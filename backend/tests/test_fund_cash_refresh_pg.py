"""Owned TEST PostgreSQL transactions; synthetic source and clocks, no network.

This does not prove a natural Worker run or current TCP/browser delivery.
Each case creates, migrates and removes its own marked random database.
"""

import os
from datetime import timedelta
from types import SimpleNamespace

import pytest
from accept_account_matrix import fingerprint
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.engine import RootTransaction
from sqlalchemy.orm import Session
from test_fund_cash_source_contract import changed_clock
from test_fund_cash_source_pg import source_env as source_env  # noqa: F401
from test_sse_fund_cash_collection import NOW, bundle

from laicai.market import fund_cash_refresh as refresh
from laicai.market import fund_cash_sources as storage
from laicai.market.fund_cash_refresh_contract import KEYS, decode_record
from laicai.market.fund_cash_refresh_read import router
from laicai.market.fund_cash_source_contract import assemble
from laicai.market.providers.sse_fund_cash_collection import (
    CollectionCleanupUnconfirmed,
    CollectionRejected,
)
from laicai.platform.database import create_database_engine
from laicai.platform.models import PlatformMetadata

FLAGS = ("LAICAI_FUND_CASH_REFRESH_PG", "LAICAI_E2E_DATABASE_ISOLATED")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(key) != "1" for key in FLAGS),
        reason="Explicit cash refresh and owned TEST isolation required",
    ),
]
PATH = "/api/v1/instruments/XSHG:510300/fund-cash-refresh"


@pytest.fixture
def env(source_env, monkeypatch):
    source_env.now = NOW
    source_env.calls = 0
    monkeypatch.setattr(refresh, "utc_now", lambda: source_env.now)
    return source_env


def record(env):
    with Session(env.engine) as session:
        return decode_record(
            dict(
                session.execute(
                    select(PlatformMetadata.key, PlatformMetadata.value).where(
                        PlatformMetadata.key.in_(KEYS)
                    )
                ).all()
            )
        )


def source(env):
    # Keep the physical advisory-lock owner, but no transaction/catalog lock,
    # while the separately controlled source is being consulted.
    with env.engine.connect() as connection:
        others = connection.execute(
            text(
                "SELECT state,xact_start FROM pg_stat_activity "
                "WHERE datname=current_database() AND pid<>pg_backend_pid()"
            )
        ).all()
        assert others and all(row == ("idle", None) for row in others)
    env.calls += 1
    value = changed_clock(bundle(), seconds=int((env.now - NOW).total_seconds()) + 1)
    env.now += timedelta(seconds=3)
    return value


def run(env, *, collect=None):
    return refresh.sweep(env.engine, now=env.now, collect=collect or (lambda: source(env)))


def get(env, *, enabled=True):
    app = FastAPI()
    app.state.engine = env.engine
    app.state.settings = SimpleNamespace(fund_cash_sources_enabled=enabled)
    app.include_router(router, prefix="/api/v1")
    before = fingerprint(env.engine)
    statements = []

    def guard(connection, _cursor, statement, _parameters, *_):
        sql = " ".join(statement.upper().split())
        assert sql.startswith(("SELECT ", "SHOW ")) or sql == "SET TRANSACTION READ ONLY"
        assert not any(part in sql for part in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY"))
        if (
            sql.startswith("SELECT ")
            and not sql.startswith("SELECT TO_REGCLASS(")
            and sql != "SELECT VALUE FROM PLATFORM_METADATA WHERE KEY = 'QUEUE_SCHEMA_VERSION'"
            and ("FUND_CASH_" in sql or "PLATFORM_METADATA" in sql)
        ):
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        statements.append(sql)

    event.listen(env.engine, "before_cursor_execute", guard)
    try:
        with TestClient(app) as http:
            response = http.get(PATH)
    finally:
        event.remove(env.engine, "before_cursor_execute", guard)
    assert response.status_code == 200, (response.json(), statements[-5:])
    assert response.headers["cache-control"] == "no-store"
    assert statements and fingerprint(env.engine) == before
    assert env.engine.url.database not in response.text
    return response.json()


def test_atomic_first_receipt_persisted_not_due_in_new_engine_and_select_only_status(env):
    before = fingerprint(env.engine)
    assert get(env)["state"] == "not_recorded"
    result = run(env)
    assert result["status"] == "published" and result["receipt_created"] is True
    after = fingerprint(env.engine)
    assert {key for key in before if before[key] != after[key]} == {
        "platform_metadata",
        "fund_cash_source_snapshots",
        "fund_cash_source_receipts",
    }
    saved = record(env)
    assert saved.success == env.now and saved.receipt_id == result["receipt_id"]
    env.engine.dispose()
    env.engine = create_database_engine(env.lease.settings)
    try:
        assert run(env) == {"status": "not_due"}
        assert fingerprint(env.engine) == after and env.calls == 1
        assert get(env)["state"] == "scheduled"
        assert get(env, enabled=False)["state"] == "disabled"
    finally:
        env.engine.dispose()


def test_same_facts_append_receipt_without_retiming_first_snapshot(env):
    # A prior finite publication, not a forced/rescheduled previous sweep.
    # Keep the same Beijing query range; crossing midnight changes coverage
    # metadata and is correctly a new semantic snapshot even with no new rows.
    env.now = NOW + timedelta(seconds=3)
    with Session(env.engine) as session, session.begin():
        first = storage.publish(session, assemble(bundle()))
    with Session(env.engine) as session:
        original = storage.load_source(session, storage.INSTRUMENT_ID, now=env.now)
        first_payload = original.snapshot.payload
        first_time = original.snapshot.recorded_at
    env.now += timedelta(minutes=20)
    result = run(env)
    assert result["status"] == "unchanged" and result["snapshot_created"] is False
    assert result["snapshot_id"] == first["snapshot_id"]
    assert result["receipt_id"] != first["receipt_id"]
    with Session(env.engine) as session:
        current = storage.load_source(session, storage.INSTRUMENT_ID, now=env.now)
        assert current.receipt.ordinal == 2
        assert current.snapshot.recorded_at == first_time
        assert current.snapshot.payload == first_payload
        assert current.batch.bundle.started_at == current.receipt.started_at
    assert get(env)["receipt_id"] == result["receipt_id"]


def test_confirmed_failure_backs_off_from_actual_finish_without_financial_changes(env):
    before = fingerprint(env.engine)

    def fail():
        env.now += timedelta(seconds=50)
        raise CollectionRejected("TIMEOUT")

    assert run(env, collect=fail) == {
        "status": "failed",
        "reason_code": "FUND_CASH_REFRESH_SOURCE_REJECTED",
    }
    saved = record(env)
    assert saved.finished == env.now
    assert saved.next_attempt == env.now + timedelta(minutes=15)
    assert {key for key in before if fingerprint(env.engine)[key] != before[key]} == {
        "platform_metadata",
    }
    assert get(env)["state"] == "retry_wait"


def test_unknown_child_exit_blocks_a_new_engine_even_months_later(env):
    error = CollectionCleanupUnconfirmed()

    def unknown():
        raise error

    with pytest.raises(CollectionCleanupUnconfirmed) as caught:
        run(env, collect=unknown)
    assert caught.value is error
    saved = record(env)
    assert saved.outcome == "in_progress" and saved.next_attempt is None
    before = fingerprint(env.engine)
    env.engine.dispose()
    env.engine = create_database_engine(env.lease.settings)
    try:
        env.now += timedelta(days=100)
        assert run(env) == {"status": "unconfirmed"}
        assert env.calls == 0 and fingerprint(env.engine) == before
        assert get(env)["state"] == "unconfirmed"
    finally:
        env.engine.dispose()


def test_success_commit_ack_loss_is_never_rewritten_as_failure(env, monkeypatch):
    commit, write = RootTransaction.commit, refresh._write
    state = {"success": False}

    def mark(session, value):
        write(session, value)
        if value.outcome in {"published", "unchanged"}:
            state["success"] = True

    def lost(transaction):
        commit(transaction)
        if state["success"]:
            state["success"] = False
            raise RuntimeError("SYNTHETIC_COMMIT_ACK_LOST")

    monkeypatch.setattr(refresh, "_write", mark)
    monkeypatch.setattr(RootTransaction, "commit", lost)
    with pytest.raises(RuntimeError, match="SYNTHETIC_COMMIT_ACK_LOST"):
        run(env)
    assert record(env).outcome == "published"
    assert run(env) == {"status": "not_due"} and env.calls == 1
    assert get(env)["state"] == "scheduled"
