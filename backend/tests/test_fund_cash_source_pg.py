"""Owned PostgreSQL source storage; synthetic facts, no accounts or daily data.

The separately opted-in live case alone runs the normal collector. All targets
are newly created, ownership-checked random TEST databases, normally migrated.
Source clocks in ordinary cases are explicit synthetic injection, not wall time.
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace

import pytest
from accept_account_matrix import fingerprint
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_fund_cash_source_contract import changed_clock, changed_row
from test_sse_fund_cash_collection import NOW
from test_sse_fund_cash_collection import bundle as synthetic_bundle
from test_task_source_capture_pg import _safe_pg

from laicai.market import fund_cash_sources as storage
from laicai.market.fund_cash_source_contract import assemble
from laicai.market.fund_cash_source_models import FundCashSourceReceipt as Receipt
from laicai.market.fund_cash_source_models import FundCashSourceSnapshot as Snapshot
from laicai.market.models import Instrument
from laicai.market.providers import sse_fund_cash_collection as provider
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION, database_health

FLAGS = ("LAICAI_FUND_CASH_SOURCE_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_ENV = "LAICAI_FUND_CASH_SOURCE_TEST_ADMIN_URL"
TABLES = {"fund_cash_source_snapshots", "fund_cash_source_receipts"}
REAL_COLLECTOR = provider.collect_bounded
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit fund cash source and owned database isolation flags required",
    ),
]


def _settings():
    try:
        url = make_url(os.environ.get(ADMIN_ENV, ""))
        valid = (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_fund_cash_source_admin")
            and not url.query
            and bool(url.password)
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("FUND_CASH_SOURCE_TEST_ADMIN_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(os.environ[ADMIN_ENV]), static_dir=None)


@pytest.fixture
def source_env(monkeypatch):
    with _safe_pg(), isolated_process_database(_settings()) as lease:
        engine = create_database_engine(lease.settings)
        env = SimpleNamespace(engine=engine, now=NOW + timedelta(seconds=3), lease=lease)
        monkeypatch.setattr(storage, "utc_now", lambda: env.now)

        def forbidden_source():
            pytest.fail("FUND_CASH_SOURCE_EXTERNAL_IO_FORBIDDEN")

        monkeypatch.setattr(provider, "collect_bounded", forbidden_source)
        try:
            with Session(engine) as session:
                assert (
                    session.scalar(text("SELECT version_num FROM alembic_version"))
                    == SCHEMA_REVISION
                )
                assert SCHEMA_REVISION == "0046_forward_simulation"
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
                descriptor["schema_revision"] = SCHEMA_REVISION
                assert descriptor["database"] == lease.name
                assert session.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
            leaf = "fund-cash-source-pg-resource-" + lease.name.split("_")[-1] + ".json"
            path = Path(__file__).resolve().parents[2] / "artifacts" / leaf
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8") as stream:
                json.dump(descriptor, stream, sort_keys=True)
            assert database_health(engine).status == "ready"
            yield env
        finally:
            engine.dispose()


def _batch(offset=0, *, changed=False):
    raw = changed_clock(synthetic_bundle(), seconds=offset)
    return assemble(changed_row(raw) if changed else raw)


def _write(env, batch, *, commit=True):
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


def _read(env, **anchors):
    with env.engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar() == "on"
            with Session(bind=connection, autoflush=False) as session:
                return storage.load_source(session, storage.INSTRUMENT_ID, now=env.now, **anchors)


def _unchanged_except(before, after, names=TABLES):
    assert set(before) == set(after)
    assert {name for name in before if before[name] != after[name]} <= names


def test_fresh_schema_and_publication_change_only_two_source_tables(source_env):
    env = source_env
    before = fingerprint(env.engine)
    assert len(before) == 70  # 69 current public tables plus the schema witness.
    assert before["platform_security_audit_events"]["count"] == 0
    with env.engine.connect() as connection:
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' "
                "AND NOT t.tgisinternal"
            ).scalar()
            == 106
        )
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM pg_sequences WHERE schemaname='public'"
            ).scalar()
            == 13
        )
    assert _read(env) is None
    saved = _write(env, _batch())
    assert saved["snapshot_created"] is saved["receipt_created"] is True
    after = fingerprint(env.engine)
    assert {name for name in before if before[name] != after[name]} == TABLES
    loaded = _read(env)
    assert loaded.snapshot.first_receipt_id == loaded.receipt.id == saved["receipt_id"]
    assert loaded.snapshot.payload == loaded.receipt.payload == loaded.batch.model_dump(mode="json")
    _unchanged_except(before, fingerprint(env.engine))


def test_exact_retry_new_receipt_a_b_a_and_rollback_preserve_original_fact(source_env):
    env = source_env
    a = _batch()
    first = _write(env, a)
    initial = _read(env)
    before = fingerprint(env.engine)
    env.now += timedelta(days=1)
    assert _write(env, a) == {**first, "snapshot_created": False, "receipt_created": False}
    assert fingerprint(env.engine) == before
    results = [first]
    for seconds, changed in ((10, False), (20, True), (30, False)):
        env.now = NOW + timedelta(seconds=seconds + 3)
        results.append(_write(env, _batch(seconds, changed=changed)))
    assert results[1]["snapshot_id"] == results[3]["snapshot_id"] == first["snapshot_id"]
    assert results[2]["snapshot_id"] != first["snapshot_id"]
    assert len({item["receipt_id"] for item in results}) == 4
    current = _read(env)
    assert current.snapshot.payload == initial.snapshot.payload
    assert current.snapshot.recorded_at == initial.snapshot.recorded_at
    assert current.snapshot.started_at == initial.snapshot.started_at
    assert (
        current.receipt.ordinal == 4 and current.receipt.recorded_at > initial.receipt.recorded_at
    )
    before = fingerprint(env.engine)
    env.now = NOW + timedelta(seconds=43)
    _write(env, _batch(40, changed=True), commit=False)
    assert fingerprint(env.engine) == before


def test_same_concurrent_batch_registers_exactly_one_pair(source_env):
    env, batch = source_env, _batch()
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(_write, env, batch) for _ in range(3)]
        results = [future.result(timeout=15) for future in futures]
    assert sum(item["receipt_created"] for item in results) == 1
    assert len({item["receipt_id"] for item in results}) == 1
    with Session(env.engine) as session:
        assert len(list(session.scalars(select(Receipt)))) == 1
        assert len(list(session.scalars(select(Snapshot)))) == 1


def test_both_tables_reject_rewrite_delete_and_truncate_and_nonempty_downgrade(source_env):
    env = source_env
    _write(env, _batch())
    before = fingerprint(env.engine)
    for table in sorted(TABLES):
        for statement in (
            f"UPDATE {table} SET payload=payload",
            f"DELETE FROM {table}",
            f"TRUNCATE {table}",
        ):
            with env.engine.connect() as connection:
                with pytest.raises(DBAPIError):
                    connection.execute(text(statement))
                connection.rollback()
    path = Path(__file__).resolve().parents[1] / "migrations/versions/0041_fund_cash_sources.py"
    spec = spec_from_file_location("fund_cash_source_nonempty_downgrade", path)
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    with env.engine.connect() as connection:
        with pytest.raises(DBAPIError):
            connection.exec_driver_sql(migration.DOWNGRADE_SQL)
        connection.rollback()
    assert fingerprint(env.engine) == before


def test_source_100ns_strings_survive_postgresql_without_precision_relabel(source_env):
    env = source_env
    payload = synthetic_bundle().model_dump(mode="json")

    def seventh(stamp):
        assert stamp.endswith("+00:00")
        return stamp[:-6] + "7Z"

    for key in ("started_at", "completed_at"):
        payload[key] = seventh(payload[key])
    for key in ("round_one", "round_two"):
        for frame in payload[key]:
            frame["received_at"] = seventh(frame["received_at"])
    for report in payload["reports"]:
        report["received_at"] = seventh(report["received_at"])
    batch = assemble(payload)
    _write(env, batch)
    loaded = _read(env)
    assert loaded.receipt.started_at == batch.bundle.started_at
    assert loaded.receipt.completed_at == batch.bundle.completed_at
    assert loaded.batch.bundle == batch.bundle
    assert loaded.receipt.started_at.endswith("7Z")


def test_source_ordering_and_new_registration_age_are_not_current_reader_age(source_env):
    env = source_env
    env.now = NOW + timedelta(seconds=13)
    _write(env, _batch(10))
    before = fingerprint(env.engine)
    for batch in (_batch(5), _batch(10, changed=True)):
        env.now = NOW + timedelta(seconds=20)
        with pytest.raises(storage.FundCashSourceStorageRejected, match="ORDER"):
            _write(env, batch)
    env.now = NOW + timedelta(minutes=20)
    with pytest.raises(storage.FundCashSourceStorageRejected, match="PAYLOAD_INVALID"):
        _write(env, _batch(30))
    assert _read(env).receipt.ordinal == 1
    assert fingerprint(env.engine) == before


def test_rr_read_only_old_dual_anchor_no_locks_flush_or_persistent_mutation(source_env):
    env = source_env
    first = _write(env, _batch())
    env.now = NOW + timedelta(seconds=13)
    latest = _write(env, _batch(10, changed=True))
    before = fingerprint(env.engine)
    operations = []

    def guard(_connection, _cursor, statement, _params, *_args):
        normalized = " ".join(statement.upper().split())
        assert (
            normalized.startswith(("SELECT ", "SHOW ")) or normalized == "SET TRANSACTION READ ONLY"
        )
        assert "FOR UPDATE" not in normalized and "PG_ADVISORY" not in normalized
        operations.append(normalized)

    event.listen(env.engine, "before_cursor_execute", guard)
    try:
        assert _read(env).receipt.id == latest["receipt_id"]
        fixed = _read(env, snapshot_id=first["snapshot_id"], receipt_id=first["receipt_id"])
        assert fixed.receipt.id == first["receipt_id"]
        with pytest.raises(storage.FundCashSourceStorageRejected, match="ANCHOR_NOT_FOUND"):
            _read(env, snapshot_id=first["snapshot_id"], receipt_id=latest["receipt_id"])
    finally:
        event.remove(env.engine, "before_cursor_execute", guard)
    assert operations and "SET TRANSACTION READ ONLY" in operations
    assert fingerprint(env.engine) == before


def test_bad_latest_cannot_hide_behind_older_good_or_explicit_fixed_history(source_env):
    env = source_env
    first = _write(env, _batch())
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
                payload={"private_source_text": "SOURCE_MUST_NOT_LEAK"},
            )
        )
    before = fingerprint(env.engine)
    with pytest.raises(storage.FundCashSourceStorageRejected) as rejected:
        _read(env)
    assert "SOURCE_MUST_NOT_LEAK" not in str(rejected.value)
    assert (
        _read(env, snapshot_id=first["snapshot_id"], receipt_id=first["receipt_id"]).receipt.ordinal
        == 1
    )
    assert fingerprint(env.engine) == before


def test_late_original_registration_is_not_resurrected_by_replaying_completed_time(source_env):
    env, batch = source_env, _batch()
    registered = NOW + timedelta(seconds=301)
    shared = dict(
        instrument_id=storage.INSTRUMENT_ID,
        started_at=batch.bundle.started_at,
        completed_at=batch.bundle.completed_at,
        recorded_at=registered,
        payload=batch.model_dump(mode="json"),
    )
    with Session(env.engine) as session, session.begin():
        session.execute(
            insert(Snapshot).values(
                id=batch.semantic_digest, first_receipt_id=batch.receipt_digest, **shared
            )
        )
        session.execute(
            insert(Receipt).values(
                id=batch.receipt_digest, snapshot_id=batch.semantic_digest, ordinal=1, **shared
            )
        )
    env.now = registered + timedelta(days=1)
    before = fingerprint(env.engine)
    with pytest.raises(storage.FundCashSourceStorageRejected, match="MISMATCH"):
        _read(env)
    assert fingerprint(env.engine) == before


def test_profile_withdrawal_blocks_display_without_touching_financial_permissions(source_env):
    env = source_env
    with Session(env.engine) as session, session.begin():
        identity = session.get(Instrument, storage.INSTRUMENT_ID)
        original = deepcopy(identity.capabilities)
        identity.capabilities = {
            **original,
            "distributions": {
                "status": "disabled",
                "reason_code": "NO_ACCOUNT_ACTIONS",
                "reason": "not approved",
            },
        }
    _write(env, _batch())  # Display is not the financial distributions permission.
    with Session(env.engine) as session, session.begin():
        identity = session.get(Instrument, storage.INSTRUMENT_ID)
        assert identity.capabilities["distributions"]["status"] == "disabled"
        identity.capabilities = {
            **identity.capabilities,
            "profile": {
                "status": "disabled",
                "reason_code": "OPERATOR_WITHDRAWN",
                "reason": "withdrawn",
            },
        }
    before = fingerprint(env.engine)
    with pytest.raises(storage.FundCashSourceStorageRejected, match="DISABLED"):
        _read(env)
    with pytest.raises(storage.FundCashSourceStorageRejected, match="DISABLED"):
        storage.collect_and_publish(env.engine)
    assert fingerprint(env.engine) == before


def test_normal_collect_and_publish_has_confirmed_transaction_and_stable_read(source_env):
    env = source_env
    before = fingerprint(env.engine)
    result = storage.collect_and_publish(env.engine, collect=synthetic_bundle)
    loaded = _read(env)
    assert loaded.receipt.id == result["receipt_id"]
    _unchanged_except(before, fingerprint(env.engine))


@pytest.mark.skipif(
    os.environ.get("LAICAI_FUND_CASH_SOURCE_LIVE") != "1",
    reason="Separate explicit normal upstream-source acceptance required",
)
def test_actual_normal_collector_commits_only_source_tables_and_reads_original_receipts(
    source_env, monkeypatch
):
    env = source_env
    monkeypatch.setattr(storage, "utc_now", lambda: datetime.now(UTC))
    before = fingerprint(env.engine)
    result = storage.collect_and_publish(env.engine, collect=REAL_COLLECTOR)
    env.now = datetime.now(UTC)
    loaded = _read(env)
    assert loaded.receipt.id == result["receipt_id"]
    assert loaded.batch.bundle.reports[0].page_count == 83
    assert loaded.batch.bundle.reports[1].page_count == 67
    assert loaded.snapshot.payload == loaded.receipt.payload
    after = fingerprint(env.engine)
    _unchanged_except(before, after)
    assert {name for name in before if before[name] != after[name]} == TABLES
    proof = {
        "status": "normal_source_committed_and_read",
        "database": env.lease.name,
        "schema_revision": SCHEMA_REVISION,
        "result": result,
        "recorded_at": loaded.receipt.recorded_at.isoformat(),
        "batch": loaded.batch.model_dump(mode="json"),
        "before": before,
        "after": after,
        "changed_tables": sorted(TABLES),
        "read_isolation": "REPEATABLE READ / READ ONLY",
        "normal_price_anchor": False,
        "normal_get_or_ui": False,
    }
    path = (
        Path(__file__).resolve().parents[2]
        / "artifacts"
        / ("fund-cash-source-normal-pg-" + env.lease.name.split("_")[-1] + ".json")
    )
    with path.open("x", encoding="utf-8") as stream:
        json.dump(proof, stream, ensure_ascii=False)
