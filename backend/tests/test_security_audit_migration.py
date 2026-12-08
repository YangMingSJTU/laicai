"""Offline security-audit DDL/model checks, never database execution."""

import importlib.util
import re
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import get_args

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

VERSIONS = Path(__file__).resolve().parents[1] / "migrations/versions"
TABLE = "platform_security_audit_events"
REASONS = {"WRITE_HOST_REJECTED", "CROSS_SITE_WRITE_REJECTED", "WRITE_ORIGIN_REJECTED"}
EVENT_KEYS = {
    "contract",
    "occurrence_id",
    "actor",
    "action",
    "object_kind",
    "object_id",
    "before_version",
    "after_version",
    "reason",
    "occurred_at",
}


def model():
    return import_module("laicai.platform.security_audit_models")


def migration():
    spec = importlib.util.spec_from_file_location(
        "security_audit_migration", VERSIONS / "0043_security_audit.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def function(sql, name):
    match = re.search(r"CREATE FUNCTION " + name + r"\([\s\S]*?\$\$;", sql)
    assert match is not None
    return match.group()


def test_one_normal_successor_and_only_frozen_execute_entrypoints(monkeypatch):
    module = migration()
    assert module.revision == "0043_security_audit"
    assert module.down_revision == "0042_fund_cash_recovery"
    assert module.branch_labels is module.depends_on is None
    scripts = ScriptDirectory(str(VERSIONS.parent))
    assert scripts.get_heads() == ["0051_intraday_monitor"]
    assert scripts.get_revision("0044_exchange_schedule").down_revision == module.revision
    calls = []
    monkeypatch.setattr(module, "op", SimpleNamespace(execute=calls.append))
    module.upgrade()
    module.downgrade()
    assert calls == [module.UPGRADE_SQL, module.DOWNGRADE_SQL]


def test_model_is_exact_append_only_row_without_sequence_or_implicit_defaults():
    module = model()
    table = module.SecurityAuditEvent.__table__
    assert module.LOCK_KEY == (91817, 20261024)
    assert table.name == TABLE
    assert set(table.columns.keys()) == {
        "id",
        "ordinal",
        "previous_id",
        "occurrence_id",
        "occurred_at",
        "recorded_at",
        "payload",
    }
    assert {column.name for column in table.primary_key} == {"id"}
    assert {column.name for column in table.columns if column.nullable} == {"previous_id"}
    for key, length in (("id", 64), ("previous_id", 64), ("occurrence_id", 32)):
        assert table.c[key].type.length == length
    assert str(table.c.ordinal.type) == "BIGINT"
    assert str(table.c.payload.type) == "JSONB"
    assert all(table.c[key].type.timezone for key in ("occurred_at", "recorded_at"))
    assert all(
        column.identity is None and column.default is None and column.server_default is None
        for column in table.columns
    )


def test_model_uniqueness_binds_root_occurrence_successor_and_continuous_ordinal():
    table = model().SecurityAuditEvent.__table__
    unique = {
        tuple(column.name for column in constraint.columns)
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert unique == {("ordinal",), ("previous_id",), ("occurrence_id",)}
    foreign = [item for item in table.constraints if isinstance(item, ForeignKeyConstraint)]
    assert len(foreign) == 1
    assert tuple(foreign[0].column_keys) == ("previous_id",)
    assert tuple(item.target_fullname for item in foreign[0].elements) == (TABLE + ".id",)
    indexes = list(table.indexes)
    assert len(indexes) == 1 and indexes[0].unique is True
    assert str(indexes[0].dialect_options["postgresql"]["where"]) == "previous_id IS NULL"
    assert "((true))" in str(CreateIndex(indexes[0]).compile(dialect=postgresql.dialect()))


def test_model_and_migration_constraints_match_without_touching_older_tables():
    table = model().SecurityAuditEvent.__table__
    sql = migration().UPGRADE_SQL
    compiled = str(CreateTable(table).compile(dialect=postgresql.dialect()))
    assert re.findall(r"CREATE TABLE ([a-z_]+)", sql) == [TABLE]
    for constraint in table.constraints:
        assert constraint.name and len(constraint.name.encode()) <= 63
        assert f"CONSTRAINT {constraint.name}" in sql
    checks = " ".join(str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint))
    for required in (
        "id ~ '^[0-9a-f]{64}$'",
        "occurrence_id ~ '^[0-9a-f]{32}$'",
        "ordinal BETWEEN 1 AND 9007199254740991",
        "ordinal = 1 AND previous_id IS NULL",
        "ordinal > 1 AND previous_id IS NOT NULL",
        "occurred_at <= recorded_at",
        "isfinite(occurred_at)",
        "isfinite(recorded_at)",
        "jsonb_typeof(payload) = 'object'",
        "pg_column_size(payload) <= 4096",
    ):
        assert required in checks and required in sql
    assert "SERIAL" not in compiled and "GENERATED" not in compiled
    assert "TIMESTAMP WITH TIME ZONE NOT NULL" in compiled
    for forbidden in (
        "CREATE SEQUENCE",
        "GENERATED",
        "CREATE EXTENSION",
        "INSERT INTO",
        "ALTER TABLE",
        "DISABLE TRIGGER",
        "CASCADE",
        "simulation_",
        "procrastinate",
        "worker_scan",
    ):
        assert forbidden.lower() not in sql.lower()


def test_insert_requires_independent_lock_before_selecting_and_validating_head():
    guard = function(migration().UPGRADE_SQL, "validate_security_audit_insert")
    lock = "classid=91817 AND objid=20261024"
    assert lock in guard
    assert "pid=pg_backend_pid()" in guard and "objsubid=2" in guard
    assert "mode='ExclusiveLock' AND granted" in guard
    assert guard.index(lock) < guard.index("SELECT * INTO previous")
    assert f"FROM {TABLE} ORDER BY ordinal DESC LIMIT 1" in guard
    for required in (
        "NEW.ordinal != 1",
        "NEW.previous_id IS NOT NULL",
        "NEW.ordinal != previous.ordinal+1",
        "NEW.previous_id IS DISTINCT FROM previous.id",
        "NEW.recorded_at < previous.recorded_at",
    ):
        assert required in guard
    assert "NEW.occurred_at < previous.occurred_at" not in guard
    assert "nextval" not in guard.lower() and "clock_timestamp" not in guard.lower()


def test_payload_shape_and_types_are_closed_before_clock_cast():
    guard = function(migration().UPGRADE_SQL, "validate_security_audit_insert")
    assert "jsonb_object_keys(NEW.payload)" in guard and "array_agg(key ORDER BY key)" in guard
    key_match = re.search(r"expected_keys text\[\] := ARRAY\[([^;]+)\];", guard)
    assert key_match is not None
    keys = re.findall(r"'([a-z_]+)'", key_match[1])
    assert keys == sorted(EVENT_KEYS)
    assert "jsonb_typeof(NEW.payload->field) IS DISTINCT FROM 'string'" in guard
    for key in ("object_id", "before_version", "after_version"):
        assert f"NEW.payload->'{key}' IS DISTINCT FROM 'null'::jsonb" in guard
    assert "NEW.payload->>'occurrence_id' IS DISTINCT FROM NEW.occurrence_id" in guard
    assert "payload_occurred IS DISTINCT FROM NEW.occurred_at" in guard
    assert guard.index("jsonb_object_keys") < guard.index("payload_clock::timestamptz")
    for fixed in (
        "platform-security-audit-event/v1",
        "unidentified_request",
        "write_rejected",
        "local_write_boundary",
        *REASONS,
    ):
        assert f"'{fixed}'" in guard
    assert "EXCEPTION WHEN OTHERS" in guard


def test_frozen_sql_vocabulary_matches_independent_current_event_contract():
    contract = import_module("laicai.platform.security_audit_contract")
    assert set(contract.Event.model_fields) == EVENT_KEYS
    assert set(get_args(contract.Reason)) == REASONS
    assert contract.EVENT_CONTRACT == "platform-security-audit-event/v1"
    assert contract.MAX_SAFE == 9007199254740991
    assert "from laicai" not in (VERSIONS / "0043_security_audit.py").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "value,valid",
    [
        ("2026-10-24T02:03:04Z", True),
        ("2026-10-24T02:03:04+00:00", True),
        ("2026-10-24T02:03:04.123456+00:00", True),
        ("2026-10-24T02:03:04.1Z", True),
        ("2026-10-24T02:03:04.1234567Z", False),
        ("2026-10-24T02:03:04.Z", False),
        ("2026-10-24T02:03:04", False),
        ("2026-10-24 02:03:04Z", False),
        ("2026-10-24T02:03:04+08:00", False),
        ("2026-10-24T02:03:04-00:00", False),
        ("2026-10-24T24:03:04Z", False),
        ("2026-10-24T02:60:04Z", False),
        ("2026-10-24T02:03:60Z", False),
        ("infinity", False),
        ("true", False),
        ("2026-10-24T02:03:04Z\n", False),
    ],
)
def test_clock_lexical_contract_preserves_operational_microseconds_only(value, valid):
    # Valid calendar days and the timestamp-column comparison require actual PG;
    # this offline test checks only the exact frozen lexical whitelist.
    pattern = migration().UTC_PATTERN
    assert (re.fullmatch(pattern, value) is not None) is valid
    assert pattern in migration().UPGRADE_SQL


def test_only_three_new_triggers_and_empty_only_downgrade():
    module = migration()
    sql = module.UPGRADE_SQL
    assert sql.count("CREATE TRIGGER ") == 3
    assert sql.count("CREATE FUNCTION ") == 2
    assert f"BEFORE INSERT ON {TABLE}" in sql
    assert f"BEFORE UPDATE OR DELETE ON {TABLE}" in sql
    assert f"BEFORE TRUNCATE ON {TABLE}" in sql
    assert "FOR EACH STATEMENT EXECUTE FUNCTION reject_security_audit_rewrite()" in sql
    down = module.DOWNGRADE_SQL
    assert down.index(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE") < down.index("IF EXISTS")
    assert f"EXISTS(SELECT 1 FROM {TABLE})" in down
    assert down.index("RAISE EXCEPTION") < down.index("DROP TABLE") < down.index("DROP FUNCTION")
    assert re.findall(r"DROP TABLE ([a-z_]+)", down) == [TABLE]
    for forbidden in ("CASCADE", "DELETE FROM", "TRUNCATE", "DISABLE TRIGGER"):
        assert forbidden not in down
