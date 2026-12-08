"""Rollback-only DDL, phase uniqueness and action scanner PostgreSQL contracts."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, event, func, insert, select, text, update
from sqlalchemy.exc import DBAPIError
from test_execution_storage_postgres import AT, NEXT_HASH, command_values, fact_values, opened
from test_execution_storage_postgres import workspace as workspace  # noqa: F401

from laicai.execution import corporate_jobs as jobs
from laicai.execution import replay
from laicai.execution.corporate_models import CorporateActionJob, SimulationActionEvidence
from laicai.execution.models import SimulationAccount, SimulationCommand, SimulationFact

pytestmark = pytest.mark.integration
NOW = AT + timedelta(hours=1)


def receipt_values(session, account=None, **changes):
    """Minimum storage fixture only; not a source-approved financial instruction."""
    account = account or opened(session)
    payload = {"synthetic_storage_test": True, "actions": []}
    input_hash = replay.digest(payload)
    return {
        "id": replay.digest({"account_id": account["id"], "input_hash": input_hash}),
        "account_id": account["id"],
        "instrument_id": account["instrument_id"],
        "currency": account["currency"],
        "source_id": "fixture-corporate-storage/v1",
        "data_mode": "fixture",
        "covered_from": AT - timedelta(days=1),
        "covered_through": AT + timedelta(days=30),
        "available_at": AT - timedelta(hours=2),
        "recorded_at": AT - timedelta(hours=1),
        "input_hash": input_hash,
        "payload": payload,
        **changes,
    }


def receipt(session, **changes):
    values = receipt_values(session, **changes)
    session.execute(insert(SimulationActionEvidence).values(**values))
    return session.get(SimulationActionEvidence, values["id"])


@pytest.mark.parametrize(
    "field", [column.name for column in SimulationActionEvidence.__table__.columns]
)
def test_every_receipt_field_is_immutable(workspace, field):
    value = receipt(workspace)
    original = getattr(value, field)
    if field in ("covered_from", "covered_through", "available_at", "recorded_at"):
        replacement = original + timedelta(seconds=1)
    elif field == "payload":
        replacement = {"revised": True}
    else:
        replacement = "changed"
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(
            update(SimulationActionEvidence)
            .where(SimulationActionEvidence.id == value.id)
            .values(**{field: replacement})
        )
    assert getattr(workspace.get(SimulationActionEvidence, value.id), field) == original


def test_receipt_delete_is_forbidden_and_source_can_precede_account_opening(workspace):
    value = receipt(workspace)
    assert value.recorded_at < workspace.get(SimulationAccount, value.account_id).created_at
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(
            delete(SimulationActionEvidence).where(SimulationActionEvidence.id == value.id)
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"account_id": "unknown"},
        {"instrument_id": "TEST:unknown"},
        {"instrument_id": "REAL:identity"},
        {"currency": "USD"},
        {"data_mode": "real"},
        {"covered_through": AT - timedelta(days=2)},
        {"available_at": NOW},
        {"payload": []},
        {"input_hash": "x" * 64},
        {"id": "too-short"},
        {"source_id": "   "},
    ],
)
def test_receipt_foreign_keys_context_hash_shapes_and_time_checks(workspace, changes):
    supplied = receipt_values(workspace, **changes)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationActionEvidence).values(**supplied))


def test_receipt_cannot_bind_existing_different_accounts_identity(workspace):
    first, second = opened(workspace), opened(workspace)
    supplied = receipt_values(workspace, account=first, account_id=second["id"])
    with pytest.raises(DBAPIError, match="own account identity"), workspace.begin_nested():
        workspace.execute(insert(SimulationActionEvidence).values(**supplied))


def test_same_receipt_identity_deduplicates_but_revisions_can_append(workspace):
    account = opened(workspace)
    supplied = receipt_values(workspace, account=account)
    workspace.execute(insert(SimulationActionEvidence).values(**supplied))
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationActionEvidence).values(**supplied))
    revised = supplied | {"payload": {"synthetic_storage_test": True, "revised": True}}
    revised["input_hash"] = replay.digest(revised["payload"])
    revised["id"] = replay.digest(
        {"account_id": account["id"], "input_hash": revised["input_hash"]}
    )
    workspace.execute(insert(SimulationActionEvidence).values(**revised))
    assert workspace.get(SimulationActionEvidence, supplied["id"]).payload == supplied["payload"]
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationActionEvidence)
            .where(SimulationActionEvidence.account_id == account["id"])
        )
        == 2
    )


def action_payload(**changes):
    return {"action_key": "fixture-dividend", "phase": "record", "terms_hash": "a" * 64, **changes}


@pytest.mark.parametrize("phase", ["record", "accrue", "pay", "split"])
def test_financial_phase_is_unique_even_with_different_command_and_receipt_terms(workspace, phase):
    account = opened(workspace)
    first = fact_values(account["id"], operation="action", payload=action_payload(phase=phase))
    workspace.execute(insert(SimulationFact).values(**first))
    duplicate = fact_values(
        account["id"],
        operation="action",
        sequence=2,
        previous_hash=NEXT_HASH,
        payload=action_payload(phase=phase, terms_hash="b" * 64),
    )
    assert duplicate["command_key"] != first["command_key"]
    with pytest.raises(DBAPIError, match="uq_simulation_action_phase"), workspace.begin_nested():
        workspace.execute(insert(SimulationFact).values(**duplicate))
    next_action = duplicate | {"payload": action_payload(action_key="another-action", phase=phase)}
    workspace.execute(insert(SimulationFact).values(**next_action))
    other = opened(workspace)
    workspace.execute(
        insert(SimulationFact).values(
            **fact_values(other["id"], operation="action", payload=action_payload(phase=phase))
        )
    )


@pytest.mark.parametrize(
    "payload",
    [
        {},
        action_payload(action_key=None),
        action_payload(action_key=1),
        action_payload(action_key="  "),
        action_payload(phase="unknown"),
        action_payload(phase=None),
        action_payload(terms_hash=None),
        action_payload(terms_hash="z" * 64),
    ],
)
def test_action_payload_minimum_contract_cannot_bypass_unique_index_with_nulls(workspace, payload):
    account = opened(workspace)
    with pytest.raises(DBAPIError, match="simulation_action_payload"), workspace.begin_nested():
        workspace.execute(
            insert(SimulationFact).values(
                **fact_values(account["id"], operation="action", payload=payload)
            )
        )


def test_separate_phases_share_action_identity_and_action_command_is_immutable(workspace):
    account = opened(workspace)
    for sequence, phase in enumerate(("record", "accrue", "pay"), start=1):
        fields = {"previous_hash": NEXT_HASH} if sequence > 1 else {}
        workspace.execute(
            insert(SimulationFact).values(
                **fact_values(
                    account["id"],
                    operation="action",
                    sequence=sequence,
                    payload=action_payload(phase=phase),
                    **fields,
                )
            )
        )
    command = command_values(account["id"], operation="action")
    workspace.execute(insert(SimulationCommand).values(**command))
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(
            update(SimulationCommand)
            .where(SimulationCommand.key == command["key"])
            .values(response={})
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"account_id": str(uuid4())},
        {"last_seen_revision": -1},
        {"last_input_hash": "invalid"},
        {"status": "paid"},
        {"last_checked_at": NOW + timedelta(seconds=1)},
    ],
)
def test_job_foreign_key_and_cursor_constraints(workspace, changes):
    account = opened(workspace)
    values = {"account_id": account["id"], "next_check_at": NOW, "status": "waiting", **changes}
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(CorporateActionJob).values(**values))


def test_readonly_connection_cannot_insert_action_cursor(workspace):
    engine = workspace.get_bind().engine
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION READ ONLY"))
        with pytest.raises(DBAPIError, match="read-only"):
            connection.execute(
                insert(CorporateActionJob).values(
                    account_id=str(uuid4()), next_check_at=NOW, status="waiting"
                )
            )


def test_job_idempotency_monotonicity_and_receipt_job_atomic_rollback(workspace):
    account = opened(workspace)
    job = jobs.locked_job(workspace, account["id"], now=NOW)
    assert jobs.locked_job(workspace, account["id"], now=NOW) is job
    jobs.update_job(workspace, job, now=NOW, head_revision=0, status="ready", input_hash="f" * 64)
    with pytest.raises(jobs.CorporateJobRejected, match="CLOCK_INVALID"):
        jobs.locked_job(workspace, account["id"], now=NOW - timedelta(seconds=1))
    with pytest.raises(RuntimeError), workspace.begin_nested():
        value = receipt(workspace, account=account)
        receipt_id = value.id
        jobs.update_job(
            workspace, job, now=NOW, head_revision=1, status="blocked", input_hash=value.input_hash
        )
        raise RuntimeError("injected publication failure")
    assert (
        workspace.scalar(
            select(SimulationActionEvidence.id).where(SimulationActionEvidence.id == receipt_id)
        )
        is None
    )
    workspace.refresh(job)
    assert job.last_seen_revision == 0 and job.last_input_hash == "f" * 64


class BorrowedSession:
    def __init__(self, session):
        self.session = session

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def __getattr__(self, name):
        return getattr(self.session, name)

    def begin(self):
        return self.session.begin_nested()


def mark_error(monkeypatch, session, account_id, *, marker=None, at=NOW):
    monkeypatch.setattr(jobs, "Session", lambda _: BorrowedSession(session))
    monkeypatch.setattr(jobs, "utc_now", lambda: at)
    jobs._mark_error(
        session.get_bind(),
        account_id,
        "postgresql://secret:password@host/db",
        started_at=NOW,
        head_revision=0,
        marker=marker,
    )


def test_failed_check_only_updates_cursor_and_locks_account_before_job(workspace, monkeypatch):
    account = opened(workspace)
    statements = []

    def trace(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    connection = workspace.get_bind()
    event.listen(connection, "before_cursor_execute", trace)
    try:
        mark_error(monkeypatch, workspace, account["id"])
    finally:
        event.remove(connection, "before_cursor_execute", trace)
    account_lock = next(
        i
        for i, sql in enumerate(statements)
        if "FROM simulation_accounts" in sql and "FOR UPDATE" in sql
    )
    job_lock = next(
        i for i, sql in enumerate(statements) if "FROM action_jobs" in sql and "FOR UPDATE" in sql
    )
    assert account_lock < job_lock
    job = workspace.get(CorporateActionJob, account["id"])
    assert job.status == "blocked" and job.reason_code == "ACTION_FAILED"
    assert workspace.get(SimulationAccount, account["id"]).revision == 0
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationFact)
            .where(SimulationFact.account_id == account["id"])
        )
        == 0
    )


@pytest.mark.parametrize("case", ["new_head", "new_input", "new_time", "new_status"])
def test_stale_failure_cannot_replace_newer_phase_or_cursor(workspace, monkeypatch, case):
    account = opened(workspace)
    job = jobs.locked_job(workspace, account["id"], now=NOW)
    jobs.update_job(workspace, job, now=NOW, head_revision=0, status="blocked")
    before = jobs._marker(job)
    if case == "new_head":
        workspace.execute(
            update(SimulationAccount)
            .where(SimulationAccount.id == account["id"])
            .values(revision=1)
        )
    else:
        changes = {
            "new_input": {"input_hash": "e" * 64},
            "new_time": {"now": NOW + timedelta(seconds=1)},
            "new_status": {"status": "waiting"},
        }[case]
        jobs.update_job(
            workspace, job, **{"now": NOW, "head_revision": 0, "status": "blocked", **changes}
        )
    expected = jobs._marker(job)
    mark_error(monkeypatch, workspace, account["id"], marker=before, at=NOW + timedelta(seconds=2))
    assert jobs._marker(job) == expected
