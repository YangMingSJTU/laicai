"""Read the frozen ordinary successor; do not execute a migration against a DB."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint

from laicai.market.calendar_receipt_models import MarketCalendarCollectionReceipt

VERSIONS = Path(__file__).resolve().parents[1] / "migrations/versions"
TABLE = "market_calendar_collection_receipts"


def migration():
    spec = importlib.util.spec_from_file_location(
        "calendar_receipts_migration", VERSIONS / "0047_calendar_receipts.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_single_normal_successor_has_no_business_import_or_data_backfill(monkeypatch):
    module = migration()
    assert module.revision == "0047_calendar_receipts"
    assert module.down_revision == "0046_forward_simulation"
    assert module.branch_labels is module.depends_on is None
    assert ScriptDirectory(str(VERSIONS.parent)).get_heads() == ["0051_intraday_monitor"]
    calls = []
    monkeypatch.setattr(module, "op", SimpleNamespace(execute=calls.append))
    module.upgrade()
    module.downgrade()
    assert calls == [module.UPGRADE_SQL, module.DOWNGRADE_SQL]
    source = (VERSIONS / "0047_calendar_receipts.py").read_text(encoding="utf-8")
    assert "from laicai" not in source


def test_model_constraints_and_independent_clock_exactly_match_static_sql():
    table = MarketCalendarCollectionReceipt.__table__
    sql = migration().UPGRADE_SQL
    assert re.findall(r"CREATE TABLE ([a-z_]+)", sql) == [TABLE]
    for constraint in table.constraints:
        assert constraint.name and len(constraint.name.encode()) <= 63
        assert f"CONSTRAINT {constraint.name}" in sql
        if isinstance(constraint, CheckConstraint):
            assert str(constraint.sqltext) in sql
    assert "DEFAULT clock_timestamp()" in sql
    assert "REFERENCES calendar_snapshots(id) ON DELETE RESTRICT" in sql
    assert "(calendar_snapshot_id, registered_at, id)" in sql


def test_only_one_table_and_two_normal_immutable_protections_are_added():
    sql = migration().UPGRADE_SQL
    assert sql.count("CREATE TRIGGER ") == 2
    assert sql.count("CREATE FUNCTION ") == 1
    assert sql.count("BEFORE UPDATE OR DELETE") == sql.count("BEFORE TRUNCATE") == 1
    for forbidden in (
        "ALTER TABLE",
        "INSERT INTO",
        "CREATE SEQUENCE",
        "CREATE EXTENSION",
        "DISABLE TRIGGER",
        "CASCADE",
        "simulation_",
        "worker_scan",
        "procrastinate",
    ):
        assert forbidden.lower() not in sql.lower()


def test_nonempty_downgrade_refuses_before_dropping_receipts_or_parent_history():
    sql = migration().DOWNGRADE_SQL
    assert sql.index("ACCESS EXCLUSIVE MODE") < sql.index("IF EXISTS") < sql.index("DROP TABLE")
    assert f"IF EXISTS(SELECT 1 FROM {TABLE})" in sql
    assert "RAISE EXCEPTION 'cannot discard immutable calendar collection receipt history'" in sql
    assert "CASCADE" not in sql and "DELETE FROM" not in sql
    assert "DROP TABLE calendar_snapshots" not in sql
