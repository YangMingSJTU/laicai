"""Opt-in current0048 storage checks; no live source or financial admission.

These definitions run only in a newly created ownership-marked TEST database.
The owned lease is entered inside every actual test body, never a yield fixture:
body assertions must reach its unknown-retention boundary before cleanup.
Synthetic issuer evidence is not a normal collection or real-source proof.
"""

import json
import os
import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from current_schema_restore_checks import snapshot
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import insert, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_moutai_share_evidence_collection import bundle

from laicai.market import stock_share_evidence_read as reader
from laicai.market import stock_share_evidence_store as storage
from laicai.market.models import Instrument
from laicai.market.stock_share_evidence_cli import _PoolFailureWitness, _retained_context
from laicai.market.stock_share_evidence_contract import make
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.local_control import dispose_checked

FLAGS = ("LAICAI_STOCK_SHARE_EVIDENCE_PG_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_STOCK_SHARE_EVIDENCE_TEST_ADMIN_URL"
UNKNOWN = "STOCK_SHARE_EVIDENCE_PG_OUTCOME_UNCONFIRMED"
HEAD = "0048_stock_share_evidence"
SOURCE_FLAGS = (
    "MARKET_COLLECTION_ENABLED",
    "FUND_DISTRIBUTIONS_ENABLED",
    "FUND_PROFILES_ENABLED",
    "FUND_CASH_SOURCES_ENABLED",
    "STOCK_PROFILES_ENABLED",
    "STOCK_DAILY_DISPLAY_ENABLED",
    "STOCK_CASH_EVIDENCE_ENABLED",
    "STOCK_SHARE_EVIDENCE_ENABLED",
    "INCIDENT_MONITOR_ENABLED",
    "AUTH_ENABLED",
)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit new-owned stock share evidence PG and isolation flags required",
    ),
]


def admin_settings():
    try:
        url = make_url(os.environ.get(ADMIN, ""))
        valid = (
            all(os.environ.get(flag) == "1" for flag in FLAGS)
            and not any(key.upper().startswith("PG") for key in os.environ)
            and all(
                os.environ.get("LAICAI_" + name) in {None, "0", "false", "False"}
                for name in SOURCE_FLAGS
            )
            and url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_stock_share_evidence_admin")
            and bool(url.password)
            and not url.query
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("STOCK_SHARE_EVIDENCE_PG_ADMIN_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(os.environ[ADMIN]), static_dir=None, auth_enabled=False)


class OutcomeUnconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(self.code)


@contextmanager
def retained_lease(manager):
    """The actual body exception reaches the lease, with a fixed retention code."""
    with manager as lease:
        try:
            yield lease
        except BaseException as primary:
            # Preserve the original pytest assertion/interrupt and its traceback.
            # Never select retention from an arbitrary original .code value.
            try:
                vars(primary)["code"] = UNKNOWN
            except BaseException:
                raise OutcomeUnconfirmed() from None
            raise


def _dispose_owned_pool(engine, witness):
    # A checked-out connection is an unknown outcome even if dispose() returns.
    # Normal disposal closes only known checked-in pooled connections.
    try:
        released = engine.pool.checkedout() == 0
    except BaseException:
        released = False
    try:
        closed = dispose_checked(engine) is True
    except BaseException:
        closed = False
    try:
        observed = witness is not None and witness.finish() is True
    except BaseException:
        observed = False
    return released and closed and observed


def _confirm_no_other_clients(settings, expected_identity):
    """Probe after the original owned pool has closed, with an independent pool."""
    engine = witness = primary = None
    try:
        engine = create_database_engine(settings)
        witness = _PoolFailureWitness()
        witness.attach(engine)
        with _retained_context(engine.connect()) as opened:
            connection = opened.execution_options(isolation_level="REPEATABLE READ")
            with _retained_context(connection.begin()):
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
                identity = tuple(
                    connection.execute(
                        text(
                            "SELECT current_database(),d.oid::bigint,pg_get_userbyid(d.datdba),"
                            "d.datdba::bigint,shobj_description(d.oid,'pg_database'),"
                            "(pg_control_system()).system_identifier::text "
                            "FROM pg_database d WHERE d.datname=current_database()"
                        )
                    ).one()
                )
                assert identity == expected_identity
                assert (
                    connection.scalar(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE datname=current_database() "
                            "AND pid<>pg_backend_pid() AND backend_type='client backend'"
                        )
                    )
                    == 0
                )
    except BaseException as error:
        primary = error
    finally:
        if engine is not None and not _dispose_owned_pool(engine, witness) and primary is None:
            primary = OutcomeUnconfirmed()
    if primary is not None:
        raise primary from None


@contextmanager
def owned_db(record_property):
    """Entered inside each test body, not a pytest yield fixture."""
    with retained_lease(
        isolated_process_database(admin_settings(), preserve_on_error_codes=frozenset({UNKNOWN}))
    ) as lease:
        engine = witness = primary = None
        try:
            engine = create_database_engine(lease.settings)
            witness = _PoolFailureWitness()
            witness.attach(engine)
            with _retained_context(engine.connect()) as connection:
                identity = tuple(
                    connection.execute(
                        text(
                            "SELECT current_database(),d.oid::bigint,pg_get_userbyid(d.datdba),"
                            "d.datdba::bigint,shobj_description(d.oid,'pg_database'),"
                            "(pg_control_system()).system_identifier::text "
                            "FROM pg_database d WHERE d.datname=current_database()"
                        )
                    ).one()
                )
                assert len(identity) == 6 and identity[0] == lease.name and identity[2] == "laicai"
                assert type(identity[1]) is type(identity[3]) is int
                assert identity[1] > 0 and identity[3] > 0
                assert re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", identity[4])
                assert identity[5].isdecimal() and 0 < int(identity[5]) < 2**64
                assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
            before = snapshot(engine)
            record_property("owned_test_database", lease.name)
            record_property("owned_test_identity", json.dumps(identity))
            yield SimpleNamespace(
                engine=engine, identity=identity, before=before, settings=lease.settings
            )
            after = snapshot(engine)
            assert before["protection_and_sequences"] == after["protection_and_sequences"]
            assert len(after["logical"]) - 1 == 72
            for table in set(before["logical"]) - {
                "stock_share_evidence_snapshots",
                "stock_share_evidence_receipts",
            }:
                assert before["logical"][table] == after["logical"][table]
            assert engine.pool.checkedout() == 0
        except BaseException as error:
            primary = error
        finally:
            if engine is not None and not _dispose_owned_pool(engine, witness) and primary is None:
                primary = OutcomeUnconfirmed()
        if primary is not None:
            raise primary from None
        _confirm_no_other_clients(lease.settings, identity)


def sample(seconds=1, tag="A"):
    # Explicit synthetic fixed-issuer display evidence, never a source receipt.
    return make(bundle(start=storage.utc_now() - timedelta(seconds=seconds), tag=tag))


def publish(engine, value):
    with _retained_context(Session(engine)) as session, _retained_context(session.begin()):
        return storage.publish(session, value)


def read(engine):
    with _retained_context(engine.connect()) as opened:
        connection = opened.execution_options(isolation_level="REPEATABLE READ")
        with _retained_context(connection.begin()):
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            with _retained_context(Session(connection, autoflush=False)) as session:
                return reader.load_evidence(session, storage.INSTRUMENT_ID)


def test_empty_rr_read_and_actual_readonly_write_rejection(record_property):
    with owned_db(record_property) as env:
        before = snapshot(env.engine)
        assert read(env.engine)["state"] == "not_collected"
        with _retained_context(env.engine.connect()) as connection:
            with _retained_context(connection.begin()):
                connection.execute(text("SET TRANSACTION READ ONLY"))
                with pytest.raises(DBAPIError) as rejected, connection.begin_nested():
                    connection.execute(text("UPDATE instruments SET name=name"))
                assert rejected.value.orig.sqlstate == "25006"
        assert snapshot(env.engine) == before


@pytest.mark.parametrize(
    "table", ["stock_share_evidence_snapshots", "stock_share_evidence_receipts"]
)
@pytest.mark.parametrize("operation", ["UPDATE", "DELETE"])
def test_registered_evidence_rejects_update_delete_and_keeps_full_catalog(
    record_property, table, operation
):
    with owned_db(record_property) as env:
        publish(env.engine, sample())
        before = snapshot(env.engine)
        sql = f"UPDATE {table} SET id=id" if operation == "UPDATE" else f"DELETE FROM {table}"
        with pytest.raises(DBAPIError) as rejected, env.engine.begin() as connection:
            connection.execute(text(sql))
        assert rejected.value.orig.sqlstate == "P0001"
        assert snapshot(env.engine) == before


def test_truncate_of_the_linked_pair_is_rejected_and_catalog_is_fixed(record_property):
    with owned_db(record_property) as env:
        publish(env.engine, sample())
        before = snapshot(env.engine)
        with pytest.raises(DBAPIError) as rejected, env.engine.begin() as connection:
            connection.execute(
                text("TRUNCATE stock_share_evidence_snapshots,stock_share_evidence_receipts")
            )
        assert rejected.value.orig.sqlstate == "P0001"
        assert snapshot(env.engine) == before


def test_first_receipt_cannot_cross_to_another_snapshot_of_same_instrument(record_property):
    with owned_db(record_property) as env:
        value = sample(tag="B")
        publication = publish(env.engine, value)
        before = snapshot(env.engine)
        unused = "f" * 64 if publication["snapshot_id"] != "f" * 64 else "e" * 64
        with pytest.raises(DBAPIError) as rejected:
            with env.engine.begin() as connection:
                connection.execute(
                    insert(storage.Snapshot).values(
                        id=unused,
                        instrument_id=storage.INSTRUMENT_ID,
                        first_receipt_id=publication["receipt_id"],
                        started_at=value.bundle.started_at,
                        completed_at=value.bundle.completed_at,
                        payload=value.model_dump(mode="json"),
                    )
                )
        assert rejected.value.orig.sqlstate == "23503"
        assert rejected.value.orig.diag.constraint_name == "fk_stock_share_evidence_first_receipt"
        assert snapshot(env.engine) == before


def test_caller_rollback_never_publishes_partial_snapshot_or_receipt(record_property):
    class ControlledAbort(Exception):
        pass

    with owned_db(record_property) as env:
        before = snapshot(env.engine)
        with pytest.raises(ControlledAbort):
            with (
                _retained_context(Session(env.engine)) as session,
                _retained_context(session.begin()),
            ):
                storage.publish(session, sample())
                assert session.scalar(select(storage.Snapshot.id)) is not None
                assert session.scalar(select(storage.Receipt.id)) is not None
                raise ControlledAbort()
        assert snapshot(env.engine) == before


def test_first_batch_is_immutable_and_latest_source_clocks_are_independent(record_property):
    with owned_db(record_property) as env:
        original = sample(seconds=3)
        publish(env.engine, original)
        first = deepcopy(read(env.engine))
        publish(env.engine, sample(seconds=1))
        latest = read(env.engine)
        assert latest["snapshot_id"] == first["snapshot_id"]
        assert latest["first_receipt"] == first["first_receipt"]
        assert latest["latest_receipt"]["ordinal"] == 2
        assert latest["latest_receipt"]["id"] != first["latest_receipt"]["id"]
        assert (
            latest["evidence"]["report"]["received_at"]
            != first["evidence"]["report"]["received_at"]
        )
        assert reader.admit_read(latest) == latest


def test_normal_empty_downgrade_and_upgrade_preserve_original_catalog(record_property, monkeypatch):
    from pathlib import Path

    with owned_db(record_property) as env:
        before = snapshot(env.engine)
        config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
        with monkeypatch.context() as patch:
            patch.setenv("LAICAI_DATABASE_URL", env.settings.require_database_url())
            command.downgrade(config, "0047_calendar_receipts")
            with env.engine.connect() as connection:
                assert (
                    connection.scalar(text("SELECT version_num FROM alembic_version"))
                    == "0047_calendar_receipts"
                )
                assert connection.execute(
                    text(
                        "SELECT to_regclass('public.stock_share_evidence_snapshots'),"
                        "to_regclass('public.stock_share_evidence_receipts')"
                    )
                ).one() == (None, None)
            command.upgrade(config, HEAD)
        assert snapshot(env.engine) == before


def test_normal_nonempty_downgrade_refuses_without_changing_history(record_property, monkeypatch):
    from pathlib import Path

    with owned_db(record_property) as env:
        publish(env.engine, sample())
        before = snapshot(env.engine)
        config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
        with monkeypatch.context() as patch:
            patch.setenv("LAICAI_DATABASE_URL", env.settings.require_database_url())
            with pytest.raises(DBAPIError) as rejected:
                command.downgrade(config, "0047_calendar_receipts")
            assert rejected.value.orig.sqlstate == "P0001"
        assert snapshot(env.engine) == before


def test_cached_writer_identity_cannot_hide_committed_profile_withdrawal(record_property):
    with owned_db(record_property) as env:
        original = None
        primary = None
        try:
            with _retained_context(Session(env.engine)) as session:
                cached = session.get(Instrument, storage.INSTRUMENT_ID)
                original = deepcopy(cached.capabilities)
                withdrawn = deepcopy(original)
                withdrawn["profile"]["status"] = "disabled"
                with env.engine.begin() as connection:
                    connection.execute(
                        update(Instrument)
                        .where(Instrument.id == storage.INSTRUMENT_ID)
                        .values(capabilities=withdrawn)
                    )
                cached.name = "unsubmitted TEST display edit"
                with pytest.raises(storage.StockShareEvidenceStorageRejected, match="DISABLED"):
                    storage.publish(session, sample())
                assert cached.capabilities == original
                assert cached.name == "unsubmitted TEST display edit"
                # Session exit rolls back the unsubmitted local edit.
        except BaseException as error:
            primary = error
            raise
        finally:
            if original is not None:
                try:
                    with _retained_context(env.engine.begin()) as connection:
                        connection.execute(
                            update(Instrument)
                            .where(Instrument.id == storage.INSTRUMENT_ID)
                            .values(capabilities=original)
                        )
                except BaseException:
                    if primary is None:
                        raise
