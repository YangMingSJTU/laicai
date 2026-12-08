"""Opt-in finite stock storage checks in new ownership-marked empty TEST DBs.

Uses projected public fixtures, not live-source coverage. No retained database,
Worker, listening API, external provider or financial account is opened here.
"""

import os
import socket
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import current_api_monitor_process as artifact_files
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
from test_stock_profile_contract import NOW, parse
from test_stock_profile_read_contract import later_batch
from test_task_source_capture_pg import _safe_pg

from laicai.market import stock_profiles as storage
from laicai.market.models import Instrument
from laicai.market.stock_profile_facts import admit, receipt_id, semantic_digest
from laicai.market.stock_profile_models import StockProfileReceipt, StockProfileSnapshot
from laicai.market.stock_profile_read_contract import EVIDENCE_PATHS
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION

FLAGS = ("LAICAI_STOCK_PROFILE_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_STOCK_PROFILE_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_stock_profile_admin"
INSTRUMENT_ID = "XSHG:600519"
TABLES = {"stock_profile_snapshots", "stock_profile_receipts"}
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit stock profile acceptance and isolation flags required",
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
        pytest.fail("STOCK_PROFILE_ADMIN_TARGET_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(os.environ[ADMIN_VARIABLE]), static_dir=None)


@pytest.fixture
def stock_env(monkeypatch):
    with _safe_pg(), isolated_process_database(_admin_settings()) as lease:
        engine = create_database_engine(lease.settings)
        try:
            with Session(engine) as session:
                descriptor = dict(
                    session.execute(
                        text(
                            "SELECT current_database() AS database,d.oid,current_user AS owner,"
                            "shobj_description(d.oid,'pg_database') AS marker "
                            "FROM pg_database d WHERE d.datname=current_database()"
                        )
                    )
                    .mappings()
                    .one()
                )
                leaf = "stock-profile-pg-resource-" + lease.name.split("_")[-1] + ".json"
                artifact_files.write_new(
                    Path(__file__).resolve().parents[2] / "artifacts" / leaf,
                    descriptor,
                    cap=4096,
                )
                assert (
                    session.scalar(text("SELECT version_num FROM alembic_version"))
                    == (SCHEMA_REVISION)
                    == "0046_forward_simulation"
                )
                assert session.get(Instrument, INSTRUMENT_ID).asset_type == "stock"
                assert session.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
            calls = []

            def no_network(*_args, **_kwargs):
                calls.append("forbidden")
                raise AssertionError("STOCK_PROFILE_EXTERNAL_NETWORK_FORBIDDEN")

            monkeypatch.setattr(socket, "create_connection", no_network)
            monkeypatch.setattr(urllib.request, "urlopen", no_network)
            monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
            monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
            monkeypatch.setattr(storage, "utc_now", lambda: NOW + timedelta(hours=2))
            yield SimpleNamespace(engine=engine)
            assert calls == []
        finally:
            engine.dispose()


def _write(env, batch):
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
        assert normalized.startswith(("SELECT ", "SHOW ")) or normalized == (
            "SET TRANSACTION READ ONLY"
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


def _read(env):
    before = fingerprint(env.engine)
    with _readonly(env) as (session, statements):
        result = storage.load_profile(session, INSTRUMENT_ID)
    assert statements and any("CURRENT_DATABASE()" in statement for statement in statements)
    assert fingerprint(env.engine) == before
    return result


def _assert_only_profile_changes(before, after):
    assert set(before) == set(after)
    assert all(
        after[key] == value for key, value in before.items() if key not in TABLES | {"instruments"}
    )


@_safe_pg()
def test_empty_normal_migration_publish_rollback_and_only_profile_authority(stock_env):
    env, batch = stock_env, parse()
    empty = _read(env)
    assert empty["data_mode"] == "unavailable" and empty["profile"] is None
    baseline = fingerprint(env.engine)
    with Session(env.engine) as session:
        old = deepcopy(session.get(Instrument, INSTRUMENT_ID).capabilities)
    with pytest.raises(RuntimeError, match="CALLER_ROLLBACK"):
        with Session(env.engine) as session, session.begin():
            storage.publish(session, batch)
            raise RuntimeError("CALLER_ROLLBACK")
    assert fingerprint(env.engine) == baseline
    result = _write(env, batch)
    assert result == {
        "snapshot_id": semantic_digest(batch),
        "receipt_id": receipt_id(batch),
        "snapshot_created": True,
        "receipt_created": True,
    }
    current = _read(env)
    assert current["profile"]["snapshot_id"] == result["snapshot_id"]
    with Session(env.engine) as session:
        identity = session.get(Instrument, INSTRUMENT_ID)
        assert identity.verification_status == "unverified"
        assert identity.capabilities["profile"]["status"] == "available"
        assert {key: value for key, value in identity.capabilities.items() if key != "profile"} == {
            key: value for key, value in old.items() if key != "profile"
        }
    _assert_only_profile_changes(baseline, fingerprint(env.engine))


@_safe_pg()
def test_same_facts_new_hash_receipts_keep_original_time_and_exact_replay_is_idle(stock_env):
    env, original = stock_env, parse()
    first = _write(env, original)
    initial = _rows(env, StockProfileSnapshot)
    later = later_batch(original)
    second = _write(env, later)
    assert second["snapshot_id"] == first["snapshot_id"]
    assert second["snapshot_created"] is False and second["receipt_created"] is True
    assert _rows(env, StockProfileSnapshot) == initial
    before = fingerprint(env.engine)
    repeated = _write(env, original)
    assert repeated == {**first, "snapshot_created": False, "receipt_created": False}
    assert fingerprint(env.engine) == before
    current = _read(env)
    assert current["profile"]["received_at"] == original.model_dump(mode="json")["received_at"]
    assert current["latest_receipt"]["receipt_id"] == receipt_id(later)
    assert len(_rows(env, StockProfileReceipt)) == 2


@_safe_pg()
def test_a_b_a_points_to_original_a_with_new_receipt_and_no_backwards_replay(stock_env):
    env, original = stock_env, parse()
    a = _write(env, original)
    b_batch = later_batch(original, changed=True)
    b = _write(env, b_batch)
    assert b["snapshot_id"] != a["snapshot_id"]
    assert _read(env)["profile"]["snapshot_id"] == b["snapshot_id"]
    third_batch = later_batch(original, minutes=2)
    third = _write(env, third_batch)
    assert third["snapshot_id"] == a["snapshot_id"] and third["snapshot_created"] is False
    assert _read(env)["profile"]["received_at"] == original.model_dump(mode="json")["received_at"]
    before = fingerprint(env.engine)
    assert _write(env, b_batch)["receipt_created"] is False
    assert fingerprint(env.engine) == before
    assert _read(env)["latest_receipt"]["receipt_id"] == third["receipt_id"]
    assert len(_rows(env, StockProfileSnapshot)) == 2
    assert sorted(row["ordinal"] for row in _rows(env, StockProfileReceipt)) == [1, 2, 3]


@_safe_pg()
def test_older_new_receipt_and_same_time_different_evidence_cannot_replace_current(stock_env):
    env, original = stock_env, parse()
    _write(env, later_batch(original, minutes=2))
    before = fingerprint(env.engine)
    for batch in (original, later_batch(original, minutes=2, changed=True)):
        with pytest.raises(storage.StockProfileStorageRejected, match="RECEIPT_ORDER_INVALID"):
            _write(env, batch)
        assert fingerprint(env.engine) == before


@_safe_pg()
def test_new_outer_time_cannot_repackage_any_old_or_backdated_source_receipt(stock_env):
    env, original = stock_env, parse()
    first = _write(env, original)
    before = fingerprint(env.engine)
    for stale_source in ("all", *range(7)):
        for delta in (timedelta(0), -timedelta(microseconds=1)):
            value = later_batch(original, changed_hash=False).model_dump(mode="json")
            paths = EVIDENCE_PATHS if stale_source == "all" else [EVIDENCE_PATHS[stale_source]]
            for section, name in paths:
                value[section][name]["received_at"] = (
                    getattr(getattr(original, section), name).received_at + delta
                )
            candidate = admit(value, now=NOW + timedelta(hours=1))
            with pytest.raises(storage.StockProfileStorageRejected, match="RECEIPT_ORDER_INVALID"):
                _write(env, candidate)
            assert fingerprint(env.engine) == before
    # A genuinely repeated complete receipt remains an idle exact retry.
    assert _write(env, original) == {**first, "snapshot_created": False, "receipt_created": False}
    assert fingerprint(env.engine) == before


@_safe_pg()
def test_withdrawal_identity_and_read_no_autoflush_never_change_data(stock_env):
    env, original = stock_env, parse()
    _write(env, original)
    with Session(env.engine) as session, session.begin():
        identity = session.get(Instrument, INSTRUMENT_ID)
        identity.capabilities = {
            **identity.capabilities,
            "profile": {
                "status": "disabled",
                "reason_code": "TEST_WITHDRAWN",
                "reason": "Withdrawn",
            },
        }
    before = fingerprint(env.engine)
    with pytest.raises(storage.StockProfileStorageRejected, match="STOCK_PROFILE_DISABLED"):
        _write(env, later_batch(original))
    with pytest.raises(storage.StockProfileStorageRejected, match="STOCK_PROFILE_DISABLED"):
        _read(env)
    assert fingerprint(env.engine) == before
    with Session(env.engine) as session, session.begin():
        identity = session.get(Instrument, INSTRUMENT_ID)
        identity.capabilities = {
            **identity.capabilities,
            "profile": {**storage.REAL_QUALITY, "status": "available"},
        }
    before = fingerprint(env.engine)
    with _readonly(env) as (session, _statements):
        identity = session.get(Instrument, INSTRUMENT_ID)
        identity.name = "Pending name must not flush"
        assert storage.load_profile(session, INSTRUMENT_ID)["data_mode"] == "real"
        assert identity in session.dirty
    assert fingerprint(env.engine) == before


@_safe_pg()
def test_concurrent_publish_waits_for_identity_and_allocates_after_commit(stock_env):
    env, original = stock_env, parse()
    started = Event()

    def later():
        started.set()
        return _write(env, later_batch(original))

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(env.engine) as first, first.begin():
            storage.publish(first, original)
            future = pool.submit(later)
            assert started.wait(1)
            # Verify actual lock contention, not a timing-only future.done check.
            deadline, blocked = monotonic() + 2, 0
            while blocked != 1 and monotonic() < deadline:
                with env.engine.connect() as observer:
                    blocked = observer.scalar(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE datname=current_database() "
                            "AND pid<>pg_backend_pid() AND wait_event_type='Lock'"
                        )
                    )
                if blocked != 1:
                    sleep(0.01)
            assert blocked == 1
        result = future.result(timeout=5)
    assert result["snapshot_created"] is False
    assert sorted(row["ordinal"] for row in _rows(env, StockProfileReceipt)) == [1, 2]
    assert _read(env)["latest_receipt"]["receipt_id"] == result["receipt_id"]


@_safe_pg()
def test_malformed_latest_receipt_never_falls_back_to_old_good_or_accepts_replay(stock_env):
    env, original = stock_env, parse()
    first = _write(env, original)
    bad = later_batch(original)
    with Session(env.engine) as session, session.begin():
        session.add(
            StockProfileReceipt(
                id="a" * 64,
                instrument_id=INSTRUMENT_ID,
                snapshot_id=first["snapshot_id"],
                ordinal=2,
                received_at=bad.received_at,
                payload=bad.model_dump(mode="json"),
            )
        )
    before = fingerprint(env.engine)
    with pytest.raises(storage.StockProfileStorageRejected, match="STOCK_PROFILE_RECEIPT_MISMATCH"):
        _read(env)
    with pytest.raises(storage.StockProfileStorageRejected, match="STOCK_PROFILE_RECEIPT_MISMATCH"):
        _write(env, original)
    assert fingerprint(env.engine) == before


@_safe_pg()
def test_correct_hash_latest_with_backdated_source_blocks_reads_replay_and_new_publish(stock_env):
    env, original = stock_env, parse()
    first = _write(env, original)
    payload = later_batch(original).model_dump(mode="json")
    payload["quote"]["evidence"]["received_at"] = original.quote.evidence.received_at - timedelta(
        microseconds=1
    )
    bad = admit(payload, now=NOW + timedelta(hours=1))
    assert semantic_digest(bad) == first["snapshot_id"]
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
    before = fingerprint(env.engine)
    with pytest.raises(storage.StockProfileStorageRejected, match="STOCK_PROFILE_RECEIPT_MISMATCH"):
        _read(env)
    for candidate in (original, later_batch(original, minutes=2)):
        with pytest.raises(
            storage.StockProfileStorageRejected, match="STOCK_PROFILE_RECEIPT_MISMATCH"
        ):
            _write(env, candidate)
        assert fingerprint(env.engine) == before


@_safe_pg()
def test_committed_publication_survives_caller_result_loss_and_exact_retry(stock_env):
    env, batch = stock_env, parse()
    # This is a controlled caller result loss after a real COMMIT, not a claim
    # that a provider/network COMMIT acknowledgement failure was reproduced.
    with pytest.raises(RuntimeError, match="CALLER_RESULT_LOST"):
        with Session(env.engine) as session:
            result = storage.publish(session, batch)
            session.commit()
            raise RuntimeError("CALLER_RESULT_LOST")
    before = fingerprint(env.engine)
    assert _write(env, batch) == {**result, "snapshot_created": False, "receipt_created": False}
    assert fingerprint(env.engine) == before
    assert _read(env)["latest_receipt"]["receipt_id"] == result["receipt_id"]


@_safe_pg()
def test_wrong_registered_identity_never_publishes_or_reads_stock_facts(stock_env):
    env, batch = stock_env, parse()
    _write(env, batch)
    # 510300 is already the normally seeded ETF on XSHG, so using it would
    # hit UNIQUE(venue,symbol) before the stock reader's identity admission.
    for field, value in (("asset_type", "etf"), ("currency", "USD"), ("symbol", "600518")):
        with Session(env.engine) as session, session.begin():
            identity = session.get(Instrument, INSTRUMENT_ID)
            original = getattr(identity, field)
            setattr(identity, field, value)
        before = fingerprint(env.engine)
        with pytest.raises(storage.StockProfileStorageRejected, match="IDENTITY_MISMATCH"):
            _read(env)
        with pytest.raises(storage.StockProfileStorageRejected, match="IDENTITY_MISMATCH"):
            _write(env, later_batch(batch))
        assert fingerprint(env.engine) == before
        with Session(env.engine) as session, session.begin():
            setattr(session.get(Instrument, INSTRUMENT_ID), field, original)


@_safe_pg()
def test_empty_stock_ddl_recreates_without_overwriting_existing_catalog(stock_env):
    env = stock_env
    before = fingerprint(env.engine)
    path = Path(__file__).resolve().parents[1] / "migrations/versions/0033_stock_profiles.py"
    spec = spec_from_file_location("stock_profile_empty_roundtrip", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    with Session(env.engine) as session, session.begin():
        with Operations.context(MigrationContext.configure(session.connection())):
            module.downgrade()
            assert (
                session.scalar(text("SELECT to_regclass('public.stock_profile_receipts')")) is None
            )
            assert session.get(Instrument, INSTRUMENT_ID) is not None
            module.upgrade()
        assert session.scalar(text("SELECT count(*) FROM stock_profile_receipts")) == 0
    assert fingerprint(env.engine) == before


def _reject(session, statement, message):
    with pytest.raises(DBAPIError) as caught, session.begin_nested():
        session.execute(text(statement))
    assert getattr(caught.value.orig, "sqlstate", None) == "P0001"
    assert caught.value.orig.diag.message_primary == message


@_safe_pg()
def test_immutable_history_and_actual_nonempty_downgrade_refuse_without_trigger_bypass(stock_env):
    env = stock_env
    _write(env, parse())
    before = fingerprint(env.engine)
    with Session(env.engine) as session, session.begin():
        for table in sorted(TABLES):
            for statement in (f"UPDATE {table} SET payload=payload", f"DELETE FROM {table}"):
                _reject(session, statement, "stock profile history is immutable")
        for statement in (
            "TRUNCATE stock_profile_receipts",
            "TRUNCATE stock_profile_receipts, stock_profile_snapshots",
        ):
            _reject(session, statement, "stock profile history is immutable")
        path = Path(__file__).resolve().parents[1] / "migrations/versions/0033_stock_profiles.py"
        spec = spec_from_file_location("stock_profile_real_downgrade", path)
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        with pytest.raises(DBAPIError) as caught, session.begin_nested():
            with Operations.context(MigrationContext.configure(session.connection())):
                module.downgrade()
        assert (
            caught.value.orig.diag.message_primary
            == "cannot discard immutable stock profile history"
        )
    assert fingerprint(env.engine) == before
