"""Exact receipt/owned lifecycle boundaries; fake SQL only, no source or PG."""

import logging
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_calendar_receipt_store import NOW, calendar_row, capture, receipt_row

from laicai.market import calendar_receipt_read as read
from laicai.market import calendar_receipt_target as target
from laicai.market.collection import calendar_for_capture

IDENTITY = {
    "database": "laicai_test_calendar",
    "oid": 17001,
    "owner": "laicai_test_owner",
    "owner_oid": 17002,
    "marker": None,
    "system_identifier": "7412345678901234567",
}


class Settings:
    db_connect_timeout = 3

    def require_database_url(self):
        return "postgresql+psycopg://laicai_test_owner:TEST@127.0.0.1:15432/laicai_test_calendar"


class Result:
    def __init__(self, value):
        self.value = value

    def one(self):
        return self.value

    def scalar_one(self):
        return self.value

    def scalars(self):
        return self

    def all(self):
        return self.value

    def mappings(self):
        return self

    def one_or_none(self):
        return self.value


@pytest.fixture
def owned(monkeypatch):
    for key in tuple(__import__("os").environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    state = SimpleNamespace(
        events=[],
        receipt=receipt_row(capture()),
        calendar=calendar_row(calendar_for_capture(capture())),
        schema=read.SCHEMA_REVISION,
        table=True,
        identity=deepcopy(IDENTITY),
        body_error=None,
        exit_error=None,
        emit_at=None,
        disposed=True,
        identity_count=0,
        change_identity=False,
    )
    logger = logging.Logger("test.calendar.owned.pool")
    logger.propagate = False
    engine = SimpleNamespace(pool=SimpleNamespace(logger=logger))
    state.logger, state.engine = logger, engine

    @contextmanager
    def boundary(name):
        state.events.append(name + ":enter")
        try:
            yield
        finally:
            state.events.append(name + ":exit")
            if state.emit_at == name:
                logger.error("PRIVATE_DRIVER_TEXT")
            if state.exit_error == name:
                raise RuntimeError("PRIVATE_EXIT_TEXT")

    class Connection:
        def __enter__(self):
            self.cm = boundary("connection")
            self.cm.__enter__()
            return self

        def __exit__(self, *args):
            return self.cm.__exit__(*args)

        def begin(self):
            return boundary("transaction")

        def execute(self, statement):
            sql = str(statement)
            state.events.append(sql)
            if sql.startswith("SET "):
                return Result(None)
            if "transaction_read_only" in sql:
                return Result(("on", "repeatable read"))
            if "alembic_version" in sql:
                return Result([state.schema])
            if "to_regclass" in sql:
                return Result(state.table)
            assert "pg_control_system" in sql
            state.identity_count += 1
            identity = dict(state.identity)
            if state.change_identity and state.identity_count > 1:
                identity["oid"] += 1
            return Result(tuple(identity.values()) + (identity["owner"], identity["owner_oid"]))

    class Session:
        def __init__(self, *, bind, autoflush):
            assert isinstance(bind, Connection) and autoflush is False
            self.protected = 0

        def __enter__(self):
            self.cm = boundary("session")
            self.cm.__enter__()
            return self

        def __exit__(self, *args):
            return self.cm.__exit__(*args)

        @property
        @contextmanager
        def no_autoflush(self):
            self.protected += 1
            try:
                yield
            finally:
                self.protected -= 1

        def execute(self, statement):
            assert self.protected == 1
            sql = str(statement)
            assert sql.startswith("SELECT ") and "FOR UPDATE" not in sql
            state.events.append(sql)
            if state.body_error is not None:
                raise state.body_error
            if "market_calendar_collection_receipts" in sql:
                assert statement.compile().params == {"id_1": state.request_id}
                return Result(state.receipt)
            assert "calendar_snapshots" in sql
            return Result(state.calendar)

    def create(_):
        state.events.append("engine:create")
        return engine

    def dispose(value):
        assert value is engine
        state.events.append("engine:dispose")
        if state.emit_at == "dispose":
            logger.error("PRIVATE_POOL_CLOSE")
        return state.disposed

    state.request_id = state.receipt["id"]
    engine.connect = Connection
    monkeypatch.setattr(read, "create_database_engine", create)
    monkeypatch.setattr(read, "Session", Session)
    monkeypatch.setattr(read, "dispose_checked", dispose)
    monkeypatch.setattr(read, "_now", lambda: NOW + timedelta(seconds=10))
    return state


def test_exact_complete_detached_read_and_cleanup(owned):
    value = read.read_receipt(Settings(), receipt_id=owned.request_id)
    assert value["database_identity"] == IDENTITY
    assert value["receipt"]["payload"] == owned.receipt["payload"]
    assert len(value["calendar"]["sessions"]) > 200
    assert set(value["calendar"]) == set(owned.calendar)
    assert (
        value["receipt"]["registered_at_semantics"] == "database_insert_clock_not_commit_timestamp"
    )
    assert value["purpose"] == "retained_collection_evidence_only"
    assert value["financial_use"] == "not_approved_by_receipt"
    assert owned.events[-1] == "engine:dispose" and owned.logger.handlers == []
    value["calendar"]["sessions"].clear()
    assert owned.calendar["sessions"]


def test_preflight_reads_schema_and_identity_without_business_rows(owned):
    assert read.preflight_target(Settings()) == IDENTITY
    assert not any(event.startswith("SELECT calendar_snapshots.") for event in owned.events)
    assert not any(
        event.startswith("SELECT market_calendar_collection_receipts.") for event in owned.events
    )
    assert owned.logger.handlers == []


@pytest.mark.parametrize("field,value", [("schema", "0046"), ("table", False), ("table", 1)])
def test_preflight_rejects_old_or_unconfirmed_schema(owned, field, value):
    setattr(owned, field, value)
    with pytest.raises(read.ReadRejected):
        read.preflight_target(Settings())
    assert owned.events[-1] == "engine:dispose" and owned.logger.handlers == []


@pytest.mark.parametrize("part", ["receipt", "calendar", "payload", "extra_column"])
def test_bad_exact_originals_never_fall_back(owned, part):
    if part == "receipt":
        owned.receipt = None
    elif part == "calendar":
        owned.calendar["sessions"] = []
    elif part == "payload":
        owned.receipt["payload"]["stdout_sha256"] = "0" * 64
    else:
        owned.calendar["unsealed"] = True
    with pytest.raises(read.ReadRejected):
        read.read_receipt(Settings(), receipt_id=owned.request_id)
    assert owned.events[-1] == "engine:dispose"


@pytest.mark.parametrize("place", ["session", "transaction", "connection", "dispose"])
def test_swallowed_pool_error_anywhere_blocks_success(owned, place):
    owned.emit_at = place
    with pytest.raises(read.ReadRejected, match="CLEANUP_UNCONFIRMED"):
        read.read_receipt(Settings(), receipt_id=owned.request_id)
    assert owned.logger.handlers == [] and owned.events[-1] == "engine:dispose"


@pytest.mark.parametrize(
    "error", [read.ReadRejected("CALENDAR_RECEIPT_NOT_FOUND"), SystemExit(4), KeyboardInterrupt()]
)
@pytest.mark.parametrize("exit_at", ["session", "transaction", "connection"])
def test_original_primary_survives_context_and_cleanup_errors(owned, error, exit_at):
    owned.body_error, owned.exit_error, owned.disposed = error, exit_at, False
    with pytest.raises(BaseException) as caught:
        read.read_receipt(Settings(), receipt_id=owned.request_id)
    assert caught.value is error
    assert owned.events[-1] == "engine:dispose" and owned.logger.handlers == []


def test_identity_changes_and_dispose_false_are_not_success(owned):
    owned.change_identity = True
    with pytest.raises(read.ReadRejected):
        read.read_receipt(Settings(), receipt_id=owned.request_id)
    owned.change_identity, owned.disposed = False, False
    with pytest.raises(read.ReadRejected, match="CLEANUP_UNCONFIRMED"):
        read.read_receipt(Settings(), receipt_id=owned.request_id)


@pytest.mark.parametrize("action", ["attach", "detach", "close"])
def test_witness_install_remove_close_failure_blocks_success(owned, monkeypatch, action):
    if action == "attach":
        original = owned.logger.addHandler

        def fail(handler):
            original(handler)
            raise RuntimeError("PRIVATE")

        monkeypatch.setattr(owned.logger, "addHandler", fail)
    elif action == "detach":
        original = owned.logger.removeHandler

        def fail(handler):
            original(handler)
            raise RuntimeError("PRIVATE")

        monkeypatch.setattr(owned.logger, "removeHandler", fail)
    else:
        monkeypatch.setattr(
            read._PoolFailureWitness, "close", lambda self: (_ for _ in ()).throw(ValueError())
        )
    with pytest.raises(read.ReadRejected):
        read.read_receipt(Settings(), receipt_id=owned.request_id)
    assert owned.events[-1] == "engine:dispose" and owned.logger.handlers == []


def test_noop_witness_install_never_opens_connection(owned, monkeypatch):
    monkeypatch.setattr(owned.logger, "addHandler", lambda handler: None)
    with pytest.raises(read.ReadRejected):
        read.read_receipt(Settings(), receipt_id=owned.request_id)
    assert owned.events == ["engine:create", "engine:dispose"]


@pytest.mark.parametrize("place", ["detach", "close"])
def test_pool_error_during_witness_final_cleanup_is_still_unknown(owned, monkeypatch, place):
    if place == "detach":
        original = owned.logger.removeHandler

        def remove(handler):
            owned.logger.error("PRIVATE_DURING_REMOVE")
            original(handler)

        monkeypatch.setattr(owned.logger, "removeHandler", remove)
    else:
        original = read._PoolFailureWitness.close

        def close(handler):
            # Simulate a diagnostic already delivered to this owned witness.
            handler.emit(None)
            original(handler)

        monkeypatch.setattr(read._PoolFailureWitness, "close", close)
    with pytest.raises(read.ReadRejected, match="CLEANUP_UNCONFIRMED"):
        read.read_receipt(Settings(), receipt_id=owned.request_id)
    assert owned.logger.handlers == []


@pytest.mark.parametrize("value", [None, "latest", "A" * 64, "0" * 63, True])
def test_bad_receipt_id_rejected_before_engine(owned, value):
    with pytest.raises(read.ReadRejected, match="INPUT_REJECTED"):
        read.read_receipt(Settings(), receipt_id=value)
    assert owned.events == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("oid", True),
        ("owner_oid", False),
        ("marker", 1),
        ("system_identifier", "18446744073709551616"),
        ("database", "a/b"),
    ],
)
def test_six_identity_strict_types(field, value):
    changed = dict(IDENTITY, **{field: value})
    with pytest.raises(target.TargetRejected):
        target.admit_identity(changed)


def test_identity_exact_keys_and_copy():
    assert target.admit_identity(IDENTITY) == IDENTITY
    assert target.admit_identity(IDENTITY) is not IDENTITY
    with pytest.raises(target.TargetRejected):
        target.admit_identity(dict(IDENTITY, extra=True))


def test_target_rejects_pg_environment_and_query(owned, monkeypatch):
    assert target.validate_target(Settings()) == (IDENTITY["database"], IDENTITY["owner"])
    monkeypatch.setenv("PGOPTIONS", "PRIVATE")
    with pytest.raises(target.TargetRejected):
        target.validate_target(Settings())
    monkeypatch.delenv("PGOPTIONS")
    settings = Settings()
    settings.require_database_url = lambda: Settings().require_database_url() + "?sslmode=disable"
    with pytest.raises(target.TargetRejected):
        target.validate_target(settings)
