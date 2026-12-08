"""Static migration/model guards; no database or Alembic runtime is opened."""

import importlib.util
from pathlib import Path
from unittest.mock import Mock

from sqlalchemy import CheckConstraint

from laicai.market.profile_models import FundProfileSnapshot

PATH = Path(__file__).resolve().parents[1] / "migrations/versions/0032_fund_profiles.py"


def migration():
    spec = importlib.util.spec_from_file_location("profile_migration", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_profile_migration_is_one_normal_current_successor_and_only_new_table(monkeypatch):
    module = migration()
    assert module.revision == "0032_fund_profiles"
    assert module.down_revision == "0031_task_source_deliveries"
    assert module.branch_labels is module.depends_on is None
    execute = Mock()
    monkeypatch.setattr(module.op, "execute", execute)
    module.upgrade()
    execute.assert_called_once_with(module.UPGRADE_SQL)
    sql = module.UPGRADE_SQL
    assert "CREATE TABLE fund_profile_snapshots" in sql
    assert "REFERENCES instruments(id)" in sql and "payload jsonb NOT NULL" in sql
    assert "BEFORE UPDATE OR DELETE" in sql and "BEFORE TRUNCATE" in sql
    assert "fund profile snapshots are immutable" in sql
    assert all(
        word not in sql
        for word in (
            "simulation_accounts",
            "fund_distribution_snapshots",
            "DISABLE TRIGGER",
            "TRUNCATE TABLE",
        )
    )


def test_nonempty_downgrade_is_forbidden_after_exclusive_lock(monkeypatch):
    module = migration()
    execute = Mock()
    monkeypatch.setattr(module.op, "execute", execute)
    module.downgrade()
    execute.assert_called_once_with(module.DOWNGRADE_SQL)
    sql = module.DOWNGRADE_SQL
    assert sql.index("IN ACCESS EXCLUSIVE MODE") < sql.index("IF EXISTS") < sql.index("DROP TABLE")
    assert "cannot discard immutable fund profiles" in sql
    assert "DROP FUNCTION reject_fund_profile_rewrite()" in sql


def test_profile_model_matches_migration_and_is_not_financial_evidence():
    table = FundProfileSnapshot.__table__
    assert table.name == "fund_profile_snapshots"
    assert set(table.columns.keys()) == {
        "id",
        "instrument_id",
        "received_at",
        "period_start",
        "period_end",
        "payload",
    }
    assert {column.name for column in table.primary_key} == {"id"}
    assert {fk.target_fullname for fk in table.foreign_keys} == {"instruments.id"}
    assert all(not column.nullable for column in table.columns)
    checks = " ".join(
        str(item.sqltext) for item in table.constraints if isinstance(item, CheckConstraint)
    )
    assert "period_start <= period_end" in checks and "jsonb_typeof(payload) = 'object'" in checks
    assert "id ~ '^[0-9a-f]{64}$'" in checks
