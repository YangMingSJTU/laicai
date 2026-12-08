"""Opted-in owned TEST storage checks with synthetic originals, never source I/O.

The parent runner supplies a new local cluster. Each case uses the established
ownership-checked random TEST lease and ordinary migrations/cleanup. No retained
database, Worker, API listener or financial permission is touched.
"""

import base64
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from process_database_support import isolated_process_database
from pydantic import SecretStr
from restore_test_support import fingerprint
from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from laicai.market import exchange_schedule_contract as contract
from laicai.market import exchange_schedule_store as storage
from laicai.market.exchange_schedule_models import MarketExchangeScheduleReceipt as Receipt
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION

FLAGS = ("LAICAI_EXCHANGE_SCHEDULE_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_ENV = "LAICAI_EXCHANGE_SCHEDULE_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_exchange_schedule_admin"
TABLE = "market_exchange_schedule_receipts"
ROOT = Path(__file__).resolve().parents[2]
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit exchange schedule PG and owned TEST isolation flags required",
    ),
]


def _settings():
    try:
        value = make_url(os.environ.get(ADMIN_ENV, ""))
        valid = (
            value.drivername == "postgresql+psycopg"
            and (value.host, value.port, value.username, value.database)
            == ("127.0.0.1", 15432, "laicai", ADMIN_PLACEHOLDER)
            and not value.query
            and bool(value.password)
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("EXCHANGE_SCHEDULE_TEST_ADMIN_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(os.environ[ADMIN_ENV]), static_dir=None)


@contextmanager
def _safe_pg():
    try:
        yield
    except (DBAPIError, psycopg.Error):
        raise RuntimeError("EXCHANGE_SCHEDULE_TEST_DATABASE_OPERATION_FAILED") from None


def _write_json(path, value):
    with path.open("x", encoding="utf-8") as target:
        json.dump(value, target, ensure_ascii=False, sort_keys=True, indent=2)


def _fingerprint(engine):
    with engine.connect() as connection:
        return fingerprint(connection.connection.driver_connection)


@pytest.fixture
def schedule_env(monkeypatch, record_property):
    bodies = tuple(("SYNTHETIC_SCHEDULE_" + source.kind).encode() for source in contract.SOURCES)
    monkeypatch.setattr(
        contract,
        "SOURCES",
        tuple(
            replace(source, byte_length=len(body), sha256=hashlib.sha256(body).hexdigest())
            for source, body in zip(contract.SOURCES, bodies, strict=True)
        ),
    )
    output = ROOT / "artifacts" / ("exchange-schedule-pg-" + uuid4().hex)
    output.mkdir(exist_ok=False)
    record_property("artifact_directory", str(output))
    descriptor = {}
    with _safe_pg(), isolated_process_database(_settings()) as lease:
        engine = create_database_engine(lease.settings)
        try:
            with engine.connect() as connection:
                descriptor.update(
                    dict(
                        connection.execute(
                            text(
                                "SELECT current_database() AS database,d.oid,"
                                "d.datdba::bigint AS owner,"
                                "shobj_description(d.oid,'pg_database') AS marker "
                                "FROM pg_database d WHERE d.datname=current_database()"
                            )
                        )
                        .mappings()
                        .one()
                    )
                )
                descriptor["schema_revision"] = connection.scalar(
                    text("SELECT version_num FROM public.alembic_version")
                )
                descriptor["table_count"] = connection.scalar(
                    text("SELECT count(*) FROM pg_tables WHERE schemaname='public'")
                )
                descriptor["protection_count"] = connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                        "JOIN pg_namespace n ON n.oid=c.relnamespace "
                        "WHERE n.nspname='public' AND NOT t.tgisinternal"
                    )
                )
                descriptor["sequence_count"] = connection.scalar(
                    text("SELECT count(*) FROM pg_sequences WHERE schemaname='public'")
                )
                assert descriptor["database"] == lease.name
                assert descriptor["schema_revision"] == SCHEMA_REVISION == "0046_forward_simulation"
                assert (
                    descriptor["table_count"],
                    descriptor["protection_count"],
                    descriptor["sequence_count"],
                ) == (69, 106, 13)
                assert connection.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
            _write_json(output / "resource.json", descriptor)
            _write_json(output / "fingerprint-initial.json", _fingerprint(engine))
            yield SimpleNamespace(
                engine=engine,
                output=output,
                lease=lease,
                bodies=bodies,
                received_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            _write_json(output / "fingerprint-final.json", _fingerprint(engine))
        finally:
            engine.dispose()
    descriptor["owned_database_cleanup_confirmed"] = True
    _write_json(output / "cleanup.json", descriptor)


def _payload(env, *, seconds=0):
    return {
        "contract": contract.CONTRACT,
        "documents": [
            {
                "kind": source.kind,
                "url": source.url,
                "sha256": source.sha256,
                "byte_length": source.byte_length,
                "received_at": (env.received_at + timedelta(seconds=seconds + index)).isoformat(),
                "body_base64": base64.b64encode(body).decode(),
            }
            for index, (source, body) in enumerate(zip(contract.SOURCES, env.bodies, strict=True))
        ],
    }


def _save(env, payload):
    with Session(env.engine) as session, session.begin():
        return storage.store_schedule_reference(session, payload)


def _rows(env):
    with Session(env.engine) as session, session.begin():
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        return [
            (row.id, row.recorded_at.isoformat(), row.payload)
            for row in session.scalars(select(Receipt).order_by(Receipt.recorded_at, Receipt.id))
        ]


def test_roundtrip_idempotency_and_read_only_projection_preserve_all_saved_state(schedule_env):
    env = schedule_env
    value = _payload(env)
    before = datetime.now(UTC)
    identity = _save(env, value)
    after = datetime.now(UTC)
    original = _rows(env)
    assert identity == contract.payload_id(value) and len(original) == 1
    assert before <= datetime.fromisoformat(original[0][1]) <= after
    assert original[0][2] == value
    assert _save(env, value) == identity
    assert _rows(env) == original
    saved = _fingerprint(env.engine)
    with Session(env.engine) as session, session.begin():
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        reference = storage.get_schedule_reference(session, datetime.now(UTC))
        assert reference == contract.public_reference(
            value, datetime.fromisoformat(original[0][1]), datetime.now(UTC)
        )
        assert reference["simulation_enabled"] is False
        assert reference["exception_coverage"] == "unverified"
        assert "body_base64" not in json.dumps(reference)
    assert _fingerprint(env.engine) == saved
    _write_json(
        env.output / "roundtrip.json", {"id": identity, "rows": original, "reference": reference}
    )


def test_concurrent_identical_registration_has_one_unchanged_database_clock(schedule_env):
    env = schedule_env
    value = _payload(env)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _save(env, value), range(2)))
    assert results == [contract.payload_id(value)] * 2
    original = _rows(env)
    assert len(original) == 1
    assert _save(env, value) == results[0]
    assert _rows(env) == original


def test_immutable_rewrites_and_nonempty_downgrade_are_rejected(schedule_env):
    env = schedule_env
    _save(env, _payload(env))
    saved = _fingerprint(env.engine)
    for sql in (
        f"UPDATE {TABLE} SET payload=payload",
        f"DELETE FROM {TABLE}",
        f"TRUNCATE {TABLE}",
    ):
        with Session(env.engine) as session, session.begin(), pytest.raises(DBAPIError):
            with session.begin_nested():
                session.execute(text(sql))
        assert _fingerprint(env.engine) == saved
    spec = spec_from_file_location(
        "exchange_schedule_pg_migration",
        ROOT / "backend/migrations/versions/0044_exchange_schedule.py",
    )
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    with env.engine.connect() as connection, connection.begin(), pytest.raises(DBAPIError):
        with connection.begin_nested():
            with Operations.context(MigrationContext.configure(connection)):
                module.downgrade()
    assert _fingerprint(env.engine) == saved


def test_shape_size_finite_clock_and_id_constraints_reject_without_history_changes(schedule_env):
    env = schedule_env
    saved = _fingerprint(env.engine)
    values = (
        {"id": "bad", "payload": {}},
        {"id": "1" * 64, "payload": []},
        {"id": "2" * 64, "payload": {"large": "x" * 1048577}},
        {"id": "3" * 64, "payload": {}, "recorded_at": text("'infinity'::timestamptz")},
        {"id": "4" * 64, "payload": {}, "recorded_at": text("'-infinity'::timestamptz")},
    )
    for value in values:
        with Session(env.engine) as session, session.begin(), pytest.raises(DBAPIError):
            with session.begin_nested():
                session.execute(insert(Receipt).values(**value))
        assert _fingerprint(env.engine) == saved


def test_newest_bad_receipt_is_rejected_without_old_good_fallback(schedule_env):
    env = schedule_env
    good_id = _save(env, _payload(env))
    with Session(env.engine) as session, session.begin():
        session.execute(insert(Receipt).values(id="f" * 64, payload={}))
    saved = _fingerprint(env.engine)
    with Session(env.engine) as session, session.begin():
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        with pytest.raises(storage.ExchangeScheduleStorageRejected):
            storage.get_schedule_reference(session, datetime.now(UTC))
    assert len(_rows(env)) == 2 and _rows(env)[0][0] == good_id
    assert _fingerprint(env.engine) == saved


def test_equal_recorded_clocks_use_id_descending_and_empty_is_none(schedule_env):
    env = schedule_env
    with Session(env.engine) as session, session.begin():
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        assert storage.get_schedule_reference(session, datetime.now(UTC)) is None
    one, two = _payload(env), _payload(env, seconds=10)
    clock = datetime.now(UTC)
    with Session(env.engine) as session, session.begin():
        session.execute(
            insert(Receipt),
            [
                {"id": contract.payload_id(value), "payload": value, "recorded_at": clock}
                for value in (one, two)
            ],
        )
    with Session(env.engine) as session, session.begin():
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        reference = storage.get_schedule_reference(session, datetime.now(UTC))
    assert reference["evidence_id"] == max(contract.payload_id(one), contract.payload_id(two))
