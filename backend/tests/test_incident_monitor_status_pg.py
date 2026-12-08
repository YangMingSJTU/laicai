"""Five finite in-process observer cycles in one normally migrated owned TEST DB.

No listener or Worker process. The retained source is fingerprinted only. The
real main/runner/publisher are used; a test gate holds each 60s interval so no
unbounded background sampler can escape the context. Only owned DB cleanup runs.
"""

import asyncio
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from queue import Queue
from types import SimpleNamespace

import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from sqlalchemy import event, text
from sqlalchemy.orm import Session
from test_extended_alerts_nonempty_pg import _actual_identity
from test_incident_valuation_pg import _read
from test_incidents_http_pg import _business_preserved
from test_incidents_pg import FLAGS as INCIDENT_FLAGS
from test_incidents_pg import _source_settings

from laicai import main
from laicai.platform import incident_collection, incident_monitor
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus, PublicationResult
from laicai.platform.incident_monitor_state import database_context

FLAGS = (*INCIDENT_FLAGS, "LAICAI_MONITOR_STATUS_ACCEPTANCE")
PATH = "/api/v1/system/incident-monitor"
PRIVATE = "PRIVATE_MONITOR_TEST_DIAGNOSTIC_NOT_PUBLIC"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit API-monitor acceptance and isolated TEST flags required",
    ),
]


@contextmanager
def _readonly(engine):
    queries = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert (
            normalized.startswith(("SELECT ", "SHOW ")) or normalized == "SET TRANSACTION READ ONLY"
        )
        assert not any(
            marker in normalized
            for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "SKIP LOCKED")
        )
        if "CURRENT_DATABASE()" in normalized or "CURRENT_USER" in normalized:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        assert not any(
            marker in normalized
            for marker in (
                " FROM PLATFORM_INCIDENT",
                " FROM RESEARCH_",
                " FROM SIMULATION_",
                " FROM DECISION_WINDOWS",
                " FROM ACCOUNT_",
                " FROM CONFIRMATION_",
            )
        )
        queries.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield queries
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _get(client, engine, *, scope="real", state):
    before = fingerprint(engine)
    with _readonly(engine) as queries:
        response = client.get(PATH, params={"scope": scope})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    current = IncidentMonitorStatus.model_validate(response.json())
    assert current.scope == scope and current.authority == "serving_api"
    assert current.state == state and current.history_complete is False
    assert any("CURRENT_DATABASE()" in query for query in queries)
    assert all(
        value not in response.text
        for value in (PRIVATE, engine.url.database, '"scope_results"', '"observations"', '"pid"')
    )
    assert fingerprint(engine) == before
    return current


def _exercise(engine, settings, monkeypatch, progress, caplog):
    real_publish = incident_monitor.publish_once
    real_collect = incident_collection.collect_sources
    paused = Queue()
    gate = asyncio.Event()
    control = {"mode": "normal", "intervals": 0}
    receipts = []

    async def held_interval(seconds):
        assert seconds == 60
        control["intervals"] += 1
        assert control["intervals"] <= 5  # No sixth sampler cycle is authorized by this test.
        paused.put(control["intervals"])
        await gate.wait()
        gate.clear()

    def scoped_sources(session, *, scope, **kwargs):
        if control["mode"] == "partial" and scope == "fixture":
            raise RuntimeError(PRIVATE)
        return real_collect(session, scope=scope, **kwargs)

    def publish(received, config):
        assert received is engine
        mode = control["mode"]
        before = fingerprint(engine)
        receipt = real_publish(received, config)
        _business_preserved(before, fingerprint(engine))
        receipts.append(PublicationResult.model_validate(receipt))
        if mode == "commit_unknown":
            # A confirmed DB commit has occurred, but the controller cannot know:
            # simulate losing the function's response, not a DB rollback.
            raise RuntimeError(PRIVATE)
        return receipt

    proxy = SimpleNamespace(
        get_running_loop=asyncio.get_running_loop,
        shield=asyncio.shield,
        CancelledError=asyncio.CancelledError,
        sleep=held_interval,
    )

    def wait(cycle):
        assert paused.get(timeout=5) == cycle
        assert len(receipts) == cycle

    def release(client):
        assert client.portal is not None
        client.portal.call(gate.set)

    active_runtime = None
    with monkeypatch.context() as patch:
        patch.setattr(main, "create_database_engine", lambda _settings: engine)
        patch.setattr(incident_monitor, "asyncio", proxy)
        patch.setattr(incident_monitor, "publish_once", publish)
        patch.setattr(incident_collection, "collect_sources", scoped_sources)
        with TestClient(
            main.create_app(settings.model_copy(update={"incident_monitor_enabled": True}))
        ) as client:
            progress["stage"] = "actual-enabled-lifecycle-first-commit"
            wait(1)
            active_runtime = client.app.state.incident_monitor_runtime
            real = _get(client, engine, state="recorded")
            fixture = _get(client, engine, scope="fixture", state="recorded")
            assert real.enabled and real.last_commit.source_outcome == "sampled"
            assert fixture.last_commit.source_outcome == "sampled"
            assert real.last_commit.cycle == fixture.last_commit.cycle == 1
            assert real.observer_context != fixture.observer_context
            assert receipts[0].observations > 0
            initial_watermark, initial_rows = _read(engine, datetime.now(UTC))
            assert initial_watermark > 0 and initial_rows

            progress["stage"] = "actual-zero-added-still-confirmed-source-sample"
            release(client)
            wait(2)
            unchanged = _get(client, engine, scope="fixture", state="recorded")
            assert unchanged.last_commit.cycle == 2 and receipts[1].observations == 0
            watermark, rows = _read(engine, datetime.now(UTC))
            assert (watermark, rows) == (initial_watermark, initial_rows)

            progress["stage"] = "actual-one-scope-failure-commits-without-borrowing-success"
            control["mode"] = "partial"
            release(client)
            wait(3)
            failed_source = _get(client, engine, scope="fixture", state="source_unavailable")
            selected_good = _get(client, engine, state="recorded")
            assert failed_source.last_commit.cycle == selected_good.last_commit.cycle == 3
            assert failed_source.last_commit.source_outcome == "unavailable"
            assert selected_good.last_commit.source_outcome == "sampled"
            assert receipts[2].scope_results == {"real": "sampled", "fixture": "unavailable"}

            progress["stage"] = "actual-lock-contention-is-not-another-observer-health-proof"
            control["mode"] = "normal"
            before_busy = fingerprint(engine)
            with engine.connect() as connection, connection.begin():
                connection.execute(text("SELECT pg_advisory_xact_lock(91817,20261016)"))
                release(client)
                wait(4)
                busy = _get(client, engine, scope="fixture", state="busy")
                assert busy.last_commit == failed_source.last_commit
                assert busy.attempt.cycle == 4 and receipts[3].status == "busy"
                assert receipts[3].scope_results == {}
            assert fingerprint(engine) == before_busy

            progress["stage"] = (
                "actual-committed-response-loss-does-not-assert-rollback-or-completion"
            )
            control["mode"] = "commit_unknown"
            before_unknown, _ = _read(engine, datetime.now(UTC))
            release(client)
            wait(5)
            unconfirmed = _get(client, engine, scope="fixture", state="failed")
            assert unconfirmed.attempt.cycle == 5
            assert unconfirmed.last_commit == failed_source.last_commit
            assert (
                receipts[4].status == "recorded"
                and receipts[4].scope_results["fixture"] == "sampled"
            )
            after_unknown, _ = _read(engine, datetime.now(UTC))
            assert after_unknown > before_unknown  # The real publication did commit.
            pinned_watermark, pinned = _read(engine, datetime.now(UTC), watermark=initial_watermark)
            assert (pinned_watermark, pinned) == (initial_watermark, initial_rows)
        # Main awaited cancellation before disposing; the held interval never
        # schedules a sixth task, and no executor remains live after the context.
        progress["stage"] = "actual-lifespan-stop-and-new-api-disabled-reset"
        assert control["intervals"] == 5 and len(receipts) == 5
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin(), Session(connection, autoflush=False) as session:
                connection.execute(text("SET TRANSACTION READ ONLY"))
                context = database_context(session, scope="fixture")
        assert active_runtime.read(scope="fixture", database=context).state == "stopped"
        before_disabled = fingerprint(engine)
        with TestClient(
            main.create_app(settings.model_copy(update={"incident_monitor_enabled": False}))
        ) as client:
            disabled = _get(client, engine, scope="fixture", state="disabled")
            assert (
                not disabled.enabled and disabled.last_commit is None and disabled.attempt is None
            )
            assert disabled.observer_context != fixture.observer_context
        assert fingerprint(engine) == before_disabled and len(receipts) == 5
    assert PRIVATE not in caplog.text


def _acceptance(monkeypatch, progress, caplog):
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("MONITOR_STATUS_EXPLICIT_ISOLATION_REQUIRED")
    settings = _source_settings()
    source = create_database_engine(settings)
    original = None
    try:
        _actual_identity(source)
        original = fingerprint(source)
        with isolated_process_database(settings) as lease:
            engine = create_database_engine(lease.settings)
            try:
                progress["stage"] = "owned-database-preflight"
                _actual_identity(engine)
                assert database_health(engine).status == "ready"
                _exercise(engine, lease.settings, monkeypatch, progress, caplog)
            finally:
                engine.dispose()
    finally:
        try:
            if original is not None:
                previous = progress["stage"]
                progress["stage"] = "retained-source-preservation"
                assert fingerprint(source) == original
                progress["stage"] = previous
        finally:
            source.dispose()


def test_serving_api_monitor_records_finite_scoped_commits_and_never_makes_get_publish(
    monkeypatch, caplog
):
    progress = {"stage": "source-isolation-guard"}
    failed = None
    try:
        _acceptance(monkeypatch, progress, caplog)
    except Exception:
        failed = progress["stage"]
    if failed is not None:
        pytest.fail("MONITOR_STATUS_ACCEPTANCE_FAILED: " + failed, pytrace=False)
