"""Actual QueuePool/DBAPI lifecycle, with closed report-source and writer doubles.

No PostgreSQL, HTTP listener or journal files are created. Only this test's writer
seam is replaced; the production pool witness and exact response adapter run.
"""

import json
import logging
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import event, text
from starlette.datastructures import QueryParams
from test_release_report_export import client as client
from test_release_report_export import storage as storage
from test_resume_command_pool_read import closed_engine

from laicai.platform import host_journal as journal
from laicai.platform import host_journal_contract as contract
from laicai.platform.access_observation_runtime import AccessObservationRuntime
from laicai.platform.pool_read_guard import PoolReadUnconfirmed
from laicai.research.backtests import routes, service
from laicai.research.backtests.models import BacktestDataset, BacktestReportRecord, BacktestRun
from laicai.research.strategies.models import StrategyRelease


def probe(monkeypatch, storage, *, failure=None, muted=None, primary=None, format="json"):
    case = closed_engine(failing_phase=failure)
    state = SimpleNamespace(
        engine=case.engine,
        host_journal_cleanup_confirmed=True,
        access_observation_runtime=AccessObservationRuntime(),
    )
    original_logger = case.engine.pool.logger
    pool_logger = getattr(original_logger, "logger", original_logger)
    disabled = logging.root.manager.disable
    if muted == "disabled":
        monkeypatch.setattr(pool_logger, "disabled", True)
    elif muted == "global":
        logging.disable(logging.CRITICAL)
    elif muted == "none":
        # Retain the real checkout and reset lifecycle. Null the pool logger
        # only once the connection exists; SQLAlchemy's own log predicates
        # otherwise dereference it before any DBAPI reset can be exercised.
        monkeypatch.setattr(case.engine.pool, "_should_log_debug", lambda: False)
        monkeypatch.setattr(case.engine.pool, "_should_log_info", lambda: False)
    writes = []

    def engine(request):
        assert request.app.state is state
        case.phase["value"] = "health"
        with case.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            connection.commit()
            if muted == "none":
                case.engine.pool.logger = None
        case.phase["value"] = "main"
        return case.engine

    class Session:
        def __init__(self, bind, *, autoflush):
            assert bind.engine is case.engine and autoflush is False

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            case.observations.append(("session-exit", "main"))

        def get(self, model, identity):
            if primary is not None:
                raise primary
            row = {
                BacktestReportRecord: storage.record,
                BacktestRun: storage.run,
                BacktestDataset: storage.dataset,
                StrategyRelease: storage.release,
            }[model]
            return row if row.id == identity else None

        def scalar(self, query):
            assert str(query) == "SELECT current_database()"
            return "laicai_test_export_closed_pool"

    def begin(request, action):
        assert request.app.state is state and action == "report.prepare_export"
        return journal.Attempt("9" * 32, "started", lifecycle_state=state)

    def finish(attempt, **observed):
        assert attempt.status == "started"
        # A prepared event cannot reach even this closed writer before both
        # original health/main DBAPI returns have completed successfully.
        if observed["outcome"] == "prepared":
            assert case.engine.pool.checkedout() == 0
            assert ("rollback", "health", True) in case.observations
            assert ("rollback", "main", True) in case.observations
            assert not any(row[0] == "swallowed-reset-error" for row in case.observations)
            assert state.host_journal_cleanup_confirmed is True
        writes.append(observed)
        return contract.Registration(occurrence_id=attempt.occurrence_id, status="unconfirmed")

    monkeypatch.setattr(routes, "require_engine", engine)
    monkeypatch.setattr(routes, "Session", Session)
    monkeypatch.setattr(journal, "begin_http", begin)
    monkeypatch.setattr(journal, "finish", finish)
    request = SimpleNamespace(
        app=SimpleNamespace(state=state),
        query_params=QueryParams({"format": format}),
    )
    result = None
    try:
        try:
            result = routes.export(storage.record.id, request, Response(), format)
        except BaseException as error:
            result = error
        checkedout = case.engine.pool.checkedout()
        assert checkedout == (1 if muted == "none" and failure is not None else 0)
        assert state.access_observation_runtime.idle()
        return SimpleNamespace(
            result=result,
            observed=tuple(case.observations),
            writes=writes,
            cleanup_confirmed=state.host_journal_cleanup_confirmed,
            checkedout=checkedout,
        )
    finally:
        case.engine.pool.logger = original_logger
        logging.disable(disabled)
        case.engine.dispose()


@pytest.mark.parametrize("format", ["json", "csv"])
@pytest.mark.parametrize("muted", [None, "disabled", "global", "none"])
def test_clean_pool_returns_release_exact_report_bytes_before_prepared_writer(
    monkeypatch,
    storage,
    format,
    muted,
):
    result = probe(monkeypatch, storage, muted=muted, format=format)
    assert type(result.result) is Response
    public = routes.public_report(storage.record)
    expected = (
        json.dumps(public, ensure_ascii=False, allow_nan=False)
        if format == "json"
        else routes._export_csv(public)
    ).encode("utf-8")
    assert result.result.body == expected
    assert result.cleanup_confirmed is True
    assert len(result.writes) == 1 and result.writes[0]["outcome"] == "prepared"
    assert result.writes[0]["details"]["bytes"] == len(expected)
    assert result.result.headers["cache-control"] == "no-store"
    assert result.result.headers["x-content-type-options"] == "nosniff"
    if format == "csv":
        assert result.result.body.startswith(b"\xef\xbb\xbf")


@pytest.mark.parametrize("failure", ["health", "main"])
@pytest.mark.parametrize("muted", [None, "disabled", "global", "none"])
def test_swallowed_reset_cannot_prepare_body_or_success_event_and_marks_cleanup_unknown(
    monkeypatch,
    storage,
    failure,
    muted,
):
    result = probe(monkeypatch, storage, failure=failure, muted=muted)
    assert ("swallowed-reset-error", failure) in result.observed
    assert isinstance(result.result, HTTPException)
    assert result.result.status_code == 503
    assert result.result.detail["code"] == "BACKTEST_EXPORT_STORAGE_INVALID"
    assert "content-disposition" not in result.result.headers
    assert "CONTROLLED" not in str(result.result.detail)
    assert result.cleanup_confirmed is False
    assert result.writes and all(item["outcome"] == "unconfirmed" for item in result.writes)


@pytest.mark.parametrize("muted", [None, "disabled", "global", "none"])
@pytest.mark.parametrize("interrupted", [False, True])
def test_primary_rejection_or_interrupt_survives_secondary_reset_unknown(
    monkeypatch,
    storage,
    muted,
    interrupted,
):
    primary = (
        KeyboardInterrupt()
        if interrupted
        else service.BacktestConflict(
            "DERIVED_EXPORT_NOT_ALLOWED",
            403,
        )
    )
    result = probe(monkeypatch, storage, failure="main", muted=muted, primary=primary)
    assert ("swallowed-reset-error", "main") in result.observed
    assert result.cleanup_confirmed is False
    if interrupted:
        assert result.result is primary
        assert result.writes == []
    else:
        assert isinstance(result.result, HTTPException)
        assert result.result.status_code == 403
        assert result.result.detail["code"] == "DERIVED_EXPORT_NOT_ALLOWED"
        assert result.writes and all(item["outcome"] == "rejected" for item in result.writes)


def test_old_fixture_guard_still_delegates_real_engine_and_state(client):
    case = closed_engine(failing_phase="main")
    case.phase["value"] = "main"
    state = SimpleNamespace(host_journal_cleanup_confirmed=True)
    try:
        with pytest.raises(PoolReadUnconfirmed):
            with routes._export_read_guard(case.engine, state):
                with case.engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
                    connection.commit()
        assert state.host_journal_cleanup_confirmed is False
        assert ("swallowed-reset-error", "main") in case.observations
        assert case.engine.pool.checkedout() == 0
        assert case.engine is not client.engine
    finally:
        case.engine.dispose()


@pytest.mark.parametrize("interrupted", [False, True])
def test_owned_event_detach_unknown_marks_state_and_preserves_original_primary(
    monkeypatch,
    interrupted,
):
    case = closed_engine()
    state = SimpleNamespace(host_journal_cleanup_confirmed=True)
    original_remove, retained = event.remove, []
    primary = KeyboardInterrupt() if interrupted else None

    def failed_remove(target, name, callback):
        if target is case.engine.pool and name == "checkin":
            retained.append((target, name, callback))
            raise RuntimeError("CONTROLLED_PRIVATE_DETACH_UNKNOWN")
        return original_remove(target, name, callback)

    monkeypatch.setattr(event, "remove", failed_remove)
    try:
        result = None
        try:
            with routes._export_read_guard(case.engine, state):
                with case.engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
                    connection.commit()
                if primary is not None:
                    raise primary
        except BaseException as error:
            result = error
        assert retained and all(event.contains(*args) for args in retained)
        assert case.engine.pool.checkedout() == 0
        assert state.host_journal_cleanup_confirmed is False
        assert result is primary if interrupted else isinstance(result, PoolReadUnconfirmed)
    finally:
        # Explicitly close only this test's retained observer after preserving
        # the original unknown result; this is not a production success proof.
        for args in retained:
            if event.contains(*args):
                original_remove(*args)
        case.engine.dispose()
