"""Staged pure guard boundaries: fake connections, no PostgreSQL or API."""

import copy
import importlib.util
import sys
from asyncio import CancelledError
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    Table,
    cast,
    func,
    literal,
    literal_column,
    select,
    text,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.sql import quoted_name
from sqlalchemy.types import UserDefinedType

SOURCE = Path(__file__).resolve().parents[1] / "src/laicai/platform/restore_preview_readonly.py"
SPEC = importlib.util.spec_from_file_location("staged_restore_preview_readonly", SOURCE)
guard = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = guard
SPEC.loader.exec_module(guard)

IDENTITY = {
    "database": "laicai_test_restore_" + "a" * 32,
    "oid": 16384,
    "owner": "laicai",
    "owner_oid": 10,
    "marker": "laicai-local-backup-restore:" + "a" * 32,
    "system_identifier": "7700030934112230640",
}
PRIVATE = "PRIVATE_DRIVER_CREDENTIAL"


class Base(DeclarativeBase):
    pass


class Row(Base):
    __tablename__ = "preview_rows"
    id: Mapped[int] = mapped_column(primary_key=True)
    value: Mapped[int]


class Result:
    def __init__(self, connection):
        self.connection = connection

    def mappings(self):
        return self

    def one(self):
        if self.connection.read_error:
            raise self.connection.read_error
        return copy.deepcopy(self.connection.actual)

    def close(self):
        self.connection.closed += 1
        if self.connection.close_error:
            raise self.connection.close_error


class Connection:
    def __init__(self, events):
        self.events, self.info, self.emitted = events, {}, []
        self.actual = {
            **IDENTITY,
            "connected_user": IDENTITY["owner"],
            "read_only": "on",
            "isolation": "repeatable read",
        }
        self.read_error = self.close_error = None
        self.closed = 0

    def exec_driver_sql(self, sql):
        returned = self.events["before_cursor_execute"](
            self, None, sql, (), SimpleNamespace(compiled=None), False
        )
        assert returned == (sql, ())
        self.emitted.append(sql)
        return Result(self)

    def execute(self, statement):
        self.events["before_execute"](self, statement, (), {}, {})
        compiled = statement.compile(dialect=postgresql.dialect())
        sql, parameters = str(compiled), compiled.params
        returned = self.events["before_cursor_execute"](
            self, None, sql, parameters, SimpleNamespace(compiled=compiled), False
        )
        assert returned == (sql, parameters)
        self.emitted.append(sql)
        return sql


@pytest.fixture
def installed(monkeypatch):
    events = {}

    def listen(engine, name, function, **options):
        assert name not in events
        if name == "before_cursor_execute":
            assert options == {"retval": True}
        else:
            assert not options
        events[name] = function

    monkeypatch.setattr(guard.event, "listen", listen)
    engine = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    guard.install_readonly_engine(engine, IDENTITY)
    return engine, events, Connection(events)


def test_install_connects_nothing_and_registers_actual_event_shapes(installed):
    _, events, connection = installed
    assert set(events) == {
        "before_execute",
        "before_cursor_execute",
        "set_connection_execution_options",
        "set_engine_execution_options",
        "begin",
        "commit",
        "rollback",
    }
    assert connection.emitted == []


def test_begin_enforces_real_mode_then_exact_reader_set_precedes_first_identity(installed):
    _, events, connection = installed
    events["begin"](connection)
    assert connection.emitted == [guard.TRANSACTION_SQL]
    for sql in guard.TRANSACTION_COMPATIBILITY:
        assert connection.execute(text(sql)) == sql
    connection.execute(select(Row).where(Row.value > 4))
    assert connection.emitted[3] == guard.IDENTITY_SQL
    assert connection.closed == 1
    connection.execute(select(func.count()).select_from(Row))
    assert connection.closed == 1


@pytest.mark.parametrize("ending", ["commit", "rollback"])
def test_every_transaction_rechecks_all_identity_even_on_same_connection(installed, ending):
    _, events, connection = installed
    events["begin"](connection)
    connection.execute(select(Row))
    events[ending](connection)
    events["begin"](connection)
    connection.actual["oid"] += 1
    with pytest.raises(guard.PreviewDatabaseError, match="IDENTITY_MISMATCH"):
        connection.execute(select(Row))
    assert sum(item == guard.IDENTITY_SQL for item in connection.emitted) == 2
    assert sum(item.startswith("SELECT preview_rows") for item in connection.emitted) == 1


@pytest.mark.parametrize(
    "key,value",
    [
        ("database", "another_database"),
        ("oid", 999),
        ("owner", "someone_else"),
        ("owner_oid", 999),
        ("marker", "laicai-local-backup-restore:" + "b" * 32),
        ("system_identifier", "7700030934112230641"),
        ("connected_user", "someone_else"),
    ],
)
def test_each_actual_identity_leaf_is_required_before_business_sql(installed, key, value):
    _, events, connection = installed
    connection.actual[key] = value
    events["begin"](connection)
    with pytest.raises(guard.PreviewDatabaseError, match="IDENTITY_MISMATCH"):
        connection.execute(select(Row))
    assert len(connection.emitted) == 2


@pytest.mark.parametrize("key,value", [("read_only", "off"), ("isolation", "read committed")])
def test_server_confirms_actual_readonly_and_repeatable_read(installed, key, value):
    _, events, connection = installed
    connection.actual[key] = value
    events["begin"](connection)
    with pytest.raises(guard.PreviewDatabaseError, match="READONLY_REQUIRED"):
        connection.execute(select(Row))


@pytest.mark.parametrize(
    "statement",
    [
        Row.__table__.insert().values(id=1, value=5),
        Row.__table__.update().values(value=5),
        Row.__table__.delete(),
        select(Row).with_for_update(),
        select(Row).with_for_update(read=True),
        select(Row).with_for_update(skip_locked=True),
        select(Row).where(text("value = 1")),
        select(literal_column("nextval('secret')")),
        select(func.nextval("sequence")),
        select(func.setval("sequence", 1)),
        select(func.set_config("transaction_read_only", "off", True)),
        select(func.pg_advisory_xact_lock(1)),
        select(func.pg_sleep(1)),
        select(func.public.count()),
        select(Row.id.op("= 1; DELETE FROM preview_rows; --")(1)),
        select(Row).prefix_with("INTO another_table"),
        select(Row).suffix_with("FOR UPDATE"),
        select(Row).add_cte(Row.__table__.delete().returning(Row.id).cte("deleted")),
    ],
)
def test_orm_writes_locks_side_effects_text_and_write_ctes_reject(installed, statement):
    _, events, connection = installed
    events["begin"](connection)
    with pytest.raises(guard.PreviewDatabaseError, match="SQL_REJECTED"):
        connection.execute(statement)
    assert connection.emitted == [guard.TRANSACTION_SQL]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1; DELETE FROM instruments",
        "SELECT nextval('some_sequence')",
        "SELECT * FROM instruments",
        "SELECT 1 FOR UPDATE",
        "WITH x AS (DELETE FROM x) SELECT 1",
        "CREATE TABLE x(a int)",
        "LOCK TABLE instruments IN ACCESS SHARE MODE",
        "SET TRANSACTION READ WRITE",
        "SET LOCAL transaction_read_only = off",
        "SET LOCAL TIME ZONE 'Asia/Shanghai'",
        "SET SESSION TIME ZONE 'UTC'",
        "SET LOCAL TIME ZONE 'UTC'; SELECT 1",
        "SET TRANSACTION ISOLATION LEVEL READ COMMITTED",
        "COMMIT",
        "BEGIN",
        "ROLLBACK",
        "COPY instruments TO STDOUT",
        "SELECT 1 -- approved prefix",
        "SELECT 1;",
    ],
)
def test_unknown_raw_sql_never_passes_by_select_prefix(installed, sql):
    _, events, connection = installed
    events["begin"](connection)
    with pytest.raises(guard.PreviewDatabaseError, match="SQL_REJECTED"):
        connection.exec_driver_sql(sql)
    assert connection.emitted == [guard.TRANSACTION_SQL]


def test_complete_fixed_raw_read_inventory_preserves_sql_and_binds_no_parameters(installed):
    _, events, connection = installed
    events["begin"](connection)
    for sql in guard.RAW_READ_SQL:
        connection.execute(text(sql))
        assert connection.emitted[-1] == sql
    assert connection.closed == 1


def test_existing_normal_health_reader_uses_only_admitted_literals(installed):
    from importlib.metadata import version

    from laicai.platform.health import SCHEMA_REVISION, database_health

    _, events, _ = installed

    class HealthResult:
        def __init__(self, value):
            self.value = value

        def one(self):
            return self.value

        def scalars(self):
            return self

        def all(self):
            return self.value

        def scalar(self):
            return self.value

    class HealthConnection(Connection):
        def __enter__(self):
            events["begin"](self)
            return self

        def __exit__(self, *args):
            events["rollback"](self)

        def execute(self, statement):
            sql = super().execute(statement)
            if sql == "SELECT 1":
                return HealthResult(1)
            if sql.startswith("SELECT to_regclass("):
                return HealthResult(("present",) * len(guard.HEALTH_TABLES))
            if sql == "SELECT version_num FROM alembic_version":
                return HealthResult([SCHEMA_REVISION])
            if sql == "SELECT value FROM platform_metadata WHERE key = 'queue_schema_version'":
                return HealthResult(version("procrastinate"))
            raise AssertionError("unexpected synthetic health result")

    connection = HealthConnection(events)
    assert database_health(SimpleNamespace(connect=lambda: connection)).status == "ready"
    assert connection.closed == 1


def test_structured_queries_support_orm_joins_aggregates_windows_and_read_cte(installed):
    _, events, connection = installed
    events["begin"](connection)
    rows = select(Row.id, func.row_number().over(order_by=Row.id).label("number")).cte("rows")
    connection.execute(select(rows.c.id).where(rows.c.number <= 20))
    connection.execute(select(func.max(Row.value), func.octet_length(cast(Row.value, Integer))))
    connection.execute(select(literal(PRIVATE)).where(Row.id.in_([1, 2])))
    assert connection.closed == 1


def test_unsafe_explicit_unquoted_identifier_and_custom_cast_cannot_emit_sql(installed):
    class Unsafe(UserDefinedType):
        def get_col_spec(self, **kwargs):
            return "integer); DELETE FROM instruments; --"

    _, events, connection = installed
    events["begin"](connection)
    table = Table(quoted_name("rows; DELETE FROM instruments", False), MetaData(), Column("id"))
    for statement in (select(table), select(cast(literal(1), Unsafe()))):
        with pytest.raises(guard.PreviewDatabaseError, match="SQL_REJECTED"):
            connection.execute(statement)


@pytest.mark.parametrize(
    "options",
    [
        {"isolation_level": "AUTOCOMMIT"},
        {"isolation_level": "READ COMMITTED"},
        {"postgresql_readonly": False},
        {"autocommit": True},
    ],
)
def test_execution_options_cannot_undo_guard(installed, options):
    engine, events, connection = installed
    for event, owner in (
        ("set_connection_execution_options", connection),
        ("set_engine_execution_options", engine),
    ):
        with pytest.raises(guard.PreviewDatabaseError, match="READONLY_REQUIRED"):
            events[event](owner, options)
    events["set_connection_execution_options"](connection, {"isolation_level": "REPEATABLE READ"})


def test_driver_failure_diagnostic_is_closed_and_cancellation_keeps_original(installed):
    _, events, connection = installed
    events["begin"](connection)
    connection.read_error = RuntimeError(PRIVATE)
    with pytest.raises(guard.PreviewDatabaseError) as observed:
        connection.execute(select(Row))
    assert PRIVATE not in str(observed.value)
    connection.read_error = CancelledError()
    with pytest.raises(CancelledError) as cancelled:
        connection.execute(select(Row))
    assert cancelled.value is connection.read_error


def test_result_cleanup_unknown_retains_original_interruption(installed):
    _, events, connection = installed
    events["begin"](connection)
    connection.read_error, connection.close_error = CancelledError(), RuntimeError(PRIVATE)
    with pytest.raises(BaseExceptionGroup) as observed:
        connection.execute(select(Row))
    assert observed.value.exceptions[0] is connection.read_error
    assert isinstance(observed.value.exceptions[1], guard.PreviewDatabaseError)
    assert PRIVATE not in str(observed.value.exceptions[1])


@pytest.mark.parametrize(
    "change",
    [
        {"extra": True},
        {"oid": True},
        {"owner_oid": 0},
        {"database": "database;DROP"},
        {"marker": "laicai-process-smoke-owner:" + "a" * 32},
        {"system_identifier": "18446744073709551616"},
    ],
)
def test_invalid_identity_rejects_before_event_install(monkeypatch, change):
    calls = []
    monkeypatch.setattr(guard.event, "listen", lambda *args, **kwargs: calls.append(args))
    with pytest.raises(guard.PreviewDatabaseError, match="IDENTITY_INVALID"):
        guard.install_readonly_engine(SimpleNamespace(), {**IDENTITY, **change})
    assert calls == []


def test_duplicate_install_same_identity_is_idempotent_and_other_identity_rejected(installed):
    engine, _, _ = installed
    guard.install_readonly_engine(engine, dict(IDENTITY))
    with pytest.raises(guard.PreviewDatabaseError, match="IDENTITY_MISMATCH"):
        guard.install_readonly_engine(engine, {**IDENTITY, "oid": 999})


def test_unattested_connection_and_late_set_never_gain_read_authority(installed):
    _, events, connection = installed
    with pytest.raises(guard.PreviewDatabaseError, match="READONLY_REQUIRED"):
        connection.exec_driver_sql("SELECT 1")
    events["begin"](connection)
    connection.execute(select(Row))
    with pytest.raises(guard.PreviewDatabaseError, match="READONLY_REQUIRED"):
        connection.execute(text(guard.TRANSACTION_SQL))


def test_static_diagnostic_rejects_unhashable_custom_code():
    assert str(guard.PreviewDatabaseError({"secret": PRIVATE})) == (
        "RESTORE_PREVIEW_DATABASE_REJECTED"
    )
