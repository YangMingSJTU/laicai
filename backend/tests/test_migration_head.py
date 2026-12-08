"""A fresh install and readiness must agree on the single product schema."""

import ast
from importlib import import_module
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from laicai.platform.database import Base
from laicai.platform.health import SCHEMA_REVISION


def test_migration_head_matches_ready_schema_without_experiment_branches():
    backend = Path(__file__).resolve().parents[1]
    scripts = ScriptDirectory.from_config(Config(str(backend / "alembic.ini")))
    assert scripts.get_heads() == [SCHEMA_REVISION]
    revisions = list(scripts.walk_revisions())
    assert len(revisions) == 44
    assert not any("runtime" in revision.revision for revision in revisions)
    assert [(item.revision, item.down_revision) for item in revisions[:27]] == [
        ("0052_intraday_clock_skew", "0051_intraday_monitor"),
        ("0051_intraday_monitor", "0050_sensitive_access"),
        ("0050_sensitive_access", "0049_operation_audit"),
        ("0049_operation_audit", "0048_stock_share_evidence"),
        ("0048_stock_share_evidence", "0047_calendar_receipts"),
        ("0047_calendar_receipts", "0046_forward_simulation"),
        ("0046_forward_simulation", "0045_stock_cash_evidence"),
        ("0045_stock_cash_evidence", "0044_exchange_schedule"),
        ("0044_exchange_schedule", "0043_security_audit"),
        ("0043_security_audit", "0042_fund_cash_recovery"),
        ("0042_fund_cash_recovery", "0041_fund_cash_sources"),
        ("0041_fund_cash_sources", "0040_stock_daily_display"),
        ("0040_stock_daily_display", "0039_decision_source_events"),
        ("0039_decision_source_events", "0038_comparison_source_events"),
        ("0038_comparison_source_events", "0037_corporate_source_events"),
        ("0037_corporate_source_events", "0036_valuation_source_events"),
        ("0036_valuation_source_events", "0035_confirmation_source_events"),
        ("0035_confirmation_source_events", "0034_stock_distribution_queries"),
        ("0034_stock_distribution_queries", "0033_stock_profiles"),
        ("0033_stock_profiles", "0032_fund_profiles"),
        ("0032_fund_profiles", "0031_task_source_deliveries"),
        ("0031_task_source_deliveries", "0030_task_source_events"),
        ("0030_task_source_events", "0029_alert_ledger"),
        ("0029_alert_ledger", "0028_decision_receipts"),
        ("0028_decision_receipts", "0027_fund_distributions"),
        ("0027_fund_distributions", "0026_strategy_observations"),
        ("0026_strategy_observations", "0017_comparison_reports"),
    ]
    assert not any(
        revision.revision.startswith(tuple(f"{n:04d}_" for n in range(18, 26)))
        for revision in revisions
    )


def test_alembic_explicitly_registers_both_current_query_models_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    registered = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "laicai.market"
        for alias in node.names
    }
    assert "stock_distribution_query_models" in registered

    models = import_module("laicai.market.stock_distribution_query_models")
    for model, table in (
        (models.StockDistributionQuerySnapshot, "stock_distribution_query_snapshots"),
        (models.StockDistributionQueryReceipt, "stock_distribution_query_receipts"),
    ):
        assert model.__table__.name == table
        assert Base.metadata.tables[table] is model.__table__


def test_alembic_registers_current_fund_cash_source_models_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.market"
        and any(alias.name == "fund_cash_source_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    models = import_module("laicai.market.fund_cash_source_models")
    for model, table in (
        (models.FundCashSourceSnapshot, "fund_cash_source_snapshots"),
        (models.FundCashSourceReceipt, "fund_cash_source_receipts"),
    ):
        assert model.__table__.name == table
        assert Base.metadata.tables[table] is model.__table__


def test_alembic_registers_current_fund_cash_recovery_model_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.market"
        and any(alias.name == "fund_cash_recovery_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    model = import_module("laicai.market.fund_cash_recovery_models").FundCashRecoveryEvent
    assert Base.metadata.tables["fund_cash_recovery_events"] is model.__table__


def test_alembic_registers_security_audit_model_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.platform"
        and any(alias.name == "security_audit_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    model = import_module("laicai.platform.security_audit_models").SecurityAuditEvent
    assert Base.metadata.tables["platform_security_audit_events"] is model.__table__


def test_alembic_registers_operation_audit_model_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.platform"
        and any(alias.name == "operation_audit_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    model = import_module("laicai.platform.operation_audit_models").OperationAuditEvent
    assert Base.metadata.tables["platform_operation_audit_events"] is model.__table__


def test_alembic_registers_sensitive_access_model_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.platform"
        and any(alias.name == "sensitive_access_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    model = import_module("laicai.platform.sensitive_access_models").SensitiveAccessEvent
    assert Base.metadata.tables["platform_sensitive_access_events"] is model.__table__


def test_alembic_registers_separate_intraday_monitor_models_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.market"
        and any(alias.name == "intraday_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    models = import_module("laicai.market.intraday_models")
    for model, table in (
        (models.IntradayQuote, "intraday_quotes"),
        (models.IntradayRule, "intraday_rules"),
        (models.IntradayEvent, "intraday_events"),
        (models.IntradayCommand, "intraday_commands"),
        (models.IntradayRuntime, "intraday_runtime"),
    ):
        assert model.__table__.name == table
        assert Base.metadata.tables[table] is model.__table__


def test_alembic_registers_exchange_schedule_model_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.market"
        and any(alias.name == "exchange_schedule_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    model = import_module("laicai.market.exchange_schedule_models").MarketExchangeScheduleReceipt
    assert Base.metadata.tables["market_exchange_schedule_receipts"] is model.__table__


def test_alembic_registers_calendar_collection_receipt_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.market"
        and any(alias.name == "calendar_receipt_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    model = import_module("laicai.market.calendar_receipt_models").MarketCalendarCollectionReceipt
    assert Base.metadata.tables["market_calendar_collection_receipts"] is model.__table__


def test_alembic_registers_stock_cash_evidence_models_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.market"
        and any(alias.name == "stock_cash_evidence_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    models = import_module("laicai.market.stock_cash_evidence_models")
    for model, table in (
        (models.StockCashEvidenceSnapshot, "stock_cash_evidence_snapshots"),
        (models.StockCashEvidenceReceipt, "stock_cash_evidence_receipts"),
    ):
        assert Base.metadata.tables[table] is model.__table__


def test_alembic_registers_current_confirmation_capture_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.platform"
        and any(alias.name == "confirmation_source_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    models = import_module("laicai.platform.confirmation_source_models")
    assert (
        Base.metadata.tables["platform_confirmation_source_capture"]
        is models.PlatformConfirmationSourceCapture.__table__
    )


def test_alembic_registers_current_valuation_capture_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.platform"
        and any(alias.name == "valuation_source_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    models = import_module("laicai.platform.valuation_source_models")
    assert (
        Base.metadata.tables["platform_valuation_source_capture"]
        is models.PlatformValuationSourceCapture.__table__
    )


def test_alembic_registers_current_corporate_capture_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module == "laicai.platform"
        and any(alias.name == "corporate_source_models" for alias in node.names)
        for node in ast.walk(tree)
    )
    models = import_module("laicai.platform.corporate_source_models")
    assert (
        Base.metadata.tables["platform_corporate_source_capture"]
        is models.PlatformCorporateSourceCapture.__table__
    )


def test_alembic_registers_current_comparison_and_decision_capture_without_database_io():
    backend = Path(__file__).resolve().parents[1]
    tree = ast.parse((backend / "migrations/env.py").read_text(encoding="utf-8"))
    for module, table, model in (
        (
            "comparison_source_models",
            "platform_comparison_source_capture",
            "PlatformComparisonSourceCapture",
        ),
        (
            "decision_source_models",
            "platform_decision_source_capture",
            "PlatformDecisionSourceCapture",
        ),
    ):
        assert any(
            isinstance(node, ast.ImportFrom)
            and node.module == "laicai.platform"
            and any(alias.name == module for alias in node.names)
            for node in ast.walk(tree)
        )
        models = import_module("laicai.platform." + module)
        assert Base.metadata.tables[table] is getattr(models, model).__table__
