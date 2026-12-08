"""Opt-in transactional helper checks; synthetic DTOs, no live source or Worker.

The helper's short sessions join the workspace connection through SAVEPOINTs.
Their commits cannot escape the caller-owned outer rollback transaction. Sweep
is deliberately not run here: its independent durable scheduling is tested
offline rather than making hidden commits in a shared integration database.
"""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from distribution_storage_fixtures import batch
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import database, workspace  # noqa: F401

from laicai.market import distribution_collection as collection
from laicai.market import distributions
from laicai.market.catalog import candidate_instrument
from laicai.market.distribution_models import FundDistributionSnapshot
from laicai.market.models import Instrument
from laicai.market.providers.sse_distributions import DisclosureRejected
from laicai.platform.models import PlatformMetadata

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


@pytest.fixture
def isolated_collection(workspace, database, monkeypatch):
    identity = workspace.get(Instrument, collection.INSTRUMENT_ID)
    if identity is None:
        identity = Instrument(**candidate_instrument().model_dump(mode="json"))
        workspace.add(identity)
    # This is only a local test setup, fully rolled back by workspace.
    identity.capabilities = candidate_instrument().model_dump(mode="json")["capabilities"]
    workspace.flush()
    connection = workspace.connection()

    def nested_session(engine):
        assert engine is database
        return Session(connection, join_transaction_mode="create_savepoint")

    monkeypatch.setattr(collection, "Session", nested_session)
    monkeypatch.setattr(collection, "database_health", lambda _: SimpleNamespace(status="ready"))
    supplied = batch(1, marker=f"synthetic-collection-pg-{uuid4().hex}")
    calls = []

    def offline_collect():
        calls.append("collect")
        return supplied

    monkeypatch.setattr(collection, "collect", offline_collect)
    return SimpleNamespace(batch=supplied, identity=identity, calls=calls, engine=database)


def snapshot_count(workspace):
    return workspace.scalar(select(func.count()).select_from(FundDistributionSnapshot))


def test_helper_publishes_snapshot_and_success_metadata_in_one_savepoint(
    workspace, isolated_collection
):
    item = isolated_collection
    before = snapshot_count(workspace)
    result = collection.collect_and_publish(item.engine)
    workspace.expire_all()
    assert item.calls == ["collect"]
    assert result["created"] is True
    assert snapshot_count(workspace) == before + 1
    row = workspace.get(FundDistributionSnapshot, result["snapshot_id"])
    assert row.payload == item.batch.model_dump(mode="json")
    assert workspace.get(PlatformMetadata, collection.SUCCESS_KEY).value == (
        item.batch.received_at.isoformat()
    )
    assert workspace.get(PlatformMetadata, collection.REASON_KEY).value == "DISCLOSURE_RECORDS_ONLY"
    assert (
        workspace.get(Instrument, item.batch.instrument_id).capabilities["distributions"]["status"]
        == "available"
    )
    assert workspace.connection().in_transaction()


def test_metadata_failure_rolls_back_new_snapshot_and_preserves_previous_snapshot_and_success(
    workspace, isolated_collection, monkeypatch
):
    item = isolated_collection
    previous = batch(
        1,
        received_at=item.batch.received_at - timedelta(seconds=1),
        marker=f"synthetic-previous-pg-{uuid4().hex}",
    )
    old_result = distributions.publish(workspace, previous)
    old_payload = deepcopy(
        workspace.get(FundDistributionSnapshot, old_result["snapshot_id"]).payload
    )
    collection._metadata(workspace, collection.SUCCESS_KEY, previous.received_at.isoformat())
    collection._metadata(workspace, collection.REASON_KEY, "DISCLOSURE_TIMEOUT")
    workspace.flush()
    before = snapshot_count(workspace)
    capability_before = deepcopy(item.identity.capabilities)
    original = collection._metadata

    def fail_reason(session, key, value):
        original(session, key, value)
        if key == collection.REASON_KEY:
            raise RuntimeError("synthetic metadata failure after snapshot insertion")

    monkeypatch.setattr(collection, "_metadata", fail_reason)
    with pytest.raises(RuntimeError, match="synthetic metadata failure"):
        collection.collect_and_publish(item.engine)
    workspace.expire_all()
    assert item.calls == ["collect"]
    assert snapshot_count(workspace) == before
    assert workspace.get(FundDistributionSnapshot, old_result["snapshot_id"]).payload == old_payload
    assert workspace.get(Instrument, item.batch.instrument_id).capabilities == capability_before
    assert workspace.get(PlatformMetadata, collection.SUCCESS_KEY).value == (
        previous.received_at.isoformat()
    )
    assert workspace.get(PlatformMetadata, collection.REASON_KEY).value == "DISCLOSURE_TIMEOUT"
    assert workspace.connection().in_transaction()


def test_disabled_helper_never_collects_or_changes_existing_snapshot(
    workspace, isolated_collection
):
    item = isolated_collection
    old_result = distributions.publish(workspace, item.batch)
    old_payload = deepcopy(
        workspace.get(FundDistributionSnapshot, old_result["snapshot_id"]).payload
    )
    item.identity.capabilities = {
        **item.identity.capabilities,
        "distributions": {
            "status": "disabled",
            "reason_code": "WITHDRAWN",
            "reason": "Synthetic display withdrawal.",
        },
    }
    workspace.flush()
    before = snapshot_count(workspace)
    with pytest.raises(DisclosureRejected, match="^DISCLOSURE_SOURCE_DISABLED$"):
        collection.collect_and_publish(item.engine)
    workspace.expire_all()
    assert item.calls == []
    assert snapshot_count(workspace) == before
    assert workspace.get(FundDistributionSnapshot, old_result["snapshot_id"]).payload == old_payload
    assert (
        workspace.get(Instrument, item.batch.instrument_id).capabilities["distributions"]["status"]
        == "disabled"
    )
    assert workspace.connection().in_transaction()
