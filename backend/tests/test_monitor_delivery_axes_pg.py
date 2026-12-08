"""Finite monitor-v2 acceptance in newly owned PostgreSQL TEST databases only.

The shared capture lease requires both explicit isolation flags and the exact
private logical admin URL; it never connects to or fingerprints a retained DB.
Normal TEST writers produce Run and Attempt sources. Only synchronous monitor
callbacks and a real in-process read-only route run: no main lifespan, observer
loop, Worker, listener, provider I/O, synthetic real research, or invented receipt.
Reverse real-pending projection is covered by the independent collection units.
"""

import os
import re
from contextlib import contextmanager

import pytest
from accept_account_matrix import fingerprint
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session
from test_research_jobs import enqueue
from test_task_source_capture_pg import FLAGS, PRIVATE, _events, _safe_pg
from test_task_source_capture_pg import captured as captured
from test_task_source_delivery_pg import (
    _business_preserved,
    _head,
    _new_run_only,
    _raw_platform_events,
    _receipts,
    _validate_deliveries,
)
from test_task_source_delivery_pg import delivery_env as delivery_env

from laicai.platform import incident_collection, incident_monitor, incident_monitor_routes
from laicai.platform.incident_models import PlatformIncident
from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus, PublicationResult
from laicai.platform.incident_monitor_state import MonitorRuntime

PATH = "/api/v1/system/incident-monitor"
ORIGIN = "http://127.0.0.1:8000"
SCOPES = {"real": "sampled", "fixture": "sampled"}
CAUGHT_UP = {"real": "no_pending", "fixture": "no_pending"}
FIXTURE_PENDING = {"real": "no_pending", "fixture": "pending"}
FROM_TABLE = re.compile(r'\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"?([A-Z_][A-Z_0-9]*)"?')
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit task-source capture acceptance and isolation flags required",
    ),
]


@contextmanager
def _serving_monitor(env):
    settings = env.settings.model_copy(update={"incident_monitor_enabled": True})
    runtime = MonitorRuntime(env.engine, enabled=True)
    # Include the actual route, without constructing main or replacing startup.
    app = FastAPI()
    app.include_router(incident_monitor_routes.router, prefix="/api/v1")
    app.state.engine = env.engine
    app.state.settings = settings
    app.state.incident_monitor_runtime = runtime
    try:
        with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 50000)) as client:
            yield settings, runtime, client
    finally:
        runtime.stopping()
        runtime.stopped()


@contextmanager
def _readonly_status_sql(engine):
    statements = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert normalized.startswith(("SELECT ", "SHOW ")) or normalized == (
            "SET TRANSACTION READ ONLY"
        )
        assert not any(
            marker in normalized
            for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "SKIP LOCKED")
        )
        # Health may read its version/queue metadata, not mutable sources,
        # journal/receipts, incidents, or financial data. to_regclass literals
        # do not constitute source-table reads.
        assert set(FROM_TABLE.findall(normalized)) <= {"ALEMBIC_VERSION", "PLATFORM_METADATA"}
        if "CURRENT_DATABASE()" in normalized or "CURRENT_USER" in normalized:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        statements.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _get_status(client, env, *, scope, state, source, delivery, cycle):
    before = fingerprint(env.engine)
    with _readonly_status_sql(env.engine) as statements:
        response = client.get(PATH, params={"scope": scope})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    status = IncidentMonitorStatus.model_validate(response.json())
    assert status.contract == "platform-incident-monitor/v2"
    assert status.scope == scope and status.state == state
    assert status.authority == "serving_api" and status.enabled is True
    assert status.history_complete is False
    assert status.attempt.cycle == status.last_commit.cycle == cycle
    assert status.attempt.outcome == state
    assert status.last_commit.source_outcome == source
    assert status.last_commit.delivery_outcome == delivery
    assert any("CURRENT_DATABASE()" in statement for statement in statements)
    assert all(
        marker not in response.text
        for marker in (
            PRIVATE,
            env.engine.url.database,
            '"scope_results"',
            '"delivery_results"',
            '"observations"',
            '"pid"',
        )
    )
    assert fingerprint(env.engine) == before
    return status


def _cycle(env, settings, runtime):
    cycle = runtime.queue()
    result = PublicationResult.model_validate(
        incident_monitor._publish(env.engine, settings, runtime, cycle)
    )
    assert result.contract == "platform-incident-publication/v2"
    assert result.status == "recorded"
    assert runtime.finish(cycle, result) is True
    return cycle, result


def _assert_no_healthy_market_incident(engine):
    with Session(engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(PlatformIncident)
                .where(
                    PlatformIncident.source_type == "task",
                    PlatformIncident.source_key == "market_research",
                )
            )
            == 0
        )


@_safe_pg()
def test_batch_100_leaves_only_fixture_attempt_pending_without_polluting_real(delivery_env):
    env = delivery_env
    with Session(env.engine) as session, session.begin():
        runs = {_new_run_only(env, session=session, blocked=False) for _ in range(98)}
    queued = enqueue(env.captured.market)
    sources = _events(env.engine)
    assert len(runs) == 98 and len(sources) == 101
    assert all(row["after"]["status"] in {"retry_wait", "queued"} for row in sources)
    assert sources[-1]["source_relation"] == "research_attempts"
    assert sources[-1]["run_id"] == queued[0]
    assert sources[-1]["context"]["data_mode"] == "fixture"
    assert "data_mode" not in sources[-1]["after"]
    assert all(
        row["after"]["data_mode"] == "fixture"
        for row in sources
        if row["source_relation"] == "research_runs"
    )
    assert _receipts(env.engine) == []

    with _serving_monitor(env) as (settings, runtime, client):
        with _business_preserved(env.engine):
            first_cycle, first = _cycle(env, settings, runtime)
            assert first.scope_results == SCOPES and first.delivery_results == FIXTURE_PENDING
            receipts = _validate_deliveries(env.engine)
            assert len(receipts) == 100
            assert {row["source_event_id"] for row in receipts} == {
                row["id"] for row in sources[:-1]
            }
            assert all(row["outcome"] == "ignored" for row in receipts)
            # Only Attempt.context can classify the remaining source. No Run
            # source remains to mask an incorrect projection of Attempt.after.
            assert sources[-1]["id"] not in {row["source_event_id"] for row in receipts}
            assert _head(env, "market_research", queued[0]) is None
            _assert_no_healthy_market_incident(env.engine)
            original_events = _raw_platform_events(env.engine)
            assert first.observations == len(original_events)

            real = _get_status(
                client,
                env,
                scope="real",
                state="recorded",
                source="sampled",
                delivery="no_pending",
                cycle=first_cycle,
            )
            fixture = _get_status(
                client,
                env,
                scope="fixture",
                state="delivery_pending",
                source="sampled",
                delivery="pending",
                cycle=first_cycle,
            )
            assert real.observer_context != fixture.observer_context
            assert real.last_commit.source_checked_at == fixture.last_commit.source_checked_at

            second_cycle, second = _cycle(env, settings, runtime)
            assert second.scope_results == SCOPES and second.delivery_results == CAUGHT_UP
            delivered = _validate_deliveries(env.engine)
            assert len(delivered) == 101 and delivered[:-1] == receipts
            assert delivered[-1]["source_event_id"] == sources[-1]["id"]
            assert delivered[-1]["outcome"] == "ignored"
            assert second.observations == (
                len(_raw_platform_events(env.engine)) - len(original_events)
            )
            assert _events(env.engine) == sources
            assert _head(env, "market_research", queued[0]) is None
            _assert_no_healthy_market_incident(env.engine)
            for scope in ("real", "fixture"):
                _get_status(
                    client,
                    env,
                    scope=scope,
                    state="recorded",
                    source="sampled",
                    delivery="no_pending",
                    cycle=second_cycle,
                )


@pytest.mark.parametrize("new_pending", [False, True], ids=["no-backlog", "late-run-backlog"])
@_safe_pg()
def test_source_failure_and_post_drain_run_backlog_have_independent_committed_axes(
    delivery_env, monkeypatch, new_pending
):
    env = delivery_env
    collect_sources = incident_collection.collect_sources
    publish_once = incident_monitor.publish_once
    consume = incident_monitor._consume
    race = {}

    def real_consume(engine, settings):
        result = consume(engine, settings)
        assert result == {
            "status": "recorded",
            "consumed": 0,
            "observations": 0,
            "ignored": 0,
            "has_more": False,
        }
        race["consumed"] = True
        return result

    def fixture_source_unavailable(session, *, scope, **kwargs):
        if scope == "fixture":
            raise RuntimeError(PRIVATE)
        return collect_sources(session, scope=scope, **kwargs)

    def after_consumer_commit(engine, settings):
        assert race["consumed"] is True
        if new_pending:
            # A normal writer commits after the actual consumer transaction,
            # before the publisher acquires its independent RR snapshot.
            race["run"] = _new_run_only(env, blocked=False)
            source = _events(env.engine, race["run"])
            assert len(source) == 1 and source[0]["source_relation"] == "research_runs"
            assert source[0]["after"]["data_mode"] == "fixture"
            race["source"] = source[0]["id"]
        # The explicit normal write above must not be blamed on monitoring.
        with _business_preserved(engine):
            return publish_once(engine, settings)

    with _serving_monitor(env) as (settings, runtime, client):
        with monkeypatch.context() as patch:
            patch.setattr(incident_monitor, "_consume", real_consume)
            patch.setattr(incident_monitor, "publish_once", after_consumer_commit)
            patch.setattr(incident_collection, "collect_sources", fixture_source_unavailable)
            failed_cycle, failed = _cycle(env, settings, runtime)
        assert failed.scope_results == {"real": "sampled", "fixture": "unavailable"}
        assert failed.delivery_results == (FIXTURE_PENDING if new_pending else CAUGHT_UP)
        assert _receipts(env.engine) == []
        assert len(_events(env.engine)) == int(new_pending)
        if new_pending:
            assert _head(env, "market_research", race["run"]) is None
        _get_status(
            client,
            env,
            scope="real",
            state="recorded",
            source="sampled",
            delivery="no_pending",
            cycle=failed_cycle,
        )
        unavailable = _get_status(
            client,
            env,
            scope="fixture",
            state="source_unavailable",
            source="unavailable",
            delivery="pending" if new_pending else "no_pending",
            cycle=failed_cycle,
        )
        assert unavailable.attempt.outcome != "delivery_pending"
        original_events = _raw_platform_events(env.engine)
        assert failed.observations == len(original_events)

        with _business_preserved(env.engine):
            recovered_cycle, recovered = _cycle(env, settings, runtime)
            assert recovered.scope_results == SCOPES and recovered.delivery_results == CAUGHT_UP
            receipts = _validate_deliveries(env.engine)
            assert len(receipts) == int(new_pending)
            if new_pending:
                assert receipts[0]["source_event_id"] == race["source"]
                assert receipts[0]["outcome"] == "ignored"
                assert _head(env, "market_research", race["run"]) is None
            all_events = _raw_platform_events(env.engine)
            assert all_events[: len(original_events)] == original_events
            assert recovered.observations == len(all_events) - len(original_events)
            for scope in ("real", "fixture"):
                current = _get_status(
                    client,
                    env,
                    scope=scope,
                    state="recorded",
                    source="sampled",
                    delivery="no_pending",
                    cycle=recovered_cycle,
                )
                assert current.last_commit.cycle > unavailable.last_commit.cycle
