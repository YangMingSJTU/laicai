"""Pure offline ownership/cleanup tests; no database, migration or Worker starts."""

from types import SimpleNamespace
from unittest.mock import Mock

import process_database_support as support
import pytest
from _pytest._io.saferepr import saferepr
from process_database_support import ProcessDatabaseError, RedactedEnvironment
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings

SENTINEL = "synthetic-private-connection-value"
DATABASE = "laicai_test_suite"


class FakeFailure(Exception):
    sqlstate = "42501"


@pytest.fixture
def boundary(monkeypatch):
    state = SimpleNamespace(
        admin="postgres",
        owner=10,
        oid=12345,
        comment=None,
        created=False,
        statements=[],
        drops=[],
        fail=None,
        metadata_override=None,
    )

    class Connection:
        def execute(self, statement, parameters=None):
            query = statement if isinstance(statement, str) else statement.as_string()
            state.statements.append((query, parameters))
            if state.fail and query.startswith(state.fail):
                raise FakeFailure(SENTINEL)
            if query.startswith("SELECT current_database(), d.oid"):
                row = (
                    getattr(state, "target_database_override", state.name),
                    state.oid,
                    state.owner,
                    state.comment,
                )
            elif query.startswith("SELECT current_database"):
                row = (state.admin, state.owner)
            elif query.startswith("CREATE DATABASE"):
                assert not state.created
                state.created = True
                state.name = query.split('"')[1]
                row = None
            elif query.startswith("COMMENT ON DATABASE"):
                state.comment = query.split(" IS '", 1)[1][:-1]
                row = None
            elif query.startswith("SELECT d.oid"):
                row = state.metadata_override or (state.oid, state.owner, state.comment)
            elif query.startswith("DROP DATABASE"):
                state.drops.append(query)
                state.created = False
                row = None
            else:
                pytest.fail("Unexpected SQL in offline database helper")
            return SimpleNamespace(fetchone=lambda: row)

        close = Mock()

    state.connection = Connection()
    state.connect = Mock(return_value=state.connection)
    state.migrate = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(support.psycopg, "connect", state.connect)
    monkeypatch.setattr(support.subprocess, "run", state.migrate)
    monkeypatch.setenv("LAICAI_DATABASE_URL", "synthetic-ambient-wrong-database")
    monkeypatch.setenv("LAICAI_TEST_DATABASE_URL", "synthetic-ambient-original-database")
    monkeypatch.setenv("LAICAI_MARKET_COLLECTION_ENABLED", "1")
    monkeypatch.setenv("LAICAI_FUND_CASH_SOURCES_ENABLED", "1")
    monkeypatch.setenv("LAICAI_FUND_DISTRIBUTIONS_ENABLED", "1")
    monkeypatch.setenv("LAICAI_FUND_PROFILES_ENABLED", "1")
    monkeypatch.setenv("LAICAI_INCIDENT_MONITOR_ENABLED", "1")
    monkeypatch.setenv("LAICAI_STOCK_PROFILES_ENABLED", "1")
    monkeypatch.setenv("LAICAI_STOCK_DAILY_DISPLAY_ENABLED", "1")
    monkeypatch.setenv("LAICAI_STATIC_DIR", "synthetic-static")
    state.source = Settings(
        database_url=SecretStr(f"postgresql+psycopg://user:{SENTINEL}@localhost/{DATABASE}"),
        market_collection_enabled=True,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=True,
        stock_daily_display_enabled=True,
        db_connect_timeout=4,
    )
    yield state


def test_fresh_owned_database_migrates_and_yields_only_its_own_environment(boundary):
    with support.isolated_process_database(boundary.source) as lease:
        assert support.NAME_PATTERN.fullmatch(lease.name)
        assert lease.name != DATABASE
        assert make_url(lease.settings.require_database_url()).database == lease.name
        assert lease.settings.db_connect_timeout == 4
        assert lease.settings.static_dir is None and not lease.settings.market_collection_enabled
        assert lease.settings.stock_profiles_enabled is False
        assert lease.settings.fund_cash_sources_enabled is False
        assert lease.settings.fund_distributions_enabled is False
        assert lease.settings.fund_profiles_enabled is False
        assert lease.settings.incident_monitor_enabled is False
        assert lease.settings.stock_daily_display_enabled is False
        assert type(lease.environment) is RedactedEnvironment
        assert (
            lease.environment["LAICAI_DATABASE_URL"]
            == lease.environment["LAICAI_TEST_DATABASE_URL"]
        )
        assert make_url(lease.environment["LAICAI_DATABASE_URL"]).database == lease.name
        assert lease.environment["LAICAI_MARKET_COLLECTION_ENABLED"] == "0"
        assert lease.environment["LAICAI_FUND_CASH_SOURCES_ENABLED"] == "0"
        assert lease.environment["LAICAI_FUND_DISTRIBUTIONS_ENABLED"] == "0"
        assert lease.environment["LAICAI_FUND_PROFILES_ENABLED"] == "0"
        assert lease.environment["LAICAI_INCIDENT_MONITOR_ENABLED"] == "0"
        assert lease.environment["LAICAI_STOCK_PROFILES_ENABLED"] == "0"
        assert lease.environment["LAICAI_STOCK_DAILY_DISPLAY_ENABLED"] == "0"
        assert lease.environment["LAICAI_DB_CONNECT_TIMEOUT"] == "4"
        assert lease.environment["PYTHONUNBUFFERED"] == "1"
        assert "LAICAI_STATIC_DIR" not in lease.environment
        assert SENTINEL not in repr(lease) and SENTINEL not in repr(boundary.source)
        migration = boundary.migrate.call_args
        assert migration.args[0] == [support.sys.executable, "-m", "laicai.platform.migrate"]
        assert migration.kwargs["env"] is lease.environment
        assert migration.kwargs["cwd"] == support.BACKEND_ROOT
        assert (
            migration.kwargs["stdout"] == migration.kwargs["stderr"] == support.subprocess.DEVNULL
        )
        assert migration.kwargs["check"] is False and migration.kwargs["timeout"] == 60
        assert not boundary.drops
    assert len(boundary.drops) == 1 and lease.name in boundary.drops[0]
    assert "FORCE" not in boundary.drops[0]
    assert any("TEMPLATE template0" in statement[0] for statement in boundary.statements)
    admin = make_url(boundary.connect.call_args_list[0].args[0])
    assert admin.database == "postgres"
    assert boundary.connect.call_args.kwargs["autocommit"] is True
    assert make_url(boundary.source.require_database_url()).database == DATABASE
    assert boundary.connection.close.call_count == 3


def test_each_context_has_distinct_database_and_owner_marker(boundary):
    with support.isolated_process_database(boundary.source) as first:
        marker = boundary.comment
    boundary.comment = None
    boundary.oid += 1
    with support.isolated_process_database(boundary.source) as second:
        assert second.name != first.name
        assert boundary.comment != marker
    assert len(boundary.drops) == 2


@pytest.mark.parametrize(
    "database", ["laicai", "laicai_testing", "contest", "postgres", "template0", ""]
)
def test_source_must_be_explicit_separate_test_segment(boundary, database):
    source = boundary.source.model_copy(
        update={"database_url": SecretStr(f"postgresql+psycopg://u:p@localhost/{database}")}
    )
    with pytest.raises(ProcessDatabaseError, match="PROCESS_DATABASE_SOURCE_INVALID"):
        with support.isolated_process_database(source):
            pytest.fail("must reject before creation")
    boundary.connect.assert_not_called()
    boundary.migrate.assert_not_called()


@pytest.mark.parametrize("key", ["dbname", "database", "service", "servicefile", "DBNAME"])
def test_source_query_cannot_redirect_connection_identity(boundary, key):
    source = boundary.source.model_copy(
        update={
            "database_url": SecretStr(
                f"postgresql+psycopg://u:p@localhost/{DATABASE}?{key}=synthetic-original"
            )
        }
    )
    with pytest.raises(ProcessDatabaseError, match="PROCESS_DATABASE_SOURCE_INVALID"):
        with support.isolated_process_database(source):
            pytest.fail("must reject query override")
    boundary.connect.assert_not_called()


def test_absent_source_url_is_error_not_fallback_or_skip(boundary):
    source = Settings(database_url=None)
    with pytest.raises(ProcessDatabaseError, match="PROCESS_DATABASE_SOURCE_INVALID"):
        with support.isolated_process_database(source):
            pytest.fail("must not use ambient URL")
    boundary.connect.assert_not_called()


def test_invalid_generated_name_is_rejected_before_any_connection(boundary, monkeypatch):
    monkeypatch.setattr(support, "uuid4", lambda: SimpleNamespace(hex="../unsafe"))
    with pytest.raises(ProcessDatabaseError, match="PROCESS_DATABASE_NAME_INVALID"):
        with support.isolated_process_database(boundary.source):
            pytest.fail("invalid generated name")
    boundary.connect.assert_not_called()


@pytest.mark.parametrize(
    "admin,owner", [(DATABASE, 10), ("template1", 10), ("postgres", True), ("postgres", 0)]
)
def test_maintenance_database_and_owner_identity_are_checked_before_create(boundary, admin, owner):
    boundary.admin, boundary.owner = admin, owner
    with pytest.raises(ProcessDatabaseError, match="PROCESS_DATABASE_ADMIN_IDENTITY_MISMATCH"):
        with support.isolated_process_database(boundary.source):
            pytest.fail("invalid administrative connection")
    assert not any(query.startswith("CREATE") for query, _ in boundary.statements)
    assert not boundary.drops


def test_create_permission_failure_is_visible_sanitized_and_never_drops(boundary):
    boundary.fail = "CREATE DATABASE"
    with pytest.raises(ProcessDatabaseError) as caught:
        with support.isolated_process_database(boundary.source):
            pytest.fail("creation must fail")
    assert caught.value.code == "PROCESS_DATABASE_CREATE_FAILED"
    assert caught.value.sqlstate == "42501"
    assert SENTINEL not in str(caught.value)
    assert not boundary.drops
    boundary.migrate.assert_not_called()


@pytest.mark.parametrize("where", ["connect", "admin", "migration", "migration_timeout"])
def test_external_failure_is_sanitized_and_owned_setup_failure_is_cleaned(boundary, where):
    if where == "connect":
        boundary.connect.side_effect = FakeFailure(SENTINEL)
        expected = "PROCESS_DATABASE_CONNECT_FAILED"
    elif where == "admin":
        boundary.fail = "SELECT current_database"
        expected = "PROCESS_DATABASE_ADMIN_IDENTITY_FAILED"
    elif where == "migration":
        boundary.migrate.return_value = SimpleNamespace(returncode=1)
        expected = "PROCESS_DATABASE_MIGRATION_FAILED"
    else:
        boundary.migrate.side_effect = support.subprocess.TimeoutExpired("synthetic", 60)
        expected = "PROCESS_DATABASE_MIGRATION_FAILED"
    with pytest.raises(ProcessDatabaseError, match=expected) as caught:
        with support.isolated_process_database(boundary.source):
            pytest.fail("external stage must fail")
    assert SENTINEL not in str(caught.value)
    assert len(boundary.drops) == (1 if where.startswith("migration") else 0)


def test_body_failure_is_not_swallowed_and_owned_database_is_cleaned(boundary):
    with pytest.raises(AssertionError, match="synthetic caller assertion"):
        with support.isolated_process_database(boundary.source):
            raise AssertionError("synthetic caller assertion")
    assert len(boundary.drops) == 1


def test_explicit_unconfirmed_child_exit_preserves_owned_database_even_before_it_connects(boundary):
    failure = ProcessDatabaseError("CURRENT_WORKER_CLEANUP_UNCONFIRMED")
    with pytest.raises(ProcessDatabaseError, match="CLEANUP_UNCONFIRMED"):
        with support.isolated_process_database(
            boundary.source,
            preserve_on_error_codes=frozenset({"CURRENT_WORKER_CLEANUP_UNCONFIRMED"}),
        ):
            raise failure
    assert boundary.created and not boundary.drops
    assert boundary.connection.close.call_count == 3


def test_preservation_still_rechecks_oid_owner_and_marker(boundary):
    with pytest.raises(ExceptionGroup) as caught:
        with support.isolated_process_database(
            boundary.source,
            preserve_on_error_codes=frozenset({"CURRENT_WORKER_CLEANUP_UNCONFIRMED"}),
        ):
            boundary.oid += 1
            raise ProcessDatabaseError("CURRENT_WORKER_CLEANUP_UNCONFIRMED")
    assert [error.code for error in caught.value.exceptions] == [
        "CURRENT_WORKER_CLEANUP_UNCONFIRMED",
        "PROCESS_DATABASE_OWNERSHIP_MISMATCH",
    ]
    assert not boundary.drops


def test_preservation_does_not_turn_ordinary_failure_into_a_leaked_database(boundary):
    with pytest.raises(AssertionError):
        with support.isolated_process_database(
            boundary.source,
            preserve_on_error_codes=frozenset({"CURRENT_WORKER_CLEANUP_UNCONFIRMED"}),
        ):
            raise AssertionError("ordinary test failure")
    assert len(boundary.drops) == 1 and not boundary.created


@pytest.mark.parametrize(
    "codes",
    [True, {"CURRENT_WORKER_CLEANUP_UNCONFIRMED"}, frozenset({1}), frozenset({"bad secret text"})],
)
def test_invalid_retention_policy_fails_before_any_connection(boundary, codes):
    with pytest.raises(ProcessDatabaseError, match="RETENTION_INVALID"):
        with support.isolated_process_database(boundary.source, preserve_on_error_codes=codes):
            pytest.fail("yielded")
    boundary.connect.assert_not_called()


@pytest.mark.parametrize("change", ["oid", "owner", "marker", "missing"])
def test_cleanup_refuses_replaced_or_unowned_database(boundary, change):
    with pytest.raises(ProcessDatabaseError, match="PROCESS_DATABASE_OWNERSHIP_MISMATCH"):
        with support.isolated_process_database(boundary.source):
            if change == "oid":
                boundary.oid += 1
            elif change == "owner":
                boundary.owner += 1
            elif change == "marker":
                boundary.comment = "another-test-owner"
            else:
                boundary.metadata_override = (None, None, None)
    assert not boundary.drops


def test_marker_setup_failure_does_not_drop_an_unmarked_database(boundary):
    boundary.fail = "COMMENT ON DATABASE"
    with pytest.raises(ExceptionGroup) as caught:
        with support.isolated_process_database(boundary.source):
            pytest.fail("marker stage must fail")
    assert [error.code for error in caught.value.exceptions] == [
        "PROCESS_DATABASE_MARKER_FAILED",
        "PROCESS_DATABASE_OWNERSHIP_MISMATCH",
    ]
    assert caught.value.exceptions[0].sqlstate == "42501"
    assert not boundary.drops and boundary.created
    boundary.migrate.assert_not_called()


def test_drop_refuses_active_connection_instead_of_force_or_termination(boundary):
    boundary.fail = "DROP DATABASE"
    with pytest.raises(ProcessDatabaseError, match="PROCESS_DATABASE_DROP_FAILED"):
        with support.isolated_process_database(boundary.source):
            pass
    assert not boundary.drops
    assert not any("FORCE" in query or "terminate" in query for query, _ in boundary.statements)


def test_invalid_sqlstate_is_not_an_exception_text_escape_channel():
    failure = ProcessDatabaseError("FIXED_ERROR", SENTINEL)
    assert failure.sqlstate is None and str(failure) == "FIXED_ERROR"


def test_actual_target_connection_mismatch_prevents_migration_but_cleans_owned_db(boundary):
    boundary.target_database_override = DATABASE
    with pytest.raises(ProcessDatabaseError, match="PROCESS_DATABASE_TARGET_IDENTITY_MISMATCH"):
        with support.isolated_process_database(boundary.source):
            pytest.fail("must reject a redirected actual connection")
    boundary.migrate.assert_not_called()
    assert len(boundary.drops) == 1


def test_migration_cannot_replace_database_identity_before_yield(boundary):
    def migrate(*_args, **_kwargs):
        boundary.oid += 1
        return SimpleNamespace(returncode=0)

    boundary.migrate.side_effect = migrate
    with pytest.raises(ExceptionGroup) as caught:
        with support.isolated_process_database(boundary.source):
            pytest.fail("must reject a replaced database before yielding")
    assert all(
        error.code == "PROCESS_DATABASE_OWNERSHIP_MISMATCH" for error in caught.value.exceptions
    )
    assert not boundary.drops


@pytest.mark.parametrize("stage", ["connect", "CREATE DATABASE"])
def test_helper_failure_traceback_locals_do_not_contain_rendered_credentials(boundary, stage):
    if stage == "connect":
        boundary.connect.side_effect = FakeFailure(SENTINEL)
    else:
        boundary.fail = stage
    with pytest.raises(ProcessDatabaseError) as caught:
        with support.isolated_process_database(boundary.source):
            pytest.fail("synthetic failure stage")
    # Inspect helper frames, not the offline test's deliberately synthetic input.
    for entry in caught.traceback:
        if entry.path.name == "process_database_support.py":
            for value in entry.frame.f_locals.values():
                assert SENTINEL not in saferepr(value)


def test_close_failure_is_sanitized_and_original_creation_error_preserved(boundary):
    boundary.fail = "CREATE DATABASE"
    boundary.connection.close.side_effect = FakeFailure(SENTINEL)
    with pytest.raises(ExceptionGroup) as caught:
        with support.isolated_process_database(boundary.source):
            pytest.fail("synthetic creation failure")
    assert [error.code for error in caught.value.exceptions] == [
        "PROCESS_DATABASE_CREATE_FAILED",
        "PROCESS_DATABASE_CLOSE_FAILED",
    ]
    assert not boundary.drops
