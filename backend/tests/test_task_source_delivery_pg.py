"""Finite delivery acceptance in newly owned PostgreSQL databases only.

The capture harness validates two explicit flags and the exact private logical
admin URL, then connects only to postgres and its random ownership-marked DB.
Real business functions produce all source records. No retained source, Worker,
business subprocess, live provider, API process, or invented delivery is used.
"""

import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from importlib import import_module
from threading import Event, current_thread
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_backtest_postgres import new_run as new_backtest
from test_incidents_http_pg import _sql_phase
from test_registered_observation_jobs_postgres import enqueue as enqueue_registered
from test_research_jobs import NOW, enqueue, state
from test_task_source_capture_pg import FLAGS, PRIVATE, _events, _safe_pg
from test_task_source_capture_pg import captured as captured

from laicai import main
from laicai.platform import (
    alerts,
    incident_collection,
    incident_monitor,
    incident_store,
    research_jobs,
)
from laicai.platform.alert_schemas import AlertItem
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.incident_contract import IncidentError
from laicai.platform.incident_models import PlatformIncident, PlatformIncidentEvent
from laicai.platform.incident_monitor_schemas import PublicationResult
from laicai.platform.incident_monitor_state import MonitorRuntime, database_context
from laicai.platform.incident_schemas import (
    AcknowledgeCommand,
    Finding,
    IncidentBinding,
    IncidentPage,
)
from laicai.platform.incident_timeline_schemas import TimelinePage
from laicai.platform.models import ResearchRun
from laicai.platform.task_source_contract import validate_source_event
from laicai.platform.task_transition_contract import TaskTransitionSnapshot, source_fingerprint
from laicai.research.backtests import jobs as backtest_jobs
from laicai.research.backtests import service as backtest_service
from laicai.research.backtests.models import BacktestReportRecord, BacktestRun
from laicai.research.strategies import registered_observation_jobs as registered_jobs
from laicai.research.strategies.observation_models import StrategyObservation

RECEIPTS = "platform_task_source_deliveries"
DELIVERY_CONTRACT = "platform-task-delivery/v1"
PLATFORM_TABLES = {"platform_incidents", "platform_incident_events", RECEIPTS}
ORIGIN = "http://127.0.0.1:8000"
PATH = "/api/v1/system/incidents"
MUTABLE_TASK_QUERY = re.compile(
    r"\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"
    r"(?:RESEARCH_RUNS|RESEARCH_ATTEMPTS|BACKTEST_RUNS|BACKTEST_ATTEMPTS)\b"
)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit task-source capture acceptance and isolation flags required",
    ),
]


@pytest.fixture
def delivery_env(captured):
    settings = captured.market[5].model_copy(
        update={
            "market_collection_enabled": False,
            "fund_distributions_enabled": False,
            "incident_monitor_enabled": False,
        }
    )
    # Import at fixture entry so collecting non-integration tests never starts a
    # consumer or requires any incomplete opt-in implementation to run.
    delivery = import_module("laicai.platform.task_source_delivery")
    assert settings.require_database_url() == captured.market[5].require_database_url()
    with Session(captured.engine) as session:
        assert SCHEMA_REVISION == "0046_forward_simulation"
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == SCHEMA_REVISION
    return SimpleNamespace(
        engine=captured.engine,
        captured=captured,
        settings=settings,
        delivery=delivery,
    )


def _receipts(engine):
    with Session(engine) as session:
        return [
            dict(row)
            for row in session.execute(
                text(
                    "SELECT contract,source_event_id,source_fingerprint,outcome,"
                    "incident_id,event_id,recorded_at "
                    f"FROM {RECEIPTS} ORDER BY source_event_id"
                )
            ).mappings()
        ]


def _raw_platform_events(engine, *, incident_id=None, watermark=None):
    with Session(engine) as session:
        query = select(PlatformIncidentEvent).order_by(PlatformIncidentEvent.sequence)
        if incident_id is not None:
            query = query.where(PlatformIncidentEvent.incident_id == incident_id)
        if watermark is not None:
            query = query.where(PlatformIncidentEvent.sequence <= watermark)
        return [
            {
                column.name: getattr(row, column.name)
                for column in PlatformIncidentEvent.__table__.columns
            }
            for row in session.scalars(query)
        ]


def _head(env, kind, run_id):
    identity = sha256(f"alerts/v1:{kind}:{run_id}".encode()).hexdigest()
    with Session(env.engine) as session:
        binding = session.scalar(
            select(PlatformIncident).where(
                PlatformIncident.source_scope == "fixture",
                PlatformIncident.source_type == "task",
                PlatformIncident.source_key == kind,
                PlatformIncident.source_id == identity,
            )
        )
        if binding is None:
            return None
        return session.scalar(
            select(PlatformIncidentEvent)
            .where(PlatformIncidentEvent.incident_id == binding.id)
            .order_by(PlatformIncidentEvent.sequence.desc())
            .limit(1)
        )


def _business_sequences(engine):
    with Session(engine) as session:
        names = session.scalars(
            text(
                "SELECT sequencename FROM pg_sequences "
                "WHERE schemaname='public' ORDER BY sequencename"
            )
        )
        return {
            name: tuple(session.execute(text(f'SELECT last_value,is_called FROM "{name}"')).one())
            for name in names
            if name != "platform_incident_events_sequence_seq"
        }


@contextmanager
def _business_preserved(engine):
    before, sequences = fingerprint(engine), _business_sequences(engine)
    yield
    after = fingerprint(engine)
    assert set(before) == set(after)
    assert all(
        after[name] == value
        for name, value in before.items()
        if name not in PLATFORM_TABLES | {"schema"}
    )
    assert before["schema"]["trigger_count"] == after["schema"]["trigger_count"]
    assert all(
        after["schema"]["components"][name] == value
        for name, value in before["schema"]["components"].items()
        if name != "sequences"
    )
    assert _business_sequences(engine) == sequences


@contextmanager
def _delivery_sql(engine):
    calls = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().replace('"', "").split())
        calls.append(normalized)
        assert not MUTABLE_TASK_QUERY.search(normalized), "DELIVERY_READ_MUTABLE_TASK_ROW"
        assert not any(
            marker in normalized for marker in ("FOR UPDATE", "FOR SHARE", "SKIP LOCKED")
        )
        assert not normalized.startswith(("UPDATE ", "DELETE ", "ALTER ", "TRUNCATE ", "DROP "))
        if normalized.startswith("INSERT "):
            assert any(
                normalized.startswith(f"INSERT INTO {name.upper()} ") for name in PLATFORM_TABLES
            )
        if "PLATFORM_TASK_SOURCE" in normalized or "PG_ADVISORY" in normalized:
            assert connection.get_isolation_level() == "READ COMMITTED"

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield calls
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _consume(env, *, limit=100, guard=True):
    with _delivery_sql(env.engine) if guard else nullcontext():
        kwargs = {"clock": env.clock} if hasattr(env, "clock") else {}
        result = env.delivery.consume_once(env.engine, env.settings, limit=limit, **kwargs)
    assert result["status"] in {"recorded", "busy"}
    assert all(
        type(result[key]) is int and 0 <= result[key] <= limit
        for key in ("consumed", "observations", "ignored")
    )
    assert result["consumed"] == result["observations"] + result["ignored"]
    assert type(result["has_more"]) is bool
    if result["status"] == "busy":
        assert not any(result[key] for key in ("consumed", "observations", "ignored", "has_more"))
    return result


def _validate_deliveries(engine):
    sources = {row["id"]: validate_source_event(row) for row in _events(engine)}
    receipts = _receipts(engine)
    assert len({row["source_event_id"] for row in receipts}) == len(receipts)
    with Session(engine) as session:
        for receipt in receipts:
            assert receipt["contract"] == DELIVERY_CONTRACT
            source = sources[receipt["source_event_id"]]
            assert receipt["source_fingerprint"] == source_fingerprint(source)
            if receipt["outcome"] == "ignored":
                assert receipt["incident_id"] is receipt["event_id"] is None
                continue
            assert receipt["outcome"] == "observed"
            recorded = session.get(PlatformIncidentEvent, receipt["event_id"])
            assert recorded.incident_id == receipt["incident_id"]
            assert recorded.event_type == "observed"
            evidence = TaskTransitionSnapshot.model_validate(recorded.snapshot).task_transition
            assert evidence.source.model_dump(mode="json") == source.model_dump(mode="json")
            assert evidence.source_fingerprint == receipt["source_fingerprint"]
            assert evidence.source.captured_at <= recorded.detected_at <= recorded.recorded_at
    return receipts


def _reject_receipt_sql(session, statement, parameters=None, *, message):
    savepoint = session.begin_nested()
    rejected = matched = False
    try:
        session.execute(text(statement), parameters or {})
    except DBAPIError as error:
        rejected = True
        matched = (
            getattr(error.orig, "sqlstate", None) == "P0001"
            and getattr(getattr(error.orig, "diag", None), "message_primary", None) == message
        )
    finally:
        savepoint.rollback()
    assert rejected and matched, "DELIVERY_EXPECTED_EXACT_STATIC_STORAGE_REJECTION"


def _drain(env, *, limit=100, on_source=None):
    total = 0
    for _ in range(200):
        before = {row["source_event_id"] for row in _receipts(env.engine)}
        result = _consume(env, limit=limit)
        assert result["status"] == "recorded"
        new = [row for row in _receipts(env.engine) if row["source_event_id"] not in before]
        assert len(new) == result["consumed"]
        total += len(new)
        if on_source is not None:
            for receipt in new:
                on_source(receipt)
        if not result["has_more"]:
            break
    else:
        raise AssertionError("DELIVERY_ACCEPTANCE_BATCH_BOUND_EXCEEDED")
    assert {row["source_event_id"] for row in _validate_deliveries(env.engine)} == {
        row["id"] for row in _events(env.engine)
    }
    return total


def _new_run_only(env, *, session=None, blocked=True):
    market = env.captured.market
    spec = market[1].model_copy(update={"kind": "backfill", "request_key": uuid4().hex})

    def create(target):
        return research_jobs.create_run(
            target,
            spec,
            market[4],
            now=NOW if blocked else NOW - timedelta(seconds=1),
            providers={} if blocked else market[3],
        ).id

    if session is not None:
        return create(session)
    with Session(env.engine) as target, target.begin():
        return create(target)


def _market_failed(env):
    market = env.captured.market
    args = enqueue(market)
    market[2].error = TimeoutError(PRIVATE)
    research_jobs.execute_run(env.engine, *args, providers=market[3], clock=lambda: NOW)
    market[2].error = None
    assert state(market, args[0])["status"] == "retry_wait"
    return args[0]


def _market_finish(env, run_id):
    market = env.captured.market
    next_at = NOW + timedelta(minutes=15)
    assert research_jobs.scan_windows(env.engine, market[4], now=next_at, providers=market[3]) == 1
    current = state(market, run_id)
    research_jobs.execute_run(
        env.engine,
        run_id,
        current["attempt"],
        current["attempt_token"],
        providers=market[3],
        clock=lambda: next_at,
    )
    assert state(market, run_id)["status"] == "succeeded"


@_safe_pg()
def test_real_writers_deliver_each_row_before_verified_recovery_and_cancel(
    delivery_env, monkeypatch
):
    env = delivery_env
    market_id = _market_failed(env)
    _market_finish(env, market_id)
    registered = env.captured.registered
    args = enqueue_registered(registered)
    ticket = registered_jobs.claim(registered.engine, *args, now=registered.now)
    assert ticket is not None
    registered_jobs.fail_attempt(
        registered.engine,
        ticket,
        now=registered.now + timedelta(seconds=1),
        code="PROCESSING_FAILED",
        retryable=True,
    )
    with Session(env.engine) as session:
        next_at = session.get(ResearchRun, args[0]).next_attempt_at
    assert (
        registered_jobs._recover(
            registered.engine, registered.task, mode="fixture", now=next_at, limit=10
        )
        == 1
    )
    with Session(env.engine) as session:
        run = session.get(ResearchRun, args[0])
        next_delivery = run.id, run.attempt, run.attempt_token
    registered_jobs.execute_run(registered.engine, *next_delivery, clock=lambda: next_at)
    with Session(env.engine) as session:
        observation = session.scalar(
            select(StrategyObservation).where(StrategyObservation.run_id == args[0])
        )
        assert observation is not None and observation.status == "valid"

    # Explicit synthetic clock advancement, not a sleep or scheduling process.
    clock = [datetime.now(UTC)]
    monkeypatch.setattr(backtest_jobs, "utc_now", lambda: clock[0])
    monkeypatch.setattr(backtest_service, "utc_now", lambda: clock[0])
    backtest = env.captured.backtest
    cancelled = new_backtest(backtest)
    assert backtest_jobs.claim(backtest[0], *cancelled, now=clock[0]) is not None
    backtest_jobs.fail_attempt(
        backtest[0], *cancelled, "CALCULATION_FAILED", retryable=True, now=clock[0]
    )
    with Session(backtest[0]) as session, session.begin():
        backtest_jobs.cancel(session, cancelled[0], now=clock[0])

    body = backtest[2].model_copy(update={"idempotency_key": "delivery-" + uuid4().hex})
    successful = new_backtest(backtest, body)
    assert backtest_jobs.claim(backtest[0], *successful, now=clock[0]) is not None
    backtest_jobs.fail_attempt(
        backtest[0], *successful, "CALCULATION_FAILED", retryable=True, now=clock[0]
    )
    clock[0] += timedelta(minutes=1)
    assert backtest_jobs.recover(backtest[0], backtest[1], now=clock[0]) == 1
    with Session(backtest[0]) as session:
        run = session.get(BacktestRun, successful[0])
        next_delivery = run.id, run.attempt, run.token
    backtest_jobs.execute(backtest[0], *next_delivery)
    env.clock = lambda: datetime.now(UTC) + timedelta(minutes=2)
    with Session(backtest[0]) as session:
        run = session.get(BacktestRun, successful[0])
        assert run.status == "succeeded"
        result = session.get(BacktestReportRecord, run.report_id).payload["result"]
        assert result["status"] == "completed" and result["research_quality"] == "historical"
        assert result["strategy_metrics"]["complete"] and result["benchmark_metrics"]["complete"]
    sources = {row["id"]: row for row in _events(env.engine)}
    checked = {"unconfirmed": False, "verified": False}

    def check_boundary(receipt):
        row = sources[receipt["source_event_id"]]
        if row["run_id"] != successful[0] or row["after"]["status"] != "succeeded":
            return
        assert receipt["outcome"] == "observed"
        head = _head(env, "backtest", successful[0])
        evidence = TaskTransitionSnapshot.model_validate(head.snapshot).task_transition
        if row["source_relation"] == "backtest_runs":
            assert head.state == "unverified"
            assert evidence.result.reason == "ATTEMPT_UNCONFIRMED"
            checked["unconfirmed"] = True
        else:
            assert row["source_relation"] == "backtest_attempts"
            assert head.state == "recovered" and evidence.result.status == "verified"
            assert evidence.result.attempt_source_event_id == row["id"]
            assert evidence.result.run_source_event_id < row["id"]
            checked["verified"] = True

    with _business_preserved(env.engine):
        assert _drain(env, limit=1, on_source=check_boundary) == len(sources)
    assert all(checked.values())
    for kind, run_id in (
        ("market_research", market_id),
        ("registered_observation", args[0]),
        ("backtest", successful[0]),
    ):
        head = _head(env, kind, run_id)
        assert head.state == "recovered"
        assert (
            TaskTransitionSnapshot.model_validate(head.snapshot).task_transition.result.status
            == "verified"
        )
    head = _head(env, "backtest", cancelled[0])
    evidence = TaskTransitionSnapshot.model_validate(head.snapshot).task_transition
    assert head.state == "closed" and evidence.assessment == "cancelled" and evidence.result is None
    assert evidence.fault.reason_code == "PROCESSING_FAILED"
    assert any(
        row["before"] is not None
        and row["before"]["status"] == "failed"
        and row["after"]["status"] == "cancelled"
        for row in sources.values()
        if row["run_id"] == cancelled[0]
    )


@_safe_pg()
def test_append_receipt_failures_rollback_and_unknown_commit_retries_original(
    delivery_env, monkeypatch
):
    env = delivery_env
    run_id = _new_run_only(env)
    original_append, original_record = env.delivery._append_finding, env.delivery._record_delivery

    for hook, original in (
        ("_append_finding", original_append),
        ("_record_delivery", original_record),
    ):

        def fail_after(*args, _original=original, **kwargs):
            _original(*args, **kwargs)
            raise RuntimeError(PRIVATE)

        with _business_preserved(env.engine), monkeypatch.context() as patch:
            patch.setattr(env.delivery, hook, fail_after)
            with pytest.raises(IncidentError) as caught:
                _consume(env)
            assert PRIVATE not in str(caught.value)
        assert _receipts(env.engine) == [] and _raw_platform_events(env.engine) == []
        assert _head(env, "market_research", run_id) is None

    armed = {"connection": None, "fired": False}
    original_commit = psycopg.Connection.commit

    def record_and_arm(session, *args, **kwargs):
        result = original_record(session, *args, **kwargs)
        armed["connection"] = session.connection().connection.driver_connection
        return result

    def commit_then_lose_response(connection):
        original_commit(connection)
        if connection is armed["connection"] and not armed["fired"]:
            armed["fired"] = True
            raise psycopg.OperationalError(PRIVATE)

    with _business_preserved(env.engine), monkeypatch.context() as patch:
        patch.setattr(env.delivery, "_record_delivery", record_and_arm)
        patch.setattr(psycopg.Connection, "commit", commit_then_lose_response)
        with pytest.raises(IncidentError) as caught:
            _consume(env)
        assert PRIVATE not in str(caught.value)
    assert armed["fired"] is True
    receipts, events = _validate_deliveries(env.engine), _raw_platform_events(env.engine)
    assert len(receipts) == len(events) == 1
    before = fingerprint(env.engine)
    repeated = _consume(env)
    assert repeated == {
        "status": "recorded",
        "consumed": 0,
        "observations": 0,
        "ignored": 0,
        "has_more": False,
    }
    assert _receipts(env.engine) == receipts and _raw_platform_events(env.engine) == events
    assert fingerprint(env.engine) == before


@_safe_pg()
def test_two_real_consumers_share_one_platform_serialization_and_unique_receipts(
    delivery_env, monkeypatch
):
    env = delivery_env
    for _ in range(8):
        _new_run_only(env)
    entered, second_lock, release = Event(), Event(), Event()
    original = env.delivery._append_finding

    def hold_first(*args, **kwargs):
        result = original(*args, **kwargs)
        if current_thread().name.endswith("_0") and not entered.is_set():
            entered.set()
            if not release.wait(5):
                raise RuntimeError("DELIVERY_ACCEPTANCE_RELEASE_TIMEOUT")
        return result

    def see_second_lock(_connection, _cursor, statement, _parameters, *_args):
        if current_thread().name.endswith("_1") and "advisory_xact_lock" in statement.lower():
            second_lock.set()

    # One guard spans both threads; per-call listener removal could race another
    # thread's live SQLAlchemy dispatch and would test the harness, not delivery.
    with _business_preserved(env.engine), _delivery_sql(env.engine), monkeypatch.context() as patch:
        patch.setattr(env.delivery, "_append_finding", hold_first)
        event.listen(env.engine, "before_cursor_execute", see_second_lock)
        try:
            with ThreadPoolExecutor(
                max_workers=2, thread_name_prefix="task-delivery-consumer"
            ) as pool:
                first = pool.submit(_consume, env, guard=False)
                try:
                    assert entered.wait(2)
                    second = pool.submit(_consume, env, guard=False)
                    assert second_lock.wait(2)
                finally:
                    release.set()
                results = first.result(timeout=5), second.result(timeout=5)
        finally:
            release.set()
            event.remove(env.engine, "before_cursor_execute", see_second_lock)
    assert sum(row["consumed"] for row in results) == 8
    assert len(_validate_deliveries(env.engine)) == len(_raw_platform_events(env.engine)) == 8
    assert _consume(env)["consumed"] == 0


@_safe_pg()
def test_late_small_ids_and_ids_committed_during_a_batch_wait_for_their_own_receipts(
    delivery_env, monkeypatch
):
    env = delivery_env
    with Session(env.engine) as low:
        transaction = low.begin()
        low_id = _new_run_only(env, session=low)
        low_source = low.scalar(
            text("SELECT id FROM platform_task_source_events WHERE run_id=:id"), {"id": low_id}
        )
        high_id = _new_run_only(env)
        high_source = _events(env.engine, high_id)[0]["id"]
        assert low_source < high_source
        try:
            result = _consume(env)
            assert result["consumed"] == 1 and result["has_more"] is False
            assert [row["source_event_id"] for row in _receipts(env.engine)] == [high_source]
        finally:
            transaction.commit()
    assert _consume(env)["consumed"] == 1
    assert {row["source_event_id"] for row in _receipts(env.engine)} == {low_source, high_source}

    original = env.delivery._append_finding
    with Session(env.engine) as low:
        transaction = low.begin()
        late_id = _new_run_only(env, session=low)
        late_source = low.scalar(
            text("SELECT id FROM platform_task_source_events WHERE run_id=:id"), {"id": late_id}
        )
        visible_id = _new_run_only(env)
        visible_source = _events(env.engine, visible_id)[0]["id"]
        committed = {"value": False}

        def append_and_commit_small(*args, **kwargs):
            result = original(*args, **kwargs)
            if not committed["value"]:
                transaction.commit()
                committed["value"] = True
            return result

        try:
            with monkeypatch.context() as patch:
                patch.setattr(env.delivery, "_append_finding", append_and_commit_small)
                result = _consume(env)
        finally:
            if transaction.is_active:
                transaction.rollback()
        assert committed["value"] is True and late_source < visible_source
        assert result["consumed"] == 1 and result["has_more"] is True
        delivered = {row["source_event_id"] for row in _receipts(env.engine)}
        assert visible_source in delivered and late_source not in delivered
    with _business_preserved(env.engine):
        assert _consume(env)["consumed"] == 1
    assert {row["source_event_id"] for row in _validate_deliveries(env.engine)} == {
        row["id"] for row in _events(env.engine)
    }


@_safe_pg()
def test_hundred_boundary_ignores_normal_baselines_and_preserves_historical_missed(delivery_env):
    env = delivery_env
    with Session(env.engine) as session, session.begin():
        for _ in range(101):
            _new_run_only(env, session=session, blocked=False)
    assert len(_events(env.engine)) == 101
    with _business_preserved(env.engine):
        first = _consume(env)
        assert first == {
            "status": "recorded",
            "consumed": 100,
            "observations": 0,
            "ignored": 100,
            "has_more": True,
        }
        assert len(_receipts(env.engine)) == 100 and _raw_platform_events(env.engine) == []
        second = _consume(env)
        assert second == {
            "status": "recorded",
            "consumed": 1,
            "observations": 0,
            "ignored": 1,
            "has_more": False,
        }
    receipts = _validate_deliveries(env.engine)
    assert len(receipts) == 101 and all(row["outcome"] == "ignored" for row in receipts)
    assert _raw_platform_events(env.engine) == []
    before = fingerprint(env.engine)
    assert _consume(env)["consumed"] == 0 and fingerprint(env.engine) == before

    market = env.captured.market
    spec = market[1].model_copy(update={"kind": "revision", "request_key": uuid4().hex})
    with Session(env.engine) as session, session.begin():
        missed = research_jobs.create_run(
            session,
            spec,
            market[4],
            now=spec.window_end + timedelta(seconds=1),
            providers=market[3],
        ).id
    with _business_preserved(env.engine):
        assert _consume(env)["observations"] == 1
        head = _head(env, "market_research", missed)
        evidence = TaskTransitionSnapshot.model_validate(head.snapshot).task_transition
        assert head.state == "open" and evidence.historical is True
        assert evidence.fault.status == "missed" and evidence.fault.attempt == 0
        with Session(env.engine) as session, session.begin():
            acknowledged = incident_store.acknowledge(
                session,
                incident_id=head.incident_id,
                command=AcknowledgeCommand(
                    scope="fixture",
                    expected_event_id=head.id,
                    request_id=str(uuid4()),
                ),
                now=datetime.now(UTC),
            )
        copied = _head(env, "market_research", missed)
        assert copied.id == acknowledged.event_id and copied.snapshot == head.snapshot
        with Session(env.engine) as session:
            _, rows = incident_store.read_rows(
                session, scope="fixture", checked_at=datetime.now(UTC)
            )
            recorded = next(row for row in rows if row.incident_id == head.incident_id)
            assert recorded.history_terminal is True and recorded.state == "open"
    _validate_deliveries(env.engine)


@_safe_pg()
def test_delivery_receipts_reject_rewrite_forgery_and_captured_identity_drift(delivery_env):
    env = delivery_env
    delivered_run = _new_run_only(env)
    assert _consume(env)["observations"] == 1
    original_receipts = _validate_deliveries(env.engine)
    original_events = _raw_platform_events(env.engine)
    receipt = original_receipts[0]
    pending_run = _new_run_only(env)
    pending = validate_source_event(_events(env.engine, pending_run)[0])
    insert_receipt = (
        f"INSERT INTO {RECEIPTS}(source_event_id,source_fingerprint,outcome,incident_id,event_id) "
        "VALUES(:source,:fingerprint,:outcome,:incident,:event)"
    )
    ignored = {
        "source": pending.id,
        "fingerprint": source_fingerprint(pending),
        "outcome": "ignored",
        "incident": None,
        "event": None,
    }
    with Session(env.engine) as session, session.begin():
        for statement in (
            f"UPDATE {RECEIPTS} SET recorded_at=clock_timestamp()",
            f"DELETE FROM {RECEIPTS}",
            f"TRUNCATE {RECEIPTS}",
        ):
            _reject_receipt_sql(session, statement, message="task source deliveries are immutable")
        _reject_receipt_sql(
            session,
            insert_receipt,
            ignored,
            message="platform incident transaction lock required",
        )
        session.execute(text("SELECT pg_advisory_xact_lock(91817,20261016)"))
        for bad in (
            {**ignored, "source": pending.id + 1_000_000},
            {
                **ignored,
                "outcome": "observed",
                "incident": receipt["incident_id"],
                "event": "f" * 64,
            },
            {**ignored, "outcome": "observed", "incident": "0" * 64, "event": receipt["event_id"]},
            {
                **ignored,
                "outcome": "observed",
                "incident": receipt["incident_id"],
                "event": receipt["event_id"],
            },
            {
                "source": receipt["source_event_id"],
                "fingerprint": "0" * 64,
                "outcome": "observed",
                "incident": receipt["incident_id"],
                "event": receipt["event_id"],
            },
        ):
            _reject_receipt_sql(
                session,
                insert_receipt,
                bad,
                message="task source delivery reference invalid",
            )
    assert _receipts(env.engine) == original_receipts
    assert _raw_platform_events(env.engine) == original_events

    # Source PKs remain unchanged. This is a real, schema-legal selected-column
    # UPDATE, captured by 0030; delivery must not rebind the existing subject.
    with Session(env.engine) as session, session.begin():
        session.execute(
            text("UPDATE research_runs SET kind='revision' WHERE id=:id"),
            {
                "id": delivered_run,
            },
        )
    drift = _events(env.engine, delivered_run)[-1]
    assert drift["before"]["kind"] == "backfill" and drift["after"]["kind"] == "revision"
    with _business_preserved(env.engine), pytest.raises(IncidentError) as caught:
        _consume(env)
    assert caught.value.code == "TASK_SOURCE_DELIVERY_ORDER_INVALID"
    # Even the lower, valid pending source in this failed batch rolls back.
    assert _receipts(env.engine) == original_receipts
    assert _raw_platform_events(env.engine) == original_events
    assert _head(env, "market_research", pending_run) is None


@_safe_pg()
def test_finite_production_monitor_entry_delivers_sources_and_confirms_serving_runtime(
    delivery_env,
    monkeypatch,
):
    env = delivery_env
    run_id = _market_failed(env)
    sources = _events(env.engine)
    assert sources and _receipts(env.engine) == []
    assert _head(env, "market_research", run_id) is None
    with Session(env.engine) as session:
        context = database_context(session, scope="real")
    settings = env.settings.model_copy(update={"incident_monitor_enabled": True})
    runtime = MonitorRuntime(env.engine, enabled=True)
    assert runtime.read(scope="fixture", database=context).state == "starting"
    try:
        with _business_preserved(env.engine):
            cycle = runtime.queue()
            assert runtime.read(scope="fixture", database=context).state == "queued"
            # One synchronous callback, not run_monitor, an executor, or a listener.
            first = PublicationResult.model_validate(
                incident_monitor._publish(env.engine, settings, runtime, cycle)
            )
            assert first.status == "recorded" and first.database_context == context
            assert first.contract == "platform-incident-publication/v2"
            assert first.scope_results == {"real": "sampled", "fixture": "sampled"}
            assert first.delivery_results == {"real": "no_pending", "fixture": "no_pending"}
            receipts = _validate_deliveries(env.engine)
            assert len(receipts) == len(sources)
            observed = [row for row in receipts if row["outcome"] == "observed"]
            assert observed and first.observations >= len(observed)
            head = _head(env, "market_research", run_id)
            assert head is not None and head.state == "open"
            evidence = TaskTransitionSnapshot.model_validate(head.snapshot).task_transition
            assert evidence.fault.reason_code == "SOURCE_TEMPORARILY_UNAVAILABLE"
            # The returned count includes both source delivery and other real samplers.
            assert first.observations == len(_raw_platform_events(env.engine))
            assert runtime.finish(cycle, first) is True
            committed = runtime.read(scope="fixture", database=context)
            assert committed.state == "recorded" and committed.authority == "serving_api"
            assert committed.enabled is True and committed.history_complete is False
            assert committed.attempt.cycle == committed.last_commit.cycle == cycle
            assert committed.attempt.outcome == "recorded"
            assert committed.last_commit.source_outcome == "sampled"
            assert committed.last_commit.delivery_outcome == "no_pending"
            assert committed.attempt.started_at <= first.source_checked_at
            assert first.recorded_at <= committed.attempt.finished_at

            preserved = _raw_platform_events(env.engine, incident_id=head.incident_id)
            before_second = len(_raw_platform_events(env.engine))
            next_cycle = runtime.queue()
            second = PublicationResult.model_validate(
                incident_monitor._publish(env.engine, settings, runtime, next_cycle)
            )
            assert second.status == "recorded"
            assert second.delivery_results == {"real": "no_pending", "fixture": "no_pending"}
            assert runtime.finish(next_cycle, second) is True
            assert _receipts(env.engine) == receipts
            assert _raw_platform_events(env.engine, incident_id=head.incident_id) == preserved
            assert second.observations == len(_raw_platform_events(env.engine)) - before_second
            current = runtime.read(scope="fixture", database=context)
            assert current.state == "recorded" and current.attempt.cycle == next_cycle
            assert current.last_commit.cycle == next_cycle
            assert current.last_commit.source_outcome == "sampled"
            assert current.last_commit.delivery_outcome == "no_pending"

            before_read = fingerprint(env.engine)
            runtime.read(scope="fixture", database=context)
            assert fingerprint(env.engine) == before_read

        real_consume = incident_monitor._consume
        real_publish = incident_monitor.publish_once
        race = {}

        def record_real_consume(engine, config):
            result = real_consume(engine, config)
            race["consumption"] = result
            return result

        def publish_after_new_business_commit(engine, config):
            # The real consumer already committed an empty, caught-up batch.
            assert race["consumption"] == {
                "status": "recorded",
                "consumed": 0,
                "observations": 0,
                "ignored": 0,
                "has_more": False,
            }
            assert engine is env.engine and config is settings
            race["run_id"] = _new_run_only(env)
            race["source_id"] = _events(env.engine, race["run_id"])[0]["id"]
            assert race["source_id"] not in {
                row["source_event_id"] for row in _receipts(env.engine)
            }
            # The intentional writer is outside this preservation boundary.
            # The actual RR sampler must make no further business changes.
            with _business_preserved(env.engine):
                return real_publish(engine, config)

        raced_cycle = runtime.queue()
        with monkeypatch.context() as patch:
            patch.setattr(incident_monitor, "_consume", record_real_consume)
            patch.setattr(incident_monitor, "publish_once", publish_after_new_business_commit)
            raced = PublicationResult.model_validate(
                incident_monitor._publish(env.engine, settings, runtime, raced_cycle)
            )
        assert raced.status == "recorded"
        assert raced.scope_results == {"real": "sampled", "fixture": "sampled"}
        assert raced.delivery_results == {"real": "no_pending", "fixture": "pending"}
        assert runtime.finish(raced_cycle, raced) is True
        pending = runtime.read(scope="fixture", database=context)
        assert pending.state == pending.attempt.outcome == "delivery_pending"
        assert pending.last_commit.cycle == raced_cycle
        assert pending.last_commit.source_outcome == "sampled"
        assert pending.last_commit.delivery_outcome == "pending"
        unaffected = runtime.read(scope="real", database=context)
        assert unaffected.state == unaffected.attempt.outcome == "recorded"
        assert unaffected.last_commit.delivery_outcome == "no_pending"
        assert _receipts(env.engine) == receipts
        assert _head(env, "market_research", race["run_id"]) is None
        assert _raw_platform_events(env.engine, incident_id=head.incident_id) == preserved

        with _business_preserved(env.engine):
            caught_up_cycle = runtime.queue()
            caught_up = PublicationResult.model_validate(
                incident_monitor._publish(env.engine, settings, runtime, caught_up_cycle)
            )
            assert caught_up.status == "recorded"
            assert caught_up.scope_results == {"real": "sampled", "fixture": "sampled"}
            assert caught_up.delivery_results == {"real": "no_pending", "fixture": "no_pending"}
            assert runtime.finish(caught_up_cycle, caught_up) is True
            confirmed = runtime.read(scope="fixture", database=context)
            assert confirmed.state == "recorded"
            assert confirmed.last_commit.cycle == caught_up_cycle
            assert confirmed.last_commit.source_outcome == "sampled"
            assert confirmed.last_commit.delivery_outcome == "no_pending"
            delivered = _validate_deliveries(env.engine)
            assert len(delivered) == len(receipts) + 1
            assert [
                row for row in delivered if row["source_event_id"] != race["source_id"]
            ] == receipts
            assert _head(env, "market_research", race["run_id"]).state == "open"
            assert _raw_platform_events(env.engine, incident_id=head.incident_id) == preserved
    finally:
        runtime.stopping()
        runtime.stopped()


def _append_actual_legacy(env, run_id):
    checked = datetime.now(UTC)
    with Session(env.engine) as session, session.begin():
        candidates = alerts.load_alerts(session, scope="fixture", checked_at=checked)
        item = AlertItem.model_validate(
            next(row for row in candidates if row["object_id"] == run_id)
        )
        finding = Finding(
            binding=IncidentBinding(
                source_scope="fixture",
                source_type="task",
                source_key=item.kind,
                source_id=item.id,
                instrument_id=item.instrument_id,
            ),
            state={
                "active": "open",
                "waiting": "waiting",
                "recovered": "recovered",
                "closed": "closed",
            }[item.state],
            source_occurred_at=item.occurred_at,
            snapshot={"task": item, "scan": None, "monitor": None},
        )
        recorded = incident_store.append_finding(
            session,
            finding,
            detected_at=checked,
            recorded_at=checked,
        )
        assert recorded is not None
        incident_id, event_id = recorded.incident_id, recorded.id
    with Session(env.engine) as session, session.begin():
        receipt = incident_store.acknowledge(
            session,
            incident_id=incident_id,
            command=AcknowledgeCommand(
                scope="fixture",
                expected_event_id=event_id,
                request_id=str(uuid4()),
            ),
            now=datetime.now(UTC),
        )
        return incident_id, receipt.event_id


@_safe_pg()
def test_legacy_ack_recovery_continues_same_subject_and_fixed_http_reads_are_readonly(
    delivery_env, monkeypatch
):
    env = delivery_env
    run_id = _market_failed(env)
    incident_id, _ = _append_actual_legacy(env, run_id)
    _market_finish(env, run_id)
    same_id, old_head = _append_actual_legacy(env, run_id)
    assert same_id == incident_id
    assert _head(env, "market_research", run_id).state == "recovered"
    original = _raw_platform_events(env.engine, incident_id=incident_id)
    watermark = original[-1]["sequence"]
    assert original[-1]["event_type"] == "acknowledged"

    with _business_preserved(env.engine):
        sampled = incident_collection.publish_once(env.engine, env.settings)
        assert sampled["status"] == "recorded"
        assert sampled["scope_results"]["fixture"] == "sampled"
        assert sampled["delivery_results"] == {"real": "no_pending", "fixture": "pending"}
        assert _raw_platform_events(env.engine, incident_id=incident_id) == original
        assert _drain(env, limit=1) > 0
    assert (
        _raw_platform_events(env.engine, incident_id=incident_id, watermark=watermark) == original
    )
    head = _head(env, "market_research", run_id)
    assert head.state == "recovered" and head.event_type == "observed"
    assert head.id != old_head and head.incident_id == incident_id
    assert (
        TaskTransitionSnapshot.model_validate(head.snapshot).task_transition.result.status
        == "verified"
    )

    unchanged = _raw_platform_events(env.engine, incident_id=incident_id)
    with Session(env.engine) as session, session.begin():
        with pytest.raises(IncidentError):
            incident_store.append_not_reported(
                session,
                incident_id,
                detected_at=datetime.now(UTC),
                recorded_at=datetime.now(UTC),
            )
    assert _raw_platform_events(env.engine, incident_id=incident_id) == unchanged

    with env.engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin(), Session(connection, autoflush=False) as session:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            _, fixed = incident_store.read_rows(
                session,
                scope="fixture",
                watermark=watermark,
                checked_at=datetime.now(UTC),
            )
            old = next(row for row in fixed if row.incident_id == incident_id)
            assert (
                old.event_id == old_head
                and old.state == "recovered"
                and old.acknowledgement is not None
            )

    with monkeypatch.context() as patch:
        patch.setattr(main, "create_database_engine", lambda _settings: env.engine)
        with TestClient(
            main.create_app(env.settings), base_url=ORIGIN, client=("127.0.0.1", 50000)
        ) as client:
            before = fingerprint(env.engine)
            with _sql_phase(env.engine, "get"):
                response = client.get(
                    PATH, params={"scope": "fixture", "status": "all", "limit": 20}
                )
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            page = IncidentPage.model_validate(response.json())
            assert page.history_complete is False
            target = next(row for row in page.items if row.incident_id == incident_id)
            assert target.event_id == head.id and target.state == "recovered"
            entries, cursor = [], None
            for _ in range(10):
                arguments = dict(
                    scope="fixture", head_event_id=head.id, watermark=page.watermark, limit=20
                )
                if cursor is not None:
                    arguments["cursor"] = cursor
                with _sql_phase(env.engine, "get"):
                    response = client.get(f"{PATH}/{incident_id}/events", params=arguments)
                assert (
                    response.status_code == 200 and response.headers["cache-control"] == "no-store"
                )
                timeline = TimelinePage.model_validate(response.json())
                entries.extend(timeline.items)
                cursor = timeline.next_cursor
                if cursor is None:
                    break
            else:
                raise AssertionError("DELIVERY_ACCEPTANCE_HTTP_PAGE_BOUND_EXCEEDED")
            assert [entry.record.event_id for entry in entries] == [
                row["id"] for row in reversed(unchanged)
            ]
            with _sql_phase(env.engine, "get"):
                denied = client.get(
                    f"{PATH}/{incident_id}/events",
                    params={
                        "scope": "real",
                        "head_event_id": head.id,
                        "watermark": page.watermark,
                    },
                )
            assert denied.status_code == 404
            assert fingerprint(env.engine) == before
