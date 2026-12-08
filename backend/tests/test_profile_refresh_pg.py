"""Finite refresh orchestration in new owned TEST databases; no Worker/service.

Reported facts are captured official values; injected receipt/attempt clocks and
collector failures are engineering fixtures, never claimed new official IO.
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Event
from types import SimpleNamespace

import psycopg
import pytest
from accept_account_matrix import fingerprint
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session
from test_fund_profiles_pg import _batch
from test_fund_profiles_pg import profile_env as profile_env
from test_fund_profiles_pg import profile_public_dto_capture as profile_public_dto_capture
from test_task_source_capture_pg import FLAGS, _safe_pg
from test_task_source_capture_pg import captured as captured

from laicai.market import profile_refresh as refresh
from laicai.market import routes
from laicai.market.models import Instrument
from laicai.market.profile_contract import INSTRUMENT_ID
from laicai.market.profile_models import FundProfileSnapshot
from laicai.market.profile_refresh_contract import (
    KEYS,
    RefreshInvalid,
    decode_record,
    project_record,
)
from laicai.market.providers.sse_profiles import ProfileCollectionRejected
from laicai.platform import scan_records, scans
from laicai.platform.incident_collection import scan_record_fingerprints, source_findings
from laicai.platform.worker_presence import WorkerPresence
from laicai.platform.worker_scans import WorkerScans

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit owned TEST database flags required",
    ),
]
PATH = "/api/v1/instruments/XSHG:510300/profile-refresh"


@pytest.fixture
def env(profile_env, monkeypatch):
    base = datetime.now(UTC) - timedelta(days=2)
    clock = SimpleNamespace(now=base + timedelta(seconds=1))
    monkeypatch.setattr(refresh, "utc_now", lambda: clock.now)
    calls = []

    def collect():
        calls.append("injected-receipt-of-reviewed-facts")
        return _batch(received_at=clock.now)

    monkeypatch.setattr(refresh, "collect", collect)
    return SimpleNamespace(
        engine=profile_env.engine, base=base, clock=clock, calls=calls, collect=collect
    )


def record(env):
    with Session(env.engine) as session:
        return decode_record(refresh._values(session))


def count(env):
    with Session(env.engine) as session:
        return session.scalar(select(func.count()).select_from(FundProfileSnapshot))


@contextmanager
def client(env, *, enabled=True):
    app = FastAPI()
    app.state.engine = env.engine
    app.state.settings = SimpleNamespace(fund_profiles_enabled=enabled)
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as value:
        yield value


def get(client, env, *, status=200, path=PATH, params=None, record_property=None):
    before = fingerprint(env.engine)
    statements = []

    def readonly(connection, _cursor, statement, _parameters, *_args):
        sql = " ".join(statement.upper().split())
        assert sql.startswith(("SELECT ", "SHOW ")) or sql == "SET TRANSACTION READ ONLY"
        assert all(value not in sql for value in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY"))
        if any(table in sql for table in ("FROM FUND_PROFILE_SNAPSHOTS", "FROM INSTRUMENTS")):
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        statements.append(sql)

    event.listen(env.engine, "before_cursor_execute", readonly)
    try:
        response = client.get(path, params=params)
    finally:
        event.remove(env.engine, "before_cursor_execute", readonly)
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert env.engine.url.database not in response.text
    assert "PRIVATE" not in response.text
    assert fingerprint(env.engine) == before
    if status == 200 and record_property is not None:
        record_property(
            "fund_profile_refresh_public_dto", json.dumps(response.json(), sort_keys=True)
        )
    return response.json()


@_safe_pg()
def test_publish_unchanged_failure_and_real_readonly_http_contract(
    env, monkeypatch, record_testsuite_property
):
    with client(env) as http:
        assert get(http, env, record_property=record_testsuite_property)["state"] == "not_recorded"
        result = refresh.sweep(env.engine, now=env.base)
        assert result["status"] == "published" and result["created"] is True
        first = record(env)
        assert first.success == env.clock.now and count(env) == 1
        get(http, env, record_property=record_testsuite_property)
        before = fingerprint(env.engine)
        assert refresh.sweep(env.engine, now=first.next_attempt - timedelta(microseconds=1)) == {
            "status": "not_due"
        }
        assert fingerprint(env.engine) == before and len(env.calls) == 1
        env.clock.now = first.next_attempt + timedelta(seconds=1)
        result = refresh.sweep(env.engine, now=first.next_attempt)
        assert result == {"status": "unchanged", "snapshot_id": first.snapshot_id, "created": False}
        second = record(env)
        assert second.success > first.success and count(env) == 1
        get(http, env, record_property=record_testsuite_property)

        def fail():
            raise ProfileCollectionRejected("PRIVATE_UNSUPPORTED_TEMPLATE")

        monkeypatch.setattr(refresh, "collect", fail)
        env.clock.now = second.next_attempt + timedelta(seconds=1)
        assert refresh.sweep(env.engine, now=second.next_attempt) == {
            "status": "failed",
            "reason_code": "PROFILE_SOURCE_REJECTED",
        }
        failed = record(env)
        assert failed.failures == 1 and failed.success == second.success and count(env) == 1
        payload = get(http, env, record_property=record_testsuite_property)
        # Actual HTTP wall time is later than this bounded fixture timeline.
        assert payload["state"] == "overdue" and payload["outcome"] == "failed"
        get(http, env, params={"x": "PRIVATE"}, status=422)
        get(http, env, params=[("x", "a"), ("x", "b")], status=422)
        get(http, env, path=PATH.replace("510300", "000000"), status=404)
    with client(env, enabled=False) as http:
        assert get(http, env, record_property=record_testsuite_property)["state"] == "disabled"


@_safe_pg()
def test_two_scans_serialize_without_holding_transaction_during_collection(env, monkeypatch):
    entered, released = Event(), Event()

    def collect():
        entered.set()
        if not released.wait(10):
            raise RuntimeError("TEST_COLLECTION_RELEASE_TIMEOUT")
        return env.collect()

    monkeypatch.setattr(refresh, "collect", collect)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(refresh.sweep, env.engine, now=env.base)
        try:
            assert entered.wait(10)
            assert record(env).outcome == "in_progress"
            assert refresh.sweep(env.engine, now=env.base) == {"status": "busy"}
            with env.engine.connect() as connection:
                states = connection.execute(
                    text(
                        "SELECT state,xact_start FROM pg_stat_activity "
                        "WHERE datname=current_database() AND pid<>pg_backend_pid() "
                        "AND pid IN (SELECT pid FROM pg_locks WHERE locktype='advisory' "
                        "AND classid=:a AND objid=:b AND objsubid=2)"
                    ),
                    {"a": refresh.LOCK_KEY[0], "b": refresh.LOCK_KEY[1]},
                ).all()
            assert states == [("idle", None)]
        finally:
            released.set()
        assert future.result(timeout=10)["status"] == "published"
    assert count(env) == 1 and len(env.calls) == 1


@_safe_pg()
def test_collection_withdrawal_never_publishes_or_reopens_display(env, monkeypatch):
    def collect():
        with Session(env.engine) as session, session.begin():
            row = session.get(Instrument, INSTRUMENT_ID)
            row.capabilities = {
                **row.capabilities,
                "profile": {
                    "status": "disabled",
                    "reason_code": "TEST_WITHDRAWN",
                    "reason": "Withdrawn",
                },
            }
        return env.collect()

    monkeypatch.setattr(refresh, "collect", collect)
    assert refresh.sweep(env.engine, now=env.base) == {
        "status": "failed",
        "reason_code": "PROFILE_ACCESS_WITHDRAWN",
    }
    assert record(env).success is None and count(env) == 0
    with client(env) as http:
        get(http, env, status=403)


@_safe_pg()
def test_transaction_rollback_keeps_attempt_and_does_not_leave_published_snapshot(env, monkeypatch):
    original = refresh._write

    def write(session, value):
        if value.outcome in {"published", "unchanged"}:
            raise RuntimeError("PRIVATE_COMPLETION_WRITE_FAILURE")
        return original(session, value)

    monkeypatch.setattr(refresh, "_write", write)
    assert refresh.sweep(env.engine, now=env.base) == {
        "status": "failed",
        "reason_code": "PROFILE_REFRESH_FAILED",
    }
    assert count(env) == 0 and record(env).failures == 1 and record(env).success is None


@_safe_pg()
def test_crash_retains_durable_attempt_and_backoff_then_retries(env, monkeypatch):
    def crash():
        raise KeyboardInterrupt

    monkeypatch.setattr(refresh, "collect", crash)
    with pytest.raises(KeyboardInterrupt):
        refresh.sweep(env.engine, now=env.base)
    pending = record(env)
    assert pending.outcome == "in_progress" and pending.failures == 0 and count(env) == 0
    assert (
        project_record(pending, checked_at=env.base + timedelta(seconds=100), enabled=True)["state"]
        == "unconfirmed"
    )
    assert refresh.sweep(env.engine, now=pending.next_attempt - timedelta(microseconds=1)) == {
        "status": "not_due"
    }

    def fail():
        raise RuntimeError("PRIVATE_BAD_SOURCE")

    monkeypatch.setattr(refresh, "collect", fail)
    env.clock.now = pending.next_attempt + timedelta(seconds=1)
    assert refresh.sweep(env.engine, now=pending.next_attempt)["status"] == "failed"
    assert record(env).failures == 2
    assert record(env).next_attempt == pending.next_attempt + timedelta(minutes=30)


@_safe_pg()
def test_lost_physical_session_lock_cannot_publish_or_return_connection_to_pool(env, monkeypatch):
    original = refresh._Lease.acquire
    lease_ref = []

    def acquire(lease):
        result = original(lease)
        lease_ref.append(lease)
        return result

    monkeypatch.setattr(refresh._Lease, "acquire", acquire)

    def collect():
        lease = lease_ref[0]
        lease.connection.execute(
            text("SELECT pg_advisory_unlock(:a,:b)"),
            {"a": refresh.LOCK_KEY[0], "b": refresh.LOCK_KEY[1]},
        )
        lease.connection.commit()
        return env.collect()

    monkeypatch.setattr(refresh, "collect", collect)
    with pytest.raises(RefreshInvalid, match="PROFILE_REFRESH_CLEANUP_FAILED"):
        refresh.sweep(env.engine, now=env.base)
    assert lease_ref[0].driver.closed and count(env) == 0
    assert record(env).outcome == "in_progress"


@_safe_pg()
def test_clock_and_bad_schedule_fail_closed_without_network_or_overwrite(env, monkeypatch):
    assert refresh.sweep(env.engine, now=env.base)["status"] == "published"
    baseline = fingerprint(env.engine)
    with pytest.raises(RefreshInvalid):
        refresh.sweep(env.engine, now=env.base - timedelta(seconds=1))
    assert fingerprint(env.engine) == baseline and len(env.calls) == 1
    with env.engine.begin() as connection:
        connection.execute(
            text("UPDATE platform_metadata SET value='PRIVATE' WHERE key=:key"), {"key": KEYS[0]}
        )
    baseline = fingerprint(env.engine)
    with pytest.raises(RefreshInvalid):
        refresh.sweep(env.engine, now=env.clock.now)
    assert fingerprint(env.engine) == baseline and len(env.calls) == 1
    with client(env) as http:
        get(http, env, status=503)


@pytest.mark.parametrize("kind", ["published", "failed", "in_progress"])
@_safe_pg()
def test_actual_http_wall_clock_statuses_are_captured_without_claiming_live_worker(
    env, monkeypatch, record_testsuite_property, kind
):
    monkeypatch.setattr(refresh, "utc_now", lambda: datetime.now(UTC))
    entered, released = Event(), Event()

    def collect():
        if kind == "failed":
            raise ProfileCollectionRejected("PRIVATE_SOURCE_FAILURE")
        if kind == "in_progress":
            entered.set()
            if not released.wait(10):
                raise RuntimeError("TEST_COLLECTION_RELEASE_TIMEOUT")
        return _batch(received_at=datetime.now(UTC))

    monkeypatch.setattr(refresh, "collect", collect)
    with client(env) as http:
        if kind == "in_progress":
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(refresh.sweep, env.engine, now=datetime.now(UTC))
                try:
                    assert entered.wait(10)
                    body = get(http, env, record_property=record_testsuite_property)
                    assert body["state"] == "in_progress" and body["consecutive_failures"] == 0
                finally:
                    released.set()
                assert future.result(timeout=10)["status"] == "published"
        else:
            assert refresh.sweep(env.engine, now=datetime.now(UTC))["status"] == kind
            body = get(http, env, record_property=record_testsuite_property)
            assert body["state"] == ("scheduled" if kind == "published" else "retry_wait")


@pytest.mark.parametrize("same_facts", [True, False])
@_safe_pg()
def test_finite_publisher_race_never_marks_an_older_different_report_as_current_success(
    env, monkeypatch, same_facts
):
    def collect():
        incoming = _batch(received_at=env.base + timedelta(seconds=1))
        latest = _batch(received_at=env.base + timedelta(seconds=2))
        if not same_facts:
            payload = latest.model_dump(mode="python")
            payload["benchmark"] = "明确标注的并发边界夹具"
            latest = type(latest).model_validate(payload)
        with Session(env.engine) as session, session.begin():
            refresh.publish(session, latest)
        return incoming

    env.clock.now = env.base + timedelta(seconds=3)
    if same_facts:
        completions = iter([env.base + timedelta(seconds=1), env.clock.now])
        monkeypatch.setattr(refresh, "utc_now", lambda: next(completions))
    monkeypatch.setattr(refresh, "collect", collect)
    result = refresh.sweep(env.engine, now=env.base)
    assert count(env) == 1
    if same_facts:
        assert result["status"] == "unchanged" and record(env).success == env.clock.now
        with Session(env.engine) as session:
            assert (
                refresh.load_status(session, checked_at=env.clock.now, enabled=True).state
                == "scheduled"
            )
    else:
        assert result == {"status": "failed", "reason_code": "PROFILE_REFRESH_FAILED"}
        assert record(env).success is None


@_safe_pg()
def test_server_committed_but_ack_lost_is_never_overwritten_as_failed(env, monkeypatch):
    original_commit = psycopg.Connection.commit
    original_write = refresh._write
    committed = {"driver": None, "armed": False, "raised": False}
    original_acquire = refresh._Lease.acquire

    def acquire(lease):
        result = original_acquire(lease)
        committed["driver"] = lease.driver
        return result

    def write(session, value):
        original_write(session, value)
        if value.outcome == "published":
            committed["armed"] = True

    def commit(driver):
        original_commit(driver)
        if driver is committed["driver"] and committed["armed"] and not committed["raised"]:
            committed["raised"] = True
            raise RuntimeError("PRIVATE_ACK_LOST_AFTER_COMMIT")

    monkeypatch.setattr(refresh._Lease, "acquire", acquire)
    monkeypatch.setattr(refresh, "_write", write)
    monkeypatch.setattr(psycopg.Connection, "commit", commit)
    with pytest.raises(RefreshInvalid, match="PROFILE_REFRESH_CLEANUP_FAILED"):
        refresh.sweep(env.engine, now=env.base)
    assert committed["raised"] and record(env).outcome == "published" and count(env) == 1
    assert committed["driver"].closed
    baseline = fingerprint(env.engine)
    assert refresh.sweep(env.engine, now=env.clock.now) == {"status": "not_due"}
    assert fingerprint(env.engine) == baseline and len(env.calls) == 1


@_safe_pg()
def test_actual_single_owner_cycle_records_all_thirteen_including_profile_and_incident_reference(
    env, monkeypatch, record_testsuite_property
):
    monkeypatch.setattr(refresh, "utc_now", lambda: datetime.now(UTC))
    monkeypatch.setattr(refresh, "collect", lambda: _batch(received_at=datetime.now(UTC)))
    calls = []
    producers = {key: lambda key=key: calls.append(key) for key in scan_records.COVERAGE}

    def profile():
        calls.append("fund_profiles")
        return refresh.sweep(env.engine, now=datetime.now(UTC))

    producers["fund_profiles"] = profile
    before = fingerprint(env.engine)
    with WorkerPresence(env.engine) as presence:
        boundary = WorkerScans(
            env.engine,
            presence,
            research_only=True,
            market_enabled=False,
            disclosures_enabled=False,
            profiles_enabled=True,
            fund_cash_sources_enabled=False,
            stock_profiles_enabled=False,
            stock_daily_enabled=False,
        )
        boundary.run_cycle(producers)
        presence.assert_owned()
    assert calls.count("fund_profiles") == 1 and "fund_distributions" not in calls
    assert count(env) == 1 and record(env).outcome == "published"
    after = fingerprint(env.engine)
    assert set(before) == set(after)
    assert all(
        value == after[key]
        for key, value in before.items()
        if key not in {"platform_metadata", "instruments", "fund_profile_snapshots"}
    )
    values = {}
    with env.engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            with Session(connection, autoflush=False) as session:
                status = scans.load_scans(
                    session,
                    scope="real",
                    checked_at=datetime.now(UTC),
                    market_enabled=False,
                    distributions_enabled=False,
                    profiles_enabled=True,
                    fund_cash_sources_enabled=False,
                    stock_profiles_enabled=False,
                    stock_daily_enabled=False,
                    record_sink=values.update,
                )
    assert len(status.items) == 15 and tuple(status.coverage) == scan_records.COVERAGE
    item = next(item for item in status.items if item.key == "fund_profiles")
    assert item.state == "fresh" and item.outcome == "returned"
    findings = source_findings(
        [], status, scope="real", record_fingerprints=scan_record_fingerprints(values)
    )
    finding = next(row for row in findings if row.binding.source_key == "fund_profiles")
    assert (
        finding.snapshot.scan.item == item and finding.snapshot.scan.record_fingerprint is not None
    )
    assert (
        finding.binding.source_id
        == "230de4dee77a72cd665b47318baec50edf9e61d03ead0ede3dcbdbc938b24815"
    )
    record_testsuite_property("fund_profile_refresh_scan_dto", status.model_dump_json())
    record_testsuite_property("fund_profile_refresh_scan_finding", finding.model_dump_json())
    assert fingerprint(env.engine) == after
