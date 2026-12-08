"""Opt-in finite SQL capture checks in newly owned, empty PostgreSQL databases.

The private URL names only a logical admin placeholder. The reviewed lease helper
actually connects to postgres and its own random, ownership-marked test DB; this
module never opens or fingerprints a retained source. No Worker, API process,
network provider, consumer, or delivery receipt is started or invented.
"""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from accept_account_matrix import fingerprint
from alembic.migration import MigrationContext
from alembic.operations import Operations
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_backtest_postgres import new_run as new_backtest
from test_backtest_postgres import workspace as backtest_workspace
from test_registered_observation_jobs_postgres import enqueue as enqueue_registered
from test_registered_observation_jobs_postgres import env as registered_workspace
from test_research_jobs import NOW, enqueue, job_env, state

from laicai.market.models import DataSnapshot, Instrument, Observation
from laicai.platform import research_jobs
from laicai.platform.config import Settings
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.platform.task_source_contract import validate_source_event
from laicai.research.backtests import jobs as backtest_jobs
from laicai.research.backtests import service as backtest_service
from laicai.research.backtests.models import BacktestReportRecord, BacktestRun
from laicai.research.strategies import registered_observation_jobs as registered_jobs
from laicai.research.strategies.observation_models import StrategyObservation

FLAGS = ("LAICAI_TASK_SOURCE_CAPTURE_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_TASK_SOURCE_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_task_capture_admin"
CONTRACT = "platform-task-source/v1"
PRIVATE = "PRIVATE_CAPTURE_SOURCE_TEXT_NEVER_PERSIST"
PRIVATE_STATUS = "PRIVATE_BAD_STATUS"
PRIVATE_ENUM = "PRIVATE_BAD"
PRIVATE_ID = "private://capture-id"
PRIVATE_REFERENCE = "private://capture-snapshot"
PRIVATE_INSTRUMENT = "private://capture-instrument"
PRIVATE_SENTINELS = (
    PRIVATE,
    PRIVATE_STATUS,
    PRIVATE_ENUM,
    PRIVATE_ID,
    PRIVATE_REFERENCE,
    PRIVATE_INSTRUMENT,
)
EVENT_COLUMNS = (
    'id, contract, source_relation, run_id, captured_at, operation, "before", "after", context'
)
RUN_KEYS = {
    "id",
    "status",
    "reason_code",
    "attempt",
    "created_at",
    "updated_at",
    "next_attempt_at",
    "lease_until",
    "observation_id",
    "snapshot_id",
    "instrument_id",
    "data_mode",
    "kind",
    "decision_date",
    "window_start",
    "window_end",
    "job_type",
    "release_id",
    "instance_revision",
}
BACKTEST_KEYS = {
    "id",
    "status",
    "reason_code",
    "attempt",
    "created_at",
    "updated_at",
    "next_attempt_at",
    "lease_until",
    "report_id",
    "release_id",
    "dataset_id",
    "instrument_id",
    "data_mode",
}
ATTEMPT_KEYS = {
    "run_id",
    "number",
    "status",
    "reason_code",
    "queued_at",
    "started_at",
    "finished_at",
}
RESEARCH_CONTEXT = {
    "job_type",
    "instrument_id",
    "data_mode",
    "kind",
    "decision_date",
    "window_start",
    "window_end",
    "release_id",
    "instance_revision",
}
BACKTEST_CONTEXT = {"release_id", "dataset_id", "instrument_id", "data_mode"}
UTC_JSON = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$")
MIGRATION = Path(__file__).resolve().parents[1] / "migrations/versions/0030_task_source_events.py"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit task-source capture acceptance and isolation flags required",
    ),
]


def _admin_settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("TASK_CAPTURE_EXPLICIT_ISOLATION_REQUIRED")
    try:
        value = make_url(os.environ.get(ADMIN_VARIABLE, ""))
        valid = (
            value.drivername == "postgresql+psycopg"
            and (value.host, value.port, value.username) == ("127.0.0.1", 15432, "laicai")
            and value.database == ADMIN_PLACEHOLDER
            and not value.query
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("TASK_CAPTURE_ADMIN_TARGET_INVALID", pytrace=False)
    return Settings(
        database_url=SecretStr(os.environ[ADMIN_VARIABLE]),
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        incident_monitor_enabled=False,
    )


@contextmanager
def _safe_pg():
    try:
        yield
    except (DBAPIError, psycopg.Error):
        raise RuntimeError("TASK_CAPTURE_DATABASE_OPERATION_FAILED") from None


@contextmanager
def _borrow_fixture(factory):
    iterator = factory.__wrapped__()
    value = next(iterator)
    try:
        yield value
    finally:
        try:
            next(iterator)
        except StopIteration:
            pass
        else:
            raise RuntimeError("TASK_CAPTURE_FIXTURE_DID_NOT_FINISH")


@pytest.fixture
def captured(monkeypatch):
    with _safe_pg(), isolated_process_database(_admin_settings()) as lease:
        monkeypatch.setenv("LAICAI_TEST_DATABASE_URL", lease.settings.require_database_url())
        with ExitStack() as stack:
            market = stack.enter_context(_borrow_fixture(job_env))
            registered = stack.enter_context(_borrow_fixture(registered_workspace))
            backtest = stack.enter_context(_borrow_fixture(backtest_workspace))
            assert market[0].url.database == lease.name
            assert registered.engine.url.database == lease.name
            assert backtest[0].url.database == lease.name
            assert _events(market[0]) == []  # No retroactive rows from fixture input seeding.
            yield SimpleNamespace(
                engine=market[0],
                market=market,
                registered=registered,
                backtest=backtest,
            )


def _events(engine, run_id=None):
    suffix = " WHERE run_id=:id" if run_id is not None else ""
    with Session(engine) as session:
        rows = session.execute(
            text(f"SELECT {EVENT_COLUMNS} FROM platform_task_source_events{suffix} ORDER BY id"),
            {"id": run_id} if run_id is not None else {},
        ).mappings()
        return [dict(row) for row in rows]


def _count(session, table):
    # All callers supply fixed table names from this source, never URL/input text.
    return session.scalar(text(f"SELECT count(*) FROM {table}"))


def _assert_shapes(engine):
    with Session(engine) as session:
        capture = (
            session.execute(
                text("SELECT singleton, contract, started_at FROM platform_task_source_capture")
            )
            .mappings()
            .one()
        )
    assert capture["singleton"] is True and capture["contract"] == CONTRACT
    rows = _events(engine)
    assert rows and len({row["id"] for row in rows}) == len(rows)
    for row in rows:
        validate_source_event(row, capture_started_at=capture["started_at"])
        assert row["contract"] == CONTRACT
        relation = row["source_relation"]
        expected = (
            RUN_KEYS
            if relation == "research_runs"
            else BACKTEST_KEYS
            if relation == "backtest_runs"
            else ATTEMPT_KEYS
        )
        assert set(row["after"]) == expected
        assert (row["before"] is None) == (row["operation"] == "insert")
        if row["before"] is not None:
            assert set(row["before"]) == expected and row["before"] != row["after"]
        for own in (row["before"], row["after"]):
            if own is None:
                continue
            assert own["run_id" if relation.endswith("attempts") else "id"] == row["run_id"]
        if relation.endswith("runs"):
            assert row["context"] is None
        else:
            assert set(row["context"]) == (
                RESEARCH_CONTEXT if relation == "research_attempts" else BACKTEST_CONTEXT
            )
        for payload in (row["before"], row["after"], row["context"]):
            for name, value in (payload or {}).items():
                if value is not None and (
                    name.endswith("_at") or name in {"lease_until", "window_start", "window_end"}
                ):
                    assert UTC_JSON.fullmatch(value)
        serialized = json.dumps(row, default=str)
        assert not any(marker in serialized for marker in PRIVATE_SENTINELS)
        assert not any(
            marker in serialized
            for marker in (
                '"token"',
                '"attempt_token"',
                '"queue_job_id"',
                '"request"',
                '"environment"',
            )
        )
    return rows


def _assert_nonfinancial_only(engine):
    with Session(engine) as session:
        for table in (
            "simulation_accounts",
            "simulation_facts",
            "simulation_commands",
            "confirmation_runs",
            "decision_windows",
            "account_valuations",
            "account_comparisons",
            "platform_incidents",
            "platform_incident_events",
            "worker_checks",
        ):
            assert _count(session, table) == 0


def _reject(session, statement, parameters=None, *, message=None, sqlstate=None):
    savepoint = session.begin_nested()
    rejected = False
    matched = message is None
    try:
        session.execute(
            text(statement) if isinstance(statement, str) else statement, parameters or {}
        )
    except DBAPIError as error:
        rejected = True
        matched = (
            message is None
            or getattr(getattr(error.orig, "diag", None), "message_primary", None) == message
        ) and (sqlstate is None or getattr(error.orig, "sqlstate", None) == sqlstate)
    finally:
        savepoint.rollback()
    assert rejected, "TASK_CAPTURE_EXPECTED_STORAGE_REJECTION"
    assert matched, "TASK_CAPTURE_EXPECTED_EXACT_STATIC_REJECTION"


@_safe_pg()
def test_normal_writers_keep_short_failures_retries_and_cancelled_failure(captured, monkeypatch):
    engine, market = captured.engine, captured.market
    first = enqueue(market)
    market[2].error = TimeoutError(PRIVATE)
    research_jobs.execute_run(engine, *first, providers=market[3], clock=lambda: NOW)
    assert state(market, first[0])["status"] == "retry_wait"
    market[2].error = None
    retry_at = NOW + timedelta(minutes=15)
    assert research_jobs.scan_windows(engine, market[4], now=retry_at, providers=market[3]) == 1
    next_state = state(market, first[0])
    research_jobs.execute_run(
        engine,
        first[0],
        2,
        next_state["attempt_token"],
        providers=market[3],
        clock=lambda: retry_at,
    )
    successful_state = state(market, first[0])
    assert successful_state["status"] == "succeeded"
    assert successful_state["observation_id"] is not None
    with Session(engine) as session:
        assert session.scalar(select(Observation).where(Observation.run_id == first[0])) is not None
    market_rows = _events(engine, first[0])
    assert market_rows[0]["operation"] == "insert"
    assert market_rows[0]["after"]["attempt"] == 0
    assert market_rows[0]["after"]["status"] == "retry_wait"
    assert any(
        row["after"].get("status") == "retry_wait"
        and row["after"].get("reason_code") == "SOURCE_TEMPORARILY_UNAVAILABLE"
        for row in market_rows
    )
    assert any(
        row["source_relation"] == "research_runs"
        and row["after"]["observation_id"] == successful_state["observation_id"]
        and row["after"]["snapshot_id"] == successful_state["snapshot_id"]
        for row in market_rows
        if row["after"]["status"] == "succeeded"
    )

    # Both run-only outcomes have no fabricated attempt or queue delivery.
    for kind, now, providers, expected in (
        ("backfill", NOW, {}, "blocked"),
        ("revision", market[1].window_end + timedelta(seconds=1), market[3], "missed"),
    ):
        spec = market[1].model_copy(update={"kind": kind, "request_key": uuid4().hex})
        with Session(engine) as session, session.begin():
            run = research_jobs.create_run(session, spec, market[4], now=now, providers=providers)
            identity = run.id
        rows = _events(engine, identity)
        assert len(rows) == 1 and rows[0]["after"]["attempt"] == 0
        assert rows[0]["after"]["status"] == expected
        with Session(engine) as session:
            assert session.get(ResearchAttempt, (identity, 1)) is None
            assert (
                session.scalar(
                    text("SELECT count(*) FROM procrastinate_jobs WHERE args->>'run_id'=:id"),
                    {"id": identity},
                )
                == 0
            )

    registered = captured.registered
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
    with Session(engine) as session:
        next_at = session.get(ResearchRun, args[0]).next_attempt_at
    assert next_at is not None and next_at <= registered.request.window_end
    assert (
        registered_jobs._recover(
            registered.engine,
            registered.task,
            mode="fixture",
            now=next_at,
            limit=10,
        )
        == 1
    )
    with Session(engine) as session:
        current = session.get(ResearchRun, args[0])
        delivery = (current.id, current.attempt, current.attempt_token)
    registered_jobs.execute_run(registered.engine, *delivery, clock=lambda: next_at)
    with Session(engine) as session:
        current = session.get(ResearchRun, args[0])
        observation = session.scalar(
            select(StrategyObservation).where(StrategyObservation.run_id == args[0])
        )
        assert current.status == "succeeded" and observation is not None
        registered_snapshot_id = current.snapshot_id
        assert registered_snapshot_id == observation.snapshot_id
    registered_rows = _events(engine, args[0])
    assert registered_rows[0]["after"]["attempt"] == 0
    # Research retry_or_finish ends the attempt as retry_wait, unlike the
    # backtest writer's failed attempt. Preserve each source's actual status.
    assert any(
        row["source_relation"] == "research_attempts"
        and row["after"]["status"] == "retry_wait"
        and row["after"]["reason_code"] == "PROCESSING_FAILED"
        and row["after"]["finished_at"] is not None
        for row in registered_rows
    )
    assert any(
        row["source_relation"] == "research_runs"
        and row["after"]["status"] == "succeeded"
        and row["after"]["snapshot_id"] == registered_snapshot_id
        for row in registered_rows
    )
    assert any(
        row["context"] is not None and row["context"].get("job_type") == registered_jobs.JOB_TYPE
        for row in registered_rows
    )

    # Synthetic clocks advance without waiting or starting a Worker process.
    clock = [datetime.now(UTC)]
    monkeypatch.setattr(backtest_jobs, "utc_now", lambda: clock[0])
    monkeypatch.setattr(backtest_service, "utc_now", lambda: clock[0])
    bt = captured.backtest
    cancelled = new_backtest(bt)
    assert backtest_jobs.claim(bt[0], *cancelled, now=clock[0]) is not None
    clock[0] += timedelta(seconds=1)
    backtest_jobs.fail_attempt(
        bt[0], *cancelled, "CALCULATION_FAILED", retryable=True, now=clock[0]
    )
    clock[0] += timedelta(seconds=1)
    with Session(bt[0]) as session, session.begin():
        backtest_jobs.cancel(session, cancelled[0], now=clock[0])
    cancelled_rows = _events(engine, cancelled[0])
    assert any(
        row["source_relation"] == "backtest_attempts"
        and row["before"] is not None
        and row["before"]["status"] == "failed"
        and row["after"]["status"] == "cancelled"
        for row in cancelled_rows
    )

    body = bt[2].model_copy(update={"idempotency_key": "task-capture-" + uuid4().hex})
    successful = new_backtest(bt, body)
    assert backtest_jobs.claim(bt[0], *successful, now=clock[0]) is not None
    backtest_jobs.fail_attempt(
        bt[0], *successful, "CALCULATION_FAILED", retryable=True, now=clock[0]
    )
    clock[0] += timedelta(minutes=1)
    assert backtest_jobs.recover(bt[0], bt[1], now=clock[0]) == 1
    with Session(bt[0]) as session:
        current = session.get(BacktestRun, successful[0])
        delivery = (current.id, current.attempt, current.token)
    backtest_jobs.execute(bt[0], *delivery)
    with Session(bt[0]) as session:
        current = session.get(BacktestRun, successful[0])
        assert current.status == "succeeded"
        assert session.get(BacktestReportRecord, current.report_id).run_id == successful[0]
        report_id = current.report_id
    backtest_rows = _events(engine, successful[0])
    assert backtest_rows[0]["after"]["attempt"] == 0
    assert any(
        row["source_relation"] == "backtest_attempts"
        and row["after"]["status"] == "failed"
        and row["after"]["reason_code"] == "PROCESSING_FAILED"
        for row in backtest_rows
    )
    assert any(
        row["source_relation"] == "backtest_runs"
        and row["after"]["status"] == "succeeded"
        and row["after"]["report_id"] == report_id
        for row in backtest_rows
    )
    rows = _assert_shapes(engine)
    assert {row["source_relation"] for row in rows} == {
        "research_runs",
        "research_attempts",
        "backtest_runs",
        "backtest_attempts",
    }
    _assert_nonfinancial_only(engine)


@_safe_pg()
def test_actual_flush_rollback_noop_and_unknown_text_are_not_fabricated(captured):
    engine, market = captured.engine, captured.market
    with Session(engine) as session:
        run = research_jobs.create_run(session, market[1], market[4], now=NOW, providers=market[3])
        identity = run.id
        assert _count(session, "platform_task_source_events") >= 3
        assert (
            session.scalar(
                text("SELECT count(*) FROM procrastinate_jobs WHERE args->>'run_id'=:id"),
                {"id": identity},
            )
            == 1
        )
        session.rollback()
    assert _events(engine) == []
    with Session(engine) as session:
        assert session.get(ResearchRun, identity) is None
        assert (
            session.scalar(
                text("SELECT count(*) FROM procrastinate_jobs WHERE args->>'run_id'=:id"),
                {"id": identity},
            )
            == 0
        )

    args = enqueue(market)
    before = len(_events(engine))
    with Session(engine, autoflush=False) as session, session.begin():
        run = session.get(ResearchRun, args[0], with_for_update=True)
        run.status = "running"
        # An assignment that never reaches SQL is not a captured transition.
        assert (
            session.connection().scalar(text("SELECT count(*) FROM platform_task_source_events"))
            == before
        )
        run.status = "queued"
        session.flush()
        assert _count(session, "platform_task_source_events") == before
        run.attempt_token = str(uuid4())
        session.flush()
        assert _count(session, "platform_task_source_events") == before
        session.execute(text("SET LOCAL TIME ZONE 'Asia/Shanghai'"))
        run.status, run.updated_at = "running", NOW + timedelta(seconds=1)
        session.flush()
        run.status, run.reason_code, run.updated_at = (
            "retry_wait",
            "PROCESSING_FAILED",
            NOW + timedelta(seconds=2),
        )
        session.flush()
    updates = _events(engine, args[0])[-2:]
    assert [(row["before"]["status"], row["after"]["status"]) for row in updates] == [
        ("queued", "running"),
        ("running", "retry_wait"),
    ]
    assert updates[-1]["after"]["updated_at"] == "2026-09-16T07:30:02.000000Z"

    with Session(engine) as session, session.begin():
        # Old source CHECKs forbid unknown run enums before an AFTER trigger can see them.
        # Exercise the fallback at its actual helper boundary, without relaxing that schema.
        for choices in (
            "ARRAY['real','fixture']",
            "ARRAY['formal','initialization','backfill','revision']",
        ):
            assert (
                session.scalar(
                    text(f"SELECT platform_task_source_enum(:private,{choices})"),
                    {"private": PRIVATE_ENUM},
                )
                == "unknown"
            )
        session.execute(
            text(
                "UPDATE research_runs SET reason_code=:private, "
                "request=request || CAST(:extra AS jsonb) WHERE id=:id"
            ),
            {
                "id": args[0],
                "private": PRIVATE,
                "extra": json.dumps(
                    {
                        "arbitrary_private_key": PRIVATE,
                        "release_id": PRIVATE,
                        "instance_revision": PRIVATE,
                        "job_type": PRIVATE,
                    }
                ),
            },
        )
        session.execute(
            text(
                "UPDATE research_attempts SET status=:status,reason_code=:private WHERE run_id=:id"
            ),
            {"id": args[0], "private": PRIVATE, "status": PRIVATE_STATUS},
        )
    rows = _assert_shapes(engine)
    assert any(row["after"]["reason_code"] == "TASK_REASON_UNRECOGNIZED" for row in rows)
    assert any(row["after"]["status"] == "unknown" for row in rows)
    assert rows[-2]["after"]["kind"] == rows[-1]["context"]["kind"] == market[1].kind
    assert rows[-2]["after"]["data_mode"] == rows[-1]["context"]["data_mode"] == "fixture"
    assert not any(marker in json.dumps(rows, default=str) for marker in PRIVATE_SENTINELS)
    _assert_nonfinancial_only(engine)


@_safe_pg()
def test_source_transactions_do_not_take_platform_lock_or_hide_late_small_ids(captured):
    engine, market = captured.engine, captured.market

    def bounded_enqueue():
        with Session(engine) as session, session.begin():
            session.execute(text("SET LOCAL statement_timeout='3s'"))
            session.execute(text("SET LOCAL lock_timeout='2s'"))
            run = research_jobs.create_run(
                session, market[1], market[4], now=NOW, providers=market[3]
            )
            return run.id, run.attempt, run.attempt_token

    # Holding the independent platform lock cannot delay a normal business writer.
    # Always release it before executor shutdown, including a failing future/timeout.
    with ThreadPoolExecutor(max_workers=1) as executor:
        with engine.connect() as platform:
            transaction = platform.begin()
            try:
                platform.execute(text("SELECT pg_advisory_xact_lock(91817,20261016)"))
                future = executor.submit(bounded_enqueue)
                args = future.result(timeout=5)
            finally:
                transaction.rollback()
        assert _events(engine, args[0])

    started = Event()
    with ThreadPoolExecutor(max_workers=1) as executor:
        with Session(engine) as locked, locked.begin():
            locked.get(ResearchRun, args[0], with_for_update=True)

            def other_claim():
                started.set()
                return research_jobs.claim(engine, *args, now=NOW, providers=market[3])

            future = executor.submit(other_claim)
            assert started.wait(2)
            with pytest.raises(FutureTimeout):
                future.result(timeout=0.1)
        assert future.result(timeout=5) is not None
    assert _events(engine, args[0])[-1]["after"]["status"] == "running"

    low_spec = market[1].model_copy(update={"kind": "backfill", "request_key": uuid4().hex})
    high_spec = market[1].model_copy(update={"kind": "revision", "request_key": uuid4().hex})
    with Session(engine) as low:
        with low.begin():
            first = research_jobs.create_run(low, low_spec, market[4], now=NOW, providers=market[3])
            low_id = first.id
            own_low = list(
                low.execute(
                    text("SELECT id FROM platform_task_source_events WHERE run_id=:id ORDER BY id"),
                    {"id": low_id},
                ).scalars()
            )
            with Session(engine) as high, high.begin():
                second = research_jobs.create_run(
                    high, high_spec, market[4], now=NOW, providers=market[3]
                )
                high_id = second.id
            visible_high = _events(engine, high_id)
            assert visible_high and max(own_low) < min(row["id"] for row in visible_high)
            assert _events(engine, low_id) == []
    visible_low = _events(engine, low_id)
    assert [row["id"] for row in visible_low] == own_low
    assert _events(engine, high_id) == visible_high
    # No receipt or MAX cursor is invented: all committed rows remain selectable.
    all_ids = {row["id"] for row in _events(engine)}
    assert set(own_low).issubset(all_ids)
    assert {row["id"] for row in visible_high}.issubset(all_ids)
    _assert_shapes(engine)
    _assert_nonfinancial_only(engine)


@_safe_pg()
def test_direct_forgery_rewrite_pk_move_and_downgrade_cannot_discard_history(captured):
    engine, market = captured.engine, captured.market
    args = enqueue(market)
    spec = market[1].model_copy(update={"kind": "backfill", "request_key": uuid4().hex})
    with Session(engine) as session, session.begin():
        # A run without child attempts proves PK rejection is not an existing FK failure.
        blocked = research_jobs.create_run(session, spec, market[4], now=NOW, providers={})
        blocked_id = blocked.id
    original = _events(engine)
    with Session(engine) as session, session.begin():
        _reject(
            session,
            "INSERT INTO platform_task_source_events(contract,source_relation,run_id,operation,"
            '"before","after",context) SELECT contract,source_relation,run_id,operation,'
            '"before","after",context FROM platform_task_source_events LIMIT 1',
            message="task source insert requires source trigger",
        )
        for statement in (
            "UPDATE platform_task_source_events SET captured_at=clock_timestamp()",
            "DELETE FROM platform_task_source_events",
            "UPDATE platform_task_source_capture SET started_at=clock_timestamp()",
            "DELETE FROM platform_task_source_capture",
            "TRUNCATE platform_task_source_capture",
        ):
            _reject(session, statement, message="task source history is immutable")
        # 0031 adds a receipt FK: bare TRUNCATE now fails before BEFORE TRUNCATE.
        # Assert that exact guard, then include both named owned tables to prove
        # the original source-history trigger still rejects without deleting data.
        _reject(
            session,
            "TRUNCATE platform_task_source_events",
            message="cannot truncate a table referenced in a foreign key constraint",
            sqlstate="0A000",
        )
        _reject(
            session,
            "TRUNCATE platform_task_source_events, platform_task_source_deliveries",
            message="task source history is immutable",
            sqlstate="P0001",
        )
        _reject(
            session,
            "UPDATE research_runs SET id=:new WHERE id=:id",
            {
                "new": str(uuid4()),
                "id": blocked_id,
            },
            message="task source row identity cannot change",
        )
        _reject(
            session,
            "UPDATE research_attempts SET number=2 WHERE run_id=:id",
            {
                "id": args[0],
            },
            message="task source row identity cannot change",
        )
        _reject(
            session,
            "UPDATE research_attempts SET run_id=:new WHERE run_id=:id",
            {
                "new": blocked_id,
                "id": args[0],
            },
            message="task source row identity cannot change",
        )

        source = dict(
            session.execute(select(ResearchRun.__table__).where(ResearchRun.id == blocked_id))
            .mappings()
            .one()
        )
        _reject(
            session,
            insert(ResearchRun).values(
                **{
                    **source,
                    "id": PRIVATE_ID,
                    "idempotency_key": uuid4().hex + uuid4().hex,
                }
            ),
            message="task source identity invalid",
        )

        # Existing referenced rows exclude FK/length failures as false guard proofs.
        # These ordinary INSERTs, and all references to them, stay inside a rollback.
        references = session.begin_nested()
        try:
            instrument = dict(
                session.execute(
                    select(Instrument.__table__).where(Instrument.id == market[1].instrument_id)
                )
                .mappings()
                .one()
            )
            session.execute(
                insert(Instrument).values(
                    **{
                        **instrument,
                        "id": PRIVATE_INSTRUMENT,
                        "symbol": uuid4().hex,
                    }
                )
            )
            snapshot = dict(
                session.execute(
                    select(DataSnapshot.__table__).where(
                        DataSnapshot.id == captured.registered.values[1].id
                    )
                )
                .mappings()
                .one()
            )
            session.execute(
                insert(DataSnapshot).values(
                    **{
                        **snapshot,
                        "id": PRIVATE_REFERENCE,
                    }
                )
            )
            _reject(
                session,
                "UPDATE research_runs SET instrument_id=:private WHERE id=:id",
                {
                    "private": PRIVATE_INSTRUMENT,
                    "id": blocked_id,
                },
                message="task source identity invalid",
            )
            _reject(
                session,
                "UPDATE research_runs SET snapshot_id=:private WHERE id=:id",
                {
                    "private": PRIVATE_REFERENCE,
                    "id": blocked_id,
                },
                message="task source identity invalid",
            )
        finally:
            references.rollback()

        module_spec = spec_from_file_location("task_capture_acceptance_migration", MIGRATION)
        assert module_spec is not None and module_spec.loader is not None
        migration = module_from_spec(module_spec)
        module_spec.loader.exec_module(migration)
        savepoint = session.begin_nested()
        rejected = False
        try:
            with Operations.context(MigrationContext.configure(session.connection())):
                migration.downgrade()
        except DBAPIError:
            rejected = True
        finally:
            savepoint.rollback()  # Never actually downgrade this acceptance DB.
        assert rejected, "TASK_CAPTURE_DOWNGRADE_WITH_HISTORY_MUST_REJECT"
    assert _events(engine) == original

    before = fingerprint(engine)
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION READ ONLY"))
        rows = list(
            connection.execute(
                text(f"SELECT {EVENT_COLUMNS} FROM platform_task_source_events ORDER BY id")
            ).mappings()
        )
        for row in rows:
            validate_source_event(row)
    assert fingerprint(engine) == before
    _assert_nonfinancial_only(engine)
