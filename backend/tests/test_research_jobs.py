"""Real PostgreSQL task transactions, not an in-memory queue substitute."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from laicai.main import create_app
from laicai.market.models import Instrument, Observation
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.platform.research_jobs import (
    JobRejected,
    WindowSpec,
    claim,
    create_run,
    execute_run,
    fail_attempt,
    publish,
    scan_windows,
)
from laicai.platform.tasks import create_task_app
from laicai.research.pipeline import (
    BarInput,
    CalendarInput,
    CalendarSession,
    ObservationBatch,
    SourceEvidence,
    prepare_batch,
)

NOW = datetime(2026, 9, 16, 7, 30, tzinfo=UTC)


def make_spec(instrument_id: str) -> WindowSpec:
    return WindowSpec(
        instrument_id=instrument_id,
        source_id="isolated-job-fixture",
        source_evidence_hash="a" * 64,
        calendar_id="isolated-job-calendar",
        calendar_evidence_hash="b" * 64,
        decision_date=NOW.date(),
        session_close=NOW - timedelta(minutes=30),
        window_start=NOW,
        window_end=NOW + timedelta(hours=5, minutes=30),
        data_mode="fixture",
    )


class FixtureProvider:
    source_id = "isolated-job-fixture"

    def __init__(self, spec):
        self.spec = spec
        self.source_id = spec.source_id
        self.error = None
        self.fetched = 0

    def windows(self, now):
        return [self.spec]

    def fetch(self, ticket):
        self.fetched += 1
        if self.error:
            raise self.error
        spec = ticket.spec
        # Explicit synthetic calendar, not a real exchange weekday approximation.
        days = [spec.decision_date - timedelta(days=offset) for offset in range(19, -1, -1)]
        sessions = tuple(
            CalendarSession(
                trading_date=day,
                close_at=spec.session_close - timedelta(days=(spec.decision_date - day).days),
            )
            for day in days
        )
        bars = tuple(
            BarInput(
                trading_date=item.trading_date,
                open=Decimal(index + 1),
                high=Decimal(index + 2),
                low=Decimal(index + 1),
                close=Decimal(index + 2),
                volume=Decimal(100),
                turnover=Decimal(1000),
                completed_at=item.close_at,
                received_at=item.close_at,
                raw_hash=f"{index:064x}",
            )
            for index, item in enumerate(sessions)
        )
        return ObservationBatch(
            instrument_id=spec.instrument_id,
            data_mode="fixture",
            decision_date=spec.decision_date,
            cutoff=ticket.claimed_at,
            kind=spec.kind,
            source=SourceEvidence(
                source_id=self.source_id,
                evidence_hash=spec.source_evidence_hash,
                reviewed_at=sessions[0].close_at,
                covered_start=days[0],
                covered_end=days[-1],
                normalization_version="test-v1",
                currency="CNY",
                evidence_refs=("synthetic-test",),
            ),
            calendar=CalendarInput(
                calendar_id=spec.calendar_id,
                evidence_hash=spec.calendar_evidence_hash,
                venue="TEST",
                timezone="UTC",
                covered_start=days[0],
                covered_end=days[-1],
                as_of=sessions[0].close_at,
                verified=True,
                sessions=sessions,
                evidence_refs=("synthetic-calendar",),
            ),
            bars=bars,
        )


@pytest.fixture
def job_env():
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("A migrated dedicated PostgreSQL test database is required")
    settings = Settings(database_url=SecretStr(url))
    engine = create_database_engine(settings)
    assert "test" in (engine.url.database or "").lower(), "refusing a non-test database"
    identity = f"TEST:{uuid4().hex}"
    with Session(engine) as session, session.begin():
        session.add(
            Instrument(
                id=identity,
                symbol=identity[5:],
                venue="TEST",
                name="任务隔离夹具",
                asset_type="etf",
                currency="CNY",
                timezone="UTC",
                verification_status="fixture",
                capabilities={},
            )
        )
    spec = make_spec(identity).model_copy(update={"source_id": f"fixture-{uuid4().hex}"})
    provider = FixtureProvider(spec)
    app = create_task_app(settings, synchronous=True)
    yield (
        engine,
        spec,
        provider,
        {provider.source_id: provider},
        app.tasks["research.observe"],
        settings,
    )
    engine.dispose()


def enqueue(env, now=NOW):
    engine, spec, _, registry, task, _ = env
    with Session(engine) as session, session.begin():
        run = create_run(session, spec, task, now=now, providers=registry)
        return run.id, run.attempt, run.attempt_token


def state(env, run_id):
    with Session(env[0]) as session:
        run = session.get(ResearchRun, run_id)
        return {
            key: getattr(run, key)
            for key in (
                "status",
                "attempt",
                "attempt_token",
                "reason_code",
                "next_attempt_at",
                "observation_id",
                "snapshot_id",
            )
        }


def test_formal_window_cannot_be_rewritten():
    valid = make_spec("TEST:VALID")
    with pytest.raises(ValidationError):
        WindowSpec.model_validate(
            {**valid.model_dump(), "window_start": NOW + timedelta(minutes=1)}
        )
    with pytest.raises(ValidationError):
        WindowSpec.model_validate({**valid.model_dump(), "instrument_id": "XSHG:510300"})


def collection_state_payload(*, reason=None, last_scan=None):
    return {
        "status": "configured" if reason is None else "blocked",
        "reason_code": reason,
        "metadata_as_of": NOW - timedelta(hours=1) if reason is None else None,
        "worker_last_scan": last_scan,
        "worker_reason": "METADATA_REFRESH_FAILED" if reason == "METADATA_REFRESH_FAILED" else None,
    }


@pytest.mark.parametrize(
    "reason",
    [
        "COLLECTION_DISABLED",
        "DATABASE_NOT_CONFIGURED",
        "CALENDAR_NOT_READY",
        "CALENDAR_COVERAGE_EXPIRED",
        "METADATA_REFRESH_FAILED",
    ],
)
def test_collection_status_reports_local_configuration_without_touching_providers(
    monkeypatch, reason
):
    from laicai.platform import research_jobs

    monkeypatch.delenv("LAICAI_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAICAI_STATIC_DIR", raising=False)
    provider = Mock()
    provider.windows.side_effect = AssertionError("API must not inspect a worker's registry")
    provider.fetch.side_effect = AssertionError("API must not fetch market data")
    monkeypatch.setattr(research_jobs, "PROVIDERS", {"unrelated": provider})
    state = collection_state_payload(reason=reason)
    with (
        patch("laicai.market.collection.collection_state", return_value=state) as read,
        patch("laicai.platform.run_routes.utc_now", return_value=NOW),
        TestClient(create_app(Settings(market_collection_enabled=True))) as client,
    ):
        response = client.get("/api/v1/research/collection-status")
        read.assert_called_once_with(None, enabled=True, now=NOW)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    payload = response.json()
    assert payload["status"] == "blocked"
    assert payload["reason_code"] == reason
    assert payload["worker_status"] == "unknown"
    assert payload["worker_last_scan"] is None
    assert payload["simulation_enabled"] is False
    assert payload["message"] != "真实数据源需通过身份、使用条件、单位、完成规则及交易日历核验。"
    provider.windows.assert_not_called()
    provider.fetch.assert_not_called()


@pytest.mark.parametrize(
    "last_scan,expected",
    [
        (None, "unknown"),
        (NOW, "online"),
        (NOW - timedelta(minutes=3), "online"),
        (NOW - timedelta(minutes=3, microseconds=1), "late"),
        (NOW + timedelta(seconds=1), "unknown"),
    ],
)
def test_collection_status_requires_recent_non_future_scan_for_online(
    monkeypatch, last_scan, expected
):
    monkeypatch.delenv("LAICAI_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAICAI_STATIC_DIR", raising=False)
    with (
        patch(
            "laicai.market.collection.collection_state",
            return_value=collection_state_payload(last_scan=last_scan),
        ),
        patch("laicai.platform.run_routes.utc_now", return_value=NOW),
        TestClient(create_app(Settings(market_collection_enabled=True))) as client,
    ):
        response = client.get("/api/v1/research/collection-status")
    payload = response.json()
    assert payload["status"] == "configured"
    assert payload["reason_code"] is None
    assert payload["worker_status"] == expected
    assert payload["retry_minutes"] == 15
    assert payload["scheduler"] == "worker_minute_scan"
    assert payload["window"] == "session_close+30m..session_close+6h"
    assert datetime.fromisoformat(payload["metadata_as_of"]) == NOW - timedelta(hours=1)


def test_collection_status_is_scoped_to_each_application_settings_and_engine(monkeypatch):
    monkeypatch.delenv("LAICAI_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAICAI_STATIC_DIR", raising=False)
    engine_one, engine_two = object(), object()

    def state(engine, *, enabled, now):
        assert now == NOW
        if engine is engine_one and enabled:
            return collection_state_payload()
        assert engine is engine_two and not enabled
        return collection_state_payload(reason="COLLECTION_DISABLED")

    with (
        patch("laicai.market.collection.collection_state", side_effect=state) as read,
        patch("laicai.platform.run_routes.utc_now", return_value=NOW),
        TestClient(create_app(Settings(market_collection_enabled=True))) as first,
        TestClient(create_app(Settings(market_collection_enabled=False))) as second,
    ):
        first.app.state.engine = engine_one
        second.app.state.engine = engine_two
        try:
            assert first.get("/api/v1/research/collection-status").json()["status"] == "configured"
            blocked = second.get("/api/v1/research/collection-status").json()
            assert blocked["status"] == "blocked"
            assert blocked["reason_code"] == "COLLECTION_DISABLED"
            assert first.get("/api/v1/research/collection-status").json()["status"] == "configured"
            assert read.call_count == 3
        finally:
            first.app.state.engine = second.app.state.engine = None


def test_collection_status_sanitizes_database_failure(monkeypatch):
    monkeypatch.delenv("LAICAI_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAICAI_STATIC_DIR", raising=False)
    with (
        patch(
            "laicai.market.collection.collection_state",
            side_effect=OperationalError("query", {}, Exception("postgresql://TOP_SECRET@host")),
        ),
        TestClient(create_app(Settings(market_collection_enabled=True))) as client,
    ):
        response = client.get("/api/v1/research/collection-status")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_UNAVAILABLE"
    assert "TOP_SECRET" not in response.text
    assert "postgresql" not in response.text


@pytest.mark.integration
def test_business_and_queue_rollback_together(job_env):
    engine, spec, _, registry, task, _ = job_env
    with Session(engine) as session:
        run = create_run(session, spec, task, now=NOW, providers=registry)
        run_id = run.id
        assert (
            session.execute(
                text("SELECT COUNT(*) FROM procrastinate_jobs WHERE args->>'run_id'=:id"),
                {"id": run_id},
            ).scalar_one()
            == 1
        )
        session.rollback()
    with Session(engine) as session:
        assert session.get(ResearchRun, run_id) is None
        assert (
            session.execute(
                text("SELECT COUNT(*) FROM procrastinate_jobs WHERE args->>'run_id'=:id"),
                {"id": run_id},
            ).scalar_one()
            == 0
        )


@pytest.mark.integration
def test_enqueue_failure_rolls_back_business_row(job_env):
    class BrokenTask:
        def configure(self, **kwargs):
            raise RuntimeError("queue unavailable")

    with pytest.raises(RuntimeError), Session(job_env[0]) as session, session.begin():
        create_run(session, job_env[1], BrokenTask(), now=NOW, providers=job_env[3])
    with Session(job_env[0]) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(ResearchRun)
                .where(ResearchRun.idempotency_key == job_env[1].identity())
            )
            == 0
        )


@pytest.mark.integration
def test_concurrent_requests_share_one_business_run_and_one_queue_job(job_env):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: enqueue(job_env), range(2)))
    assert results[0] == results[1]
    with Session(job_env[0]) as session:
        assert (
            session.execute(
                text("SELECT COUNT(*) FROM procrastinate_jobs WHERE args->>'run_id'=:id"),
                {"id": results[0][0]},
            ).scalar_one()
            == 1
        )


@pytest.mark.integration
def test_changed_payload_does_not_rewrite_original_request(job_env):
    enqueue(job_env)
    with pytest.raises(JobRejected, match="IDEMPOTENCY_CONFLICT"):
        with Session(job_env[0]) as session, session.begin():
            create_run(
                session,
                job_env[1].model_copy(update={"source_id": "changed"}),
                job_env[4],
                now=NOW,
                providers=job_env[3],
            )


@pytest.mark.integration
def test_duplicate_deliveries_publish_once_with_atomic_success(job_env):
    args = enqueue(job_env)
    execute_run(job_env[0], *args, providers=job_env[3], clock=lambda: NOW)
    execute_run(job_env[0], *args, providers=job_env[3], clock=lambda: NOW)
    result = state(job_env, args[0])
    assert result["status"] == "succeeded"
    assert result["observation_id"] and result["snapshot_id"]
    assert job_env[2].fetched == 1
    with Session(job_env[0]) as session:
        assert (
            session.scalar(
                select(func.count()).select_from(Observation).where(Observation.run_id == args[0])
            )
            == 1
        )
        assert session.get(ResearchAttempt, (args[0], 1)).status == "succeeded"


@pytest.mark.integration
def test_publication_rollback_never_marks_success(job_env, monkeypatch):
    from laicai.platform import research_jobs

    actual = research_jobs.commit_observation

    def interrupted(*args, **kwargs):
        actual(*args, **kwargs)
        raise ConnectionError("interrupted before commit")

    monkeypatch.setattr(research_jobs, "commit_observation", interrupted)
    args = enqueue(job_env)
    execute_run(job_env[0], *args, providers=job_env[3], clock=lambda: NOW)
    assert state(job_env, args[0])["status"] == "retry_wait"
    with Session(job_env[0]) as session:
        assert (
            session.scalar(
                select(func.count()).select_from(Observation).where(Observation.run_id == args[0])
            )
            == 0
        )


@pytest.mark.integration
def test_source_timeout_retries_only_at_persisted_15_minute_slot(job_env):
    args = enqueue(job_env)
    job_env[2].error = TimeoutError("secret=https://must-not-be-recorded.invalid")
    execute_run(job_env[0], *args, providers=job_env[3], clock=lambda: NOW)
    result = state(job_env, args[0])
    assert result["reason_code"] == "SOURCE_TEMPORARILY_UNAVAILABLE"
    assert result["next_attempt_at"] == NOW + timedelta(minutes=15)
    assert (
        scan_windows(job_env[0], job_env[4], now=NOW + timedelta(minutes=14), providers=job_env[3])
        == 0
    )
    assert (
        scan_windows(job_env[0], job_env[4], now=NOW + timedelta(minutes=15), providers=job_env[3])
        == 1
    )


@pytest.mark.integration
def test_stale_worker_cannot_publish_after_recovery(job_env):
    args = enqueue(job_env)
    old = claim(job_env[0], *args, now=NOW, providers=job_env[3])
    prepared = prepare_batch(job_env[2].fetch(old))
    scan_windows(job_env[0], job_env[4], now=NOW + timedelta(minutes=11), providers=job_env[3])
    scan_windows(job_env[0], job_env[4], now=NOW + timedelta(minutes=15), providers=job_env[3])
    latest = state(job_env, args[0])
    assert latest["attempt"] == 2
    assert not publish(job_env[0], old, prepared, now=NOW + timedelta(minutes=15))
    fail_attempt(job_env[0], old, now=NOW + timedelta(minutes=15), code="OLD", retryable=False)
    assert state(job_env, args[0])["status"] == "queued"
    execute_run(
        job_env[0],
        args[0],
        2,
        latest["attempt_token"],
        providers=job_env[3],
        clock=lambda: NOW + timedelta(minutes=15),
    )
    assert state(job_env, args[0])["status"] == "succeeded"


@pytest.mark.integration
def test_queued_job_lost_or_delayed_is_recovered_by_scan(job_env):
    args = enqueue(job_env)
    scan_windows(job_env[0], job_env[4], now=NOW + timedelta(minutes=11), providers=job_env[3])
    assert state(job_env, args[0])["status"] == "retry_wait"
    assert claim(job_env[0], *args, now=NOW + timedelta(minutes=12), providers=job_env[3]) is None


@pytest.mark.integration
def test_window_expiry_records_missed_without_historical_formal_output(job_env):
    args = enqueue(job_env)
    future = job_env[1].window_end + timedelta(seconds=1)
    scan_windows(job_env[0], job_env[4], now=future, providers=job_env[3])
    execute_run(job_env[0], *args, providers=job_env[3], clock=lambda: future)
    assert state(job_env, args[0])["status"] == "missed"
    assert job_env[2].fetched == 0


@pytest.mark.integration
def test_unapproved_source_is_blocked_without_enqueuing_or_fetching(job_env):
    engine, spec, provider, registry, task, _ = job_env
    real = spec.model_copy(update={"instrument_id": "XSHG:510300", "data_mode": "real"})
    # Unique historical research request avoids touching daily operational identities.
    real = real.model_copy(update={"kind": "backfill", "request_key": uuid4().hex})
    with Session(engine) as session, session.begin():
        run = create_run(session, real, task, now=NOW, providers=registry)
        assert run.status == "blocked" and run.reason_code == "SOURCE_NOT_VERIFIED"
        assert run.attempt == 0
    assert provider.fetched == 0


@pytest.mark.integration
def test_gate_rechecked_when_delivered_after_provider_revocation(job_env):
    args = enqueue(job_env)
    assert claim(job_env[0], *args, now=NOW, providers={}) is None
    assert state(job_env, args[0])["reason_code"] == "PROVIDER_NOT_REGISTERED"


@pytest.mark.integration
def test_network_phase_holds_no_run_row_lock(job_env):
    args = enqueue(job_env)
    provider = job_env[2]
    actual = provider.fetch

    def checking(ticket):
        with Session(job_env[0]) as session, session.begin():
            session.execute(text("SET LOCAL lock_timeout='100ms'"))
            assert (
                session.scalar(
                    select(ResearchRun).where(ResearchRun.id == ticket.run_id).with_for_update()
                )
                is not None
            )
        return actual(ticket)

    provider.fetch = checking
    execute_run(job_env[0], *args, providers=job_env[3], clock=lambda: NOW)
    assert state(job_env, args[0])["status"] == "succeeded"


@pytest.mark.integration
def test_diagnostic_api_omits_tokens_credentials_and_raw_payloads(job_env):
    args = enqueue(job_env)
    with TestClient(create_app(job_env[5])) as client:
        response = client.get(f"/api/v1/research/runs/{args[0]}")
        assert response.status_code == 200
        assert response.json()["attempts"][0]["status"] == "queued"
        assert "token" not in response.text and "request" not in response.text
        assert client.get("/api/v1/research/collection-status").json()["status"] == "blocked"
        assert client.get("/api/v1/research/runs?limit=21").status_code == 422
        assert client.get(f"/api/v1/research/runs/{uuid4()}").status_code == 404
        assert client.post("/api/v1/research/runs").status_code == 405


@pytest.mark.integration
def test_restart_scan_does_not_skip_a_due_retry_slot(job_env):
    args = enqueue(job_env)
    claim(job_env[0], *args, now=NOW, providers=job_env[3])
    scan_windows(job_env[0], job_env[4], now=NOW + timedelta(minutes=15), providers=job_env[3])
    result = state(job_env, args[0])
    assert result["status"] == "queued" and result["attempt"] == 2


@pytest.mark.integration
@pytest.mark.parametrize("broken_discovery", [True, False])
def test_new_window_failure_cannot_block_saved_run_recovery(job_env, broken_discovery):
    args = enqueue(job_env)
    claim(job_env[0], *args, now=NOW, providers=job_env[3])
    provider = job_env[2]
    if broken_discovery:

        def broken(now):
            raise TimeoutError("source calendar unavailable")

        provider.windows = broken
    else:
        provider.spec = provider.spec.model_copy(update={"source_evidence_hash": "c" * 64})
    scan_windows(job_env[0], job_env[4], now=NOW + timedelta(minutes=15), providers=job_env[3])
    result = state(job_env, args[0])
    assert result["status"] == "queued" and result["attempt"] == 2


@pytest.mark.integration
def test_independent_worker_process_publishes_and_restart_reuses_same_result(job_env):
    now = datetime.now(UTC)
    close = now - timedelta(minutes=31)
    spec = job_env[1].model_copy(
        update={
            "decision_date": close.date(),
            "session_close": close,
            "window_start": close + timedelta(minutes=30),
            "window_end": close + timedelta(hours=6),
        }
    )
    with Session(job_env[0]) as session, session.begin():
        run = create_run(session, spec, job_env[4], now=now, providers=job_env[3])
        run_id = run.id
    env = os.environ.copy()
    env["LAICAI_DATABASE_URL"] = job_env[5].require_database_url()
    env["LAICAI_STOCK_PROFILES_ENABLED"] = "0"
    previous = None
    for _ in range(2):
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("worker_fixture_runner.py")), run_id],
            env=env,
            capture_output=True,
            timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        assert result.returncode == 0, "isolated worker process failed; no raw logs exposed"
        current = state(job_env, run_id)
        assert current["status"] == "succeeded", current["reason_code"]
        assert current["attempt"] == 1
        if previous:
            assert current == previous
        previous = current
