"""Opted-in owned empty TEST boundaries only; no real-identity rows are inserted.

An actual candidate/receipt association needs its separate normal real-source
chain. These definitions prove only empty rejection and PostgreSQL RR/RO denial.
"""

import json
import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from current_schema_restore_checks import snapshot
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from laicai.execution import real_finance_packet_read as reader
from laicai.market.calendar_receipt_read import _PoolFailureWitness
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.local_control import dispose_checked

ROOT = Path(__file__).resolve().parents[2]
ADMIN_ENV = "LAICAI_REAL_FINANCE_PACKET_CALENDAR_TEST_ADMIN_URL"
FLAGS = ("LAICAI_REAL_FINANCE_PACKET_CALENDAR_PG", "LAICAI_E2E_DATABASE_ISOLATED")
CODE = "REAL_FINANCE_PACKET_CALENDAR_PG_UNKNOWN"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit packet calendar PG and owned TEST isolation flags required",
    ),
]


def _settings():
    try:
        url = make_url(os.environ.get(ADMIN_ENV, ""))
        assert url.drivername == "postgresql+psycopg" and not url.query and url.password
        assert (url.host, url.port, url.username, url.database) == (
            "127.0.0.1",
            15432,
            "laicai",
            "laicai_test_real_finance_packet_admin",
        )
    except Exception:
        pytest.fail("REAL_FINANCE_PACKET_CALENDAR_TEST_ADMIN_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(os.environ[ADMIN_ENV]), static_dir=None)


def _save(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True, indent=2)


def _catalog(settings):
    engine = value = primary = None
    witness = _PoolFailureWitness()
    try:
        engine = create_database_engine(settings)
        witness.attach(engine)
        value = snapshot(engine)
    except BaseException as error:
        primary = error
    finally:
        try:
            disposed = engine is None or dispose_checked(engine) is True
        except BaseException as error:
            disposed = False
            if primary is None:
                primary = error
        try:
            observed = witness.finish() is True
        except BaseException as error:
            observed = False
            if primary is None:
                primary = error
        if not (disposed and observed) and primary is None:
            primary = AssertionError(CODE)
    if primary is not None:
        raise primary from None
    return value


@contextmanager
def _environment(record_property):
    output = ROOT / "artifacts" / ("real-finance-packet-calendar-pg-" + uuid4().hex)
    output.mkdir(exist_ok=False)
    record_property("artifact_directory", str(output))
    with isolated_process_database(_settings(), preserve_on_error_codes=frozenset({CODE})) as lease:
        try:
            assert "test" in lease.name.split("_")
            before = _catalog(lease.settings)
            _save(output / "initial-catalog.json", before)
            yield SimpleNamespace(settings=lease.settings, output=output)
            after = _catalog(lease.settings)
            _save(output / "final-catalog.json", after)
            assert after == before
        except BaseException as error:
            # Explicit context delivers the actual test-body failure to retention.
            vars(error)["code"] = CODE
            raise
    _save(output / "cleanup.json", {"owned_database_cleanup_confirmed": True})


def _read(settings):
    return reader.read_candidate(
        settings,
        instrument_id="XSHG:510300",
        snapshot_id="a" * 64,
        view_context="v1:" + "a" * 64 + ":none:1",
        calendar_receipt_id="b" * 64,
    )


def test_empty_owned_database_cannot_return_candidate_or_receipt(record_property):
    with _environment(record_property) as env:
        with pytest.raises(reader.ReadRejected, match="SOURCE_WITHDRAWN"):
            _read(env.settings)
        _save(
            env.output / "scope.json",
            {
                "kind": "empty_source_rejection_only",
                "real_identity_rows_inserted": False,
                "candidate_returned": False,
            },
        )


def test_owned_reader_transaction_rejects_even_zero_row_update(record_property, monkeypatch):
    with _environment(record_property) as env:
        observed = {"attempted": False, "sqlstate": None}

        def create(settings):
            engine = create_database_engine(settings)

            @event.listens_for(engine, "after_cursor_execute")
            def read_only_probe(connection, cursor, statement, parameters, context, many):
                if "transaction_read_only" not in statement or observed["attempted"]:
                    return
                observed["attempted"] = True
                try:
                    connection.exec_driver_sql(
                        "UPDATE public.instruments SET name=name WHERE FALSE"
                    )
                except DBAPIError as error:
                    observed["sqlstate"] = error.orig.sqlstate
                    raise
                pytest.fail("READ_ONLY_WRITE_WAS_NOT_REJECTED")

            return engine

        monkeypatch.setattr(reader, "create_database_engine", create)
        with pytest.raises(reader.ReadRejected, match="READ_UNCONFIRMED"):
            _read(env.settings)
        assert observed == {"attempted": True, "sqlstate": "25006"}
        _save(env.output / "read-only-denial.json", observed)
