"""Offline successor/model checks; do not execute DDL against any database."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from laicai.market.fund_cash_recovery_models import FundCashRecoveryEvent
from laicai.market.models import Instrument  # noqa: F401 - resolve the existing FK only

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


def migration():
    spec = importlib.util.spec_from_file_location(
        "fund_cash_recovery_migration", VERSIONS / "0042_fund_cash_recovery.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_recovery_is_static_and_precedes_the_security_and_schedule_successors(monkeypatch):
    module = migration()
    assert module.revision == "0042_fund_cash_recovery"
    assert module.down_revision == "0041_fund_cash_sources"
    assert module.branch_labels is module.depends_on is None
    scripts = ScriptDirectory(str(VERSIONS.parent))
    assert scripts.get_heads() == ["0051_intraday_monitor"]
    assert scripts.get_revision("0043_security_audit").down_revision == module.revision
    calls = []
    monkeypatch.setattr(module, "op", SimpleNamespace(execute=calls.append))
    module.upgrade()
    module.downgrade()
    assert calls == [module.UPGRADE_SQL, module.DOWNGRADE_SQL]


def test_adds_exactly_one_append_only_table_two_protections_and_no_allocated_sequence():
    sql = migration().UPGRADE_SQL
    assert re.findall(r"CREATE TABLE ([a-z_]+)", sql) == ["fund_cash_recovery_events"]
    assert sql.count("CREATE TRIGGER ") == 2
    assert sql.count("BEFORE UPDATE OR DELETE") == sql.count("BEFORE TRUNCATE") == 1
    assert sql.count("CREATE FUNCTION ") == 1
    assert "fund cash recovery history is immutable" in sql
    assert "WHERE previous_id IS NULL" in sql
    for forbidden in (
        "CREATE SEQUENCE",
        "SERIAL",
        "GENERATED",
        "INSERT INTO",
        "UPDATE instruments",
        "DISABLE TRIGGER",
        "CASCADE",
        "simulation_",
        "platform_metadata",
        "worker_scan",
        "ALTER TABLE fund_cash_source",
    ):
        assert forbidden.lower() not in sql.lower()


def test_model_preserves_complete_payload_and_strong_named_chain_constraints():
    table = FundCashRecoveryEvent.__table__
    sql = migration().UPGRADE_SQL
    assert table.name == "fund_cash_recovery_events"
    assert set(table.c.keys()) == {
        "id",
        "instrument_id",
        "ordinal",
        "previous_id",
        "kind",
        "attempt_id",
        "request_id",
        "event_digest",
        "recorded_at",
        "payload",
    }
    assert {column.name for column in table.c if column.nullable} == {"previous_id", "request_id"}
    assert {column.name for column in table.primary_key} == {"id"}
    assert table.c.recorded_at.type.timezone is True
    assert str(table.c.ordinal.type) == "BIGINT" and str(table.c.payload.type) == "JSONB"
    assert all(column.default is column.server_default is None for column in table.c)
    for item in table.constraints:
        assert item.name and len(item.name.encode()) <= 63
        assert f"CONSTRAINT {item.name}" in sql
    unique = {
        tuple(column.name for column in item.columns)
        for item in table.constraints
        if isinstance(item, UniqueConstraint)
    }
    assert unique == {
        ("id", "instrument_id"),
        ("instrument_id", "ordinal"),
        ("instrument_id", "previous_id"),
        ("kind", "attempt_id"),
        ("kind", "request_id"),
    }
    previous = next(
        item
        for item in table.constraints
        if isinstance(item, ForeignKeyConstraint) and item.name == "fk_fund_cash_recovery_previous"
    )
    assert tuple(previous.column_keys) == ("previous_id", "instrument_id")
    assert tuple(item.target_fullname for item in previous.elements) == (
        "fund_cash_recovery_events.id",
        "fund_cash_recovery_events.instrument_id",
    )
    checks = " ".join(
        str(item.sqltext) for item in table.constraints if isinstance(item, CheckConstraint)
    )
    for required in (
        "ordinal > 0",
        "ordinal = 1 AND previous_id IS NULL",
        "ordinal > 1 AND previous_id IS NOT NULL",
        "kind = 'started' AND request_id IS NULL",
        "kind IN ('rearmed','consumed') AND request_id IS NOT NULL",
        "pg_column_size(payload) <= 8192",
    ):
        assert required in checks


def test_postgresql_compilation_matches_migration_types_and_root_uniqueness():
    table = FundCashRecoveryEvent.__table__
    dialect = postgresql.dialect()
    sql = str(CreateTable(table).compile(dialect=dialect))
    assert "SERIAL" not in sql
    assert "ordinal BIGINT NOT NULL" in sql
    assert "payload JSONB NOT NULL" in sql
    assert "recorded_at TIMESTAMP WITH TIME ZONE NOT NULL" in sql
    indexes = [str(CreateIndex(item).compile(dialect=dialect)) for item in table.indexes]
    assert indexes == [
        "CREATE UNIQUE INDEX uq_fund_cash_recovery_root ON fund_cash_recovery_events "
        "(instrument_id) WHERE previous_id IS NULL"
    ]


def test_downgrade_refuses_nonempty_history_before_dropping_any_object():
    sql = migration().DOWNGRADE_SQL
    assert sql.index("LOCK TABLE") < sql.index("IF EXISTS") < sql.index("RAISE EXCEPTION")
    assert sql.index("RAISE EXCEPTION") < sql.index("DROP TABLE") < sql.index("DROP FUNCTION")
    assert "cannot discard immutable fund cash recovery history" in sql
    assert "EXISTS(SELECT 1 FROM fund_cash_recovery_events)" in sql
    for forbidden in ("DISABLE TRIGGER", "CASCADE", "DELETE FROM", "TRUNCATE"):
        assert forbidden not in sql
