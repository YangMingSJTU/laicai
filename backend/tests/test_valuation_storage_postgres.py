"""Rollback-only report immutability and scanner-state checks on dedicated PostgreSQL."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, event, func, insert, select, update
from sqlalchemy.exc import DBAPIError
from test_execution_storage_postgres import AT, INITIAL_HASH, NEXT_HASH, fact_values, opened
from test_execution_storage_postgres import workspace as workspace  # noqa: F401

from laicai.execution import valuation_jobs as jobs
from laicai.execution.models import SimulationAccount, SimulationFact
from laicai.execution.valuation_models import SimulationValuationJob, SimulationValuationReport

pytestmark = pytest.mark.integration
NOW = AT + timedelta(hours=1)


def values(session, account=None, *, prefix=0, **changes):
    """Minimum DDL-only fixture, never advertised as a replayable financial report."""
    account = account or opened(session)
    fact = None
    if prefix:
        fact = fact_values(account["id"], operation="state")
        session.execute(insert(SimulationFact).values(**fact))
    return {
        "id": uuid4().hex * 2,
        "account_id": account["id"],
        "account_revision": prefix,
        "state_hash": NEXT_HASH if prefix else INITIAL_HASH,
        "binding_hash": account["binding_hash"],
        "last_fact_id": fact["id"] if fact else None,
        "as_of": AT + timedelta(microseconds=1),
        "known_at": NOW,
        "recorded_at": NOW + timedelta(seconds=1),
        "account_payload": {"synthetic_storage_test": True},
        "inputs": {"prices": []},
        "input_hash": "2" * 64,
        "manifest": {"contract": "synthetic-storage/v1"},
        "manifest_hash": "3" * 64,
        "payload": {"equity": None},
        "payload_hash": "4" * 64,
        "status": "incomplete",
        **changes,
    }


def report(session, **changes):
    supplied = values(session, **changes)
    session.execute(insert(SimulationValuationReport).values(**supplied))
    return session.get(SimulationValuationReport, supplied["id"])


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "account_id",
        "account_revision",
        "state_hash",
        "binding_hash",
        "last_fact_id",
        "as_of",
        "known_at",
        "recorded_at",
        "account_payload",
        "inputs",
        "input_hash",
        "manifest",
        "manifest_hash",
        "payload",
        "payload_hash",
        "status",
    ],
)
def test_report_fields_cannot_be_rewritten(workspace, field):
    value = report(workspace)
    original = getattr(value, field)
    if field in ("as_of", "known_at", "recorded_at"):
        replacement = original + timedelta(seconds=1)
    elif field == "account_revision":
        replacement = 2
    elif isinstance(original, dict):
        replacement = {"changed": True}
    else:
        replacement = "changed"
    with pytest.raises(DBAPIError, match="reports are immutable"):
        with workspace.begin_nested():
            workspace.execute(
                update(SimulationValuationReport)
                .where(SimulationValuationReport.id == value.id)
                .values(**{field: replacement})
            )
    assert getattr(workspace.get(SimulationValuationReport, value.id), field) == original


def test_report_cannot_be_deleted(workspace):
    value = report(workspace)
    with pytest.raises(DBAPIError, match="reports are immutable"):
        with workspace.begin_nested():
            workspace.execute(
                delete(SimulationValuationReport).where(SimulationValuationReport.id == value.id)
            )


@pytest.mark.parametrize(
    "changes",
    [
        {"account_revision": -1},
        {"last_fact_id": "f" * 64},
        {"status": "ready"},
        {"inputs": []},
        {"account_payload": None},
        {"manifest": []},
        {"payload": []},
        {"binding_hash": "f" * 64},
        {"as_of": AT - timedelta(seconds=1)},
        {"known_at": AT},
        {"recorded_at": AT},
    ],
)
def test_report_storage_shape_time_and_account_binding_constraints(workspace, changes):
    supplied = values(workspace, **changes)
    with pytest.raises(DBAPIError):
        with workspace.begin_nested():
            workspace.execute(insert(SimulationValuationReport).values(**supplied))


@pytest.mark.parametrize("case", ["wrong_owner", "wrong_revision", "wrong_state", "future_known"])
def test_report_requires_its_own_complete_fact_prefix_anchor(workspace, case):
    supplied = values(workspace, prefix=1)
    if case == "wrong_owner":
        supplied["account_id"] = opened(workspace)["id"]
    elif case == "wrong_revision":
        supplied["account_revision"] = 2
    elif case == "wrong_state":
        supplied["state_hash"] = "f" * 64
    else:
        supplied["known_at"] = AT + timedelta(microseconds=2)
    with pytest.raises(DBAPIError, match="complete fact prefix anchor"):
        with workspace.begin_nested():
            workspace.execute(insert(SimulationValuationReport).values(**supplied))


def test_late_recorded_prefix_is_legal_when_known_at_covers_it(workspace):
    value = report(workspace, prefix=1)
    fact = workspace.get(SimulationFact, value.last_fact_id)
    assert value.as_of < fact.processed_at <= value.known_at
    assert value.state_hash == fact.result_hash and value.account_revision == fact.sequence


def test_semantic_identity_ignores_repeated_check_clocks_but_preserves_input_revisions(workspace):
    supplied = values(workspace)
    workspace.execute(insert(SimulationValuationReport).values(**supplied))
    repeated = supplied | {
        "id": uuid4().hex * 2,
        "known_at": NOW + timedelta(minutes=1),
        "recorded_at": NOW + timedelta(minutes=2),
    }
    with pytest.raises(DBAPIError, match="valuation_semantic_identity"):
        with workspace.begin_nested():
            workspace.execute(insert(SimulationValuationReport).values(**repeated))
    revised = repeated | {"input_hash": "5" * 64, "inputs": {"revised_price": True}}
    workspace.execute(insert(SimulationValuationReport).values(**revised))
    assert workspace.get(SimulationValuationReport, supplied["id"]).inputs == {"prices": []}
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationValuationReport)
            .where(SimulationValuationReport.account_id == supplied["account_id"])
        )
        == 2
    )


def test_report_sequence_is_generated_unique_and_independent_of_equal_timestamps(workspace):
    account = opened(workspace)
    first = report(workspace, account=account)
    second = report(workspace, account=account, input_hash="5" * 64)
    assert first.recorded_at == second.recorded_at and second.sequence > first.sequence > 0
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationValuationReport)
            .where(
                SimulationValuationReport.account_id == account["id"],
                SimulationValuationReport.sequence <= first.sequence,
            )
        )
        == 1
    )
    with pytest.raises(DBAPIError):
        with workspace.begin_nested():
            workspace.execute(
                update(SimulationValuationReport)
                .where(SimulationValuationReport.id == first.id)
                .values(sequence=second.sequence + 1)
            )
    with pytest.raises(DBAPIError):
        with workspace.begin_nested():
            workspace.execute(
                insert(SimulationValuationReport).values(
                    **values(
                        workspace,
                        account=account,
                        input_hash="6" * 64,
                        sequence=123456789,
                    )
                )
            )


def test_job_preserves_previous_report_on_blocked_checks_and_tracks_head_not_prefix(workspace):
    value = report(workspace, prefix=1)
    cursor = jobs.locked_job(workspace, value.account_id, now=NOW)
    jobs.update_job(
        workspace,
        cursor,
        now=NOW,
        head_revision=5,
        status="incomplete",
        input_hash=value.input_hash,
        report_id=value.id,
    )
    jobs.update_job(
        workspace,
        cursor,
        now=NOW + timedelta(minutes=15),
        head_revision=6,
        status="blocked",
        reason_code="MISSING_PROVIDER",
    )
    assert cursor.last_report_id == value.id and cursor.last_input_hash == value.input_hash
    assert cursor.last_seen_revision == 6 and value.account_revision == 1
    assert cursor.next_check_at == NOW + timedelta(minutes=30)


def test_job_pointer_cannot_reference_another_accounts_report(workspace):
    value = report(workspace)
    another = opened(workspace)
    with pytest.raises(DBAPIError, match="must belong to its account"):
        with workspace.begin_nested():
            workspace.execute(
                insert(SimulationValuationJob).values(
                    account_id=another["id"],
                    last_seen_revision=0,
                    last_report_id=value.id,
                    next_check_at=NOW,
                    status="ready",
                )
            )


def test_job_is_idempotent_and_refuses_regressed_clock(workspace):
    account = opened(workspace)
    cursor = jobs.locked_job(workspace, account["id"], now=NOW)
    assert jobs.locked_job(workspace, account["id"], now=NOW) is cursor
    jobs.update_job(workspace, cursor, now=NOW, head_revision=0, status="blocked")
    with pytest.raises(jobs.ValuationJobRejected, match="CLOCK_INVALID"):
        jobs.locked_job(workspace, account["id"], now=NOW - timedelta(seconds=1))
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationValuationJob)
            .where(SimulationValuationJob.account_id == account["id"])
        )
        == 1
    )


def test_report_and_job_rollback_together(workspace):
    with pytest.raises(RuntimeError):
        with workspace.begin_nested():
            value = report(workspace)
            report_id, account_id = value.id, value.account_id
            cursor = jobs.locked_job(workspace, account_id, now=NOW)
            jobs.update_job(
                workspace, cursor, now=NOW, head_revision=0, status="incomplete", report_id=value.id
            )
            raise RuntimeError("injected failure")
    assert (
        workspace.scalar(
            select(SimulationValuationReport.id).where(SimulationValuationReport.id == report_id)
        )
        is None
    )
    assert (
        workspace.scalar(
            select(SimulationValuationJob.account_id).where(
                SimulationValuationJob.account_id == account_id
            )
        )
        is None
    )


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


def mark_error(monkeypatch, session, account_id, *, marker=None, head=0, at=NOW):
    monkeypatch.setattr(jobs, "Session", lambda _: BorrowedSession(session))
    monkeypatch.setattr(jobs, "utc_now", lambda: at)
    jobs._mark_error(
        session.get_bind(),
        account_id,
        "postgresql://secret:password@host/db",
        started_at=NOW,
        head_revision=head,
        marker=marker,
    )


def test_error_diagnostic_does_not_write_financial_history_and_has_account_job_lock_order(
    workspace, monkeypatch
):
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
        i
        for i, sql in enumerate(statements)
        if "FROM valuation_jobs" in sql and "FOR UPDATE" in sql
    )
    assert account_lock < job_lock
    cursor = workspace.get(SimulationValuationJob, account["id"])
    assert cursor.status == "blocked" and cursor.reason_code == "VALUATION_FAILED"
    assert cursor.next_check_at == NOW + timedelta(minutes=15)
    assert workspace.get(SimulationAccount, account["id"]).revision == 0
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationFact)
            .where(SimulationFact.account_id == account["id"])
        )
        == 0
    )


@pytest.mark.parametrize("case", ["new_head", "new_report", "new_time", "new_status"])
def test_stale_failure_cannot_replace_newer_job_or_head(workspace, monkeypatch, case):
    account = opened(workspace)
    cursor = jobs.locked_job(workspace, account["id"], now=NOW)
    jobs.update_job(workspace, cursor, now=NOW, head_revision=0, status="blocked")
    before = jobs._marker(cursor)
    if case == "new_head":
        workspace.execute(
            update(SimulationAccount)
            .where(SimulationAccount.id == account["id"])
            .values(revision=1)
        )
    elif case == "new_report":
        value = report(workspace, account=account)
        jobs.update_job(
            workspace, cursor, now=NOW, head_revision=0, status="incomplete", report_id=value.id
        )
    elif case == "new_time":
        jobs.update_job(
            workspace, cursor, now=NOW + timedelta(seconds=1), head_revision=0, status="blocked"
        )
    else:
        jobs.update_job(
            workspace, cursor, now=NOW, head_revision=0, status="waiting", reason_code="NEW_STATUS"
        )
    expected = jobs._marker(cursor)
    mark_error(monkeypatch, workspace, account["id"], marker=before, at=NOW + timedelta(seconds=2))
    assert jobs._marker(cursor) == expected
