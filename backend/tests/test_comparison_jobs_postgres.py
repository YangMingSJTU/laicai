"""Pair scan cursors and stale-error fencing on rollback-only TEST records."""

from datetime import timedelta

import pytest
from sqlalchemy import event, func, select, update
from test_benchmark_storage_postgres import paired
from test_comparison_storage_postgres import report, valuation_reference
from test_execution_storage_postgres import AT
from test_execution_storage_postgres import workspace as workspace  # noqa: F401
from test_valuation_storage_postgres import BorrowedSession

from laicai.execution import comparison_jobs as jobs
from laicai.execution.comparison_models import SimulationComparisonJob, SimulationComparisonReport
from laicai.execution.models import SimulationAccount
from laicai.execution.valuation_models import SimulationValuationJob

pytestmark = pytest.mark.integration
NOW = AT + timedelta(hours=8)


def progress(session, pair):
    rows = {
        "strategy": session.get(SimulationAccount, pair.strategy_account_id),
        "benchmark": session.get(SimulationAccount, pair.benchmark_account_id),
    }
    return jobs._heads(rows), jobs._watermarks(session, rows)


def save_job(session, pair, **changes):
    heads, marks = progress(session, pair)
    cursor = jobs.locked_job(session, pair.id, NOW)
    jobs.update_job(
        session, cursor, now=NOW, heads=heads, watermarks=marks, status="ready", **changes
    )
    return cursor


def source_job(session, account_id, **changes):
    job = SimulationValuationJob(
        account_id=account_id,
        last_seen_revision=0,
        next_check_at=NOW + timedelta(minutes=15),
        last_checked_at=NOW,
        status="ready",
        **changes,
    )
    session.add(job)
    session.flush()
    return job


def sources(session, pair):
    return jobs._source_markers(
        session,
        {
            side: session.get(SimulationAccount, getattr(pair, side + "_account_id"))
            for side in jobs.SIDES
        },
    )


def test_locked_job_is_idempotent_and_blocked_refresh_keeps_report(workspace):
    pair = paired(workspace)
    value = report(workspace, pair=pair)
    cursor = save_job(workspace, pair, input_hash=value.input_hash, report_id=value.id)
    assert jobs.locked_job(workspace, pair.id, NOW) is cursor
    heads, marks = progress(workspace, pair)
    jobs.update_job(
        workspace,
        cursor,
        now=NOW + timedelta(seconds=1),
        heads=heads,
        watermarks=marks,
        status="blocked",
        reason_code="SOURCE_MISSING",
    )
    assert cursor.last_report_id == value.id and cursor.last_input_hash == value.input_hash
    assert cursor.status == "blocked" and cursor.next_check_at == NOW + timedelta(
        minutes=15, seconds=1
    )


@pytest.mark.parametrize(
    "side,kind",
    [(side, kind) for side in jobs.SIDES for kind in ("revision", "valuation", "source_check")],
)
def test_scanner_reacts_to_either_head_or_watermark_before_retry_interval(
    workspace, monkeypatch, side, kind
):
    pair = paired(workspace)
    cursor = save_job(workspace, pair)
    identifier = getattr(pair, side + "_account_id")
    if kind == "revision":
        workspace.execute(
            update(SimulationAccount).where(SimulationAccount.id == identifier).values(revision=1)
        )
    elif kind == "valuation":
        valuation_reference(workspace, identifier)
    else:
        source = source_job(workspace, identifier)
        source.last_checked_at = NOW + timedelta(seconds=1)
        source.status = "blocked"
        source.reason_code = "PRICE_MISSING"
        workspace.flush()
    visited = []
    monkeypatch.setattr(jobs, "Session", lambda _: BorrowedSession(workspace))
    monkeypatch.setattr(
        jobs, "dispatch", lambda _, strategy_id: visited.append(strategy_id) or True
    )
    jobs.scan(object(), now=NOW + timedelta(seconds=1))
    assert pair.strategy_account_id in visited
    assert cursor.next_check_at > NOW + timedelta(seconds=1)


def test_current_pair_is_not_hot_looped_and_visibility_does_not_disable_due_report(
    workspace, monkeypatch
):
    pair = paired(workspace)
    save_job(workspace, pair)
    workspace.execute(
        update(SimulationAccount)
        .where(SimulationAccount.id == pair.strategy_account_id)
        .values(archived=True)
    )
    visited = []
    monkeypatch.setattr(jobs, "Session", lambda _: BorrowedSession(workspace))
    monkeypatch.setattr(
        jobs, "dispatch", lambda _, strategy_id: visited.append(strategy_id) or True
    )
    jobs.scan(object(), now=NOW + timedelta(seconds=1))
    assert pair.strategy_account_id not in visited
    jobs.scan(object(), now=NOW + timedelta(minutes=15))
    assert pair.strategy_account_id in visited


def marker_error(
    session, monkeypatch, pair, *, heads=None, watermarks=None, source_markers=None, marker=None
):
    actual_heads, actual_marks = progress(session, pair)
    monkeypatch.setattr(jobs, "Session", lambda _: BorrowedSession(session))
    monkeypatch.setattr(jobs, "utc_now", lambda: NOW + timedelta(seconds=2))
    jobs._mark_error(
        object(),
        pair.strategy_account_id,
        "postgresql://secret:password@host/db",
        started_at=NOW,
        pair_id=pair.id,
        heads=actual_heads if heads is None else heads,
        watermarks=actual_marks if watermarks is None else watermarks,
        source_markers=sources(session, pair) if source_markers is None else source_markers,
        marker=marker,
    )


def test_error_marker_locks_both_accounts_in_order_then_job_and_never_writes_facts(
    workspace, monkeypatch
):
    pair = paired(workspace)
    statements = []

    def trace(_connection, _cursor, statement, parameters, *_args):
        statements.append((statement, parameters))

    event.listen(workspace.get_bind(), "before_cursor_execute", trace)
    try:
        marker_error(workspace, monkeypatch, pair)
    finally:
        event.remove(workspace.get_bind(), "before_cursor_execute", trace)
    account_locks = [
        (index, params)
        for index, (sql, params) in enumerate(statements)
        if "FROM simulation_accounts" in sql and "FOR UPDATE" in sql
    ]
    assert len(account_locks) == 2
    locked_ids = [next(iter(params.values())) for _, params in account_locks]
    assert locked_ids == sorted((pair.strategy_account_id, pair.benchmark_account_id))
    job_lock = next(
        index
        for index, (sql, _) in enumerate(statements)
        if "FROM comparison_jobs" in sql and "FOR UPDATE" in sql
    )
    assert account_locks[-1][0] < job_lock
    assert not any(
        "INSERT INTO simulation_" in sql or "UPDATE simulation_" in sql for sql, _ in statements
    )
    cursor = workspace.get(SimulationComparisonJob, pair.id)
    assert cursor.status == "blocked" and cursor.reason_code == "COMPARISON_FAILED"


@pytest.mark.parametrize(
    "change",
    [
        "strategy_head",
        "benchmark_head",
        "strategy_value",
        "benchmark_value",
        "job_status",
        "job_time",
        "job_report",
    ],
)
def test_stale_failure_never_overwrites_newer_heads_watermarks_or_job(
    workspace, monkeypatch, change
):
    pair = paired(workspace)
    cursor = save_job(workspace, pair)
    heads, marks = progress(workspace, pair)
    marker = jobs._marker(cursor)
    if change.endswith("head"):
        side = change.removesuffix("_head")
        workspace.execute(
            update(SimulationAccount)
            .where(SimulationAccount.id == getattr(pair, side + "_account_id"))
            .values(revision=1, state_hash="e" * 64)
        )
    elif change.endswith("value"):
        side = change.removesuffix("_value")
        valuation_reference(workspace, getattr(pair, side + "_account_id"))
    elif change == "job_status":
        cursor.status = "waiting"
    elif change == "job_time":
        cursor.last_checked_at += timedelta(seconds=1)
    else:
        cursor.last_report_id = report(workspace, pair=pair).id
    workspace.flush()
    expected = jobs._marker(cursor)
    marker_error(workspace, monkeypatch, pair, heads=heads, watermarks=marks, marker=marker)
    assert jobs._marker(cursor) == expected


@pytest.mark.parametrize("side", jobs.SIDES)
@pytest.mark.parametrize("change", ["created", "checked", "status", "reason", "report"])
def test_stale_failure_cannot_override_a_newer_source_job(workspace, monkeypatch, side, change):
    pair = paired(workspace)
    cursor = save_job(workspace, pair)
    account_id = getattr(pair, side + "_account_id")
    source = None if change == "created" else source_job(workspace, account_id)
    captured = sources(workspace, pair)
    if change == "created":
        source_job(workspace, account_id)
    elif change == "checked":
        source.last_checked_at = NOW + timedelta(seconds=1)
    elif change == "status":
        source.status = "blocked"
    elif change == "reason":
        source.reason_code = "PRICE_MISSING"
    else:
        source.last_report_id = valuation_reference(workspace, account_id).id
    workspace.flush()
    expected = jobs._marker(cursor)
    marker_error(workspace, monkeypatch, pair, source_markers=captured, marker=expected)
    assert jobs._marker(cursor) == expected


def test_job_report_and_all_progress_fields_persist_without_changing_account_heads(workspace):
    pair = paired(workspace)
    strategy = valuation_reference(workspace, pair.strategy_account_id)
    benchmark = valuation_reference(workspace, pair.benchmark_account_id)
    value = report(
        workspace,
        pair=pair,
        strategy_watermark=strategy.sequence,
        benchmark_watermark=benchmark.sequence,
    )
    cursor = save_job(workspace, pair, input_hash=value.input_hash, report_id=value.id)
    assert cursor.last_strategy_revision == cursor.last_benchmark_revision == 0
    assert cursor.last_strategy_valuation_sequence == strategy.sequence
    assert cursor.last_benchmark_valuation_sequence == benchmark.sequence
    assert (
        workspace.scalar(
            select(SimulationAccount.revision).where(
                SimulationAccount.id == pair.strategy_account_id
            )
        )
        == 0
    )


def dispatch_setup(workspace, monkeypatch):
    from laicai.execution import comparison_service

    pair = paired(workspace)
    monkeypatch.setattr(jobs, "Session", lambda _: BorrowedSession(workspace))
    monkeypatch.setattr(jobs, "utc_now", lambda: NOW)
    return pair, comparison_service


def test_dispatch_runs_one_transaction_and_stores_report_and_cursor(workspace, monkeypatch):
    pair, service = dispatch_setup(workspace, monkeypatch)
    before = progress(workspace, pair)
    calls = []

    def refresh(session, strategy_id, *, test_scope):
        calls.append((strategy_id, test_scope))
        value = report(session, pair=pair)
        save_job(session, pair, input_hash=value.input_hash, report_id=value.id)
        return {"status": "incomplete", "report_id": value.id}

    monkeypatch.setattr(service, "refresh", refresh)
    assert jobs.dispatch(object(), pair.strategy_account_id) is True
    assert calls == [(pair.strategy_account_id, True)]
    cursor = workspace.get(SimulationComparisonJob, pair.id)
    assert cursor.last_report_id is not None
    assert progress(workspace, pair) == before


def test_failed_refresh_rolls_back_partial_report_before_safe_diagnostic(workspace, monkeypatch):
    pair, service = dispatch_setup(workspace, monkeypatch)
    before = progress(workspace, pair)

    def refresh(session, _strategy_id, *, test_scope):
        assert test_scope is True
        value = report(session, pair=pair)
        save_job(session, pair, input_hash=value.input_hash, report_id=value.id)
        raise RuntimeError("postgresql://secret:password@host/db")

    monkeypatch.setattr(service, "refresh", refresh)
    assert jobs.dispatch(object(), pair.strategy_account_id) is False
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationComparisonReport)
            .where(SimulationComparisonReport.pair_id == pair.id)
        )
        == 0
    )
    cursor = workspace.get(SimulationComparisonJob, pair.id)
    assert cursor.status == "blocked" and cursor.reason_code == "COMPARISON_FAILED"
    assert cursor.last_report_id is None and cursor.last_input_hash is None
    assert progress(workspace, pair) == before


def test_dispatch_cannot_treat_benchmark_id_as_the_strategy_parent(workspace, monkeypatch):
    pair, service = dispatch_setup(workspace, monkeypatch)

    def forbidden(*_args, **_kwargs):
        pytest.fail("benchmark identity must not reach refresh")

    monkeypatch.setattr(service, "refresh", forbidden)
    assert jobs.dispatch(object(), pair.benchmark_account_id) is False
    assert workspace.get(SimulationComparisonJob, pair.id) is None


def test_diagnostic_failure_logs_no_provider_message(workspace, monkeypatch, caplog):
    pair, service = dispatch_setup(workspace, monkeypatch)

    def unavailable(*_args, **_kwargs):
        raise RuntimeError("postgresql://secret:password@host/db")

    monkeypatch.setattr(service, "refresh", unavailable)
    monkeypatch.setattr(jobs, "_mark_error", unavailable)
    assert jobs.dispatch(object(), pair.strategy_account_id) is False
    assert "diagnostic deferred" in caplog.text
    assert "secret" not in caplog.text and "postgresql" not in caplog.text
