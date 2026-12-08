"""Frozen source-reference DDL/model checks; these tests never execute a migration."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from laicai.market.exchange_schedule_models import MarketExchangeScheduleReceipt

VERSIONS = Path(__file__).resolve().parents[1] / "migrations/versions"
TABLE = "market_exchange_schedule_receipts"


def migration():
    spec = importlib.util.spec_from_file_location(
        "exchange_schedule_migration", VERSIONS / "0044_exchange_schedule.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_one_static_normal_successor_and_frozen_entrypoints(monkeypatch):
    module = migration()
    assert module.revision == "0044_exchange_schedule"
    assert module.down_revision == "0043_security_audit"
    assert module.branch_labels is module.depends_on is None
    scripts = ScriptDirectory(str(VERSIONS.parent))
    assert scripts.get_heads() == ["0051_intraday_monitor"]
    assert scripts.get_revision("0045_stock_cash_evidence").down_revision == module.revision
    calls = []
    monkeypatch.setattr(module, "op", SimpleNamespace(execute=calls.append))
    module.upgrade()
    module.downgrade()
    assert calls == [module.UPGRADE_SQL, module.DOWNGRADE_SQL]
    assert "from laicai" not in (VERSIONS / "0044_exchange_schedule.py").read_text(encoding="utf-8")


def test_model_has_only_payload_id_and_independent_database_clock():
    table = MarketExchangeScheduleReceipt.__table__
    assert table.name == TABLE
    assert set(table.columns.keys()) == {"id", "recorded_at", "payload"}
    assert {column.name for column in table.primary_key} == {"id"}
    assert not any(column.nullable for column in table.columns)
    assert str(table.c.payload.type) == "JSONB"
    assert table.c.id.type.length == 64
    assert table.c.recorded_at.type.timezone is True
    assert str(table.c.recorded_at.server_default.arg) == "clock_timestamp()"
    assert all(column.default is None and column.identity is None for column in table.columns)
    assert all(column.server_default is None for column in (table.c.id, table.c.payload))
    assert not table.foreign_keys
    indexes = list(table.indexes)
    assert len(indexes) == 1 and indexes[0].unique is False
    assert tuple(column.name for column in indexes[0].columns) == ("recorded_at", "id")


def test_model_checks_and_index_match_independent_static_migration():
    table = MarketExchangeScheduleReceipt.__table__
    sql = migration().UPGRADE_SQL
    assert re.findall(r"CREATE TABLE ([a-z_]+)", sql) == [TABLE]
    for constraint in table.constraints:
        assert constraint.name and len(constraint.name.encode()) <= 63
        assert f"CONSTRAINT {constraint.name}" in sql
    for check in (
        str(item.sqltext) for item in table.constraints if isinstance(item, CheckConstraint)
    ):
        assert check in sql
    assert "DEFAULT clock_timestamp()" in sql
    assert "ON market_exchange_schedule_receipts (recorded_at, id)" in sql
    assert "clock_timestamp()" in str(CreateTable(table).compile(dialect=postgresql.dialect()))


def test_upgrade_only_adds_one_table_two_protections_and_no_financial_hooks():
    sql = migration().UPGRADE_SQL
    assert sql.count("CREATE TRIGGER ") == 2
    assert sql.count("BEFORE UPDATE OR DELETE") == sql.count("BEFORE TRUNCATE") == 1
    assert sql.count("CREATE FUNCTION ") == 1
    assert "FOR EACH ROW EXECUTE FUNCTION reject_exchange_schedule_rewrite()" in sql
    assert "FOR EACH STATEMENT EXECUTE FUNCTION reject_exchange_schedule_rewrite()" in sql
    for forbidden in (
        "INSERT INTO",
        "ALTER TABLE",
        "CREATE SEQUENCE",
        "CREATE EXTENSION",
        "DISABLE TRIGGER",
        "CASCADE",
        "simulation_",
        "procrastinate",
        "worker_scan",
    ):
        assert forbidden.lower() not in sql.lower()


def test_nonempty_downgrade_refuses_history_loss_before_drop():
    sql = migration().DOWNGRADE_SQL
    assert sql.index("ACCESS EXCLUSIVE MODE") < sql.index("IF EXISTS") < sql.index("DROP TABLE")
    assert f"IF EXISTS(SELECT 1 FROM {TABLE})" in sql
    assert "RAISE EXCEPTION 'cannot discard immutable exchange schedule source history'" in sql
    assert "CASCADE" not in sql and "DELETE FROM" not in sql
