"""Opted-in TEST calendar/receipt storage only, never actual metadata collection.

No Instrument, research observation, account or provider registration is created.
The explicit with-block propagates test-body failures into owned-DB retention.
The normal real-source collection/atomic publisher chain needs its own acceptance.
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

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
from test_calendar_receipt_store import calendar_row, capture

from laicai.market import calendar_receipt_contract as contract
from laicai.market import calendar_receipt_store as store
from laicai.market.calendar_receipt_models import MarketCalendarCollectionReceipt as Receipt
from laicai.market.collection import calendar_for_capture
from laicai.market.models import CalendarSnapshot, Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine

ROOT = Path(__file__).resolve().parents[2]
TABLE = "market_calendar_collection_receipts"
CODE = "CALENDAR_RECEIPT_PG_TEST_UNKNOWN"
ADMIN_ENV = "LAICAI_CALENDAR_RECEIPT_TEST_ADMIN_URL"
FLAGS = ("LAICAI_CALENDAR_RECEIPT_PG", "LAICAI_E2E_DATABASE_ISOLATED")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit calendar receipt PG and owned TEST isolation flags required",
    ),
]


def _settings():
    try:
        url = make_url(os.environ.get(ADMIN_ENV, ""))
        valid = (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_calendar_receipt_admin")
            and not url.query
            and bool(url.password)
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("CALENDAR_RECEIPT_TEST_ADMIN_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(os.environ[ADMIN_ENV]), static_dir=None)


def _save_json(path, value):
    def native(item):
        if isinstance(item, datetime):
            return item.isoformat()
        raise TypeError("CALENDAR_RECEIPT_TEST_EVIDENCE_INVALID")

    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, default=native, sort_keys=True, indent=2)


def _fingerprint(engine):
    with engine.connect() as connection:
        return fingerprint(connection.connection.driver_connection)


@contextmanager
def _environment(record_property):
    output = ROOT / "artifacts" / ("calendar-receipt-pg-" + uuid4().hex)
    output.mkdir(exist_ok=False)
    record_property("artifact_directory", str(output))
    settings = _settings()
    # A test body's exception must reach this context directly. A pytest yield
    # fixture would resume normally and could incorrectly clean an unknown case.
    with isolated_process_database(settings, preserve_on_error_codes=frozenset({CODE})) as lease:
        engine = None
        primary = None
        try:
            engine = create_database_engine(lease.settings)
            with engine.connect() as connection:
                identity = dict(
                    connection.execute(
                        text(
                            "SELECT current_database() AS database,d.oid,current_user AS owner,"
                            "d.datdba::bigint AS owner_oid,"
                            "shobj_description(d.oid,'pg_database') AS marker,"
                            "(SELECT system_identifier::text FROM pg_control_system()) "
                            "AS system_identifier "
                            "FROM pg_database d WHERE d.datname=current_database()"
                        )
                    )
                    .mappings()
                    .one()
                )
                assert identity["database"] == lease.name
                assert "test" in lease.name.split("_")
                assert identity["owner"] == "laicai"
                assert identity["marker"].startswith("laicai-process-smoke-owner:")
                assert int(identity["oid"]) > 0 and int(identity["owner_oid"]) > 0
            _save_json(output / "resource.json", identity)
            _save_json(output / "initial-fingerprint.json", _fingerprint(engine))
            value = capture(received_at=datetime.now(UTC) - timedelta(seconds=2))
            yield SimpleNamespace(engine=engine, output=output, capture=value, identity=identity)
            _save_json(output / "final-fingerprint.json", _fingerprint(engine))
        except BaseException as error:
            primary = error
        finally:
            if engine is not None:
                try:
                    engine.dispose()
                except BaseException as error:
                    if primary is None:
                        primary = error
        if primary is not None:
            # Preserve the original test/operation exception and expose only a
            # closed retention code to the exact-ownership lease cleanup.
            vars(primary)["code"] = CODE
            raise primary from None
    _save_json(output / "cleanup.json", {"owned_database_cleanup_confirmed": True})


def _insert_calendar(env):
    calendar = calendar_for_capture(env.capture)
    values = calendar_row(calendar)
    with Session(env.engine) as session, session.begin():
        session.execute(insert(CalendarSnapshot).values(**values))
    return calendar


def _save(env, calendar):
    with Session(env.engine) as session, session.begin():
        return store.store_calendar_receipt(session, env.capture, calendar)


def _rows(env):
    with Session(env.engine) as session, session.begin():
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        receipts = [dict(row) for row in session.execute(select(Receipt.__table__)).mappings()]
        calendars = [
            dict(row) for row in session.execute(select(CalendarSnapshot.__table__)).mappings()
        ]
        instruments = list(session.scalars(select(Instrument.id)))
    return receipts, calendars, instruments


def test_normal_store_preserves_complete_calendar_and_does_not_create_instrument(record_property):
    with _environment(record_property) as env:
        calendar = _insert_calendar(env)
        original_receipts, original_calendars, original_instruments = _rows(env)
        assert original_receipts == []
        before = datetime.now(UTC)
        identity = _save(env, calendar)
        after = datetime.now(UTC)
        receipts, calendars, instruments = _rows(env)
        assert calendars == original_calendars and instruments == original_instruments
        assert len(receipts) == 1 and receipts[0]["id"] == identity
        assert before <= receipts[0]["registered_at"] <= after
        assert identity == contract.capture_id(env.capture)
        assert receipts[0]["payload"] == contract.capture_payload(env.capture)
        saved = _fingerprint(env.engine)
        assert _save(env, calendar) == identity
        assert _rows(env) == (receipts, calendars, instruments)
        assert _fingerprint(env.engine) == saved
        _save_json(
            env.output / "roundtrip.json",
            {
                "receipt_id": identity,
                "registered_at": receipts[0]["registered_at"],
                "calendar_snapshot_id": receipts[0]["calendar_snapshot_id"],
                "synthetic_storage_only": True,
                "calendar_unchanged": True,
                "instrument_rows_unchanged": True,
            },
        )


def test_concurrent_same_capture_has_one_original_registration(record_property):
    with _environment(record_property) as env:
        calendar = _insert_calendar(env)
        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(lambda _: _save(env, calendar), range(2)))
        assert ids == [contract.capture_id(env.capture)] * 2
        original = _rows(env)
        assert len(original[0]) == 1
        assert _save(env, calendar) == ids[0] and _rows(env) == original


def test_real_immutable_triggers_and_nonempty_downgrade_refuse_without_delta(record_property):
    with _environment(record_property) as env:
        _save(env, _insert_calendar(env))
        saved = _fingerprint(env.engine)
        for sql in (
            f"UPDATE {TABLE} SET payload=payload",
            f"DELETE FROM {TABLE}",
            f"TRUNCATE {TABLE}",
        ):
            with (
                Session(env.engine) as session,
                session.begin(),
                pytest.raises(DBAPIError) as caught,
            ):
                with session.begin_nested():
                    session.execute(text(sql))
            assert caught.value.orig.sqlstate == "P0001"
            assert _fingerprint(env.engine) == saved
        spec = spec_from_file_location(
            "calendar_receipt_pg_migration",
            ROOT / "backend/migrations/versions/0047_calendar_receipts.py",
        )
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        with (
            env.engine.connect() as connection,
            connection.begin(),
            pytest.raises(DBAPIError) as caught,
        ):
            with connection.begin_nested():
                with Operations.context(MigrationContext.configure(connection)):
                    module.downgrade()
        assert caught.value.orig.sqlstate == "P0001"
        assert _fingerprint(env.engine) == saved


def test_rr_read_only_write_refuses_and_all_saved_state_stays_equal(record_property):
    with _environment(record_property) as env:
        calendar = _insert_calendar(env)
        saved = _fingerprint(env.engine)
        with Session(env.engine) as session, session.begin(), pytest.raises(DBAPIError) as caught:
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            store.store_calendar_receipt(session, env.capture, calendar)
        assert caught.value.orig.sqlstate == "25006"
        assert _fingerprint(env.engine) == saved


def test_database_shape_size_finite_clock_and_parent_fk_reject_without_delta(record_property):
    with _environment(record_property) as env:
        calendar = _insert_calendar(env)
        snapshot_id = calendar_row(calendar)["id"]
        saved = _fingerprint(env.engine)
        valid = {"id": "1" * 64, "calendar_snapshot_id": snapshot_id, "payload": {}}
        cases = [
            dict(valid, id="bad"),
            dict(valid, calendar_snapshot_id="bad"),
            dict(valid, calendar_snapshot_id="0" * 64),
            dict(valid, payload=[]),
            dict(valid, payload={"TEST_large": "x" * 4194305}),
            dict(valid, registered_at=text("'infinity'::timestamptz")),
            dict(valid, registered_at=text("'-infinity'::timestamptz")),
        ]
        for value in cases:
            with Session(env.engine) as session, session.begin(), pytest.raises(DBAPIError):
                with session.begin_nested():
                    session.execute(insert(Receipt).values(**value))
            assert _fingerprint(env.engine) == saved


def test_bad_actual_calendar_cannot_gain_receipt_from_valid_capture(record_property):
    with _environment(record_property) as env:
        calendar = calendar_for_capture(env.capture)
        values = calendar_row(calendar)
        values["verified"] = False
        with Session(env.engine) as session, session.begin():
            session.execute(insert(CalendarSnapshot).values(**values))
        saved = _fingerprint(env.engine)
        with Session(env.engine) as session, session.begin():
            with pytest.raises(store.CalendarReceiptStorageRejected):
                store.store_calendar_receipt(session, env.capture, calendar)
        assert _rows(env)[0] == []
        assert _fingerprint(env.engine) == saved


def test_calendar_and_receipt_both_follow_the_callers_atomic_rollback(record_property):
    with _environment(record_property) as env:
        saved = _fingerprint(env.engine)
        calendar = calendar_for_capture(env.capture)
        with pytest.raises(RuntimeError, match="^TEST_CALLER_ABORT$"):
            with Session(env.engine) as session, session.begin():
                session.execute(insert(CalendarSnapshot).values(**calendar_row(calendar)))
                store.store_calendar_receipt(session, env.capture, calendar)
                raise RuntimeError("TEST_CALLER_ABORT")
        assert _fingerprint(env.engine) == saved
