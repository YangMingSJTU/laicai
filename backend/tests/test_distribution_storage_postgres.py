"""Opt-in isolated PG guards for synthetic display DTOs, without source access.

All cases use the caller's rollback transaction; immutable history triggers are
never disabled and no service/Worker is started. These records are not live
source coverage or financial-action approvals.
"""

from copy import deepcopy
from datetime import timedelta
from uuid import uuid4

import pytest
from distribution_storage_fixtures import RECEIVED, batch
from sqlalchemy import delete, event, func, select, update
from sqlalchemy.exc import DBAPIError
from test_execution_accounts_postgres import database, workspace  # noqa: F401

from laicai.execution import corporate_sources
from laicai.market import distributions
from laicai.market.catalog import candidate_instrument, registered_instrument
from laicai.market.distribution_models import FundDistributionSnapshot
from laicai.market.models import Instrument

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def supplied(count=25, *, received_at=RECEIVED):
    return batch(count, received_at=received_at, marker=f"synthetic-pg-test-{uuid4().hex}")


def count(session):
    return session.scalar(select(func.count()).select_from(FundDistributionSnapshot))


def test_snapshot_publish_duplicate_is_one_row_and_catalog_only_gains_display_capability(workspace):
    item = supplied()
    identity = workspace.get(Instrument, item.instrument_id)
    before = deepcopy(identity.capabilities)
    verification = identity.verification_status
    original_count = count(workspace)
    source_registry = (
        dict(corporate_sources.PROVIDERS),
        corporate_sources.TRUSTED_REGISTRY,
        corporate_sources.FINALIZATION_APPROVALS,
    )
    first = distributions.publish(workspace, item)
    second = distributions.publish(workspace, item)
    assert first == {"snapshot_id": second["snapshot_id"], "created": True}
    assert second["created"] is False
    assert count(workspace) == original_count + 1
    current = registered_instrument(workspace, candidate_instrument())
    assert current.verification_status == verification
    assert current.capabilities["distributions"].status == "available"
    assert {
        key: value.model_dump(mode="json")
        for key, value in current.capabilities.items()
        if key != "distributions"
    } == {key: value for key, value in before.items() if key != "distributions"}
    assert source_registry == (
        dict(corporate_sources.PROVIDERS),
        corporate_sources.TRUSTED_REGISTRY,
        corporate_sources.FINALIZATION_APPROVALS,
    )


def test_failed_publication_rolls_back_snapshot_and_capability_as_one_transaction(
    workspace, monkeypatch
):
    item = supplied()
    identity = workspace.get(Instrument, item.instrument_id)
    before = deepcopy(identity.capabilities)
    original_count = count(workspace)
    original = workspace.flush

    def fail_after_flush(*args, **kwargs):
        changed = identity in workspace.dirty
        original(*args, **kwargs)
        if changed:
            raise RuntimeError("synthetic publication failure")

    with pytest.raises(RuntimeError, match="synthetic publication failure"):
        with workspace.begin_nested():
            monkeypatch.setattr(workspace, "flush", fail_after_flush)
            distributions.publish(workspace, item)
    monkeypatch.setattr(workspace, "flush", original)
    workspace.expire_all()
    assert count(workspace) == original_count
    assert workspace.get(Instrument, item.instrument_id).capabilities == before


@pytest.mark.parametrize("operation", ["update", "delete"])
def test_snapshot_history_rewrite_is_rejected_by_database_trigger(workspace, operation):
    identifier = distributions.publish(workspace, supplied())["snapshot_id"]
    before = deepcopy(workspace.get(FundDistributionSnapshot, identifier).payload)
    statement = (
        update(FundDistributionSnapshot).values(payload={})
        if operation == "update"
        else delete(FundDistributionSnapshot)
    ).where(FundDistributionSnapshot.id == identifier)
    with pytest.raises(DBAPIError, match="immutable"):
        with workspace.begin_nested():
            workspace.execute(statement)
    workspace.expire_all()
    assert workspace.get(FundDistributionSnapshot, identifier).payload == before


def test_new_snapshot_preserves_old_cursor_and_whole_read_is_select_only(workspace):
    first = supplied()
    original = distributions.publish(workspace, first)
    page = distributions.load_page(workspace, first.instrument_id)
    assert page["snapshot_id"] == original["snapshot_id"]
    newer = supplied(30, received_at=RECEIVED + timedelta(seconds=1))
    published = distributions.publish(workspace, newer)
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.strip().split()[0].upper())

    connection = workspace.connection()
    event.listen(connection, "before_cursor_execute", capture)
    try:
        workspace.expire_all()
        continuation = distributions.load_page(
            workspace, first.instrument_id, cursor=page["next_cursor"]
        )
        latest = distributions.load_page(workspace, first.instrument_id)
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert continuation["snapshot_id"] == original["snapshot_id"]
    assert [record["id"] for record in continuation["items"]] == [
        record.id for record in first.records[20:]
    ]
    assert continuation["summary"]["record_count"] == 25
    assert latest["snapshot_id"] == published["snapshot_id"]
    assert latest["summary"]["record_count"] == 30
    assert set(statements) == {"SELECT"}
    assert workspace.get(FundDistributionSnapshot, original["snapshot_id"]) is not None


@pytest.mark.parametrize("continuation", [False, True])
def test_distribution_capability_withdrawal_fences_first_page_and_existing_cursor(
    workspace, continuation
):
    item = supplied()
    identifier = distributions.publish(workspace, item)["snapshot_id"]
    page = distributions.load_page(workspace, item.instrument_id)
    identity = workspace.get(Instrument, item.instrument_id)
    identity.capabilities = {
        **identity.capabilities,
        "distributions": {
            "status": "disabled",
            "reason_code": "WITHDRAWN",
            "reason": "Display disabled.",
        },
    }
    workspace.flush()
    cursor = page["next_cursor"] if continuation else None
    with pytest.raises(distributions.DistributionRejected, match="DISTRIBUTIONS_DISABLED"):
        distributions.load_page(workspace, item.instrument_id, cursor=cursor)
    assert workspace.get(FundDistributionSnapshot, identifier) is not None


def test_loading_distributions_never_autoflushes_unrelated_pending_changes(workspace):
    item = supplied()
    distributions.publish(workspace, item)
    identity = workspace.get(Instrument, item.instrument_id)
    identity.name = "Synthetic pending local change, not a source update"
    assert identity in workspace.dirty
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.strip().split()[0].upper())

    connection = workspace.connection()
    event.listen(connection, "before_cursor_execute", capture)
    try:
        page = distributions.load_page(workspace, item.instrument_id)
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert page["data_mode"] == "real"
    assert identity in workspace.dirty
    assert set(statements) == {"SELECT"}
