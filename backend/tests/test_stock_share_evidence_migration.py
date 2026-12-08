"""Static normal0048 migration checks; no PostgreSQL resources are opened."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

from alembic.script import ScriptDirectory
from sqlalchemy import ForeignKeyConstraint, PrimaryKeyConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import AddConstraint

from laicai.market.models import Instrument  # noqa: F401 - resolve existing FK target
from laicai.market.stock_share_evidence_models import (
    StockShareEvidenceReceipt,
    StockShareEvidenceSnapshot,
)

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"
TABLES = ("stock_share_evidence_snapshots", "stock_share_evidence_receipts")


def migration():
    spec = importlib.util.spec_from_file_location(
        "stock_share_evidence_migration", VERSIONS / "0048_stock_share_evidence.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compact(value):
    return re.sub(r"\s+", "", value).lower()


def test_normal_successor_only_executes_its_static_sql(monkeypatch):
    module = migration()
    assert module.revision == "0048_stock_share_evidence"
    assert module.down_revision == "0047_calendar_receipts"
    assert module.branch_labels is module.depends_on is None
    assert ScriptDirectory(str(VERSIONS.parent)).get_heads() == ["0051_intraday_monitor"]
    calls = []
    monkeypatch.setattr(module, "op", SimpleNamespace(execute=calls.append))
    module.upgrade()
    module.downgrade()
    assert calls == [module.UPGRADE_SQL, module.DOWNGRADE_SQL]
    assert "from laicai" not in (VERSIONS / "0048_stock_share_evidence.py").read_text(
        encoding="utf-8"
    )


def test_all_complete_orm_constraint_definitions_match_migration_not_only_names():
    sql = migration().UPGRADE_SQL
    for model in (StockShareEvidenceSnapshot, StockShareEvidenceReceipt):
        table = model.__table__
        for constraint in table.constraints:
            compiled = str(AddConstraint(constraint).compile(dialect=postgresql.dialect()))
            if isinstance(constraint, PrimaryKeyConstraint):
                assert tuple(column.name for column in constraint.columns) == ("id",)
                definition = f"id varchar(64) NOT NULL CONSTRAINT {constraint.name} PRIMARY KEY"
            elif isinstance(constraint, ForeignKeyConstraint) and len(constraint.elements) == 1:
                assert constraint.elements[0].target_fullname == "instruments.id"
                assert tuple(constraint.column_keys) == ("instrument_id",)
                definition = (
                    f"instrument_id varchar(64) NOT NULL CONSTRAINT {constraint.name} "
                    "REFERENCES instruments(id)"
                )
            else:
                definition = compiled.split(" ADD ", 1)[1]
            assert compact(definition) in compact(sql)
    assert "6291456" in sql and "12582912" not in sql


def test_only_two_own_tables_four_immutable_protections_and_one_guard_function():
    sql = migration().UPGRADE_SQL
    assert re.findall(r"CREATE TABLE ([a-z_]+)", sql) == list(TABLES)
    assert re.findall(r"CREATE FUNCTION ([a-z_]+)", sql) == ["reject_stock_share_evidence_rewrite"]
    assert re.findall(r"BEFORE UPDATE OR DELETE ON ([a-z_]+)", sql) == list(TABLES)
    assert re.findall(r"BEFORE TRUNCATE ON ([a-z_]+)", sql) == list(TABLES)
    assert sql.count("FOR EACH ROW") == sql.count("FOR EACH STATEMENT") == 2
    assert sql.count("EXECUTE FUNCTION reject_stock_share_evidence_rewrite()") == 4
    assert "RAISE EXCEPTION 'stock share evidence history is immutable'" in sql
    assert sql.count("ALTER TABLE") == 1


def test_cycle_has_exact_three_column_first_binding_and_two_column_back_binding():
    sql = compact(migration().UPGRADE_SQL)
    assert (
        "foreignkey(first_receipt_id,instrument_id,id)references"
        "stock_share_evidence_receipts(id,instrument_id,snapshot_id)"
        "deferrableinitiallydeferred"
    ) in sql
    assert "unique(id,instrument_id,snapshot_id)" in sql
    assert (
        "foreignkey(snapshot_id,instrument_id)referencesstock_share_evidence_snapshots(id,instrument_id)"
    ) in sql
    assert sql.count("deferrableinitiallydeferred") == 1


def test_no_old_table_edits_instrument_seeding_permissions_or_new_sequences():
    sql = migration().UPGRADE_SQL.lower()
    for forbidden in (
        "create sequence",
        "bigserial",
        "generated",
        "insert into",
        "update instruments",
        "delete from",
        "disable trigger",
        "cascade",
        "simulation_",
        "procrastinate",
        "worker_scan",
        "account_",
        "stock_cash_evidence",
        "market_calendar_collection_receipts",
    ):
        assert forbidden not in sql
    assert sql.count("references instruments(id)") == 2
    assert sql.count("instrument_id = 'xshg:600519'") == 2


def test_downgrade_locks_both_tables_and_refuses_any_rows_before_only_own_drops():
    sql = migration().DOWNGRADE_SQL
    assert sql.index("ACCESS EXCLUSIVE MODE") < sql.index("IF EXISTS") < sql.index("DROP TABLE")
    assert "LOCK TABLE stock_share_evidence_receipts, stock_share_evidence_snapshots" in sql
    assert all(f"EXISTS(SELECT 1 FROM {table})" in sql for table in TABLES)
    assert "cannot discard immutable stock share evidence history" in sql
    assert sql.index("DROP CONSTRAINT") < sql.index("DROP TABLE stock_share_evidence_receipts")
    assert re.findall(r"DROP TABLE ([a-z_]+)", sql) == list(reversed(TABLES))
    assert re.findall(r"DROP FUNCTION ([a-z_]+)", sql) == ["reject_stock_share_evidence_rewrite"]
    assert "CASCADE" not in sql and "DELETE FROM" not in sql and "TRUNCATE" not in sql
