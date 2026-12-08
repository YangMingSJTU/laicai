"""Pure fake-driver cases, never PostgreSQL connections or child processes."""

import copy
import hashlib
import re
from asyncio import CancelledError
from dataclasses import replace

import pytest
from pydantic import SecretStr

from laicai.platform import local_backup_database as database
from laicai.platform.config import Settings
from laicai.platform.local_backup_contract import canonical, digest

PRIVATE = "PRIVATE_DATABASE_PASSWORD_OR_ERROR"
RESTORE_ID = "a" * 32
MARKER = "laicai-local-backup-restore:" + RESTORE_ID
TARGET_NAME = "laicai_test_restore_" + RESTORE_ID
TABLES = sorted(
    [
        "alembic_version",
        "stock_cash_evidence_snapshots",
        "stock_cash_evidence_receipts",
        "market_calendar_collection_receipts",
        "stock_share_evidence_snapshots",
        "stock_share_evidence_receipts",
        "platform_operation_audit_events",
        "platform_sensitive_access_events",
        "intraday_quotes",
        "intraday_rules",
        "intraday_events",
        "intraday_commands",
        "intraday_runtime",
        *[f"table_{index:02}" for index in range(66)],
    ]
)
LOCALE = {
    "encoding": "UTF8",
    "collate": "C",
    "ctype": "C",
    "provider": "c",
    "locale": None,
    "icu_rules": None,
    "collation_version": None,
}


def settings(name="laicai_test_source", user="laicai"):
    return Settings(
        database_url=SecretStr(f"postgresql+psycopg://{user}:{PRIVATE}@127.0.0.1:15499/{name}")
    )


def compact(value):
    return " ".join((value.as_string(None) if hasattr(value, "as_string") else value).split())


class Result:
    def __init__(self, rows, connection):
        self.rows, self.connection = rows, connection

    def fetchall(self):
        return copy.deepcopy(self.rows)

    def close(self):
        self.connection.events.append("cursor.close")
        if self.connection.cursor_close_error:
            raise self.connection.cursor_close_error


class RowCursor:
    def __init__(self, connection):
        self.connection, self.offset, self.table = connection, 0, None

    def execute(self, query):
        text = compact(query)
        assert 'COLLATE "C"' in text
        self.connection.queries.append((text, None))
        self.table = re.search(r'public\."([a-z_0-9]+)"', text)[1]
        self.connection.events.append("rows.execute:" + self.table)
        if self.connection.row_execute_error:
            raise self.connection.row_execute_error

    def fetchmany(self, size):
        self.connection.events.append("rows.fetch:" + self.table)
        self.connection.hook("fetch", self.table)
        values = self.connection.data[self.table]
        batch = values[self.offset : self.offset + size]
        self.offset += len(batch)
        return [(row,) for row in batch]

    def close(self):
        self.connection.events.append("rows.close")
        if self.connection.row_close_error:
            raise self.connection.row_close_error


class Connection:
    def __init__(self, name="laicai_test_source", *, oid=1234, marker=None, user="laicai"):
        self.name, self.oid, self.marker, self.user = name, oid, marker, user
        self.owner, self.system, self.version = user, "12345678901234567890", 170011
        self.locale = copy.deepcopy(LOCALE)
        self.tables = list(TABLES)
        self.data = {name: ['{"synthetic":1}'] for name in self.tables}
        self.catalog = {
            "types": [
                (
                    "procrastinate_job_event_type",
                    "e",
                    "laicai",
                    None,
                    ["deferred", "started", "failed"],
                    [],
                    None,
                    None,
                ),
                (
                    "procrastinate_job_status",
                    "e",
                    "laicai",
                    None,
                    ["todo", "doing", "succeeded"],
                    [],
                    None,
                    None,
                ),
                (
                    "procrastinate_job_to_defer_v1",
                    "c",
                    "laicai",
                    None,
                    [],
                    [
                        {
                            "ordinal": 1,
                            "name": "queue_name",
                            "type": "character varying",
                            "collation": "pg_catalog.default",
                            "dimensions": 0,
                            "not_null": False,
                            "identity": "",
                            "generated": "",
                            "storage": "x",
                            "compression": "",
                        }
                    ],
                    "p",
                    None,
                ),
            ],
            "relations": [
                (
                    name,
                    "r",
                    "p",
                    "laicai",
                    None,
                    False,
                    False,
                    "d",
                    None,
                    "default",
                    "pg_database_owner",
                    None,
                )
                for name in self.tables
            ],
            "columns": [
                (name, 1, "id", "text", True, "", "", None, None, 0, "x", "")
                for name in self.tables
            ],
            "constraints": [
                (
                    "table_00",
                    "ck",
                    "c",
                    "CHECK ((id = ANY ((ARRAY['a'::character varying, "
                    "'b'::character varying])::text[])))",
                    True,
                    False,
                    False,
                )
            ],
            "indexes": [("table_00", "ix", "CREATE INDEX ix ON table_00 (id)", True, True, True)],
            "functions": [
                (
                    "fn",
                    "",
                    "CREATE FUNCTION fn() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN END'",
                    "laicai",
                    None,
                )
            ],
            "triggers": [
                (
                    self.tables[index % len(self.tables)],
                    f"trigger_{index:03}",
                    f"CREATE TRIGGER t{index}",
                    "O",
                )
                for index in range(129)
            ],
            "sequences": [
                (
                    f"seq_{index}",
                    "bigint",
                    "1",
                    "1",
                    "9223372036854775807",
                    "1",
                    "1",
                    False,
                    "laicai",
                    "p",
                    None,
                    [{"schema": "public", "table": "table_00", "column": "id", "dependency": "a"}],
                )
                for index in range(15)
            ],
        }
        self.transaction = ("on", "repeatable read")
        self.revisions = [(database.SCHEMA_REVISION,)]
        self.snapshot = "00000003-0000001B-1"
        self.supported = (0,) * database.SUPPORTED_COUNTER_COUNT
        self.empty = (0, 0, 0, 0)
        self.other_backends = []
        self.activity_rows = None
        self.exists = []
        self.queries, self.events = [], []
        self.closed = self.rolled_back = False
        self.close_error = self.rollback_error = self.cursor_close_error = None
        self.row_close_error = self.row_execute_error = None
        self.hook = lambda stage, text: None

    def execute(self, query, parameters=None):
        text = compact(query)
        self.queries.append((text, parameters))
        self.events.append("query:" + text)
        self.hook("query", text)
        if text.startswith("SELECT set_config("):
            return Result([(parameters[0], parameters[2])], self)
        if text.startswith("SET "):
            return Result([], self)
        if text == compact(database.IDENTITY_SQL):
            return Result(
                [
                    (
                        self.system,
                        self.oid,
                        self.name,
                        self.user,
                        self.owner,
                        self.version,
                        self.marker,
                        *self.locale.values(),
                    )
                ],
                self,
            )
        if text == database.TRANSACTION_SQL:
            return Result([self.transaction], self)
        if text == database.REVISION_SQL:
            return Result(self.revisions, self)
        if text == compact(database.TABLES_SQL):
            return Result([(name,) for name in self.tables], self)
        if text == compact(database.SUPPORTED_SQL):
            return Result([self.supported], self)
        if text == compact(database.EMPTY_SQL):
            return Result([self.empty], self)
        if text == database.CLEAR_ACTIVITY_SQL:
            return Result([(None,)], self)
        if text == compact(database.FOREIGN_SESSIONS_SQL):
            assert parameters == (self.oid,)
            assert "pid<>pg_backend_pid()" in text
            assert "backend_type='client backend' OR backend_type IS NULL" in text
            rows = self.activity_rows
            if rows is None:
                rows = [(sum(kind in ("client backend", None) for kind in self.other_backends),)]
            return Result(rows, self)
        if text == "SELECT pg_export_snapshot()":
            self.events.append("snapshot.exported")
            return Result([(self.snapshot,)], self)
        if text == "SELECT oid FROM pg_database WHERE datname=%s":
            return Result(self.exists, self)
        if text.startswith("CREATE DATABASE ") or text.startswith("COMMENT ON DATABASE "):
            return Result([], self)
        for key, statement in database.CATALOG_SQL.items():
            if text == compact(statement):
                return Result(self.catalog[key], self)
        raise AssertionError("Unknown SQL in fake driver: " + text)

    def cursor(self, *, name):
        assert name == "local_backup_rows"
        return RowCursor(self)

    def rollback(self):
        self.events.append("rollback")
        self.rolled_back = True
        if self.rollback_error:
            raise self.rollback_error

    def close(self):
        self.events.append("connection.close")
        self.closed = True
        if self.close_error:
            raise self.close_error


class Factory:
    def __init__(self, *connections):
        self.connections, self.calls = list(connections), []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if not self.connections:
            raise AssertionError("Unexpected connection")
        return self.connections.pop(0)


def capture(connection=None):
    connection = connection or Connection()
    with database.source_snapshot(
        settings(connection.name, connection.user),
        deadline=120,
        connect=Factory(connection),
        monotonic=lambda: 0,
    ) as value:
        return value


def target_fixture():
    original = capture()
    identity = replace(
        original.actual_identity, database_name=TARGET_NAME, database_oid=4321, marker=MARKER
    )
    return original, database.OwnedRestoreTarget(
        settings(TARGET_NAME), MARKER, 4321, identity, TARGET_NAME, "laicai"
    )


def target_connection(**updates):
    connection = Connection(TARGET_NAME, oid=4321, marker=MARKER)
    for name, value in updates.items():
        setattr(connection, name, value)
    return connection


@pytest.fixture(autouse=True)
def no_inherited_pg_overrides(monkeypatch):
    import os

    for key in list(os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)


def test_source_snapshot_is_rr_read_only_holds_export_through_body_and_confirms_close():
    connection = Connection()
    factory = Factory(connection)
    with database.source_snapshot(
        settings(), deadline=120, connect=factory, monotonic=lambda: 0
    ) as value:
        assert not connection.closed and not connection.rolled_back
        assert value.snapshot_id == connection.snapshot
        assert value.test_scope is True and value.logical["test_scope"] is True
        assert value.source.database_identity == digest(
            {
                "contract": "local-backup-database-identity/v1",
                "system_identifier": connection.system,
                "oid": connection.oid,
                "name": connection.name,
            }
        )
        assert value.source.role_identity == digest(
            {"contract": "local-backup-role-identity/v1", "role": "laicai"}
        )
        assert value.source.schema_revision == database.SCHEMA_REVISION
        assert len(value.logical["fingerprint"]["tables"]) == 79
        assert connection.events.index("snapshot.exported") < next(
            index
            for index, event in enumerate(connection.events)
            if event.startswith("rows.execute")
        )
        connection.events.append("owned.dump.exit_confirmed")
    assert connection.events[-3:] == ["owned.dump.exit_confirmed", "rollback", "connection.close"]
    assert factory.calls[0]["options"] == "-c statement_timeout=3000 -c lock_timeout=1000"
    assert factory.calls[0]["autocommit"] is False
    assert factory.calls[0]["connect_timeout"] == 3
    wire = canonical(value.logical)
    assert (
        PRIVATE.encode() not in wire
        and b"current_user" not in wire
        and b"system_identifier" not in wire
    )


@pytest.mark.parametrize(
    "name,scope",
    [
        ("laicai_test_source", True),
        ("test", True),
        ("laicai_TEST_source", True),
        ("laicai_testing_source", False),
        ("laicai_local", False),
    ],
)
def test_source_scope_uses_actual_whole_database_segment(name, scope):
    assert capture(Connection(name)).test_scope is scope


@pytest.mark.parametrize("component", list(database.CATALOG_SQL))
def test_every_static_component_changes_hash(component):
    first, second = Connection(), Connection()
    rows = [list(row) for row in second.catalog[component]]
    index = {
        "types": 4,
        "relations": 4,
        "columns": 7,
        "constraints": 3,
        "indexes": 2,
        "functions": 2,
        "triggers": 2,
        "sequences": 6,
    }[component]
    rows[0][index] = "ALTERED" if component != "sequences" else "2"
    second.catalog[component] = rows
    left, right = capture(first).logical, capture(second).logical
    assert (
        left["fingerprint"]["components"][component]["sha256"]
        != right["fingerprint"]["components"][component]["sha256"]
    )


def test_rows_use_length_framing_counts_and_no_sequence_values():
    connection = Connection()
    connection.data["table_00"] = ["a", "bc"]
    value = capture(connection)
    expected = hashlib.sha256()
    for raw in (b"a", b"bc"):
        expected.update(len(raw).to_bytes(8, "big"))
        expected.update(raw)
    assert value.logical["fingerprint"]["tables"]["table_00"] == {
        "count": 2,
        "sha256": expected.hexdigest(),
    }
    changed = Connection()
    changed.data["table_00"] = ["ab", "c"]
    assert (
        capture(changed).logical["fingerprint"]["tables"]["table_00"]["sha256"]
        != expected.hexdigest()
    )
    queries = " ".join(text for text, _ in connection.queries)
    assert "last_value" not in queries and "is_called" not in queries
    assert "pg_sequence" in queries and "SET LOCAL extra_float_digits TO 3" in queries
    assert "SET LOCAL TIME ZONE 'UTC'" in queries


@pytest.mark.parametrize("index", range(database.SUPPORTED_COUNTER_COUNT))
def test_each_unsupported_shape_counter_fails_closed(index):
    connection = Connection()
    counts = list(connection.supported)
    counts[index] = 1
    connection.supported = tuple(counts)
    with pytest.raises(database.LocalBackupDatabaseError, match="DATABASE_SCHEMA_REJECTED"):
        capture(connection)
    assert connection.closed and connection.rolled_back


@pytest.mark.parametrize(
    "change",
    [
        "version",
        "revision",
        "count",
        "duplicate",
        "order",
        "disabled",
        "sequence",
        "locale",
        "readonly",
        "snapshot",
        "user",
        "oid",
        "system",
    ],
)
def test_bad_source_identity_structure_and_transaction_are_closed(change):
    connection = Connection()
    if change == "version":
        connection.version = 180000
    elif change == "revision":
        connection.revisions = [("0042_fund_cash_recovery",)]
    elif change == "count":
        connection.tables.pop()
    elif change == "duplicate":
        connection.tables[-1] = connection.tables[-2]
    elif change == "order":
        connection.tables.reverse()
    elif change == "disabled":
        connection.catalog["triggers"][0] = (*connection.catalog["triggers"][0][:-1], "D")
    elif change == "sequence":
        connection.catalog["sequences"].pop()
    elif change == "locale":
        connection.locale["encoding"] = "SQL_ASCII"
    elif change == "readonly":
        connection.transaction = ("off", "read committed")
    elif change == "snapshot":
        connection.snapshot = PRIVATE
    elif change == "user":
        connection.user = "another_role"
    elif change == "oid":
        connection.oid = True
    elif change == "system":
        connection.system = "0"
    with pytest.raises(database.LocalBackupDatabaseError) as rejected:
        with database.source_snapshot(
            settings(), deadline=120, connect=Factory(connection), monotonic=lambda: 0
        ):
            pass
    assert str(rejected.value).startswith("LOCAL_BACKUP_") and PRIVATE not in str(rejected.value)
    assert connection.closed


@pytest.mark.parametrize(
    "primary", [ValueError(PRIVATE), KeyboardInterrupt(PRIVATE), SystemExit(PRIVATE)]
)
def test_body_primary_object_wins_rollback_and_connection_close_errors(primary):
    connection = Connection()
    connection.close_error = RuntimeError(PRIVATE)
    connection.rollback_error = KeyboardInterrupt("SECONDARY")
    with pytest.raises(type(primary)) as caught:
        with database.source_snapshot(
            settings(), deadline=120, connect=Factory(connection), monotonic=lambda: 0
        ):
            raise primary
    assert caught.value is primary
    assert connection.closed and connection.rolled_back
    assert primary.backup_cleanup_unconfirmed is True


@pytest.mark.parametrize(
    "failure", ["close", "rollback", "cursor", "row_cursor", "query", "row_query"]
)
def test_unconfirmed_or_failed_driver_phases_never_report_snapshot_success(failure):
    connection = Connection()
    if failure == "close":
        connection.close_error = RuntimeError(PRIVATE)
    elif failure == "rollback":
        connection.rollback_error = RuntimeError(PRIVATE)
    elif failure == "cursor":
        connection.cursor_close_error = RuntimeError(PRIVATE)
    elif failure == "row_cursor":
        connection.row_close_error = RuntimeError(PRIVATE)
    elif failure == "row_query":
        connection.row_execute_error = RuntimeError(PRIVATE)
    else:

        def hook(stage, text):
            if text == compact(database.IDENTITY_SQL):
                raise RuntimeError(PRIVATE)

        connection.hook = hook
    with pytest.raises(database.LocalBackupDatabaseError) as caught:
        capture(connection)
    assert PRIVATE not in str(caught.value)
    assert connection.closed


def test_model_body_primary_is_preserved_over_cursor_close(monkeypatch):
    connection = Connection()
    original = KeyboardInterrupt(PRIVATE)
    connection.row_execute_error, connection.row_close_error = original, SystemExit("SECONDARY")
    with pytest.raises(KeyboardInterrupt) as caught:
        capture(connection)
    assert caught.value is original and connection.closed


def test_logical_full_tree_roundtrips_no_implicit_defaults_and_duplicate_bytes_reject():
    logical = capture().logical
    assert database.admit_logical(logical) == logical
    assert database.admit_logical(canonical(logical)) == logical
    changed = database.admit_logical(logical)
    changed["test_scope"] = False
    assert logical["test_scope"] is True
    repeated = canonical(logical).replace(b'"pg_major":17', b'"pg_major":17,"pg_major":17')
    with pytest.raises(database.LocalBackupDatabaseError, match="LOGICAL_INVALID"):
        database.admit_logical(repeated)


@pytest.mark.parametrize(
    "kind",
    [
        "extra",
        "missing",
        "scope",
        "major",
        "tablecount",
        "noalembic",
        "tablename",
        "component",
        "triggercount",
        "sequencecount",
        "digest",
        "count_bool",
        "negative",
        "oversize",
        "nan",
    ],
)
def test_logical_rejects_partial_or_polluted_data_before_a_restore_target_exists(kind, monkeypatch):
    logical = copy.deepcopy(capture().logical)
    if kind == "extra":
        logical["path"] = PRIVATE
    elif kind == "missing":
        del logical["test_scope"]
    elif kind == "scope":
        logical["test_scope"] = 1
    elif kind == "major":
        logical["pg_major"] = True
    elif kind == "tablecount":
        logical["fingerprint"]["tables"].pop("table_00")
    elif kind == "noalembic":
        logical["fingerprint"]["tables"]["replacement"] = logical["fingerprint"]["tables"].pop(
            "alembic_version"
        )
    elif kind == "tablename":
        logical["fingerprint"]["tables"]["unsafe;drop"] = logical["fingerprint"]["tables"].pop(
            "table_00"
        )
    elif kind == "component":
        del logical["fingerprint"]["components"]["functions"]
    elif kind == "triggercount":
        logical["fingerprint"]["components"]["triggers"]["count"] = 99
    elif kind == "sequencecount":
        logical["fingerprint"]["components"]["sequences"]["count"] = 12
    elif kind == "digest":
        logical["fingerprint"]["tables"]["table_00"]["sha256"] = "A" * 64
    elif kind == "count_bool":
        logical["fingerprint"]["tables"]["table_00"]["count"] = True
    elif kind == "negative":
        logical["fingerprint"]["tables"]["table_00"]["count"] = -1
    elif kind == "oversize":
        monkeypatch.setattr(database, "MAX_LOGICAL_BYTES", 1)
    elif kind == "nan":
        logical["fingerprint"]["tables"]["table_00"]["count"] = float("nan")
    with pytest.raises(database.LocalBackupDatabaseError, match="LOGICAL_INVALID"):
        database.admit_logical(logical)


@pytest.mark.parametrize("deadline", [True, None, -1, 0, 120.00001, float("nan"), float("inf")])
def test_bad_absolute_deadline_does_not_connect(deadline):
    factory = Factory()
    with pytest.raises(database.LocalBackupDatabaseError, match="CLOCK_INVALID"):
        with database.source_snapshot(
            settings(), deadline=deadline, connect=factory, monotonic=lambda: 0
        ):
            pass
    assert factory.calls == []


@pytest.mark.parametrize("phase", ["query", "fetch", "close", "regression"])
def test_query_and_fetch_expiry_regression_and_drain_charge_original_budget(phase):
    now = [0.0]
    connection = Connection()

    def hook(stage, text):
        if (phase == "query" and text == compact(database.IDENTITY_SQL)) or (
            phase == "fetch" and stage == "fetch"
        ):
            now[0] = 121.0
        if phase == "regression" and text == compact(database.IDENTITY_SQL):
            now[0] = -1.0

    connection.hook = hook
    with pytest.raises(database.LocalBackupDatabaseError) as rejected:
        with database.source_snapshot(
            settings(), deadline=120, connect=Factory(connection), monotonic=lambda: now[0]
        ):
            if phase == "close":
                now[0] = 120
    assert rejected.value.code in {
        "LOCAL_BACKUP_DATABASE_TIMEOUT",
        "LOCAL_BACKUP_DATABASE_CLOCK_INVALID",
    }
    assert connection.closed


def test_timeouts_use_remaining_budget_for_each_query_not_a_fresh_window():
    now = [119.5]
    connection = Connection()
    with database.source_snapshot(
        settings(), deadline=120, connect=Factory(connection), monotonic=lambda: now[0]
    ):
        pass
    calls = [
        parameters
        for query, parameters in connection.queries
        if query.startswith("SELECT set_config(")
    ]
    assert calls and all(
        int(parameters[0]) <= 500 and int(parameters[2]) <= 500 for parameters in calls
    )


def test_source_normal_errors_have_closed_code_and_no_credentials(monkeypatch):
    def fail(**kwargs):
        raise RuntimeError(PRIVATE)

    with pytest.raises(database.LocalBackupDatabaseError) as rejected:
        with database.source_snapshot(settings(), deadline=120, connect=fail, monotonic=lambda: 0):
            pass
    assert str(rejected.value) == "LOCAL_BACKUP_DATABASE_CONNECT_UNCONFIRMED"
    assert PRIVATE not in str(rejected.value)
    monkeypatch.setenv("PGOPTIONS", PRIVATE)
    with pytest.raises(database.LocalBackupDatabaseError, match="TARGET_INVALID"):
        capture()


def test_create_restore_target_uses_only_precommitted_id_template0_owner_marker_and_close():
    source = capture().source
    admin, target = Connection("postgres"), target_connection()
    factory = Factory(admin, target)
    result = database.create_restore_target(
        settings("postgres"),
        source=source,
        test_scope=True,
        restore_id=RESTORE_ID,
        deadline=120,
        connect=factory,
        monotonic=lambda: 0,
    )
    assert result.name == TARGET_NAME and result.marker == MARKER and result.oid == 4321
    assert result.settings.require_database_url().endswith("/" + TARGET_NAME)
    assert admin.closed and target.closed
    statements = [query for query, _ in admin.queries]
    assert (
        'CREATE DATABASE "' + TARGET_NAME + '" WITH TEMPLATE template0 OWNER "laicai"' in statements
    )
    assert any(
        query.startswith('COMMENT ON DATABASE "' + TARGET_NAME + '" IS ') and MARKER in query
        for query in statements
    )
    assert not any(
        "DROP " in query or "FORCE" in query or "alembic" in query for query in statements
    )
    assert factory.calls[0]["autocommit"] is True and factory.calls[1]["autocommit"] is False


@pytest.mark.parametrize("kind", ["not_postgres", "bad_id", "scope_bool", "role", "exists"])
def test_create_refuses_unadmitted_inputs_without_adopting_or_creating(kind):
    source = capture().source
    admin = Connection("postgres", user="other" if kind == "role" else "laicai")
    if kind == "exists":
        admin.exists = [(4321,)]
    kwargs = {
        "source": source,
        "test_scope": True,
        "restore_id": RESTORE_ID,
        "deadline": 120,
        "connect": Factory(admin),
        "monotonic": lambda: 0,
    }
    if kind == "bad_id":
        kwargs["restore_id"] = "not-random-id"
    if kind == "scope_bool":
        kwargs["test_scope"] = 1
    admin_settings = settings("not_postgres" if kind == "not_postgres" else "postgres", admin.user)
    with pytest.raises(database.LocalBackupDatabaseError):
        database.create_restore_target(admin_settings, **kwargs)
    assert not any(query.startswith("CREATE DATABASE") for query, _ in admin.queries)


@pytest.mark.parametrize("phase", ["create", "comment", "close", "nonempty"])
def test_ambiguous_create_keeps_preknown_name_marker_and_never_drops(phase):
    source = capture().source
    admin, target = Connection("postgres"), target_connection()

    def hook(stage, text):
        if (phase == "create" and text.startswith("CREATE DATABASE")) or (
            phase == "comment" and text.startswith("COMMENT ON DATABASE")
        ):
            raise RuntimeError(PRIVATE)

    admin.hook = hook
    if phase == "close":
        admin.close_error = RuntimeError(PRIVATE)
    if phase == "nonempty":
        target.empty = (1, 0, 0, 0)
    with pytest.raises(
        database.LocalBackupDatabaseError, match="RESTORE_TARGET_UNCONFIRMED"
    ) as caught:
        database.create_restore_target(
            settings("postgres"),
            source=source,
            test_scope=True,
            restore_id=RESTORE_ID,
            deadline=120,
            connect=Factory(admin, target),
            monotonic=lambda: 0,
        )
    assert caught.value.target_name == TARGET_NAME and caught.value.marker == MARKER
    assert PRIVATE not in str(caught.value)
    assert not any(
        "DROP " in query or "FORCE" in query for query, _ in [*admin.queries, *target.queries]
    )


def test_create_primary_baseexception_survives_admin_close_and_still_binds_target():
    source = capture().source
    primary = KeyboardInterrupt(PRIVATE)
    admin = Connection("postgres")
    admin.close_error = RuntimeError("SECONDARY")

    def hook(stage, text):
        if text.startswith("CREATE DATABASE"):
            raise primary

    admin.hook = hook
    with pytest.raises(KeyboardInterrupt) as caught:
        database.create_restore_target(
            settings("postgres"),
            source=source,
            test_scope=True,
            restore_id=RESTORE_ID,
            deadline=120,
            connect=Factory(admin),
            monotonic=lambda: 0,
        )
    assert caught.value is primary and primary.target_name == TARGET_NAME and admin.closed


def test_guard_covers_restore_but_verification_uses_a_new_rr_connection():
    source, target = target_fixture()
    guard, restored = target_connection(), target_connection()
    factory = Factory(guard, restored)
    with database.restore_target_guard(
        target, expected_source=source.source, deadline=90, connect=factory, monotonic=lambda: 0
    ) as admitted:
        assert admitted is target.settings and not guard.closed
        guard.events.append("restore.original_handle.exit_confirmed")
    assert guard.closed and guard.events[-3:] == [
        "restore.original_handle.exit_confirmed",
        "rollback",
        "connection.close",
    ]
    result = database.verify_restore_target(
        target,
        expected_source=source.source,
        expected_logical=source.logical,
        deadline=120,
        connect=factory,
        monotonic=lambda: 0,
    )
    assert restored.closed and len(factory.calls) == 2
    assert result == {
        "verified": True,
        "table_count": 79,
        "protection_count": 129,
        "sequence_count": 15,
        "logical_sha256": digest(source.logical),
    }
    assert not any(query == compact(database.EMPTY_SQL) for query, _ in restored.queries)


@pytest.mark.parametrize("kind", ["oid", "marker", "owner", "system", "role", "nonempty"])
def test_guard_rechecks_actual_ownership_and_empty_target(kind):
    source, target = target_fixture()
    connection = target_connection()
    if kind == "oid":
        connection.oid += 1
    elif kind == "marker":
        connection.marker += "unknown"
    elif kind == "owner":
        connection.owner = "another_role"
    elif kind == "system":
        connection.system = "123"
    elif kind == "role":
        connection.user = "another_role"
    elif kind == "nonempty":
        connection.empty = (0, 1, 0, 0)
    reached = False
    with pytest.raises(database.LocalBackupDatabaseError):
        with database.restore_target_guard(
            target,
            expected_source=source.source,
            deadline=90,
            connect=Factory(connection),
            monotonic=lambda: 0,
        ):
            reached = True
    assert not reached and connection.closed


@pytest.mark.parametrize(
    "kind", ["rows", "columns", "functions", "trigger", "sequence", "locale", "scope", "badlogical"]
)
def test_restore_verification_rejects_any_content_or_metadata_change_without_cleanup(kind):
    source, target = target_fixture()
    connection = target_connection()
    expected = copy.deepcopy(source.logical)
    if kind == "rows":
        connection.data["table_00"] = []
    elif kind in ("columns", "functions"):
        rows = [list(row) for row in connection.catalog[kind]]
        rows[0][2] += "changed"
        connection.catalog[kind] = rows
    elif kind == "trigger":
        connection.catalog["triggers"].pop()
    elif kind == "sequence":
        connection.catalog["sequences"].pop()
    elif kind == "locale":
        connection.locale["ctype"] = "C.UTF-8"
    elif kind == "scope":
        expected["test_scope"] = False
    elif kind == "badlogical":
        expected["test_scope"] = "test"
    with pytest.raises(database.LocalBackupDatabaseError):
        database.verify_restore_target(
            target,
            expected_source=source.source,
            expected_logical=expected,
            deadline=120,
            connect=Factory(connection),
            monotonic=lambda: 0,
        )
    assert not any("DROP " in query or "FORCE" in query for query, _ in connection.queries)


def test_only_reviewed_constant_array_cast_rewrite_is_equivalent():
    before = "CHECK ((id = ANY ((ARRAY['a'::character varying, 'b'::character varying])::text[])))"
    after = (
        "CHECK ((id = ANY (ARRAY[('a'::character varying)::text, ('b'::character varying)::text])))"
    )
    assert database.normalize_constraint(before) == after
    assert database.normalize_constraint("x::character varying") == "x::character varying"
    assert database.normalize_constraint("ARRAY['a'::text]") == "ARRAY['a'::text]"
    left, right = Connection(), Connection()
    row = list(right.catalog["constraints"][0])
    row[3] = after
    right.catalog["constraints"][0] = row
    assert capture(left).logical == capture(right).logical


def test_sql_and_fake_driver_suite_never_calls_real_connect_or_process(monkeypatch):
    import subprocess

    def forbidden(*args, **kwargs):
        raise AssertionError("No actual resource in pure tests")

    monkeypatch.setattr(database.psycopg, "connect", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    value = capture()
    assert database.admit_logical(canonical(value.logical)) == value.logical


def test_first_cleanup_cancelled_error_preserves_exact_instance():
    primary = CancelledError(PRIVATE)

    class Resource:
        def close(self):
            raise primary

    with pytest.raises(CancelledError) as caught:
        with database._closing(Resource()):
            pass
    assert caught.value is primary
    assert primary.backup_cleanup_unconfirmed is True


def test_first_cleanup_keyboardinterrupt_preserves_it_and_still_closes():
    primary = KeyboardInterrupt(PRIVATE)
    connection = Connection()
    connection.rollback_error = primary
    connection.close_error = RuntimeError("SECONDARY")
    with pytest.raises(KeyboardInterrupt) as caught:
        with database._session(settings(), database._Budget(120, lambda: 0), Factory(connection)):
            pass
    assert caught.value is primary and connection.closed
    assert primary.backup_cleanup_unconfirmed is True


def test_reserved_schema_prefix_is_literal_not_sql_wildcard():
    assert "LIKE 'pg_%'" not in database.SUPPORTED_SQL + database.EMPTY_SQL
    assert "left(nspname,3)<>'pg_'" in database.SUPPORTED_SQL
    assert database.EMPTY_SQL.count("left(n.nspname,3)<>'pg_'") == 3
    assert "left(nspname,3)<>'pg_'" in database.EMPTY_SQL
    assert "t.typcategory='A' AND et.typarray=t.oid" in database.SUPPORTED_SQL
    assert "AND p.prokind NOT IN ('f','p')" in database.SUPPORTED_SQL
    assert ") IS NOT TRUE" in database.SUPPORTED_SQL


def test_new_target_never_inherits_source_runtime_permissions():
    gates = (
        "market_collection_enabled",
        "fund_distributions_enabled",
        "fund_profiles_enabled",
        "fund_cash_sources_enabled",
        "stock_profiles_enabled",
        "stock_daily_display_enabled",
        "incident_monitor_enabled",
    )
    admin_settings = settings("postgres").model_copy(update=dict.fromkeys(gates, True))
    target = database.create_restore_target(
        admin_settings,
        source=capture().source,
        test_scope=True,
        restore_id=RESTORE_ID,
        deadline=120,
        connect=Factory(Connection("postgres"), target_connection()),
        monotonic=lambda: 0,
    )
    assert all(getattr(target.settings, gate) is False for gate in gates)
    assert all(getattr(admin_settings, gate) is True for gate in gates)


@pytest.mark.parametrize("kind", ["missing", "unknown", "wrong_kind", "duplicate", "order"])
def test_queue_type_component_is_closed_and_complete(kind):
    connection = Connection()
    rows = [list(row) for row in connection.catalog["types"]]
    if kind == "missing":
        rows.pop()
    elif kind == "unknown":
        rows.append(["another_enum", "e", "laicai", None, ["x"], [], None, None])
    elif kind == "wrong_kind":
        rows[0][1] = "d"
    elif kind == "duplicate":
        rows[0] = rows[1]
    else:
        rows.reverse()
    connection.catalog["types"] = rows
    with pytest.raises(database.LocalBackupDatabaseError, match="SCHEMA_REJECTED"):
        capture(connection)


@pytest.mark.parametrize("type_index,field", [(0, 4), (1, 4), (2, 5), (2, 6), (0, 3)])
def test_queue_enum_order_composite_attributes_and_privileges_are_fingerprinted(type_index, field):
    first, second = Connection(), Connection()
    rows = [list(row) for row in second.catalog["types"]]
    if field == 4:
        rows[type_index][field] = list(reversed(rows[type_index][field]))
    elif field == 5:
        rows[type_index][field][0]["collation"] = "pg_catalog.C"
    else:
        rows[type_index][field] = "changed"
    second.catalog["types"] = rows
    assert capture(first).logical != capture(second).logical


def test_cursor_body_failure_is_retained_but_cleanup_unknown_is_observable():
    primary = ValueError(PRIVATE)

    class Resource:
        def close(self):
            raise RuntimeError("SECONDARY")

    with pytest.raises(ValueError) as caught:
        with database._closing(Resource()):
            raise primary
    assert caught.value is primary and primary.backup_cleanup_unconfirmed is True


def test_raw_translation_preserves_secondary_cursor_cleanup_unknown():
    class Cursor:
        def fetchall(self):
            raise ValueError(PRIVATE)

        def close(self):
            raise RuntimeError("SECONDARY")

    class Driver:
        def execute(self, query, parameters):
            return Cursor()

    with pytest.raises(database.LocalBackupDatabaseError) as caught:
        database._raw(Driver(), "SELECT synthetic")
    assert caught.value.code == "LOCAL_BACKUP_DATABASE_QUERY_FAILED"
    assert getattr(caught.value, "backup_cleanup_unconfirmed", False) is True
    assert PRIVATE not in str(caught.value)


def test_rows_translation_preserves_secondary_cursor_cleanup_unknown():
    connection = Connection()
    connection.row_close_error = RuntimeError("SECONDARY")

    def fail_fetch(stage, text):
        if stage == "fetch":
            raise ValueError(PRIVATE)

    connection.hook = fail_fetch
    with pytest.raises(database.LocalBackupDatabaseError) as caught:
        database._rows_digest(connection, database._Budget(120, lambda: 0), "table_00", [0])
    assert caught.value.code == "LOCAL_BACKUP_DATABASE_QUERY_FAILED"
    assert getattr(caught.value, "backup_cleanup_unconfirmed", False) is True
    assert PRIVATE not in str(caught.value)


@pytest.mark.parametrize("kind", ["client backend", None])
def test_other_client_or_unknown_backend_rejects_target_but_never_source(kind):
    source_connection = Connection()
    source_connection.other_backends = [kind]
    source = capture(source_connection)
    assert not any("pg_stat_activity" in query for query, _ in source_connection.queries)
    _, target = target_fixture()
    connection = target_connection(other_backends=[kind])
    with pytest.raises(database.LocalBackupDatabaseError, match="RESTORE_TARGET_REJECTED"):
        with database.restore_target_guard(
            target,
            expected_source=source.source,
            deadline=90,
            connect=Factory(connection),
            monotonic=lambda: 0,
        ):
            pytest.fail("Foreign client must not be admitted")
    assert connection.closed
    assert not any("terminate" in query or "REVOKE" in query for query, _ in connection.queries)


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [(True,)],
        [(False,)],
        [(None,)],
        [(1,)],
        [(-1,)],
        [(0.0,)],
        [("0",)],
        [(0, 0)],
        [(0,), (0,)],
        ["0"],
        {"count": 0},
    ],
)
def test_foreign_session_query_requires_exact_integer_zero(rows):
    source, target = target_fixture()
    connection = target_connection(activity_rows=rows)
    with pytest.raises(database.LocalBackupDatabaseError, match="RESTORE_TARGET_REJECTED"):
        with database.restore_target_guard(
            target,
            expected_source=source.source,
            deadline=90,
            connect=Factory(connection),
            monotonic=lambda: 0,
        ):
            pytest.fail("Malformed count must not be admitted")
    assert connection.closed


@pytest.mark.parametrize("phase", ["create", "guard", "verify"])
def test_each_target_admission_clears_activity_cache_and_checks_actual_oid_first(phase):
    source, target = target_fixture()
    connection = target_connection(other_backends=["autovacuum worker"])
    if phase == "create":
        database.create_restore_target(
            settings("postgres"),
            source=source.source,
            test_scope=True,
            restore_id=RESTORE_ID,
            deadline=120,
            connect=Factory(Connection("postgres"), connection),
            monotonic=lambda: 0,
        )
    elif phase == "guard":
        with database.restore_target_guard(
            target,
            expected_source=source.source,
            deadline=90,
            connect=Factory(connection),
            monotonic=lambda: 0,
        ):
            pass
    else:
        database.verify_restore_target(
            target,
            expected_source=source.source,
            expected_logical=source.logical,
            deadline=120,
            connect=Factory(connection),
            monotonic=lambda: 0,
        )
    statements = [query for query, _ in connection.queries]
    clear = statements.index(database.CLEAR_ACTIVITY_SQL)
    count = statements.index(compact(database.FOREIGN_SESSIONS_SQL))
    before_identity = max(
        index
        for index, query in enumerate(statements[:clear])
        if query == compact(database.IDENTITY_SQL)
    )
    after = statements.index(
        database.REVISION_SQL if phase == "verify" else compact(database.EMPTY_SQL)
    )
    assert before_identity < clear < count < after
    assert connection.queries[count][1] == (4321,)
    assert statements.count(database.CLEAR_ACTIVITY_SQL) == 1
    assert connection.closed


@pytest.mark.parametrize("phase", ["clear", "count"])
@pytest.mark.parametrize("failure", ["cancel", "expiry"])
def test_activity_admission_keeps_original_cancellation_and_absolute_budget(phase, failure):
    source, target = target_fixture()
    connection, now = target_connection(), [0]
    primary = CancelledError(PRIVATE)
    selected = (
        database.CLEAR_ACTIVITY_SQL if phase == "clear" else compact(database.FOREIGN_SESSIONS_SQL)
    )

    def hook(stage, text):
        if text == selected:
            if failure == "cancel":
                raise primary
            now[0] = 90

    connection.hook = hook
    expected_error = CancelledError if failure == "cancel" else database.LocalBackupDatabaseError
    with pytest.raises(expected_error) as caught:
        with database.restore_target_guard(
            target,
            expected_source=source.source,
            deadline=90,
            connect=Factory(connection),
            monotonic=lambda: now[0],
        ):
            pytest.fail("Unfinished admission must not enter restore body")
    if failure == "cancel":
        assert caught.value is primary
    else:
        assert caught.value.code == "LOCAL_BACKUP_DATABASE_TIMEOUT"
    assert connection.closed and connection.rolled_back
