"""Offline restore ownership tests; no real connections or subprocesses."""

import ast
import inspect
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_restore_database as support
import pytest
from process_database_support import ProcessDatabaseError, RedactedEnvironment
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings

SENTINEL = "synthetic-credential-must-never-be-rendered"
SOURCE = "laicai_test_process_" + "c" * 32


class FakeFailure(Exception):
    sqlstate = "42501"


@pytest.fixture
def boundary(monkeypatch):
    state = SimpleNamespace(
        admin="postgres",
        user="laicai",
        owner_name="laicai",
        owner=10,
        oid=12345,
        comment=None,
        created=False,
        statements=[],
        drops=[],
        fail=None,
        metadata_override=None,
        target_override=None,
        tables=0,
        sessions=0,
        close_fail=False,
        connections=[],
    )
    for flag in support.FLAGS:
        monkeypatch.setenv(flag, "1")
    for gate in support.GATES:
        monkeypatch.setenv(gate, "1")
    monkeypatch.setenv("LAICAI_DATABASE_URL", "synthetic-ambient-wrong-database")
    monkeypatch.setenv("LAICAI_TEST_DATABASE_URL", "synthetic-ambient-original-database")
    monkeypatch.setenv("LAICAI_STATIC_DIR", "synthetic-static")
    monkeypatch.setenv("PGHOSTADDR", "192.0.2.5")
    monkeypatch.setenv("PGOPTIONS", "synthetic-untrusted-options")
    monkeypatch.setenv("HTTPS_PROXY", "synthetic-proxy")

    class Connection:
        def __init__(self, database):
            self.database, self.closed, self.readonly = database, False, False

        def execute(self, statement, parameters=None):
            assert not self.closed
            query = statement if isinstance(statement, str) else statement.as_string()
            state.statements.append((self.database, query, parameters))
            if state.fail and query.startswith(state.fail):
                raise FakeFailure(SENTINEL)
            if query.startswith("BEGIN TRANSACTION"):
                assert self.database == state.name
                self.readonly = True
                row = None
            elif query == "ROLLBACK":
                assert self.readonly
                self.readonly = False
                row = None
            elif query.startswith("SELECT current_database(), d.oid"):
                assert self.readonly
                row = state.target_override or (
                    state.name,
                    state.oid,
                    state.owner,
                    state.owner_name,
                    state.user,
                    state.comment,
                )
            elif query.startswith("SELECT current_database"):
                assert self.database == "postgres"
                row = (state.admin, state.user, state.owner)
            elif query.startswith("CREATE DATABASE"):
                assert self.database == "postgres" and not state.created
                state.created = True
                state.name = query.split('"')[1]
                state.comment = None
                row = None
            elif query.startswith("COMMENT ON DATABASE"):
                assert self.database == "postgres"
                state.comment = query.split(" IS '", 1)[1][:-1]
                row = None
            elif query.startswith("SELECT d.oid"):
                assert self.database == "postgres"
                assert parameters == (state.name,)
                row = (
                    state.metadata_override
                    if state.metadata_override is not None
                    else (state.oid, state.owner, state.comment)
                    if state.created
                    else None
                )
            elif "FROM pg_tables" in query:
                assert self.readonly
                row = (state.tables,)
            elif "FROM pg_stat_activity" in query:
                assert self.database == "postgres" and parameters == (state.name,)
                row = (state.sessions,)
            elif query.startswith("DROP DATABASE"):
                assert self.database == "postgres"
                state.drops.append(query)
                state.created = False
                row = None
            else:
                pytest.fail("Unexpected SQL in offline restore helper")
            return SimpleNamespace(fetchone=lambda: row)

        def close(self):
            self.closed = True
            if state.close_fail:
                raise FakeFailure(SENTINEL)

    def connect(info, **_kwargs):
        connection = Connection(make_url(info).database)
        state.connections.append(connection)
        return connection

    state.connect = Mock(side_effect=connect)
    monkeypatch.setattr(support.psycopg, "connect", state.connect)
    state.source = Settings(
        database_url=SecretStr(f"postgresql+psycopg://laicai:{SENTINEL}@127.0.0.1:15432/{SOURCE}"),
        db_connect_timeout=4,
        static_dir="synthetic-static",
        market_collection_enabled=True,
        fund_distributions_enabled=True,
        fund_profiles_enabled=True,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=True,
        stock_daily_display_enabled=True,
        incident_monitor_enabled=True,
    )
    return state


def test_only_template0_empty_target_yields_then_exact_drop_is_confirmed(boundary):
    with support.empty_restore_database(boundary.source) as lease:
        assert support.NAME_PATTERN.fullmatch(lease.name)
        assert not support.SOURCE_PATTERN.fullmatch(lease.name)
        assert lease.name != SOURCE
        assert lease.oid == boundary.oid and lease.owner == boundary.owner
        assert lease.owner_name == "laicai"
        assert support.MARKER_PATTERN.fullmatch(lease.marker)
        assert make_url(lease.settings.require_database_url()).database == lease.name
        assert not boundary.drops
        identity = support.check_empty(lease)
        assert identity == {
            "database": lease.name,
            "oid": boundary.oid,
            "owner": "laicai",
            "owner_oid": boundary.owner,
            "marker": lease.marker,
        }
        assert all(c.closed for c in boundary.connections[1:])
    assert len(boundary.drops) == 1 and not boundary.created
    assert lease.name in boundary.drops[0] and "FORCE" not in boundary.drops[0]
    queries = [q for _, q, _ in boundary.statements]
    assert next(q for q in queries if q.startswith("CREATE DATABASE")).endswith(
        "TEMPLATE template0"
    )
    assert queries[-1].startswith("SELECT d.oid")  # Actual absence after DROP.
    assert all(c.closed for c in boundary.connections)
    assert make_url(boundary.connect.call_args_list[0].args[0]).database == "postgres"


def test_settings_and_environment_do_not_inherit_source_gates_or_credentials_in_repr(boundary):
    with support.empty_restore_database(boundary.source) as lease:
        assert type(lease.environment) is RedactedEnvironment
        for name in (
            "market_collection_enabled",
            "fund_distributions_enabled",
            "fund_profiles_enabled",
            "fund_cash_sources_enabled",
            "stock_profiles_enabled",
            "stock_daily_display_enabled",
            "incident_monitor_enabled",
        ):
            assert getattr(lease.settings, name) is False
        assert lease.settings.static_dir is None
        assert lease.settings.db_connect_timeout == 4
        assert all(lease.environment[gate] == "0" for gate in support.GATES)
        assert not any(name.upper().startswith("PG") for name in lease.environment)
        assert (
            "HTTPS_PROXY" not in lease.environment and "LAICAI_STATIC_DIR" not in lease.environment
        )
        assert lease.environment["LAICAI_DATABASE_URL"] == lease.settings.require_database_url()
        assert (
            lease.environment["LAICAI_TEST_DATABASE_URL"] == lease.settings.require_database_url()
        )
        assert SENTINEL not in repr(lease) + str(lease.environment) + repr(lease.settings)
        for call in boundary.connect.call_args_list:
            assert call.kwargs["autocommit"] is True
            assert call.kwargs["hostaddr"] == "127.0.0.1"
            assert call.kwargs["connect_timeout"] == 4
            assert "statement_timeout=5000" in call.kwargs["options"]
            assert "lock_timeout=3000" in call.kwargs["options"]


def test_after_restore_identity_is_valid_but_empty_check_refuses_existing_tables(boundary):
    with support.empty_restore_database(boundary.source) as lease:
        before = support.check_identity(lease)
        boundary.tables = 55
        assert support.check_identity(lease) == before
        with pytest.raises(ProcessDatabaseError, match="EMPTY_TARGET_REQUIRED"):
            support.check_empty(lease)
    assert len(boundary.drops) == 1


@pytest.mark.parametrize("tables", [1, 55, True, -1])
def test_initial_public_table_count_must_be_exact_integer_zero(boundary, tables):
    boundary.tables = tables
    with pytest.raises(ProcessDatabaseError, match="EMPTY_TARGET_REQUIRED"):
        with support.empty_restore_database(boundary.source):
            pytest.fail("initial target was not verified empty")
    assert len(boundary.drops) == 1 and not boundary.created
    assert all(connection.closed for connection in boundary.connections)


def test_each_target_and_marker_are_fresh_and_the_source_is_never_a_target(boundary):
    with support.empty_restore_database(boundary.source) as first:
        pass
    boundary.oid += 1
    with support.empty_restore_database(boundary.source) as second:
        assert first.name != second.name
        assert first.marker != second.marker
    assert len(boundary.drops) == 2
    assert all(SOURCE not in query for query in boundary.drops)


@pytest.mark.parametrize("flag", support.FLAGS)
@pytest.mark.parametrize("value", [None, "0", "true", "yes", " 1"])
def test_each_exact_opt_in_is_required_before_a_connection(boundary, monkeypatch, flag, value):
    if value is None:
        monkeypatch.delenv(flag)
    else:
        monkeypatch.setenv(flag, value)
    with pytest.raises(ProcessDatabaseError, match="EXPLICIT_ISOLATION_REQUIRED"):
        with support.empty_restore_database(boundary.source):
            pytest.fail("yielded")
    boundary.connect.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"database": "laicai_local_20261020"},
        {"database": "postgres"},
        {"database": "laicai_test_suite"},
        {"database": "laicai_test_restore_" + "a" * 32},
        {"host": "localhost"},
        {"host": "192.0.2.1"},
        {"port": 5432},
        {"username": "postgres"},
        {"password": ""},
        {"query": {"service": "other"}},
        {"query": {"hostaddr": "192.0.2.1"}},
        {"query": {"options": "ignored"}},
    ],
)
def test_source_requires_exact_local_owned_process_endpoint(boundary, change):
    bad = boundary.source.model_copy(
        update={
            "database_url": SecretStr(
                make_url(boundary.source.require_database_url())
                .set(**change)
                .render_as_string(hide_password=False)
            )
        }
    )
    with pytest.raises(ProcessDatabaseError, match="ENDPOINT_INVALID"):
        with support.empty_restore_database(bad):
            pytest.fail("yielded")
    boundary.connect.assert_not_called()


def test_source_requires_explicit_port_not_a_libpq_default(boundary):
    source = boundary.source.model_copy(
        update={
            "database_url": SecretStr(f"postgresql+psycopg://laicai:{SENTINEL}@127.0.0.1/{SOURCE}")
        }
    )
    with pytest.raises(ProcessDatabaseError, match="ENDPOINT_INVALID"):
        with support.empty_restore_database(source):
            pytest.fail("yielded")
    boundary.connect.assert_not_called()


@pytest.mark.parametrize(
    "codes",
    [True, {"CURRENT_RESTORE_COMMIT_UNCONFIRMED"}, frozenset({1}), frozenset({"bad secret"})],
)
def test_bad_retention_set_is_rejected_before_connect(boundary, codes):
    with pytest.raises(ProcessDatabaseError, match="RETENTION_INVALID"):
        with support.empty_restore_database(boundary.source, preserve_on_error_codes=codes):
            pytest.fail("yielded")
    boundary.connect.assert_not_called()


@pytest.mark.parametrize("generated", ["../unsafe", "A" * 32, "0" * 31, "0" * 33])
def test_bad_generated_name_or_marker_never_connects(boundary, monkeypatch, generated):
    monkeypatch.setattr(support, "uuid4", lambda: SimpleNamespace(hex=generated))
    with pytest.raises(ProcessDatabaseError, match="NAME_INVALID"):
        with support.empty_restore_database(boundary.source):
            pytest.fail("yielded")
    boundary.connect.assert_not_called()


@pytest.mark.parametrize(
    "field,value", [("admin", SOURCE), ("user", "postgres"), ("owner", True), ("owner", 0)]
)
def test_maintenance_identity_must_match_before_creation(boundary, field, value):
    setattr(boundary, field, value)
    with pytest.raises(ProcessDatabaseError, match="ADMIN_IDENTITY_MISMATCH"):
        with support.empty_restore_database(boundary.source):
            pytest.fail("yielded")
    assert not boundary.created and not boundary.drops


@pytest.mark.parametrize(
    "field,value",
    [
        ("oid", 12346),
        ("owner", 11),
        ("comment", "unowned"),
        ("metadata_override", (None, None, None)),
    ],
)
def test_replaced_or_unmarked_database_is_never_dropped(boundary, field, value):
    with pytest.raises(ProcessDatabaseError, match="OWNERSHIP_MISMATCH"):
        with support.empty_restore_database(boundary.source):
            setattr(boundary, field, value)
    assert not boundary.drops and boundary.created


def test_existing_session_causes_preservation_without_forced_disconnect(boundary):
    with pytest.raises(ProcessDatabaseError, match="ACTIVE_SESSIONS"):
        with support.empty_restore_database(boundary.source):
            boundary.sessions = 1
    assert boundary.created and not boundary.drops
    assert not any(
        "terminate" in query.lower() or "FORCE" in query for _, query, _ in boundary.statements
    )


@pytest.mark.parametrize("count", [True, False, -1])
def test_session_count_is_not_coerced_to_a_safe_integer_zero(boundary, count):
    with pytest.raises(ProcessDatabaseError, match="ACTIVE_SESSIONS"):
        with support.empty_restore_database(boundary.source):
            boundary.sessions = count
    assert boundary.created and not boundary.drops


def test_drop_return_without_actual_absence_is_not_success(boundary):
    with pytest.raises(ProcessDatabaseError, match="REMOVAL_UNCONFIRMED"):
        with support.empty_restore_database(boundary.source) as lease:
            boundary.metadata_override = (lease.oid, lease.owner, lease.marker)
    assert len(boundary.drops) == 1


@pytest.mark.parametrize("wrapped", [False, True])
def test_exact_unknown_code_preserves_even_inside_cleanup_wrapper(boundary, wrapped):
    code = "CURRENT_RESTORE_COMMIT_UNCONFIRMED"
    failure = ProcessDatabaseError(code)
    if wrapped:
        failure = ExceptionGroup(
            "safe wrapper", [failure, ProcessDatabaseError("OTHER_SAFE_ERROR")]
        )
    with pytest.raises((ProcessDatabaseError, ExceptionGroup)) as caught:
        with support.empty_restore_database(
            boundary.source, preserve_on_error_codes=frozenset({code})
        ):
            raise failure
    assert caught.value is failure and boundary.created and not boundary.drops
    assert all(connection.closed for connection in boundary.connections)


def test_ordinary_caller_failure_is_reraised_after_confirmed_cleanup(boundary):
    with pytest.raises(AssertionError, match="synthetic assertion"):
        with support.empty_restore_database(boundary.source):
            raise AssertionError("synthetic assertion")
    assert len(boundary.drops) == 1 and not boundary.created


def test_retention_still_checks_ownership_and_does_not_mask_new_failure(boundary):
    with pytest.raises(ExceptionGroup) as caught:
        with support.empty_restore_database(
            boundary.source,
            preserve_on_error_codes=frozenset({"CURRENT_RESTORE_COMMIT_UNCONFIRMED"}),
        ):
            boundary.comment = "changed"
            raise ProcessDatabaseError("CURRENT_RESTORE_COMMIT_UNCONFIRMED")
    assert [error.code for error in caught.value.exceptions] == [
        "CURRENT_RESTORE_COMMIT_UNCONFIRMED",
        "CURRENT_RESTORE_DATABASE_OWNERSHIP_MISMATCH",
    ]
    assert boundary.created and not boundary.drops


@pytest.mark.parametrize(
    "where,code",
    [
        ("connect", "CONNECT_FAILED"),
        ("SELECT current_database(), current_user", "ADMIN_IDENTITY_FAILED"),
        ("CREATE DATABASE", "CREATE_FAILED"),
        ("SELECT count(*) FROM pg_tables", "EMPTY_READ_FAILED"),
        ("DROP DATABASE", "DROP_FAILED"),
    ],
)
def test_database_failures_are_sanitized_and_cleanup_is_not_falsely_confirmed(
    boundary, where, code
):
    if where == "connect":
        boundary.connect.side_effect = FakeFailure(SENTINEL)
    else:
        boundary.fail = where
    with pytest.raises(ProcessDatabaseError, match=code) as caught:
        with support.empty_restore_database(boundary.source):
            pass
    assert SENTINEL not in str(caught.value) and caught.value.sqlstate == "42501"
    assert bool(boundary.drops) == (where == "SELECT count(*) FROM pg_tables")
    if where == "DROP DATABASE":
        assert boundary.created


def test_marker_failure_never_drops_an_unmarked_target(boundary):
    boundary.fail = "COMMENT ON DATABASE"
    with pytest.raises(ExceptionGroup) as caught:
        with support.empty_restore_database(boundary.source):
            pytest.fail("yielded")
    assert [error.code for error in caught.value.exceptions] == [
        "CURRENT_RESTORE_DATABASE_MARKER_FAILED",
        "CURRENT_RESTORE_DATABASE_OWNERSHIP_MISMATCH",
    ]
    assert boundary.created and not boundary.drops
    assert all(SENTINEL not in str(error) for error in caught.value.exceptions)


def test_close_failure_cannot_be_reported_as_success(boundary):
    with pytest.raises(ProcessDatabaseError, match="CLOSE_FAILED"):
        with support.empty_restore_database(boundary.source):
            boundary.close_fail = True
    assert len(boundary.drops) == 1 and not boundary.created


@pytest.mark.parametrize("field", ["name", "oid", "owner", "marker", "environment"])
def test_forged_lease_refuses_before_opening_target(boundary, field):
    with support.empty_restore_database(boundary.source) as lease:
        forged = replace(
            lease,
            **{
                field: {
                    "name": SOURCE,
                    "oid": True,
                    "owner": True,
                    "marker": "unowned",
                    "environment": {},
                }[field]
            },
        )
        count = boundary.connect.call_count
        with pytest.raises(ProcessDatabaseError, match="LEASE_INVALID"):
            support.check_identity(forged)
        assert boundary.connect.call_count == count


def test_target_identity_wrong_endpoint_never_falls_back_to_metadata_only(boundary):
    with support.empty_restore_database(boundary.source) as lease:
        boundary.target_override = (
            SOURCE,
            lease.oid,
            lease.owner,
            "laicai",
            "laicai",
            lease.marker,
        )
        with pytest.raises(ProcessDatabaseError, match="TARGET_IDENTITY_MISMATCH"):
            support.check_identity(lease)
        boundary.target_override = None


def test_actual_owner_name_must_match_not_only_a_new_role_with_the_same_login_name(boundary):
    with support.empty_restore_database(boundary.source) as lease:
        boundary.owner_name = "synthetic-renamed-original-owner"
        with pytest.raises(ProcessDatabaseError, match="TARGET_IDENTITY_MISMATCH"):
            support.check_identity(lease)
        boundary.owner_name = "laicai"


@pytest.mark.parametrize("operation", [support.check_identity, support.check_empty])
def test_public_checks_recheck_opt_in_before_connect_but_cleanup_still_runs(
    boundary, monkeypatch, operation
):
    with support.empty_restore_database(boundary.source) as lease:
        count = boundary.connect.call_count
        monkeypatch.setenv(support.FLAGS[0], "0")
        with pytest.raises(ProcessDatabaseError, match="EXPLICIT_ISOLATION_REQUIRED"):
            operation(lease)
        assert boundary.connect.call_count == count
    assert len(boundary.drops) == 1 and not boundary.created


def test_no_migration_process_network_source_or_trigger_bypass_is_imported_or_called():
    source = inspect.getsource(support)
    tree = ast.parse(source)
    imports = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert not imports & {"subprocess", "socket", "httpx", "laicai.worker"}
    calls = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert not calls & {"_migrate", "migrate", "Popen", "run", "refresh", "create_engine"}
    assert "platform.migrate" not in source and "DISABLE TRIGGER" not in source
    assert "pg_terminate_backend" not in source and "WITH (FORCE)" not in source
