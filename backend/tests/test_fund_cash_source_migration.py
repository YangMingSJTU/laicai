"""Offline current-successor model/DDL checks, never database execution."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import AddConstraint, CreateTable

from laicai.market.fund_cash_source_models import (
    UTC_PATTERN,
    FundCashSourceReceipt,
    FundCashSourceSnapshot,
)
from laicai.market.models import Instrument  # noqa: F401 - resolve only the existing FK target

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"
TABLES = ("fund_cash_source_snapshots", "fund_cash_source_receipts")


def migration():
    spec = importlib.util.spec_from_file_location(
        "fund_cash_source_migration", VERSIONS / "0041_fund_cash_sources.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compact(value):
    return re.sub(r"\s+", " ", value).strip()


def test_normal_single_successor_and_only_static_execute_entrypoints(monkeypatch):
    module = migration()
    assert module.revision == "0041_fund_cash_sources"
    assert module.down_revision == "0040_stock_daily_display"
    assert module.branch_labels is module.depends_on is None
    scripts = ScriptDirectory(str(VERSIONS.parent))
    assert scripts.get_heads() == ["0051_intraday_monitor"]
    assert scripts.get_revision("0042_fund_cash_recovery").down_revision == module.revision
    calls = []
    monkeypatch.setattr(module, "op", SimpleNamespace(execute=calls.append), raising=False)
    module.upgrade()
    module.downgrade()
    assert calls == [module.UPGRADE_SQL, module.DOWNGRADE_SQL]


def test_upgrade_only_adds_two_tables_four_protections_one_function_and_no_sequence():
    sql = migration().UPGRADE_SQL
    assert re.findall(r"CREATE TABLE ([a-z_]+)", sql) == list(TABLES)
    assert sql.count("CREATE TRIGGER ") == 4
    assert sql.count("BEFORE UPDATE OR DELETE") == sql.count("BEFORE TRUNCATE") == 2
    assert sql.count("CREATE FUNCTION ") == 1
    assert "reject_fund_cash_source_rewrite()" in sql
    assert "fund cash source history is immutable" in sql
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
    ):
        assert forbidden.lower() not in sql.lower()


@pytest.mark.parametrize(
    "model,name,extra",
    [
        (FundCashSourceSnapshot, TABLES[0], {"first_receipt_id"}),
        (FundCashSourceReceipt, TABLES[1], {"snapshot_id", "ordinal"}),
    ],
)
def test_models_keep_exact_types_original_precision_and_complete_payload(model, name, extra):
    table = model.__table__
    assert table.name == name
    assert (
        set(table.columns.keys())
        == {"id", "instrument_id", "started_at", "completed_at", "recorded_at", "payload"} | extra
    )
    assert all(not column.nullable for column in table.columns)
    assert {column.name for column in table.primary_key} == {"id"}
    for key in ("id", "instrument_id", *extra - {"ordinal"}):
        assert table.c[key].type.length == 64
    for key in ("started_at", "completed_at"):
        assert table.c[key].type.length == 33
        assert str(table.c[key].type) == "VARCHAR(33)"
    assert table.c.recorded_at.type.timezone is True
    assert str(table.c.payload.type) == "JSONB"
    assert all(column.default is None and column.server_default is None for column in table.columns)
    if "ordinal" in extra:
        assert str(table.c.ordinal.type) == "BIGINT"
    checks = " ".join(
        str(item.sqltext) for item in table.constraints if isinstance(item, CheckConstraint)
    )
    for required in (
        "id ~ '^[0-9a-f]{64}$'",
        "instrument_id = 'XSHG:510300'",
        "jsonb_typeof(payload) = 'object'",
        "pg_column_size(payload) <= 16777216",
        "started_at ~",
        "completed_at ~",
        "{1,7}",
        "[+]00:00",
        "CAST(started_at AS timestamptz)",
        "CAST(completed_at AS timestamptz)",
        "<= recorded_at",
    ):
        assert required in checks


def test_models_and_migration_have_identical_named_constraints_and_compiled_types():
    sql = migration().UPGRADE_SQL
    dialect = postgresql.dialect()
    for model in (FundCashSourceSnapshot, FundCashSourceReceipt):
        table = model.__table__
        compiled = str(CreateTable(table).compile(dialect=dialect))
        for constraint in table.constraints:
            assert constraint.name and len(constraint.name.encode()) <= 63
            assert f"CONSTRAINT {constraint.name}" in sql
            if isinstance(constraint, ForeignKeyConstraint) and constraint.use_alter:
                compiled += str(AddConstraint(constraint).compile(dialect=dialect))
        assert f"CREATE TABLE {table.name}" in compiled
        assert "started_at VARCHAR(33) NOT NULL" in compiled
        assert "completed_at VARCHAR(33) NOT NULL" in compiled
        assert "recorded_at TIMESTAMP WITH TIME ZONE NOT NULL" in compiled
        assert "payload JSONB NOT NULL" in compiled
        assert "SERIAL" not in compiled
        assert "'XSHG:510300'" in compiled


def test_cycle_is_exact_identity_bound_and_only_first_receipt_is_deferred():
    snapshot = FundCashSourceSnapshot.__table__
    receipt = FundCashSourceReceipt.__table__
    first = next(
        item
        for item in snapshot.constraints
        if isinstance(item, ForeignKeyConstraint)
        and item.name == "fk_fund_cash_source_first_receipt"
    )
    assert tuple(first.column_keys) == ("first_receipt_id", "instrument_id")
    assert tuple(element.target_fullname for element in first.elements) == (
        "fund_cash_source_receipts.id",
        "fund_cash_source_receipts.instrument_id",
    )
    assert first.use_alter is True and first.deferrable is True and first.initially == "DEFERRED"
    back = next(
        item
        for item in receipt.constraints
        if isinstance(item, ForeignKeyConstraint) and item.name == "fk_fund_cash_receipt_snapshot"
    )
    assert tuple(back.column_keys) == ("snapshot_id", "instrument_id")
    assert back.deferrable is None
    for table in (snapshot, receipt):
        unique = {
            tuple(column.name for column in item.columns)
            for item in table.constraints
            if isinstance(item, UniqueConstraint)
        }
        assert ("id", "instrument_id") in unique
    assert ("instrument_id", "ordinal") in {
        tuple(column.name for column in item.columns)
        for item in receipt.constraints
        if isinstance(item, UniqueConstraint)
    }
    assert "ordinal > 0" in " ".join(
        str(item.sqltext) for item in receipt.constraints if isinstance(item, CheckConstraint)
    )


def test_database_timestamp_projection_never_replaces_business_100ns_storage():
    sql = migration().UPGRADE_SQL
    assert sql.count("started_at varchar(33) NOT NULL") == 2
    assert sql.count("completed_at varchar(33) NOT NULL") == 2
    assert sql.count("CAST(started_at AS timestamptz) <= CAST(completed_at AS timestamptz)") == 2
    assert sql.count("CAST(completed_at AS timestamptz) <= recorded_at") == 2
    assert "DEFERRABLE INITIALLY DEFERRED" in sql
    assert "first_receipt_id varchar(64) NOT NULL" in sql


def test_all_four_sql_clock_patterns_equal_the_orm_literal_without_dropped_fractional_digits():
    matches = re.findall(
        r"CHECK\((?:started_at|completed_at) ~\s*'([^']+)'\)", migration().UPGRADE_SQL
    )
    assert matches == [UTC_PATTERN] * 4


@pytest.mark.parametrize(
    "value,valid",
    [
        ("2026-10-23T04:00:00Z", True),
        ("2026-10-23T04:00:00.1Z", True),
        ("2026-10-23T04:00:00.1234567Z", True),
        ("2026-10-23T04:00:00.1234567+00:00", True),
        ("2026-10-23T04:00:00.123456+00:00", True),
        ("2026-10-23T04:00:00.12345678Z", False),
        ("2026-10-23T04:00:00.Z", False),
        ("2026-10-23T04:00:00", False),
        ("2026-10-23T04:00:00+08:00", False),
        ("2026-10-23T04:00:00.1234567-00:00", False),
        ("infinity", False),
        ("2026-10-23 04:00:00Z", False),
    ],
)
def test_clock_literal_only_admits_original_utc_lexical_forms(value, valid):
    # Calendar validity and coarse monotonic casts are PostgreSQL's separate
    # responsibility; precise 100ns comparisons remain in the source contract.
    assert bool(re.fullmatch(UTC_PATTERN, value)) is valid


def test_downgrade_locks_both_tables_and_rejects_any_history_before_any_drop():
    sql = migration().DOWNGRADE_SQL
    assert sql.index(
        "LOCK TABLE fund_cash_source_receipts, fund_cash_source_snapshots IN ACCESS EXCLUSIVE MODE"
    ) < sql.index("IF EXISTS")
    assert "EXISTS(SELECT 1 FROM fund_cash_source_receipts)" in sql
    assert "EXISTS(SELECT 1 FROM fund_cash_source_snapshots)" in sql
    assert sql.index("RAISE EXCEPTION") < sql.index("DROP CONSTRAINT") < sql.index("DROP TABLE")
    assert "cannot discard immutable fund cash source history" in sql
    assert re.findall(r"DROP TABLE ([a-z_]+)", sql) == [TABLES[1], TABLES[0]]
    assert sql.index("DROP TABLE fund_cash_source_snapshots") < sql.index(
        "DROP FUNCTION reject_fund_cash_source_rewrite()"
    )
    assert all(
        term not in sql for term in ("DISABLE TRIGGER", "CASCADE", "DELETE FROM", "TRUNCATE")
    )
