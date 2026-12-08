"""Static0045 DDL/model boundaries; never open a database."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import AddConstraint, CreateTable

from laicai.market.models import Instrument  # noqa: F401 - resolve the existing FK target
from laicai.market.stock_cash_evidence_models import (
    MAX_ORDINAL,
    MAX_PAYLOAD_BYTES,
    UTC_PATTERN,
    StockCashEvidenceReceipt,
    StockCashEvidenceSnapshot,
)

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"
TABLES = ("stock_cash_evidence_snapshots", "stock_cash_evidence_receipts")


def migration():
    spec = importlib.util.spec_from_file_location(
        "stock_cash_evidence_migration", VERSIONS / "0045_stock_cash_evidence.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_single_normal_successor_and_only_explicit_static_execute(monkeypatch):
    module = migration()
    assert module.revision == "0045_stock_cash_evidence"
    assert module.down_revision == "0044_exchange_schedule"
    assert module.branch_labels is module.depends_on is None
    assert ScriptDirectory(str(VERSIONS.parent)).get_heads() == ["0051_intraday_monitor"]
    calls = []
    monkeypatch.setattr(module, "op", SimpleNamespace(execute=calls.append))
    module.upgrade()
    module.downgrade()
    assert calls == [module.UPGRADE_SQL, module.DOWNGRADE_SQL]


def test_only_two_independent_tables_four_protections_and_no_permissions_or_sequences():
    sql = migration().UPGRADE_SQL
    assert re.findall(r"CREATE TABLE ([a-z_]+)", sql) == list(TABLES)
    assert sql.count("CREATE TRIGGER ") == 4
    assert sql.count("BEFORE UPDATE OR DELETE") == sql.count("BEFORE TRUNCATE") == 2
    assert sql.count("CREATE FUNCTION ") == 1
    for forbidden in (
        "CREATE SEQUENCE",
        "GENERATED",
        "bigserial",
        "INSERT INTO",
        "UPDATE instruments",
        "DISABLE TRIGGER",
        "CASCADE",
        "simulation_",
        "procrastinate",
        "worker_scan",
        "account_",
    ):
        assert forbidden.lower() not in sql.lower()
    assert "stock cash evidence history is immutable" in sql


@pytest.mark.parametrize(
    "model,name,extra",
    [
        (StockCashEvidenceSnapshot, TABLES[0], {"first_receipt_id"}),
        (StockCashEvidenceReceipt, TABLES[1], {"snapshot_id", "ordinal"}),
    ],
)
def test_models_preserve_original_payload_clock_strings_and_db_registration(model, name, extra):
    table = model.__table__
    assert table.name == name
    assert set(table.columns) == {table.c[key] for key in table.columns.keys()}
    assert set(table.columns.keys()) == {
        "id",
        "instrument_id",
        "started_at",
        "completed_at",
        "recorded_at",
        "payload",
        *extra,
    }
    assert all(not column.nullable for column in table.columns)
    assert {column.name for column in table.primary_key} == {"id"}
    assert table.c.recorded_at.type.timezone is True
    assert str(table.c.recorded_at.server_default.arg) == "clock_timestamp()"
    assert all(column.default is None for column in table.columns)
    assert all(
        column.server_default is None for column in table.columns if column.name != "recorded_at"
    )
    assert str(table.c.payload.type) == "JSONB"
    for key in ("started_at", "completed_at"):
        assert str(table.c[key].type) == "VARCHAR(33)"
    for key in ("id", "instrument_id", *extra - {"ordinal"}):
        assert table.c[key].type.length == 64
    checks = " ".join(str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint))
    for required in (
        "instrument_id = 'XSHG:600519'",
        "jsonb_typeof(payload) = 'object'",
        f"octet_length(payload::text) <= {MAX_PAYLOAD_BYTES}",
        f"started_at ~ '{UTC_PATTERN}'",
        f"completed_at ~ '{UTC_PATTERN}'",
        "isfinite(recorded_at)",
        "CAST(completed_at AS timestamptz) <= recorded_at",
    ):
        assert required in checks
    if "ordinal" in extra:
        assert str(table.c.ordinal.type) == "BIGINT"
        assert f"ordinal BETWEEN 1 AND {MAX_ORDINAL}" in checks
    assert MAX_ORDINAL == 9_007_199_254_740_991
    assert MAX_PAYLOAD_BYTES == 12 * 1024 * 1024


def test_model_and_migration_constraints_compile_identically():
    sql = migration().UPGRADE_SQL
    for model in (StockCashEvidenceSnapshot, StockCashEvidenceReceipt):
        table = model.__table__
        compiled = str(CreateTable(table).compile(dialect=postgresql.dialect()))
        for constraint in table.constraints:
            assert constraint.name and len(constraint.name.encode()) <= 63
            assert f"CONSTRAINT {constraint.name}" in sql
            if isinstance(constraint, ForeignKeyConstraint) and constraint.use_alter:
                compiled += str(AddConstraint(constraint).compile(dialect=postgresql.dialect()))
        assert f"CREATE TABLE {table.name}" in compiled
        assert "SERIAL" not in compiled
        assert "DEFAULT clock_timestamp()" in compiled
        assert "payload JSONB NOT NULL" in compiled


def test_exact_identity_cycle_defers_only_first_receipt_reference():
    snapshot = StockCashEvidenceSnapshot.__table__
    receipt = StockCashEvidenceReceipt.__table__
    first = next(c for c in snapshot.foreign_key_constraints if c.use_alter)
    assert tuple(first.column_keys) == ("first_receipt_id", "instrument_id")
    assert tuple(e.target_fullname for e in first.elements) == (
        "stock_cash_evidence_receipts.id",
        "stock_cash_evidence_receipts.instrument_id",
    )
    assert first.deferrable is True and first.initially == "DEFERRED"
    back = next(c for c in receipt.foreign_key_constraints if c.name.endswith("receipt_snapshot"))
    assert tuple(back.column_keys) == ("snapshot_id", "instrument_id")
    assert back.deferrable is None
    assert tuple(e.target_fullname for e in back.elements) == (
        "stock_cash_evidence_snapshots.id",
        "stock_cash_evidence_snapshots.instrument_id",
    )
    for table in (snapshot, receipt):
        unique = {
            tuple(c.name for c in item.columns)
            for item in table.constraints
            if isinstance(item, UniqueConstraint)
        }
        assert ("id", "instrument_id") in unique
    assert ("instrument_id", "ordinal") in {
        tuple(c.name for c in item.columns)
        for item in receipt.constraints
        if isinstance(item, UniqueConstraint)
    }


def test_downgrade_refuses_nonempty_immutable_history_before_dropping_only_own_objects():
    sql = migration().DOWNGRADE_SQL
    assert sql.index("LOCK TABLE") < sql.index("IF EXISTS") < sql.index("DROP TABLE")
    assert "cannot discard immutable stock cash evidence history" in sql
    assert all(f"EXISTS(SELECT 1 FROM {table})" in sql for table in TABLES)
    assert sql.index("DROP CONSTRAINT") < sql.index("DROP TABLE stock_cash_evidence_receipts")
    assert "CASCADE" not in sql and "DELETE" not in sql
