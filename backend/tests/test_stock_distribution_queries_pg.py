"""Opt-in owned empty TEST database checks, synthetic query evidence only.

The fixture's preparation clock is explicitly synthetic; historical SELECTs
still prove original admission instead of borrowing current admission time.
No daily/retained DB, source HTTP, Worker or financial account is opened.
"""

import os
import socket
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import httpx
import pytest
from accept_account_matrix import fingerprint
from alembic.migration import MigrationContext
from alembic.operations import Operations
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from stock_distribution_query_storage_support import query_batch
from test_task_source_capture_pg import _safe_pg

from laicai.market import stock_distribution_queries as storage
from laicai.market.models import Instrument
from laicai.market.stock_distribution_query_models import (
    StockDistributionQueryReceipt as Receipt,
)
from laicai.market.stock_distribution_query_models import (
    StockDistributionQuerySnapshot as Snapshot,
)
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION

FLAGS = ("LAICAI_STOCK_DISTRIBUTION_QUERY_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_STOCK_DISTRIBUTION_QUERY_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_stock_distribution_query_admin"
TABLES = {Snapshot.__tablename__, Receipt.__tablename__}
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit independent distribution query acceptance and isolation flags required",
    ),
]


def _admin_settings():
    try:
        value = make_url(os.environ.get(ADMIN_VARIABLE, ""))
        valid = (
            value.drivername == "postgresql+psycopg"
            and (value.host, value.port, value.username) == ("127.0.0.1", 15432, "laicai")
            and value.database == ADMIN_PLACEHOLDER
            and not value.query
            and all(os.environ.get(flag) == "1" for flag in FLAGS)
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("STOCK_DISTRIBUTION_QUERY_ADMIN_TARGET_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(os.environ[ADMIN_VARIABLE]), static_dir=None)


@pytest.fixture
def query_env(monkeypatch):
    with _safe_pg(), isolated_process_database(_admin_settings()) as lease:
        engine = create_database_engine(lease.settings)
        try:
            with Session(engine) as session:
                assert (
                    session.scalar(text("SELECT version_num FROM alembic_version"))
                    == (SCHEMA_REVISION)
                    == "0046_forward_simulation"
                )
                assert (
                    session.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
                    == 69
                )
                assert session.get(Instrument, storage.INSTRUMENT_ID).asset_type == "stock"
                assert session.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
            calls = []

            def no_network(*_a, **_k):
                calls.append("forbidden")
                raise AssertionError("QUERY_EXTERNAL_NETWORK_FORBIDDEN")

            monkeypatch.setattr(socket, "create_connection", no_network)
            monkeypatch.setattr(urllib.request, "urlopen", no_network)
            monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
            monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
            env = SimpleNamespace(
                engine=engine, now=query_batch().completed_at + timedelta(seconds=1)
            )
            monkeypatch.setattr(storage, "utc_now", lambda: env.now)
            yield env
            assert calls == []
        finally:
            engine.dispose()


def _write(env, batch, *, recorded_at=None):
    # Only this owned fixture's source/writer preparation clock is synthetic.
    env.now = recorded_at or batch.completed_at + timedelta(seconds=1)
    with Session(env.engine) as session, session.begin():
        return storage.publish(session, batch)


def _rows(env, model):
    with Session(env.engine) as session:
        return [
            {column.name: deepcopy(getattr(row, column.name)) for column in model.__table__.columns}
            for row in session.scalars(select(model).order_by(model.id))
        ]


@contextmanager
def _readonly(env):
    operations = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert (
            normalized.startswith(("SELECT ", "SHOW ")) or normalized == "SET TRANSACTION READ ONLY"
        )
        assert not any(word in normalized for word in ("FOR UPDATE", "PG_ADVISORY", "SKIP LOCKED"))
        if normalized.startswith("SELECT "):
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        operations.append(normalized)

    with env.engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            event.listen(connection, "before_cursor_execute", guard)
            try:
                with Session(connection, autoflush=False) as session:
                    yield session, operations
            finally:
                event.remove(connection, "before_cursor_execute", guard)


def _read(env, **anchors):
    before = fingerprint(env.engine)
    with _readonly(env) as (session, operations):
        # The read uses the REAL system clock, not synthetic fixture preparation.
        result = storage.load_query(
            session, storage.INSTRUMENT_ID, now=datetime.now(UTC), **anchors
        )
    assert operations
    assert fingerprint(env.engine) == before
    return result


@_safe_pg()
def test_empty_normal_migration_caller_rollback_and_no_catalog_or_financial_mutation(query_env):
    env, batch = query_env, query_batch()
    before = fingerprint(env.engine)
    assert _read(env) is None
    with pytest.raises(RuntimeError, match="CALLER_ROLLBACK"):
        with Session(env.engine) as session, session.begin():
            storage.publish(session, batch)
            raise RuntimeError("CALLER_ROLLBACK")
    assert fingerprint(env.engine) == before
    result = _write(env, batch)
    assert result == {
        "snapshot_id": batch.semantic_digest,
        "receipt_id": batch.receipt_digest,
        "snapshot_created": True,
        "receipt_created": True,
    }
    after = fingerprint(env.engine)
    assert set(before) == set(after)
    assert all(after[key] == value for key, value in before.items() if key not in TABLES)
    assert _read(env)["batch"] == batch


@_safe_pg()
def test_exact_retry_beyond_ttl_new_collection_and_a_b_a_preserve_first_times(query_env):
    env, a = query_env, query_batch()
    first = _write(env, a)
    original = _rows(env, Snapshot)
    second_batch = query_batch(seconds=60)
    second = _write(env, second_batch)
    assert second["snapshot_id"] == first["snapshot_id"] and second["snapshot_created"] is False
    b = _write(env, query_batch(seconds=120, changed=True))
    third = _write(env, query_batch(seconds=180))
    assert b["snapshot_id"] != first["snapshot_id"] and third["snapshot_id"] == first["snapshot_id"]
    assert (
        next(row for row in _rows(env, Snapshot) if row["id"] == first["snapshot_id"])
        == original[0]
    )
    before = fingerprint(env.engine)
    assert _write(env, a, recorded_at=a.completed_at + timedelta(days=1)) == {
        **first,
        "snapshot_created": False,
        "receipt_created": False,
    }
    assert fingerprint(env.engine) == before
    assert sorted(row["ordinal"] for row in _rows(env, Receipt)) == [1, 2, 3, 4]
    latest = _read(env)
    assert latest["receipt"]["id"] == third["receipt_id"] and latest["original_batch"] == a
    old = _read(env, snapshot_id=first["snapshot_id"], receipt_id=first["receipt_id"])
    assert old["receipt"]["ordinal"] == 1 and old["batch"] == a


@_safe_pg()
def test_new_stale_or_overlapping_or_backdated_collection_rejected_without_writes(query_env):
    env, a = query_env, query_batch()
    _write(env, a)
    before = fingerprint(env.engine)
    for batch, at, reason in (
        (
            query_batch(seconds=60),
            a.completed_at + timedelta(seconds=60, microseconds=-1),
            "PAYLOAD_INVALID",
        ),
        (query_batch(seconds=60), a.completed_at + timedelta(seconds=181), "PAYLOAD_INVALID"),
        (
            query_batch(seconds=1, changed=True),
            a.completed_at + timedelta(seconds=2),
            "RECEIPT_ORDER_INVALID",
        ),
    ):
        with pytest.raises(storage.StockDistributionQueryStorageRejected, match=reason):
            _write(env, batch, recorded_at=at)
        assert fingerprint(env.engine) == before


@_safe_pg()
def test_bad_latest_rejects_head_and_retry_but_explicit_valid_history_survives(query_env):
    env, a = query_env, query_batch()
    first = _write(env, a)
    later = query_batch(seconds=60)
    with Session(env.engine) as session, session.begin():
        session.add(
            Receipt(
                id="a" * 64,
                instrument_id=storage.INSTRUMENT_ID,
                snapshot_id=first["snapshot_id"],
                ordinal=2,
                started_at=later.started_at,
                completed_at=later.completed_at,
                recorded_at=later.completed_at + timedelta(seconds=1),
                payload=later.model_dump(mode="json"),
            )
        )
    before = fingerprint(env.engine)
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="RECEIPT_MISMATCH"):
        _read(env)
    with pytest.raises(storage.StockDistributionQueryStorageRejected, match="RECEIPT_MISMATCH"):
        _write(env, a, recorded_at=later.completed_at + timedelta(seconds=2))
    assert (
        _read(env, snapshot_id=first["snapshot_id"], receipt_id=first["receipt_id"])["batch"] == a
    )
    assert fingerprint(env.engine) == before


@_safe_pg()
def test_concurrent_publish_serializes_on_instrument_and_allocates_next_ordinal(query_env):
    env, a, started = query_env, query_batch(), Event()

    def later():
        started.set()
        return _write(env, query_batch(seconds=60))

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(env.engine) as first, first.begin():
            storage.publish(first, a)
            future = pool.submit(later)
            assert started.wait(1)
            deadline, blocked = monotonic() + 2, 0
            while not blocked and monotonic() < deadline:
                with env.engine.connect() as observer:
                    blocked = observer.scalar(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE datname=current_database() "
                            "AND pid<>pg_backend_pid() AND wait_event_type='Lock'"
                        )
                    )
                if not blocked:
                    sleep(0.01)
            assert blocked == 1
        result = future.result(timeout=5)
    assert result["receipt_created"] is True and result["snapshot_created"] is False
    assert sorted(row["ordinal"] for row in _rows(env, Receipt)) == [1, 2]


@_safe_pg()
def test_read_does_not_autoflush_pending_identity_and_withdrawal_preserves_history(query_env):
    env, a = query_env, query_batch()
    _write(env, a)
    before = fingerprint(env.engine)
    with _readonly(env) as (session, _operations):
        identity = session.get(Instrument, storage.INSTRUMENT_ID)
        identity.name = "Pending display label must not flush"
        assert (
            storage.load_query(session, storage.INSTRUMENT_ID, now=datetime.now(UTC))["batch"] == a
        )
        assert identity in session.dirty
    assert fingerprint(env.engine) == before
    with Session(env.engine) as session, session.begin():
        row = session.get(Instrument, storage.INSTRUMENT_ID)
        row.capabilities = {
            **row.capabilities,
            "profile": {
                "status": "disabled",
                "reason_code": "TEST_WITHDRAWN",
                "reason": "Withdrawn",
            },
        }
    before = fingerprint(env.engine)
    for action in (lambda: _read(env), lambda: _write(env, query_batch(seconds=60))):
        with pytest.raises(storage.StockDistributionQueryStorageRejected, match="QUERY_DISABLED"):
            action()
    assert fingerprint(env.engine) == before


def _migration():
    path = (
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0034_stock_distribution_queries.py"
    )
    spec = spec_from_file_location("distribution_query_migration", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@_safe_pg()
def test_empty_ddl_roundtrip_never_changes_existing_instrument_or_other_history(query_env):
    env, module = query_env, _migration()
    before = fingerprint(env.engine)
    with Session(env.engine) as session, session.begin():
        with Operations.context(MigrationContext.configure(session.connection())):
            module.downgrade()
            assert session.get(Instrument, storage.INSTRUMENT_ID) is not None
            module.upgrade()
    assert fingerprint(env.engine) == before


@_safe_pg()
def test_immutable_update_delete_truncate_and_nonempty_downgrade_refuse(query_env):
    env, module = query_env, _migration()
    _write(env, query_batch())
    before = fingerprint(env.engine)
    with Session(env.engine) as session, session.begin():
        for table in sorted(TABLES):
            for statement in (
                f"UPDATE {table} SET payload=payload",
                f"DELETE FROM {table}",
                f"TRUNCATE {table} CASCADE",
            ):
                with pytest.raises(DBAPIError) as caught, session.begin_nested():
                    session.execute(text(statement))
                assert getattr(caught.value.orig, "sqlstate", None) == "P0001"
                assert (
                    caught.value.orig.diag.message_primary
                    == "stock distribution query history is immutable"
                )
        with pytest.raises(DBAPIError) as caught, session.begin_nested():
            with Operations.context(MigrationContext.configure(session.connection())):
                module.downgrade()
        assert (
            caught.value.orig.diag.message_primary
            == "cannot discard immutable stock distribution query history"
        )
    assert fingerprint(env.engine) == before
