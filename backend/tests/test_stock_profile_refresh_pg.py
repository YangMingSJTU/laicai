"""Finite owned-DB stock refresh engineering checks, never live-source coverage.

The normal stock_env lease creates and drops only its marked empty TEST database.
Collector facts are reviewed public projections; all seven injected source clocks
move inside each engineering attempt. No listening service or persistent Worker
is started, no retained database is opened, and no external source is contacted.
"""

import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event
from types import SimpleNamespace

import psycopg
import pytest
from accept_account_matrix import fingerprint
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from test_stock_profile_contract import parse
from test_stock_profiles_pg import FLAGS
from test_stock_profiles_pg import stock_env as stock_env
from test_task_source_capture_pg import _safe_pg

from laicai.market import routes
from laicai.market import stock_profile_refresh as refresh
from laicai.market import stock_profile_refresh_read as refresh_read
from laicai.market import stock_profiles as storage
from laicai.market.models import Instrument
from laicai.market.providers.stock_profile_transport import StockProfileTransportError
from laicai.market.stock_profile_contract import INSTRUMENT_ID
from laicai.market.stock_profile_facts import admit, receipt_id
from laicai.market.stock_profile_models import StockProfileReceipt, StockProfileSnapshot
from laicai.market.stock_profile_read_contract import EVIDENCE_PATHS
from laicai.market.stock_profile_refresh_contract import (
    KEYS,
    SUCCESS_INTERVAL,
    RefreshInvalid,
    RefreshRecord,
    decode_record,
    encode_record,
    project_record,
    retry_interval,
)
from laicai.platform import scan_records, scan_routes
from laicai.platform.models import PlatformMetadata
from laicai.platform.worker_presence import WorkerPresence
from laicai.platform.worker_scans import WorkerScans

PATH = f"/api/v1/instruments/{INSTRUMENT_ID}/stock-profile-refresh"
PRIVATE = "PRIVATE_STOCK_REFRESH_SENTINEL"
FROM_TABLE = re.compile(r'\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"?([A-Z_][A-Z_0-9]*)"?')
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit stock profile acceptance and isolation flags required",
    ),
]


def batch_at(moment, *, changed=False, sequence=1):
    """Complete seven-source engineering receipt, never just an outer timestamp."""
    payload = parse().model_dump(mode="json")
    payload["received_at"] = moment
    for index, (section, name) in enumerate(EVIDENCE_PATHS):
        payload[section][name]["received_at"] = moment - timedelta(microseconds=7 - index)
    payload["quote"]["evidence"]["body_sha256"] = hashlib.sha256(
        f"stock-refresh-engineering-source-{sequence}".encode()
    ).hexdigest()
    if changed:
        payload["financials"]["net_profit"]["value"] = "46033330567.780000"
    return admit(payload, now=moment)


@pytest.fixture
def env(stock_env, monkeypatch):
    base = datetime.now(UTC) - timedelta(seconds=30)
    clock = SimpleNamespace(now=base + timedelta(seconds=1))
    calls = []

    def collect():
        calls.append("injected-complete-seven-source-receipt")
        return batch_at(clock.now, sequence=len(calls))

    monkeypatch.setattr(refresh, "utc_now", lambda: clock.now)
    monkeypatch.setattr(storage, "utc_now", lambda: clock.now)
    monkeypatch.setattr(refresh, "collect", collect)
    # The public route still executes real RR/RO SQL. This explicit engineering
    # clock permits finite 12-hour/backoff boundary checks without waiting days.
    monkeypatch.setattr(refresh_read, "datetime", SimpleNamespace(now=lambda _zone: clock.now))
    return SimpleNamespace(
        engine=stock_env.engine, base=base, clock=clock, calls=calls, collect=collect
    )


@pytest.fixture(scope="session")
def capture(record_testsuite_property):
    if os.environ.get("LAICAI_STOCK_PROFILE_REFRESH_DTO_CAPTURE") != "1":
        return None

    def record(body, *, database, path=PATH, query=None, name="stock_profile_refresh_public_dto"):
        value = {"path": path, "query": {} if query is None else query, "payload": body}
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False)
        assert database not in encoded and PRIVATE not in encoded
        assert not any(
            item in encoded.lower()
            for item in ("postgresql://", "postgresql+psycopg://", '"password"', '"token"')
        )
        record_testsuite_property(name, encoded)

    return record


def record(env):
    with Session(env.engine) as session:
        values = refresh._values(session)
    assert not values or set(values) == set(KEYS)
    assert all(len(value) <= 128 for value in values.values())
    return decode_record(values)


def counts(env):
    with Session(env.engine) as session:
        return tuple(
            session.scalar(select(func.count()).select_from(model))
            for model in (StockProfileSnapshot, StockProfileReceipt)
        )


def authority(env):
    with Session(env.engine) as session:
        return {
            item.id: (item.verification_status, deepcopy(item.capabilities))
            for item in session.scalars(select(Instrument))
        }


def assert_display_only(before, after, before_authority, env):
    assert set(before) == set(after)
    allowed = {
        "platform_metadata",
        "instruments",
        "stock_profile_snapshots",
        "stock_profile_receipts",
    }
    assert all(after[key] == value for key, value in before.items() if key not in allowed)
    current = authority(env)
    assert set(current) == set(before_authority)
    for instrument_id, (verified, capabilities) in before_authority.items():
        assert current[instrument_id][0] == verified
        expected = (
            capabilities
            if instrument_id != INSTRUMENT_ID
            else {key: value for key, value in capabilities.items() if key != "profile"}
        )
        actual = (
            current[instrument_id][1]
            if instrument_id != INSTRUMENT_ID
            else {
                key: value for key, value in current[instrument_id][1].items() if key != "profile"
            }
        )
        assert actual == expected


@contextmanager
def client(env, *, enabled=True):
    app = FastAPI()
    app.state.engine = env.engine
    app.state.settings = SimpleNamespace(
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=enabled,
        stock_daily_display_enabled=False,
    )
    app.include_router(routes.router, prefix="/api/v1")
    app.include_router(scan_routes.router, prefix="/api/v1")
    # Production routers only; no lifespan, background collector or socket port.
    with TestClient(app) as http:
        yield http


def get(http, env, *, status=200, path=PATH, params=None, captured=None):
    before = fingerprint(env.engine)
    statements = []

    def readonly(connection, _cursor, statement, _parameters, *_args):
        sql = " ".join(statement.upper().split())
        assert sql.startswith(("SELECT ", "SHOW ")) or sql == "SET TRANSACTION READ ONLY"
        assert not any(
            item in sql for item in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "SKIP LOCKED")
        )
        assert set(FROM_TABLE.findall(sql)) <= {
            "ALEMBIC_VERSION",
            "PLATFORM_METADATA",
            "INSTRUMENTS",
            "STOCK_PROFILE_SNAPSHOTS",
            "STOCK_PROFILE_RECEIPTS",
        }
        health = sql == "SELECT 1" or sql.startswith(
            (
                "SELECT TO_REGCLASS(",
                "SELECT VERSION_NUM FROM ALEMBIC_VERSION",
                "SELECT VALUE FROM PLATFORM_METADATA",
            )
        )
        if sql.startswith("SELECT ") and not health:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        statements.append(sql)

    event.listen(env.engine, "before_cursor_execute", readonly)
    try:
        response = http.get(path, params=params)
    finally:
        event.remove(env.engine, "before_cursor_execute", readonly)
    assert response.status_code == status and response.headers["cache-control"] == "no-store"
    assert env.engine.url.database not in response.text and PRIVATE not in response.text
    assert "postgresql://" not in response.text and "postgresql+psycopg://" not in response.text
    assert fingerprint(env.engine) == before
    body = response.json()
    if status == 200:
        assert any("CURRENT_DATABASE()" in sql for sql in statements)
        if captured is not None:
            captured(
                body,
                database=env.engine.url.database,
                path=path,
                query={} if params is None else params,
                name="stock_profile_scan_public_dto"
                if path == "/api/v1/system/scans"
                else ("stock_profile_refresh_public_dto"),
            )
    return body


@_safe_pg()
def test_first_unchanged_new_receipt_and_readonly_status_preserve_first_facts(env, capture):
    baseline, original_authority = fingerprint(env.engine), authority(env)
    with client(env, enabled=False) as http:
        assert get(http, env, captured=capture)["state"] == "disabled"
    with client(env) as http:
        assert get(http, env, captured=capture)["state"] == "not_recorded"
        first = refresh.sweep(env.engine, now=env.base)
        assert (
            first["status"] == "published"
            and first["snapshot_created"] is first["receipt_created"] is True
        )
        stored = record(env)
        assert (
            stored.receipt_id == first["receipt_id"] and stored.snapshot_id == first["snapshot_id"]
        )
        assert counts(env) == (1, 1)
        first_row = None
        with Session(env.engine) as session:
            first_row = deepcopy(session.get(StockProfileSnapshot, first["snapshot_id"]).payload)
        first_status = get(http, env, captured=capture)
        assert first_status["state"] == "scheduled" and first_status["outcome"] == "published"
        before = fingerprint(env.engine)
        assert refresh.sweep(env.engine, now=stored.next_attempt - timedelta(microseconds=1)) == {
            "status": "not_due"
        }
        assert fingerprint(env.engine) == before and len(env.calls) == 1
        env.clock.now = stored.next_attempt + timedelta(seconds=1)
        later = refresh.sweep(env.engine, now=stored.next_attempt)
        assert later["status"] == "unchanged" and later["snapshot_created"] is False
        assert later["receipt_created"] is True and later["receipt_id"] != first["receipt_id"]
        assert later["snapshot_id"] == first["snapshot_id"] and counts(env) == (1, 2)
        with Session(env.engine) as session:
            assert session.get(StockProfileSnapshot, first["snapshot_id"]).payload == first_row
            receipt = session.get(StockProfileReceipt, later["receipt_id"])
            assert receipt.received_at <= record(env).success
        second_status = get(http, env, captured=capture)
        assert second_status["state"] == "scheduled" and second_status["outcome"] == "unchanged"
        assert second_status["last_success_at"] != first_status["last_success_at"]
        assert second_status["receipt_id"] == later["receipt_id"]
        get(http, env, params={"refresh": PRIVATE}, status=422)
        get(http, env, params=[("x", "a"), ("x", "b")], status=422)
        get(http, env, path=PATH.replace("600519", "510300"), status=404)
    assert_display_only(baseline, fingerprint(env.engine), original_authority, env)


@_safe_pg()
def test_true_a_b_a_is_published_again_while_original_snapshot_time_stays_original(
    env, monkeypatch
):
    first = refresh.sweep(env.engine, now=env.base)
    initial = record(env)
    env.clock.now = initial.next_attempt + timedelta(seconds=1)
    monkeypatch.setattr(
        refresh, "collect", lambda: batch_at(env.clock.now, changed=True, sequence=2)
    )
    second = refresh.sweep(env.engine, now=initial.next_attempt)
    assert second["status"] == "published" and second["snapshot_id"] != first["snapshot_id"]
    prior = record(env)
    env.clock.now = prior.next_attempt + timedelta(seconds=1)
    monkeypatch.setattr(refresh, "collect", lambda: batch_at(env.clock.now, sequence=3))
    third = refresh.sweep(env.engine, now=prior.next_attempt)
    assert third["status"] == "published" and third["snapshot_created"] is False
    assert (
        third["snapshot_id"] == first["snapshot_id"] and third["receipt_id"] != first["receipt_id"]
    )
    assert counts(env) == (2, 3) and record(env).receipt_id == third["receipt_id"]
    with Session(env.engine) as session:
        assert (
            session.get(StockProfileSnapshot, first["snapshot_id"]).received_at == initial.success
        )


@_safe_pg()
def test_busy_no_io_transaction_and_pending_status_boundaries_are_real_http(
    env, monkeypatch, capture
):
    entered, released = Event(), Event()

    def collect():
        entered.set()
        if not released.wait(15):
            raise RuntimeError("STOCK_REFRESH_TEST_RELEASE_TIMEOUT")
        return env.collect()

    monkeypatch.setattr(refresh, "collect", collect)
    with client(env) as http, ThreadPoolExecutor(max_workers=1) as pool:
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
            for seconds, state in ((1, "in_progress"), (100, "unconfirmed"), (900, "overdue")):
                env.clock.now = env.base + timedelta(seconds=seconds)
                body = get(http, env, captured=capture)
                assert body["state"] == state and body["last_success_at"] is None
                assert body["consecutive_failures"] == 0
        finally:
            env.clock.now = env.base + timedelta(seconds=901)
            released.set()
        assert future.result(timeout=10)["status"] == "published"
    assert counts(env) == (1, 1) and len(env.calls) == 1


@_safe_pg()
def test_failure_backoff_is_capped_and_keeps_old_success_anchor_without_new_facts(
    env, monkeypatch, capture
):
    refresh.sweep(env.engine, now=env.base)
    original = record(env)

    def failed():
        raise StockProfileTransportError(PRIVATE)

    monkeypatch.setattr(refresh, "collect", failed)
    with client(env) as http:
        for number in range(1, 9):
            previous = record(env)
            attempt = previous.next_attempt
            env.clock.now = attempt + timedelta(seconds=1)
            assert refresh.sweep(env.engine, now=attempt) == {
                "status": "failed",
                "reason_code": "STOCK_PROFILE_REFRESH_SOURCE_REJECTED",
            }
            current = record(env)
            assert current.failures == min(number, 6)
            assert current.next_attempt == attempt + retry_interval(min(number, 6))
            assert (current.success, current.snapshot_id, current.receipt_id) == (
                original.success,
                original.snapshot_id,
                original.receipt_id,
            )
            assert counts(env) == (1, 1)
            body = get(http, env, captured=capture if number == 1 else None)
            assert body["state"] == "retry_wait" and body["outcome"] == "failed"


@_safe_pg()
def test_preflight_and_during_collection_withdrawal_never_reopen_permission(env, monkeypatch):
    def withdraw():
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

    def collect():
        withdraw()
        return env.collect()

    monkeypatch.setattr(refresh, "collect", collect)
    assert refresh.sweep(env.engine, now=env.base) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_REFRESH_ACCESS_WITHDRAWN",
    }
    assert counts(env) == (0, 0) and record(env).success is None
    baseline = fingerprint(env.engine)
    with pytest.raises(storage.StockProfileStorageRejected, match="STOCK_PROFILE_DISABLED"):
        refresh.sweep(env.engine, now=record(env).next_attempt)
    assert fingerprint(env.engine) == baseline and len(env.calls) == 1
    with client(env) as http:
        get(http, env, status=403)


@_safe_pg()
def test_partial_three_key_completion_write_rolls_back_receipt_snapshot_and_capability(
    env, monkeypatch
):
    original_write = refresh._write
    baseline, original_authority = fingerprint(env.engine), authority(env)

    def write(session, value):
        if value.outcome in {"published", "unchanged"}:
            key, encoded = next(iter(encode_record(value).items()))
            session.execute(
                insert(PlatformMetadata)
                .values(key=key, value=encoded)
                .on_conflict_do_update(index_elements=["key"], set_={"value": encoded})
            )
            raise RuntimeError(PRIVATE)
        return original_write(session, value)

    monkeypatch.setattr(refresh, "_write", write)
    assert refresh.sweep(env.engine, now=env.base) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_REFRESH_FAILED",
    }
    current = record(env)
    assert current.outcome == "failed" and current.failures == 1
    assert current.success is current.snapshot_id is current.receipt_id is None
    assert counts(env) == (0, 0) and authority(env) == original_authority
    assert_display_only(baseline, fingerprint(env.engine), original_authority, env)


@_safe_pg()
def test_crash_retains_durable_attempt_without_fake_failure_then_backoff_accounts_for_interruption(
    env, monkeypatch
):
    def crash():
        raise KeyboardInterrupt

    monkeypatch.setattr(refresh, "collect", crash)
    with pytest.raises(KeyboardInterrupt):
        refresh.sweep(env.engine, now=env.base)
    pending = record(env)
    assert pending.outcome == "in_progress" and pending.failures == 0
    assert counts(env) == (0, 0)
    assert (
        project_record(pending, checked_at=env.base + timedelta(seconds=100), enabled=True)["state"]
        == "unconfirmed"
    )
    assert refresh.sweep(env.engine, now=pending.next_attempt - timedelta(microseconds=1)) == {
        "status": "not_due"
    }

    def fail():
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(refresh, "collect", fail)
    env.clock.now = pending.next_attempt + timedelta(seconds=1)
    assert refresh.sweep(env.engine, now=pending.next_attempt)["status"] == "failed"
    assert record(env).failures == 2
    assert record(env).next_attempt == pending.next_attempt + timedelta(minutes=30)


@pytest.mark.parametrize(
    "case", ["outer_before_attempt", "one_source_before_attempt", "future_source", "replayed_batch"]
)
@_safe_pg()
def test_old_incomplete_or_wrong_receipts_cannot_be_claimed_as_success(env, monkeypatch, case):
    first = refresh.sweep(env.engine, now=env.base)
    original = record(env)
    with Session(env.engine) as session:
        old = deepcopy(session.get(StockProfileReceipt, first["receipt_id"]).payload)
    attempt = original.next_attempt
    env.clock.now = attempt + timedelta(seconds=1)

    def collect():
        if case == "replayed_batch":
            return old
        payload = batch_at(env.clock.now, sequence=2).model_dump(mode="json")
        if case == "outer_before_attempt":
            older = attempt - timedelta(microseconds=1)
            payload["received_at"] = older
            for section, name in EVIDENCE_PATHS:
                payload[section][name]["received_at"] = older
        elif case == "one_source_before_attempt":
            payload["quote"]["evidence"]["received_at"] = attempt - timedelta(microseconds=1)
        else:
            payload["quote"]["evidence"]["received_at"] = env.clock.now + timedelta(microseconds=1)
        return payload

    monkeypatch.setattr(refresh, "collect", collect)
    assert refresh.sweep(env.engine, now=attempt) == {
        "status": "failed",
        "reason_code": "STOCK_PROFILE_REFRESH_FAILED",
    }
    assert counts(env) == (1, 1)
    failed = record(env)
    assert failed.success == original.success and failed.receipt_id == original.receipt_id


@_safe_pg()
def test_lost_physical_lock_cannot_publish_and_original_driver_is_discarded(env, monkeypatch):
    original_acquire = refresh._Lease.acquire
    leases = []

    def acquire(lease):
        result = original_acquire(lease)
        leases.append(lease)
        return result

    def collect():
        lease = leases[0]
        lease.connection.execute(
            text("SELECT pg_advisory_unlock(:a,:b)"),
            {"a": refresh.LOCK_KEY[0], "b": refresh.LOCK_KEY[1]},
        )
        lease.connection.commit()
        return env.collect()

    monkeypatch.setattr(refresh._Lease, "acquire", acquire)
    monkeypatch.setattr(refresh, "collect", collect)
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_CLEANUP_FAILED"):
        refresh.sweep(env.engine, now=env.base)
    assert leases[0].driver.closed and counts(env) == (0, 0)
    assert record(env).outcome == "in_progress"


@_safe_pg()
def test_actual_server_commit_with_lost_ack_never_gets_overwritten_as_failed(env, monkeypatch):
    original_commit, original_write, original_acquire = (
        psycopg.Connection.commit,
        refresh._write,
        refresh._Lease.acquire,
    )
    state = {"driver": None, "armed": False, "raised": False}

    def acquire(lease):
        result = original_acquire(lease)
        state["driver"] = lease.driver
        return result

    def write(session, value):
        original_write(session, value)
        if value.outcome == "published":
            state["armed"] = True

    def commit(driver):
        original_commit(driver)
        if driver is state["driver"] and state["armed"] and not state["raised"]:
            state["raised"] = True
            raise RuntimeError(PRIVATE)

    monkeypatch.setattr(refresh._Lease, "acquire", acquire)
    monkeypatch.setattr(refresh, "_write", write)
    monkeypatch.setattr(psycopg.Connection, "commit", commit)
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_CLEANUP_FAILED"):
        refresh.sweep(env.engine, now=env.base)
    assert state["raised"] and state["driver"].closed
    current = record(env)
    assert current.outcome == "published" and current.success is not None
    assert counts(env) == (1, 1)
    baseline = fingerprint(env.engine)
    assert refresh.sweep(env.engine, now=env.clock.now) == {"status": "not_due"}
    assert fingerprint(env.engine) == baseline and len(env.calls) == 1


@pytest.mark.parametrize(
    "fault", ["missing_receipt", "wrong_snapshot", "receipt_after_success", "partial_metadata"]
)
@_safe_pg()
def test_status_and_preflight_reject_bad_success_anchor_or_partial_metadata_without_io(
    env, monkeypatch, fault
):
    refresh.sweep(env.engine, now=env.base)
    original = record(env)
    with Session(env.engine) as session, session.begin():
        if fault == "partial_metadata":
            session.execute(text("DELETE FROM platform_metadata WHERE key=:key"), {"key": KEYS[2]})
        else:
            change = (
                {"receipt_id": "f" * 64}
                if fault == "missing_receipt"
                else {"snapshot_id": "f" * 64}
                if fault == "wrong_snapshot"
                else {
                    "success": original.attempt,
                    "finished": original.attempt,
                    "next_attempt": original.attempt + SUCCESS_INTERVAL,
                }
            )
            refresh._write(session, replace(original, **change))
    baseline = fingerprint(env.engine)

    def forbidden():
        pytest.fail("BAD_ANCHOR_MUST_NOT_COLLECT", pytrace=False)

    monkeypatch.setattr(refresh, "collect", forbidden)
    with pytest.raises(RefreshInvalid):
        refresh.sweep(env.engine, now=env.clock.now)
    assert fingerprint(env.engine) == baseline
    with client(env) as http:
        get(http, env, status=503)


@pytest.mark.parametrize("outcome", ["published", "unchanged"])
@pytest.mark.parametrize("source", [None, *range(7)])
@_safe_pg()
def test_correct_hash_receipt_requires_complete_success_window_before_read_or_sweep(
    env, monkeypatch, outcome, source
):
    attempt = env.base + timedelta(seconds=2)
    moment = env.base + timedelta(seconds=1 if source is None else 3)
    payload = batch_at(moment).model_dump(mode="json")
    if source is not None:
        section, name = EVIDENCE_PATHS[source]
        payload[section][name]["received_at"] = attempt - timedelta(microseconds=1)
    batch = admit(payload, now=moment)
    finished = max(attempt, moment) + timedelta(seconds=1)
    env.clock.now = finished + timedelta(seconds=1)
    # Store a legitimately admitted, hash-checked public-fact receipt without
    # bypassing immutable triggers, then corrupt only mutable success metadata.
    with Session(env.engine) as session, session.begin():
        saved = storage.publish(session, batch)
        refresh._write(
            session,
            RefreshRecord(
                attempt,
                finished,
                finished,
                finished + SUCCESS_INTERVAL,
                0,
                outcome,
                "STOCK_PROFILE_REFRESH_" + outcome.upper(),
                saved["snapshot_id"],
                saved["receipt_id"],
            ),
        )
    with Session(env.engine) as session:
        assert storage.load_profile(session, INSTRUMENT_ID)["profile"] is not None
        checked = session.get(StockProfileReceipt, saved["receipt_id"])
        assert storage._validated_receipt(session, checked, now=env.clock.now)[2] == batch
    baseline = fingerprint(env.engine)

    def forbidden():
        pytest.fail("BAD_SUCCESS_WINDOW_MUST_NOT_COLLECT", pytrace=False)

    monkeypatch.setattr(refresh, "collect", forbidden)
    with client(env) as http:
        get(http, env, status=503)
    with pytest.raises(RefreshInvalid, match="STOCK_PROFILE_REFRESH_STATE_INVALID"):
        refresh.sweep(env.engine, now=finished + SUCCESS_INTERVAL)
    assert fingerprint(env.engine) == baseline and not env.calls


@_safe_pg()
def test_correct_hash_bad_latest_never_becomes_refresh_success_or_overwrites_telemetry(env):
    first = refresh.sweep(env.engine, now=env.base)
    prior = record(env)
    payload = batch_at(env.clock.now + timedelta(seconds=1), sequence=2).model_dump(mode="json")
    with Session(env.engine) as session:
        original = session.get(StockProfileReceipt, first["receipt_id"]).payload
    payload["quote"]["evidence"]["received_at"] = datetime.fromisoformat(
        original["quote"]["evidence"]["received_at"]
    ) - timedelta(microseconds=1)
    env.clock.now += timedelta(seconds=2)
    bad = admit(payload, now=env.clock.now)
    with Session(env.engine) as session, session.begin():
        session.add(
            StockProfileReceipt(
                id=receipt_id(bad),
                instrument_id=INSTRUMENT_ID,
                snapshot_id=first["snapshot_id"],
                ordinal=2,
                received_at=bad.received_at,
                payload=bad.model_dump(mode="json"),
            )
        )
    baseline = fingerprint(env.engine)
    with pytest.raises(storage.StockProfileStorageRejected, match="STOCK_PROFILE_RECEIPT_MISMATCH"):
        refresh.sweep(env.engine, now=prior.next_attempt)
    assert fingerprint(env.engine) == baseline and record(env) == prior and len(env.calls) == 1
    with client(env) as http:
        get(http, env, status=503)


@_safe_pg()
def test_real_single_owner_thirteen_component_cycle_and_actual_scan_http_are_recorded(
    env, monkeypatch, capture
):
    # Actual wall-clock receipts for this finite in-process owner cycle; the
    # collector still returns engineering facts and performs no source IO.
    monkeypatch.setattr(refresh, "utc_now", lambda: datetime.now(UTC))
    monkeypatch.setattr(storage, "utc_now", lambda: datetime.now(UTC))
    monkeypatch.setattr(refresh_read, "datetime", datetime)
    monkeypatch.setattr(refresh, "collect", lambda: batch_at(datetime.now(UTC), sequence=1))
    calls = []
    producers = {key: lambda key=key: calls.append(key) for key in scan_records.COVERAGE}

    def stock():
        calls.append("stock_profiles")
        return refresh.sweep(env.engine, now=datetime.now(UTC))

    producers["stock_profiles"] = stock
    baseline, original_authority = fingerprint(env.engine), authority(env)
    with WorkerPresence(env.engine) as presence:
        boundary = WorkerScans(
            env.engine,
            presence,
            research_only=True,
            market_enabled=False,
            disclosures_enabled=False,
            profiles_enabled=False,
            fund_cash_sources_enabled=False,
            stock_profiles_enabled=True,
            stock_daily_enabled=False,
        )
        boundary.run_cycle(producers)
        presence.assert_owned()
    assert calls.count("stock_profiles") == 1
    assert "fund_profiles" not in calls and "market_collection" not in calls
    assert counts(env) == (1, 1) and record(env).outcome == "published"
    assert_display_only(baseline, fingerprint(env.engine), original_authority, env)
    with client(env) as http:
        payload = get(
            http, env, path="/api/v1/system/scans", params={"scope": "real"}, captured=capture
        )
    assert len(payload["items"]) == len(payload["coverage"]) == 15
    assert payload["worker_mode"] == "research_only" and payload["configuration_match"] == "matched"
    item = next(item for item in payload["items"] if item["key"] == "stock_profiles")
    assert item["state"] == "fresh" and item["outcome"] == "returned"
    assert all(
        item["state"] == "not_scheduled"
        for item in payload["items"]
        if item["execution_scope"] == "fixture"
    )
