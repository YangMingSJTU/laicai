"""Owned new-database checks using explicitly synthetic stock display rows.

No daily data, live collector, Worker or financial account. Preparation and
router-only HTTP reads use a declared synthetic clock after the source review.
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from accept_account_matrix import fingerprint
from fastapi import FastAPI
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from stock_daily_test_support import STARTED, collection
from test_task_source_capture_pg import _safe_pg

from laicai.market import stock_dailies as storage
from laicai.market.models import Instrument
from laicai.market.stock_daily_contract import admit
from laicai.market.stock_daily_models import StockDailyReceipt as Receipt
from laicai.market.stock_daily_models import StockDailySnapshot as Snapshot
from laicai.market.stock_daily_routes import router
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.http_safety import HttpSafetyMiddleware

FLAGS = ("LAICAI_STOCK_DAILY_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_ENV = "LAICAI_STOCK_DAILY_TEST_ADMIN_URL"
PATH = "/api/v1/instruments/XSHG:600519/stock-daily"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit stock daily and owned database isolation flags required",
    ),
]


def _settings():
    try:
        value = make_url(os.environ.get(ADMIN_ENV, ""))
        valid = (
            value.drivername == "postgresql+psycopg"
            and (value.host, value.port, value.username, value.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_stock_daily_admin")
            and not value.query
            and bool(value.password)
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("STOCK_DAILY_TEST_ADMIN_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(os.environ[ADMIN_ENV]), static_dir=None)


@pytest.fixture
def daily_env(monkeypatch):
    with _safe_pg(), isolated_process_database(_settings()) as lease:
        engine = create_database_engine(lease.settings)
        env = SimpleNamespace(engine=engine, now=STARTED + timedelta(seconds=3))
        monkeypatch.setattr(storage, "utc_now", lambda: env.now)
        try:
            with Session(engine) as session:
                assert (
                    session.scalar(text("SELECT version_num FROM alembic_version"))
                    == "0046_forward_simulation"
                )
                assert (
                    session.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
                    == 69
                )
                assert session.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
                descriptor = (
                    session.execute(
                        text(
                            "SELECT current_database() AS database, d.oid, current_user AS owner, "
                            "shobj_description(d.oid,'pg_database') AS marker "
                            "FROM pg_database d WHERE d.datname=current_database()"
                        )
                    )
                    .mappings()
                    .one()
                )
                artifact = (
                    Path(__file__).resolve().parents[2]
                    / "artifacts"
                    / (
                        "stock-daily-pg-resource-"
                        + lease.name.removeprefix("laicai_test_process_")
                        + ".json"
                    )
                )
                with artifact.open("x", encoding="utf-8") as target:
                    json.dump(dict(descriptor), target, sort_keys=True)
            yield env
        finally:
            engine.dispose()


def _write(env, raw, *, commit=True):
    batch = admit(
        raw, now=storage._time(raw.completed_at) if hasattr(raw, "completed_at") else env.now
    )
    with Session(env.engine) as session:
        try:
            result = storage.publish(session, batch)
            if commit:
                session.commit()
            else:
                session.rollback()
            return result
        finally:
            session.rollback()


def _raw(env, offset=0, *, close=None):
    raw = collection(started_at=STARTED + timedelta(seconds=offset))
    if close is not None:
        raw["rows"][-1]["close"] = close
    env.now = STARTED + timedelta(seconds=offset + 3)
    return raw


def _client(env):
    app = FastAPI()
    app.state.engine = env.engine
    app.add_middleware(HttpSafetyMiddleware)
    app.include_router(router, prefix="/api/v1")
    return TestClient(app)


def test_fresh_schema_publication_isolated_capability_and_immutable_pair(daily_env):
    env = daily_env
    with _client(env) as client:
        empty = client.get(PATH)
        assert empty.status_code == 200
        assert empty.json()["availability"] == "not_collected"
        assert empty.json()["snapshot"] is empty.json()["receipt"] is None
    with Session(env.engine) as session, session.begin():
        row = session.get(Instrument, storage.INSTRUMENT_ID)
        original = deepcopy(row.capabilities)
        row.capabilities = {
            **row.capabilities,
            "profile": {
                "status": "disabled",
                "reason_code": "OPERATOR_WITHDRAWN",
                "reason": "withdrawn",
            },
        }
        original["profile"] = row.capabilities["profile"]
    saved = _write(env, _raw(env))
    with Session(env.engine) as session:
        row = session.get(Instrument, storage.INSTRUMENT_ID)
        assert row.capabilities["daily_bars"]["reason_code"] == storage.AVAILABLE_CODE
        assert {key: value for key, value in row.capabilities.items() if key != "daily_bars"} == {
            key: value for key, value in original.items() if key != "daily_bars"
        }
        snapshot = session.get(Snapshot, saved["snapshot_id"])
        assert snapshot.first_receipt_id == saved["receipt_id"]
    before = fingerprint(env.engine)
    for table in ("stock_daily_snapshots", "stock_daily_receipts"):
        for statement in (
            f"UPDATE {table} SET payload=payload",
            f"DELETE FROM {table}",
            f"TRUNCATE {table}",
        ):
            with env.engine.connect() as connection:
                with pytest.raises(DBAPIError):
                    connection.execute(text(statement))
                connection.rollback()
    assert fingerprint(env.engine) == before


def test_exact_retry_content_reuse_revision_a_b_a_and_rollback(daily_env):
    env = daily_env
    raw_a = _raw(env)
    first = _write(env, raw_a)
    before = fingerprint(env.engine)
    env.now += timedelta(days=1)
    retry = _write(env, admit(raw_a, now=STARTED + timedelta(seconds=3)))
    assert retry == {**first, "snapshot_created": False, "receipt_created": False}
    assert fingerprint(env.engine) == before
    same = _write(env, _raw(env, 10))
    assert same["snapshot_id"] == first["snapshot_id"] and same["receipt_id"] != first["receipt_id"]
    revision = _write(env, _raw(env, 20, close="100.5000"))
    assert revision["snapshot_id"] != first["snapshot_id"]
    reverted = _write(env, _raw(env, 30))
    assert reverted["snapshot_id"] == first["snapshot_id"] and not reverted["snapshot_created"]
    before_rollback = fingerprint(env.engine)
    _write(env, _raw(env, 40, close="100.7500"), commit=False)
    assert fingerprint(env.engine) == before_rollback
    with Session(env.engine) as session:
        rows = list(session.scalars(select(Receipt).order_by(Receipt.ordinal)))
        assert [row.ordinal for row in rows] == [1, 2, 3, 4]
        assert session.get(Snapshot, first["snapshot_id"]).first_receipt_id == first["receipt_id"]
        # The new source receipt is older, not the reader's current clock.
        late = _raw(env, 25)
        env.now = STARTED + timedelta(seconds=45)
        with pytest.raises(storage.StockDailyStorageRejected, match="RECEIPT_ORDER_INVALID"):
            storage.publish(session, admit(late, now=env.now))
        session.rollback()


def test_concurrent_exact_publication_registers_only_one_receipt(daily_env):
    env = daily_env
    raw = _raw(env)
    batch = admit(raw, now=env.now)
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(_write, env, batch) for _ in range(3)]
        results = [future.result(timeout=15) for future in futures]
    assert len({result["receipt_id"] for result in results}) == 1
    assert sum(result["receipt_created"] for result in results) == 1
    with Session(env.engine) as session:
        assert len(list(session.scalars(select(Receipt)))) == 1
        assert len(list(session.scalars(select(Snapshot)))) == 1


def test_real_router_rr_read_only_fixed_anchors_and_no_persistent_changes(daily_env):
    env = daily_env
    first = _write(env, _raw(env))
    current = _write(env, _raw(env, 10, close="100.5000"))
    before = fingerprint(env.engine)
    operations = []

    def guard(connection, _cursor, statement, _params, *_args):
        normalized = " ".join(statement.upper().split())
        assert (
            normalized.startswith(("SELECT ", "SHOW ")) or normalized == "SET TRANSACTION READ ONLY"
        )
        assert "FOR UPDATE" not in normalized and "PG_ADVISORY" not in normalized
        if normalized.startswith("SELECT ") and "FROM STOCK_DAILY_" in normalized:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar() == "on"
        operations.append(normalized)

    event.listen(env.engine, "before_cursor_execute", guard)
    try:
        with _client(env) as client:
            latest = client.get(PATH)
            assert latest.status_code == 200 and latest.headers["cache-control"] == "no-store"
            assert latest.json()["receipt"]["id"] == current["receipt_id"]
            fixed = client.get(
                PATH,
                params={"snapshot_id": first["snapshot_id"], "receipt_id": first["receipt_id"]},
            )
            assert (
                fixed.status_code == 200
                and fixed.json()["snapshot"]["fact"]["rows"][-1]["close"] == "101"
            )
            mismatch = client.get(
                PATH,
                params={"snapshot_id": first["snapshot_id"], "receipt_id": current["receipt_id"]},
            )
            assert mismatch.status_code == 409
            for query in (
                "?snapshot_id=" + first["snapshot_id"],
                "?limit=1",
                "?receipt_id=x",
                "?x=y&x=z",
            ):
                assert client.get(PATH + query).status_code == 422
    finally:
        event.remove(env.engine, "before_cursor_execute", guard)
    assert operations and "SET TRANSACTION READ ONLY" in operations
    assert fingerprint(env.engine) == before


def test_bad_latest_never_falls_back_and_daily_withdrawal_does_not_change_profile(daily_env):
    env = daily_env
    first = _write(env, _raw(env))
    with Session(env.engine) as session, session.begin():
        original = session.get(Receipt, first["receipt_id"])
        session.add(
            Receipt(
                id="f" * 64,
                instrument_id=storage.INSTRUMENT_ID,
                snapshot_id=first["snapshot_id"],
                ordinal=2,
                started_at=original.started_at,
                completed_at=original.completed_at,
                recorded_at=original.recorded_at,
                payload={"private_source_text": "MUST_NOT_LEAK"},
            )
        )
    with _client(env) as client:
        response = client.get(PATH)
        assert response.status_code == 503
        assert "MUST_NOT_LEAK" not in response.text and "private_source_text" not in response.text
        # Explicit old dual context is independently valid, not an implicit fallback.
        assert (
            client.get(
                PATH,
                params={"snapshot_id": first["snapshot_id"], "receipt_id": first["receipt_id"]},
            ).status_code
            == 200
        )
        with Session(env.engine) as session, session.begin():
            row = session.get(Instrument, storage.INSTRUMENT_ID)
            profile = deepcopy(row.capabilities["profile"])
            row.capabilities = {
                **row.capabilities,
                "daily_bars": {
                    "status": "disabled",
                    "reason_code": "OPERATOR_WITHDRAWN",
                    "reason": "withdrawn",
                },
            }
        assert client.get(PATH).status_code == 403
        with Session(env.engine) as session:
            assert session.get(Instrument, storage.INSTRUMENT_ID).capabilities["profile"] == profile
