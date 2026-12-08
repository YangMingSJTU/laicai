"""Offline restore lifecycle/guard failures: no DB or child process is executed."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import incident_restore_support as support
import pytest
from pydantic import SecretStr

from laicai.platform.config import Settings

PRIVATE = "synthetic-private-never-report"
RUN_TOOL = support.run_tool


@pytest.fixture
def boundary(monkeypatch, tmp_path):
    for flag in support.FLAGS:
        monkeypatch.setenv(flag, "1")
    state = SimpleNamespace(
        created=False, oid=123, owner=10, marker=None, name=None, drops=[], calls=[], fail=None
    )

    class Connection:
        def execute(self, statement, parameters=None):
            query = statement if isinstance(statement, str) else statement.as_string()
            state.calls.append(query)
            if state.fail and query.startswith(state.fail):
                raise RuntimeError(PRIVATE)
            if query.startswith("SELECT current_database(), d.oid"):
                value = (state.name, state.oid, state.owner, state.marker)
            elif query.startswith("SELECT current_database"):
                value = ("postgres", state.owner)
            elif query.startswith("SELECT d.oid"):
                value = (state.oid, state.owner, state.marker) if state.created else None
            elif query.startswith("CREATE DATABASE"):
                state.created, state.name, value = True, query.split('"')[1], None
            elif query.startswith("COMMENT ON DATABASE"):
                state.marker, value = query.split(" IS '", 1)[1][:-1], None
            elif query.startswith("DROP DATABASE"):
                state.drops.append(query)
                state.created, value = False, None
            else:
                pytest.fail("Unexpected mocked SQL")
            return SimpleNamespace(fetchone=lambda: value)

        close = Mock()

    state.connection = Connection()
    state.connect = Mock(return_value=state.connection)
    state.migrate = Mock()
    monkeypatch.setattr(support.owned.psycopg, "connect", state.connect)
    monkeypatch.setattr(support.owned, "_migrate", state.migrate)
    monkeypatch.setattr(support, "check_tools", Mock())

    def tool(operation, _lease, archive, _settings):
        state.calls.append(operation)
        if state.fail == operation:
            support.reject("TOOL_FAILED")
        if operation == "dump":
            archive.write_bytes(b"offline mock archive")

    monkeypatch.setattr(support, "run_tool", tool)
    state.source = Settings(
        database_url=SecretStr(
            f"postgresql+psycopg://laicai:{PRIVATE}@127.0.0.1:15432/{support.SOURCE}"
        ),
        static_dir=None,
        incident_monitor_enabled=False,
    )
    state.archive = tmp_path / "owned.dump"
    return state


def test_restore_is_before_yield_and_upgrade_is_only_explicit(boundary):
    with support.restored_database(boundary.source, boundary.archive) as lease:
        assert (
            boundary.calls.index("dump")
            < next(i for i, call in enumerate(boundary.calls) if call.startswith("CREATE"))
            < boundary.calls.index("restore")
        )
        boundary.migrate.assert_not_called()
        assert support.owned.NAME_PATTERN.fullmatch(lease.name)
        assert lease.name != support.SOURCE and lease.oid == boundary.oid
        assert lease.settings.incident_monitor_enabled is False
        assert lease.settings.stock_profiles_enabled is False
        assert lease.environment["LAICAI_INCIDENT_MONITOR_ENABLED"] == "0"
        assert lease.environment["LAICAI_STOCK_PROFILES_ENABLED"] == "0"
        support.upgrade(lease)
        boundary.migrate.assert_called_once_with(lease)
        assert PRIVATE not in repr(lease)
    assert len(boundary.drops) == 1 and lease.name in boundary.drops[0]
    assert not any(word in boundary.drops[0] for word in ("FORCE", support.SOURCE))
    assert boundary.archive.read_bytes() == b"offline mock archive"


@pytest.mark.parametrize("flag", support.FLAGS)
def test_upgrade_requires_flags_again_before_migration(boundary, monkeypatch, flag):
    with support.restored_database(boundary.source, boundary.archive) as lease:
        monkeypatch.delenv(flag)
        with pytest.raises(support.owned.ProcessDatabaseError, match="EXPLICIT_ISOLATION_REQUIRED"):
            support.upgrade(lease)
        boundary.migrate.assert_not_called()


def test_migration_environment_cannot_inherit_libpq_replication_or_endpoint_options(
    boundary, monkeypatch
):
    monkeypatch.setenv("PGOPTIONS", "-c session_replication_role=replica")
    monkeypatch.setenv("PGHOST", "evil")
    with support.restored_database(boundary.source, boundary.archive) as lease:
        assert not any(key.upper().startswith("PG") for key in lease.environment)


@pytest.mark.parametrize(
    "failure,drops",
    [("dump", 0), ("CREATE DATABASE", 0), ("COMMENT ON DATABASE", 0), ("restore", 1)],
)
def test_setup_failures_never_drop_unverified_or_uncreated_database(boundary, failure, drops):
    boundary.fail = failure
    expected = (
        ExceptionGroup if failure == "COMMENT ON DATABASE" else support.owned.ProcessDatabaseError
    )
    with pytest.raises(expected) as caught:
        with support.restored_database(boundary.source, boundary.archive):
            pytest.fail("must not yield")
    assert PRIVATE not in str(caught.value)
    assert len(boundary.drops) == drops
    boundary.migrate.assert_not_called()


@pytest.mark.parametrize("field,value", [("oid", 456), ("owner", 99), ("marker", "other-owner")])
def test_changed_ownership_refuses_cleanup_without_force(boundary, field, value):
    with pytest.raises(support.owned.ProcessDatabaseError, match="OWNERSHIP_MISMATCH"):
        with support.restored_database(boundary.source, boundary.archive):
            setattr(boundary, field, value)
    assert boundary.drops == []


def test_caller_failure_cleans_only_verified_owned_database(boundary):
    with pytest.raises(RuntimeError, match="controlled-caller-failure"):
        with support.restored_database(boundary.source, boundary.archive):
            raise RuntimeError("controlled-caller-failure")
    assert len(boundary.drops) == 1


def test_upgrade_rechecks_ownership_before_migration(boundary):
    with support.restored_database(boundary.source, boundary.archive) as lease:
        original = boundary.oid
        boundary.oid += 1
        with pytest.raises(support.owned.ProcessDatabaseError, match="OWNERSHIP_MISMATCH"):
            support.upgrade(lease)
        boundary.oid = original
        boundary.migrate.assert_not_called()


@pytest.mark.parametrize(
    "field",
    [
        "market_collection_enabled",
        "fund_distributions_enabled",
        "fund_profiles_enabled",
        "fund_cash_sources_enabled",
        "stock_profiles_enabled",
        "stock_daily_display_enabled",
        "incident_monitor_enabled",
    ],
)
def test_upgrade_cannot_enable_collectors_or_monitor(boundary, field):
    with support.restored_database(boundary.source, boundary.archive) as lease:
        altered = replace(lease, settings=lease.settings.model_copy(update={field: True}))
        with pytest.raises(support.owned.ProcessDatabaseError, match="OWNED_TARGET_REQUIRED"):
            support.upgrade(altered)
        boundary.migrate.assert_not_called()


@pytest.mark.parametrize(
    "key,value",
    [
        ("LAICAI_DATABASE_URL", "postgresql+psycopg://laicai:p@127.0.0.1:15432/" + support.SOURCE),
        ("LAICAI_TEST_DATABASE_URL", "other"),
        ("LAICAI_INCIDENT_MONITOR_ENABLED", "1"),
        ("LAICAI_MARKET_COLLECTION_ENABLED", "1"),
        ("LAICAI_FUND_DISTRIBUTIONS_ENABLED", "1"),
        ("LAICAI_FUND_PROFILES_ENABLED", "1"),
        ("LAICAI_STOCK_PROFILES_ENABLED", "1"),
        ("PGOPTIONS", "-c session_replication_role=replica"),
    ],
)
def test_upgrade_rechecks_private_child_environment_not_only_settings(boundary, key, value):
    with support.restored_database(boundary.source, boundary.archive) as lease:
        environment = lease.environment.copy()
        environment[key] = value
        with pytest.raises(support.owned.ProcessDatabaseError, match="OWNED_TARGET_REQUIRED"):
            support.upgrade(replace(lease, environment=environment))
        boundary.migrate.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        lambda lease: replace(lease, marker="unrelated-owner"),
        lambda lease: replace(lease, owner=True),
        lambda lease: replace(lease, oid=0),
        lambda lease: replace(
            lease,
            settings=lease.settings.model_copy(
                update={
                    "database_url": SecretStr(
                        lease.settings.require_database_url().replace(
                            "postgresql+psycopg", "postgresql+psycopg2"
                        )
                    )
                }
            ),
        ),
    ],
)
def test_upgrade_rejects_invalid_marker_identity_or_driver_before_connect(boundary, change):
    with support.restored_database(boundary.source, boundary.archive) as lease:
        before = boundary.connect.call_count
        with pytest.raises(support.owned.ProcessDatabaseError, match="OWNED_TARGET_REQUIRED"):
            support.upgrade(change(lease))
        assert boundary.connect.call_count == before
        boundary.migrate.assert_not_called()


def test_archive_is_exclusive_and_never_overwritten(boundary):
    boundary.archive.write_bytes(b"keep")
    with pytest.raises(support.owned.ProcessDatabaseError, match="ARCHIVE_EXISTS"):
        with support.restored_database(boundary.source, boundary.archive):
            pytest.fail("must reject existing backup")
    assert boundary.archive.read_bytes() == b"keep"
    boundary.connect.assert_not_called()


@pytest.mark.parametrize("flag", support.FLAGS)
def test_flags_gate_before_any_backup_or_connection(boundary, monkeypatch, flag):
    monkeypatch.delenv(flag)
    with pytest.raises(support.owned.ProcessDatabaseError, match="EXPLICIT_ISOLATION_REQUIRED"):
        with support.restored_database(boundary.source, boundary.archive):
            pytest.fail("must reject")
    assert not boundary.archive.exists()
    boundary.connect.assert_not_called()


@pytest.mark.parametrize("suffix", ["?host=evil", "?dbname=other", "?service=evil"])
def test_url_options_cannot_redirect_source(boundary, suffix):
    settings = boundary.source.model_copy(
        update={"database_url": SecretStr(boundary.source.require_database_url() + suffix)}
    )
    with pytest.raises(support.owned.ProcessDatabaseError, match="EXACT_SOURCE_REQUIRED"):
        support.check_source(settings)


@pytest.mark.parametrize(
    "part,value",
    [
        (support.SOURCE, "laicai_preview"),
        ("127.0.0.1", "localhost"),
        ("15432", "5432"),
        ("laicai:", "postgres:"),
    ],
)
def test_source_exact_identity_is_not_general_test_permission(boundary, part, value):
    settings = boundary.source.model_copy(
        update={
            "database_url": SecretStr(boundary.source.require_database_url().replace(part, value))
        }
    )
    with pytest.raises(support.owned.ProcessDatabaseError, match="EXACT_SOURCE_REQUIRED"):
        support.check_source(settings)


def test_private_tool_environment_scrubs_inherited_libpq_redirects(boundary, monkeypatch):
    monkeypatch.setenv("PGHOST", "evil")
    monkeypatch.setenv("PGSERVICE", "evil")
    value = support.tool_environment(boundary.source)
    assert "PGHOST" not in value and "PGSERVICE" not in value
    assert value["PGPASSWORD"] == PRIVATE
    assert PRIVATE not in repr(value)


def test_row_preservation_allows_only_migration_receipt_and_empty_two_tables():
    before = {
        "schema": {},
        "alembic_version": {"count": 1},
        "simulation_facts": {"count": 2, "sha256": "a"},
    }
    after = deepcopy(before) | {name: {"count": 0} for name in support.NEW_TABLES}
    support.verify_rows(before, after)
    for change in (
        {"simulation_facts": {"count": 2, "sha256": "b"}},
        {"platform_incidents": {"count": 1}},
        {"unexpected": {"count": 0}},
        {"alembic_version": {"count": 0}},
    ):
        with pytest.raises(support.owned.ProcessDatabaseError):
            support.verify_rows(before, after | change)


def test_pg_tools_are_hidden_bounded_and_cannot_clean_or_redirect(boundary, monkeypatch, tmp_path):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for name in ("pg_dump.exe", "pg_restore.exe"):
        (binaries / name).write_bytes(b"not executable; subprocess is mocked")
    monkeypatch.setattr(support, "BIN", binaries)
    execute = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(support.subprocess, "run", execute)
    with support.restored_database(boundary.source, boundary.archive) as lease:
        for operation, target in (("dump", support.SOURCE), ("restore", lease.name)):
            RUN_TOOL(operation, lease, boundary.archive, boundary.source)
            args, options = execute.call_args
            assert "--dbname=" + target in args[0]
            assert "--host=127.0.0.1" in args[0] and "--port=15432" in args[0]
            assert "--username=laicai" in args[0] and "--no-password" in args[0]
            assert not any(
                value in args[0] for value in ("--clean", "--create", "--disable-triggers")
            )
            assert PRIVATE not in repr(args[0])
            assert options["stdout"] == options["stderr"] == support.subprocess.DEVNULL
            assert options["timeout"] == 120 and options["check"] is False
            assert PRIVATE not in repr(options["env"])
        with pytest.raises(support.owned.ProcessDatabaseError, match="TOOL_OPERATION_INVALID"):
            RUN_TOOL("clean", lease, boundary.archive, boundary.source)
        execute.return_value.returncode = 1
        with pytest.raises(support.owned.ProcessDatabaseError, match="TOOL_FAILED"):
            RUN_TOOL("restore", lease, boundary.archive, boundary.source)


def catalogs():
    before = dict.fromkeys(support.catalog_support.CATALOG_SQL)
    before.update(
        columns={"parent": [["id", "bigint"]], "child": [["parent_id", "bigint"]]},
        constraints={"child": {"fk": ["f", "FOREIGN KEY(parent_id) REFERENCES parent(id)", True]}},
        indexes={},
        triggers={"parent": {"immutable_history": ["definition", "O"]}},
        enums={"queue_status": [["queued"]]},
        composites={"queue_request": [["id", "bigint"]]},
        functions={"reject_immutable_rewrite()": ["old function"]},
        sequences={"old_seq": ["bigint", 1, 1, 9223372036854775807, 1, False, 1, 7, True]},
    )
    roles = [
        ("public.child", 5, "pg_catalog.RI_FKey_check_ins()"),
        ("public.child", 17, "pg_catalog.RI_FKey_check_upd()"),
        ("public.parent", 9, "pg_catalog.RI_FKey_noaction_del()"),
        ("public.parent", 17, "pg_catalog.RI_FKey_noaction_upd()"),
    ]
    before["constraint_triggers"] = {
        "child": [
            [
                "fk",
                "f",
                "public.parent",
                attached,
                event,
                function,
                False,
                False,
                "",
                None,
                0,
                "",
                "O",
            ]
            for attached, event, function in roles
        ]
    }
    after = deepcopy(before)
    for category in ("columns", "constraints", "indexes"):
        after[category].update(
            {name: [] if category == "columns" else {} for name in support.NEW_TABLES}
        )
    after["triggers"].update(
        {
            "platform_incidents": {
                name: ["definition", "O"]
                for name in (
                    "incident_binding_insert",
                    "incident_binding_requires_first_event",
                    "immutable_history",
                )
            },
            "platform_incident_events": {
                name: ["definition", "O"] for name in ("incident_event_insert", "immutable_history")
            },
        }
    )
    after["functions"].update({name: ["new function"] for name in support.NEW_FUNCTIONS})
    after["sequences"][support.NEW_SEQUENCE] = [
        "bigint",
        1,
        1,
        9223372036854775807,
        1,
        False,
        1,
        1,
        False,
    ]
    return before, after


def test_catalog_preservation_keeps_old_types_protections_functions_and_sequences():
    support.verify_delta(*catalogs())


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v["columns"]["child"].append(["new_column", "text"]),
        lambda v: v["columns"].pop("parent"),
        lambda v: v["triggers"]["parent"]["immutable_history"].__setitem__(1, "D"),
        lambda v: v["constraint_triggers"]["child"].pop(),
        lambda v: v["constraint_triggers"]["child"][0].__setitem__(-1, "D"),
        lambda v: v["enums"]["queue_status"].append(["changed"]),
        lambda v: v["composites"]["queue_request"].append(["extra", "text"]),
        lambda v: v["functions"]["reject_immutable_rewrite()"].__setitem__(0, "changed function"),
        lambda v: v["sequences"]["old_seq"].__setitem__(-2, 8),
        lambda v: v["sequences"][support.NEW_SEQUENCE].__setitem__(-1, True),
        lambda v: v["triggers"]["platform_incidents"].pop("incident_binding_requires_first_event"),
        lambda v: v["functions"].update(unexpected_function=["new body"]),
        lambda v: v["triggers"]["platform_incidents"].update(extra=["definition", "O"]),
    ],
)
def test_catalog_changes_or_disabled_missing_protection_are_rejected(change):
    before, after = catalogs()
    change(after)
    with pytest.raises(
        (support.owned.ProcessDatabaseError, support.catalog_support.PreservationRejected)
    ):
        support.verify_delta(before, after)
