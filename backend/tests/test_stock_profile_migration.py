"""Static normal-successor DDL and model checks; never opens a database."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import Mock

from sqlalchemy import CheckConstraint

from laicai.market.stock_profile_models import StockProfileReceipt, StockProfileSnapshot

PATH = Path(__file__).resolve().parents[1] / "migrations/versions/0033_stock_profiles.py"


def migration():
    spec = spec_from_file_location("stock_profile_migration", PATH)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_stock_migration_is_normal_successor_and_self_contained(monkeypatch):
    module = migration()
    assert module.revision == "0033_stock_profiles"
    assert module.down_revision == "0032_fund_profiles"
    assert module.branch_labels is module.depends_on is None
    execute = Mock()
    monkeypatch.setattr(module.op, "execute", execute)
    module.upgrade()
    execute.assert_called_once_with(module.UPGRADE_SQL)
    sql = module.UPGRADE_SQL
    assert "'XSHG:600519','600519','XSHG','贵州茅台','stock'" in sql
    assert "ON CONFLICT DO NOTHING" in sql and "unverified" in sql
    assert '"profile":{"status":"not_connected"' in sql
    for capability in ("daily_bars", "distributions", "research", "simulation"):
        assert f'"{capability}":{{"status":"disabled"' in sql
    assert "CREATE TABLE stock_profile_snapshots" in sql
    assert "CREATE TABLE stock_profile_receipts" in sql
    assert "UNIQUE(instrument_id,ordinal)" in sql
    assert "FOREIGN KEY(snapshot_id,instrument_id)" in sql
    assert sql.count("BEFORE UPDATE OR DELETE") == sql.count("BEFORE TRUNCATE") == 2
    assert not any(word in sql for word in ("MAX(", "DISABLE TRIGGER", "IDENTITY", "watchlist"))


def test_both_nonempty_tables_guard_downgrade_before_drop(monkeypatch):
    module = migration()
    execute = Mock()
    monkeypatch.setattr(module.op, "execute", execute)
    module.downgrade()
    execute.assert_called_once_with(module.DOWNGRADE_SQL)
    sql = module.DOWNGRADE_SQL
    assert sql.index("IN ACCESS EXCLUSIVE MODE") < sql.index("IF EXISTS") < sql.index("DROP TABLE")
    assert "EXISTS(SELECT 1 FROM stock_profile_receipts)" in sql
    assert "EXISTS(SELECT 1 FROM stock_profile_snapshots)" in sql
    assert "cannot discard immutable stock profile history" in sql
    assert "DELETE FROM instruments" not in sql


def test_models_match_exact_display_only_tables():
    expected = (
        (StockProfileSnapshot, {"id", "instrument_id", "received_at", "payload"}),
        (
            StockProfileReceipt,
            {"id", "instrument_id", "snapshot_id", "ordinal", "received_at", "payload"},
        ),
    )
    for model, columns in expected:
        table = model.__table__
        assert set(table.columns.keys()) == columns
        assert {column.name for column in table.primary_key} == {"id"}
        assert all(not column.nullable for column in table.columns)
        checks = " ".join(
            str(item.sqltext) for item in table.constraints if isinstance(item, CheckConstraint)
        )
        assert "id ~ '^[0-9a-f]{64}$'" in checks
        assert "instrument_id = 'XSHG:600519'" in checks
        assert "jsonb_typeof(payload) = 'object'" in checks
    assert {fk.target_fullname for fk in StockProfileReceipt.__table__.foreign_keys} == {
        "instruments.id",
        "stock_profile_snapshots.id",
        "stock_profile_snapshots.instrument_id",
    }
