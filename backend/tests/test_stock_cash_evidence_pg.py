"""Opt-in new-owned0045 storage checks, without a Worker or live source.

Every document is an explicitly synthetic injected decoder fixture. Default
collection skips; only a new ownership-marked template0 TEST database is used.
"""

import json
import os
import re
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_moutai_cash_evidence_collection import bundle

from laicai.market import stock_cash_evidence_store as storage
from laicai.market.models import Instrument
from laicai.market.stock_cash_evidence_contract import assemble
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine

FLAGS = ("LAICAI_STOCK_CASH_EVIDENCE_PG_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_STOCK_CASH_EVIDENCE_TEST_ADMIN_URL"
UNKNOWN = "STOCK_CASH_EVIDENCE_PG_CLEANUP_UNCONFIRMED"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit new-owned stock cash evidence PG and isolation flags required",
    ),
]


class CleanupUnconfirmed(RuntimeError):
    code = UNKNOWN

    def __init__(self, *_args):
        self.code = UNKNOWN
        super().__init__(self.code)


def admin_settings():
    try:
        url = make_url(os.environ.get(ADMIN, ""))
        valid = (
            all(os.environ.get(flag) == "1" for flag in FLAGS)
            and not any(key.upper().startswith("PG") for key in os.environ)
            and url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_stock_cash_evidence_admin")
            and bool(url.password)
            and not url.query
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("STOCK_CASH_EVIDENCE_PG_ADMIN_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(os.environ[ADMIN]), static_dir=None, auth_enabled=False)


@pytest.fixture
def owned(record_property):
    with isolated_process_database(
        admin_settings(), preserve_on_error_codes=frozenset({UNKNOWN})
    ) as lease:
        engine = create_database_engine(lease.settings)
        primary = None
        try:
            with engine.connect() as connection:
                row = connection.execute(
                    text(
                        "SELECT current_database(),d.oid,current_user,d.datdba,"
                        "shobj_description(d.oid,'pg_database'),"
                        "(pg_control_system()).system_identifier::text "
                        "FROM pg_database d WHERE d.datname=current_database()"
                    )
                ).one()
                assert row[0] == lease.name and row[2] == "laicai"
                assert re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", row[4])
                assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
                    "0046_forward_simulation"
                )
                assert connection.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
            record_property("owned_test_database", lease.name)
            record_property(
                "owned_test_identity",
                json.dumps(
                    dict(
                        zip(
                            (
                                "database",
                                "oid",
                                "owner",
                                "owner_oid",
                                "marker",
                                "system_identifier",
                            ),
                            row,
                            strict=True,
                        )
                    ),
                    sort_keys=True,
                ),
            )
            yield SimpleNamespace(engine=engine, identity=tuple(row))
        except BaseException as error:
            primary = error
        finally:
            try:
                engine.dispose()
                with engine.connect() as connection:
                    assert (
                        connection.scalar(
                            text(
                                "SELECT count(*) FROM pg_stat_activity "
                                "WHERE datname=current_database() AND pid<>pg_backend_pid()"
                            )
                        )
                        == 0
                    )
                engine.dispose()
            except BaseException as error:
                raise CleanupUnconfirmed(UNKNOWN) from BaseExceptionGroup(
                    "Stock cash evidence case and cleanup", ([primary] if primary else []) + [error]
                )
            if primary is not None:
                raise primary
    record_property("owned_database_cleanup_confirmed", True)


def fresh(tag="A"):
    return assemble(bundle(start=datetime.now(UTC) - timedelta(seconds=1), tag=tag))


def write(owned, value):
    with Session(owned.engine) as session, session.begin():
        return storage.publish(session, value)


def fingerprint(owned):
    # Whole physical public table/trigger/sequence counts remain independent of
    # the two table-row fingerprints; no historical manifest is modified here.
    with owned.engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        return {
            "rows": {
                name: list(
                    connection.scalars(
                        text(f"SELECT to_jsonb(t) FROM public.{name} t ORDER BY t.id")
                    )
                )
                for name in ("stock_cash_evidence_snapshots", "stock_cash_evidence_receipts")
            },
            "instrument": connection.scalar(
                text("SELECT to_jsonb(t) FROM instruments t WHERE id='XSHG:600519'")
            ),
            "tables": connection.scalar(
                text(
                    "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname='public' AND c.relkind='r'"
                )
            ),
            "triggers": connection.scalar(
                text(
                    "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname='public' AND NOT t.tgisinternal"
                )
            ),
            "sequences": connection.scalar(
                text(
                    "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname='public' AND c.relkind='S'"
                )
            ),
        }


@contextmanager
def readonly(owned):
    statements = []

    def observe(_connection, _cursor, statement, *_):
        statements.append(statement)

    event.listen(owned.engine, "before_cursor_execute", observe)
    try:
        with owned.engine.connect().execution_options(
            isolation_level="REPEATABLE READ"
        ) as connection:
            with connection.begin(), Session(connection, autoflush=False) as session:
                connection.execute(text("SET TRANSACTION READ ONLY"))
                yield session
    finally:
        event.remove(owned.engine, "before_cursor_execute", observe)
    assert statements and all(
        statement.lstrip().upper().startswith(("SELECT", "SET")) for statement in statements
    )
    assert all("FOR UPDATE" not in statement.upper() for statement in statements)


def test_owned_stock_evidence_same_semantics_a_b_a_and_old_idempotency(owned):
    first = fresh()
    first_result = write(owned, first)
    baseline = fingerprint(owned)
    repeated = write(owned, fresh())
    changed = write(owned, fresh("B"))
    returned = write(owned, fresh())
    assert first_result["snapshot_created"] is True
    assert repeated["snapshot_created"] is False
    assert changed["snapshot_created"] is True
    assert returned["snapshot_id"] == first_result["snapshot_id"]
    assert write(owned, first)["receipt_created"] is False
    final = fingerprint(owned)
    assert (final["tables"], final["triggers"], final["sequences"]) == (69, 106, 13)
    assert final["instrument"] == baseline["instrument"]
    snapshots = final["rows"]["stock_cash_evidence_snapshots"]
    receipts = final["rows"]["stock_cash_evidence_receipts"]
    assert len(snapshots) == 2 and len(receipts) == 4
    assert (
        next(row for row in snapshots if row["id"] == first.semantic_digest)
        == (baseline["rows"]["stock_cash_evidence_snapshots"][0])
    )
    assert sorted(row["ordinal"] for row in receipts) == [1, 2, 3, 4]


def test_owned_stock_evidence_rr_readonly_get_never_collects_or_changes_any_private_row(
    owned, monkeypatch
):
    from laicai.market.providers import moutai_cash_evidence_collection as source

    value = fresh()
    write(owned, value)
    before = fingerprint(owned)
    monkeypatch.setattr(source, "collect", lambda *a, **k: pytest.fail("No collection on read"))
    with readonly(owned) as session:
        loaded = storage.load_evidence(session, storage.INSTRUMENT_ID)
        assert loaded.batch == value and loaded.receipt.ordinal == 1
        assert loaded.receipt.recorded_at >= datetime.fromisoformat(value.bundle.completed_at)
    assert fingerprint(owned) == before


def test_owned_stock_evidence_writer_requires_original_instrument_row_lock(owned):
    value = fresh()
    with Session(owned.engine) as holder, holder.begin():
        holder.scalar(
            select(Instrument).where(Instrument.id == storage.INSTRUMENT_ID).with_for_update()
        )
        with Session(owned.engine) as blocked:
            blocked.execute(text("SET LOCAL lock_timeout='100ms'"))
            with pytest.raises(DBAPIError):
                storage.publish(blocked, value)
            blocked.rollback()
    assert fingerprint(owned)["rows"] == {
        "stock_cash_evidence_snapshots": [],
        "stock_cash_evidence_receipts": [],
    }
    assert write(owned, value)["receipt_created"] is True


def test_owned_stock_evidence_update_delete_and_truncate_are_immutable(owned):
    write(owned, fresh())
    before = fingerprint(owned)
    statements = [
        operation.format(table=table)
        for table in ("stock_cash_evidence_snapshots", "stock_cash_evidence_receipts")
        for operation in ("UPDATE {table} SET payload=payload", "DELETE FROM {table}")
    ] + ["TRUNCATE stock_cash_evidence_snapshots, stock_cash_evidence_receipts"]
    for statement in statements:
        with Session(owned.engine) as session:
            with pytest.raises(DBAPIError):
                session.execute(text(statement))
            session.rollback()
    assert fingerprint(owned) == before
