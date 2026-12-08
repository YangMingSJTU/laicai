"""Owned empty-database engineering checks with explicitly synthetic clocks.

No source socket, background Worker or daily/retained database is used here.
The independently opted-in daily_env lease creates/migrates/drops one random
marked TEST database per case; all collected prices below are synthetic.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from threading import Event
from types import SimpleNamespace

import pytest
from accept_account_matrix import fingerprint
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text
from sqlalchemy.engine import RootTransaction
from sqlalchemy.orm import Session
from stock_daily_test_support import collection
from test_stock_daily_pg import FLAGS
from test_stock_daily_pg import daily_env as daily_env

from laicai.market import stock_dailies as storage
from laicai.market import stock_daily_refresh as refresh
from laicai.market.models import Instrument
from laicai.market.providers.stock_daily_transport import StockDailyTransportError
from laicai.market.stock_daily_models import StockDailyReceipt, StockDailySnapshot
from laicai.market.stock_daily_refresh_contract import KEYS, decode_record, next_check_at
from laicai.market.stock_daily_routes import router
from laicai.platform.models import PlatformMetadata

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit stock daily acceptance and owned TEST isolation flags required",
    ),
]
BASE = datetime(2026, 10, 21, 9, 32, tzinfo=UTC)
PATH = "/api/v1/instruments/XSHG:600519/stock-daily-refresh"
DAILY_PATH = "/api/v1/instruments/XSHG:600519/stock-daily"
PRIVATE = "PRIVATE_STOCK_DAILY_REFRESH_ERROR"


@pytest.fixture
def env(daily_env, monkeypatch):
    daily_env.now = BASE
    daily_env.calls = []
    monkeypatch.setattr(refresh, "utc_now", lambda: daily_env.now)
    return daily_env


def source(env):
    env.calls.append(env.now)
    # The collection-owning physical connection must be idle, without an open
    # transaction or instrument row lock, throughout source IO.
    with env.engine.connect() as connection:
        others = connection.execute(
            text(
                "SELECT state,xact_start FROM pg_stat_activity "
                "WHERE datname=current_database() AND pid<>pg_backend_pid()"
            )
        ).all()
        assert others and all(row == ("idle", None) for row in others)
    raw = collection(started_at=env.now + timedelta(microseconds=1))
    env.now += timedelta(seconds=3)
    return raw


def run(env, *, at=None, collect=None):
    if at is not None:
        env.now = at
    return refresh.sweep(env.engine, now=env.now, collect=collect or (lambda: source(env)))


def record(env):
    with Session(env.engine) as session:
        values = dict(
            session.execute(
                select(PlatformMetadata.key, PlatformMetadata.value).where(
                    PlatformMetadata.key.in_(KEYS)
                )
            ).all()
        )
    assert set(values) in (set(), set(KEYS))
    assert all(len(value) <= 128 for value in values.values())
    return decode_record(values)


def counts(env):
    with Session(env.engine) as session:
        return tuple(
            session.scalar(select(func.count()).select_from(model))
            for model in (StockDailySnapshot, StockDailyReceipt)
        )


@contextmanager
def client(env, *, enabled=True):
    app = FastAPI()
    app.state.engine = env.engine
    app.state.settings = SimpleNamespace(stock_daily_display_enabled=enabled)
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as http:
        yield http


def get(env, *, enabled=True, status=200, path=PATH):
    before = fingerprint(env.engine)
    statements = []

    def guard(connection, _cursor, statement, _parameters, *_):
        sql = " ".join(statement.upper().split())
        assert sql.startswith(("SELECT ", "SHOW ")) or sql == "SET TRANSACTION READ ONLY"
        assert all(term not in sql for term in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY"))
        health_query = sql.startswith("SELECT TO_REGCLASS(")
        if (
            not health_query
            and sql.startswith("SELECT ")
            and ("STOCK_DAILY_" in sql or "INSTRUMENTS" in sql or "CURRENT_DATABASE()" in sql)
        ):
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        statements.append(sql)

    event.listen(env.engine, "before_cursor_execute", guard)
    try:
        with client(env, enabled=enabled) as http:
            response = http.get(path)
    finally:
        event.remove(env.engine, "before_cursor_execute", guard)
    assert response.status_code == status, (response.json(), statements[-5:])
    assert response.headers["cache-control"] == "no-store"
    assert PRIVATE not in response.text and env.engine.url.database not in response.text
    assert fingerprint(env.engine) == before
    if status == 200:
        assert "SET TRANSACTION READ ONLY" in statements
        assert any("CURRENT_DATABASE()" in sql for sql in statements)
    return response.json()


def test_first_publish_and_status_change_only_four_display_tables(env):
    assert get(env)["state"] == "not_recorded"
    assert get(env, enabled=False)["state"] == "disabled"
    before = fingerprint(env.engine)
    with Session(env.engine) as session:
        original = {
            item.id: (item.verification_status, deepcopy(item.capabilities))
            for item in session.scalars(select(Instrument))
        }
    result = run(env)
    assert result["status"] == "published" and result["receipt_created"] is True
    current = record(env)
    assert current.outcome == "published" and current.failures == 0
    assert current.next_attempt == next_check_at(current.finished)
    body = get(env)
    assert body["state"] == "scheduled" and body["receipt_id"] == result["receipt_id"]
    assert body["last_success_at"] == storage._stamp(current.success)
    after = fingerprint(env.engine)
    assert set(after) == set(before)
    allowed = {"platform_metadata", "instruments", "stock_daily_snapshots", "stock_daily_receipts"}
    assert {key for key in before if after[key] != before[key]} == allowed
    with Session(env.engine) as session:
        for item in session.scalars(select(Instrument)):
            verified, capabilities = original[item.id]
            if item.id == storage.INSTRUMENT_ID:
                assert item.verification_status == "verified"
                assert item.capabilities["daily_bars"]["reason_code"] == storage.AVAILABLE_CODE
                assert {k: v for k, v in item.capabilities.items() if k != "daily_bars"} == {
                    k: v for k, v in capabilities.items() if k != "daily_bars"
                }
            else:
                assert (item.verification_status, item.capabilities) == (verified, capabilities)


def test_not_due_is_zero_write_and_unchanged_preserves_first_fact_times(env):
    first = run(env)
    current = record(env)
    before = fingerprint(env.engine)
    assert run(env, collect=lambda: pytest.fail("not due source")) == {"status": "not_due"}
    assert fingerprint(env.engine) == before
    old = get(env, path=DAILY_PATH)
    second = run(env, at=current.next_attempt)
    assert second["status"] == "unchanged" and second["snapshot_created"] is False
    assert second["snapshot_id"] == first["snapshot_id"]
    assert second["receipt_id"] != first["receipt_id"] and counts(env) == (1, 2)
    new = get(env, path=DAILY_PATH)
    assert old["snapshot"] == new["snapshot"]
    assert new["receipt"]["ordinal"] == 2
    assert get(env)["receipt_id"] == second["receipt_id"]
    assert get(env, enabled=False)["state"] == "disabled"
    assert get(env, path=DAILY_PATH) == new


def test_failure_retry_keeps_immutable_quote_and_previous_success(env):
    run(env)
    previous = record(env)
    old = get(env, path=DAILY_PATH)

    def failed():
        env.now += timedelta(seconds=2)
        raise RuntimeError(PRIVATE)

    result = run(env, at=previous.next_attempt, collect=failed)
    assert result == {"status": "failed", "reason_code": "STOCK_DAILY_REFRESH_FAILED"}
    failed_record = record(env)
    assert failed_record.success == previous.success and failed_record.failures == 1
    assert failed_record.next_attempt == failed_record.attempt + timedelta(minutes=15)
    assert get(env)["state"] == "retry_wait"
    assert get(env, path=DAILY_PATH) == old and counts(env) == (1, 1)
    assert run(env, at=failed_record.next_attempt)["status"] == "unchanged"
    assert record(env).failures == 0 and counts(env) == (1, 2)


def test_unknown_source_exit_preserves_pending_until_restart_and_due(env):
    def uncertain():
        # Only an injected closed transport outcome; no child is started here.
        raise StockDailyTransportError("STOCK_DAILY_CLEANUP_UNCONFIRMED")

    with pytest.raises(StockDailyTransportError, match="STOCK_DAILY_CLEANUP_UNCONFIRMED"):
        run(env, collect=uncertain)
    pending = record(env)
    assert pending.outcome == "in_progress" and pending.finished is None
    assert counts(env) == (0, 0) and get(env)["state"] == "in_progress"
    # A fresh physical pool does not repair or erase a previously pending result.
    env.engine.dispose()
    assert record(env) == pending
    env.now = pending.attempt + timedelta(seconds=91)
    assert get(env)["state"] == "unconfirmed"
    env.now = pending.next_attempt
    assert get(env)["state"] == "overdue"
    assert run(env)["status"] == "published" and record(env).failures == 0


def test_one_physical_lease_shared_with_another_due_caller(env):
    entered, release = Event(), Event()

    def collecting():
        entered.set()
        assert release.wait(15), "owned collector release timed out"
        return source(env)

    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(run, env, collect=collecting)
        try:
            assert entered.wait(10)
            assert run(env, collect=lambda: pytest.fail("second source")) == {"status": "busy"}
            assert get(env)["state"] == "in_progress"
        finally:
            release.set()
        assert task.result(timeout=20)["status"] == "published"
    assert len(env.calls) == 1 and counts(env) == (1, 1)


def test_publication_rollback_records_failure_but_no_quote_or_capability(env, monkeypatch):
    original = storage.publish

    def fail_after_write(session, value):
        original(session, value)
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(storage, "publish", fail_after_write)
    assert run(env) == {"status": "failed", "reason_code": "STOCK_DAILY_REFRESH_FAILED"}
    assert counts(env) == (0, 0) and record(env).outcome == "failed"
    assert get(env, path=DAILY_PATH)["availability"] == "not_collected"
    assert get(env)["state"] == "retry_wait"


def test_withdrawn_during_source_never_reopens_daily_permission(env):
    def collecting():
        with Session(env.engine) as session, session.begin():
            row = session.get(Instrument, storage.INSTRUMENT_ID)
            row.capabilities = {
                **row.capabilities,
                "daily_bars": {
                    "status": "disabled",
                    "reason_code": "OPERATOR_WITHDRAWN",
                    "reason": PRIVATE,
                },
            }
        return source(env)

    assert run(env, collect=collecting) == {
        "status": "failed",
        "reason_code": "STOCK_DAILY_REFRESH_ACCESS_WITHDRAWN",
    }
    assert counts(env) == (0, 0)
    get(env, status=403)
    get(env, status=403, path=DAILY_PATH)
    with pytest.raises(storage.StockDailyStorageRejected, match="STOCK_DAILY_DISABLED"):
        run(env, at=record(env).next_attempt, collect=lambda: pytest.fail("withdrawn source"))


def test_malformed_partial_metadata_never_repairs_or_collects(env):
    with Session(env.engine) as session, session.begin():
        session.add(PlatformMetadata(key=KEYS[0], value=PRIVATE))
    before = fingerprint(env.engine)
    with pytest.raises(ValueError):
        run(env, collect=lambda: pytest.fail("malformed source"))
    assert fingerprint(env.engine) == before
    get(env, status=503)


def test_commit_ack_unknown_does_not_overwrite_committed_success_as_failure(env, monkeypatch):
    published = SimpleNamespace(value=False, raised=False)
    publish, commit = storage.publish, RootTransaction.commit

    def mark_publication(session, value):
        result = publish(session, value)
        published.value = True
        return result

    def unknown_ack(transaction):
        result = commit(transaction)
        if published.value and not published.raised:
            published.raised = True
            raise RuntimeError(PRIVATE)
        return result

    monkeypatch.setattr(storage, "publish", mark_publication)
    monkeypatch.setattr(RootTransaction, "commit", unknown_ack)
    with pytest.raises(RuntimeError, match=PRIVATE):
        run(env)
    assert published.raised
    assert counts(env) == (1, 1)
    assert record(env).outcome == "published" and record(env).failures == 0
    assert get(env)["state"] == "scheduled"


def test_completion_cannot_precede_published_receipt_after_partial_clock_regression(
    env, monkeypatch
):
    publish = storage.publish

    def delayed_registration_then_clock_step(session, value):
        # Synthetic wall-clock fault: the final sample is after source finish,
        # but before the publisher's actual receipt registration. Checking only
        # source finish must not permit a permanently incoherent success record.
        env.now += timedelta(seconds=2)
        result = publish(session, value)
        env.now -= timedelta(seconds=1)
        return result

    monkeypatch.setattr(storage, "publish", delayed_registration_then_clock_step)
    result = run(env)
    assert result == {"status": "failed", "reason_code": "STOCK_DAILY_REFRESH_FAILED"}
    assert counts(env) == (0, 0)
    current = record(env)
    assert current.finished == env.now and current.success is None
    assert get(env)["state"] == "retry_wait"
    assert get(env, path=DAILY_PATH)["availability"] == "not_collected"
