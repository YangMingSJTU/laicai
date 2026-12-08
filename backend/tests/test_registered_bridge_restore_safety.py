"""Offline safety checks for the exact, finite registered bridge restore helper."""

from types import SimpleNamespace

import pytest
import verify_registered_account_bridge_restore as restore


@pytest.mark.parametrize("state", ("O", "A"))
def test_accepts_normal_and_always_enabled_triggers(state):
    assert restore.validate_trigger_states(
        [("public", "simulation_facts", "immutable", state)]
    ) == [{"schema": "public", "table": "simulation_facts", "name": "immutable", "enabled": state}]


@pytest.mark.parametrize("state", ("D", "R", "", "O ", "o", 1, None))
def test_refuses_disabled_replica_only_and_invalid_triggers(state):
    with pytest.raises(RuntimeError, match="BRIDGE_RESTORE_TRIGGER_NOT_ENABLED"):
        restore.validate_trigger_states([("public", "simulation_facts", "immutable", state)])


@pytest.mark.parametrize(
    "rows",
    (
        [],
        [("private", "simulation_facts", "immutable", "O")],
        [("public", "", "immutable", "O")],
        [("public", "simulation_facts", "", "O")],
        [("public", "simulation_facts", "immutable")],
        [("public", "simulation_facts", "immutable", "O")] * 2,
    ),
)
def test_refuses_incomplete_or_duplicate_trigger_inventory(rows):
    with pytest.raises(RuntimeError, match="BRIDGE_RESTORE_TRIGGER_NOT_ENABLED"):
        restore.validate_trigger_states(rows)


@pytest.mark.parametrize("database", ("postgres", "laicai_preview", "laicai_test", ""))
def test_refuses_any_unlisted_database(database):
    with pytest.raises(RuntimeError, match="BRIDGE_RESTORE_EXACT_DATABASE_REQUIRED"):
        restore.settings(database, "not-a-real-password")


@pytest.mark.parametrize(
    "name,database",
    (
        ("pg_dump", restore.RESTORED),
        ("pg_restore", restore.DATABASE),
        ("psql", restore.RESTORED),
        ("pg_restore", "laicai_preview"),
    ),
)
def test_refuses_wrong_tool_target_before_spawning(name, database, monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("an invalid command must not be spawned")

    monkeypatch.setattr(restore.subprocess, "run", forbidden)
    with pytest.raises(RuntimeError, match="BRIDGE_RESTORE_TOOL_TARGET_MISMATCH"):
        restore.execute_tool(name, database, {}, [])


def test_existing_archive_refused_before_database_access(monkeypatch):
    monkeypatch.setattr(restore, "DUMP", SimpleNamespace(exists=lambda: True))

    def forbidden(*_args):
        raise AssertionError("existing artifact must stop before database inspection")

    monkeypatch.setattr(restore, "target_metadata", forbidden)
    with pytest.raises(RuntimeError, match="BRIDGE_RESTORE_PRIOR_ARTIFACTS_REFUSED"):
        restore.preflight(None, None, "unused")


def test_existing_target_refused_before_tools_or_restore(monkeypatch):
    monkeypatch.setattr(restore, "DUMP", SimpleNamespace(exists=lambda: False))
    monkeypatch.setattr(restore, "RESULT", SimpleNamespace(exists=lambda: False))
    monkeypatch.setattr(restore, "target_metadata", lambda *_: (restore.ROLE, "existing"))

    def forbidden(*_args):
        raise AssertionError("existing target must stop before any tool execution")

    monkeypatch.setattr(restore, "tools", forbidden)
    with pytest.raises(RuntimeError, match="BRIDGE_RESTORE_EXISTING_TARGET_REFUSED"):
        restore.preflight(None, None, "unused")
