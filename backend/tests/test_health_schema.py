"""The personal-use API supports exactly the current schema and queue package."""

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from laicai.platform import health


class Result:
    def __init__(self, value):
        self.value = value

    def one(self):
        return self.value

    def scalar(self):
        return self.value

    def scalars(self):
        return self

    def all(self):
        return self.value


class Connection:
    def __init__(
        self,
        *,
        revisions=None,
        missing_table=False,
        missing_distributions=False,
        missing_receipts=False,
        missing_incidents=False,
        missing_incident_events=False,
        missing_task_capture=False,
        missing_task_events=False,
        missing_task_deliveries=False,
        missing_profiles=False,
        missing_stock_profiles=False,
        missing_stock_receipts=False,
        missing_distribution_query_snapshots=False,
        missing_distribution_query_receipts=False,
        missing_confirmation_capture=False,
        missing_valuation_capture=False,
        missing_corporate_capture=False,
        missing_comparison_capture=False,
        missing_decision_capture=False,
        missing_stock_daily_snapshots=False,
        missing_stock_daily_receipts=False,
        missing_fund_cash_snapshots=False,
        missing_fund_cash_receipts=False,
        missing_fund_cash_recovery=False,
        missing_security_audit=False,
        missing_exchange_schedule=False,
        missing_stock_cash_evidence_snapshots=False,
        missing_stock_cash_evidence_receipts=False,
        missing_calendar_collection_receipts=False,
        missing_stock_share_evidence_snapshots=False,
        missing_stock_share_evidence_receipts=False,
        missing_operation_audit=False,
        missing_sensitive_access=False,
        missing_intraday_table=None,
        queue="test",
    ):
        self.revisions = [health.SCHEMA_REVISION] if revisions is None else revisions
        self.missing_table = missing_table
        self.missing_distributions = missing_distributions
        self.missing_receipts = missing_receipts
        self.missing_incidents = missing_incidents
        self.missing_incident_events = missing_incident_events
        self.missing_task_capture = missing_task_capture
        self.missing_task_events = missing_task_events
        self.missing_task_deliveries = missing_task_deliveries
        self.missing_profiles = missing_profiles
        self.missing_stock_profiles = missing_stock_profiles
        self.missing_stock_receipts = missing_stock_receipts
        self.missing_distribution_query_snapshots = missing_distribution_query_snapshots
        self.missing_distribution_query_receipts = missing_distribution_query_receipts
        self.missing_confirmation_capture = missing_confirmation_capture
        self.missing_valuation_capture = missing_valuation_capture
        self.missing_corporate_capture = missing_corporate_capture
        self.missing_comparison_capture = missing_comparison_capture
        self.missing_decision_capture = missing_decision_capture
        self.missing_stock_daily_snapshots = missing_stock_daily_snapshots
        self.missing_stock_daily_receipts = missing_stock_daily_receipts
        self.missing_fund_cash_snapshots = missing_fund_cash_snapshots
        self.missing_fund_cash_receipts = missing_fund_cash_receipts
        self.missing_fund_cash_recovery = missing_fund_cash_recovery
        self.missing_security_audit = missing_security_audit
        self.missing_exchange_schedule = missing_exchange_schedule
        self.missing_stock_cash_evidence_snapshots = missing_stock_cash_evidence_snapshots
        self.missing_stock_cash_evidence_receipts = missing_stock_cash_evidence_receipts
        self.missing_calendar_collection_receipts = missing_calendar_collection_receipts
        self.missing_stock_share_evidence_snapshots = missing_stock_share_evidence_snapshots
        self.missing_stock_share_evidence_receipts = missing_stock_share_evidence_receipts
        self.missing_operation_audit = missing_operation_audit
        self.missing_sensitive_access = missing_sensitive_access
        self.missing_intraday_table = missing_intraday_table
        self.queue = queue
        self.queries = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def execute(self, statement):
        sql = str(statement)
        self.queries.append(sql)
        if sql == "SELECT 1":
            return Result(1)
        if "to_regclass('public.alembic_version')" in sql:
            assert "to_regclass('public.fund_distribution_snapshots')" in sql
            assert "to_regclass('public.decision_receipts')" in sql
            assert "to_regclass('public.platform_incidents')" in sql
            assert "to_regclass('public.platform_incident_events')" in sql
            assert "to_regclass('public.platform_task_source_capture')" in sql
            assert "to_regclass('public.platform_task_source_events')" in sql
            assert "to_regclass('public.platform_task_source_deliveries')" in sql
            assert "to_regclass('public.fund_profile_snapshots')" in sql
            assert "to_regclass('public.stock_profile_snapshots')" in sql
            assert "to_regclass('public.stock_profile_receipts')" in sql
            assert "to_regclass('public.stock_distribution_query_snapshots')" in sql
            assert "to_regclass('public.stock_distribution_query_receipts')" in sql
            assert "to_regclass('public.platform_confirmation_source_capture')" in sql
            assert "to_regclass('public.platform_valuation_source_capture')" in sql
            assert "to_regclass('public.platform_corporate_source_capture')" in sql
            assert "to_regclass('public.platform_comparison_source_capture')" in sql
            assert "to_regclass('public.platform_decision_source_capture')" in sql
            assert "to_regclass('public.stock_daily_snapshots')" in sql
            assert "to_regclass('public.stock_daily_receipts')" in sql
            assert "to_regclass('public.fund_cash_source_snapshots')" in sql
            assert "to_regclass('public.fund_cash_source_receipts')" in sql
            assert "to_regclass('public.fund_cash_recovery_events')" in sql
            assert "to_regclass('public.platform_security_audit_events')" in sql
            assert "to_regclass('public.market_exchange_schedule_receipts')" in sql
            assert "to_regclass('public.stock_cash_evidence_snapshots')" in sql
            assert "to_regclass('public.stock_cash_evidence_receipts')" in sql
            assert "to_regclass('public.market_calendar_collection_receipts')" in sql
            assert "to_regclass('public.stock_share_evidence_snapshots')" in sql
            assert "to_regclass('public.stock_share_evidence_receipts')" in sql
            assert "to_regclass('public.platform_operation_audit_events')" in sql
            assert "to_regclass('public.platform_sensitive_access_events')" in sql
            for table in (
                "intraday_quotes",
                "intraday_rules",
                "intraday_events",
                "intraday_commands",
                "intraday_runtime",
            ):
                assert f"to_regclass('public.{table}')" in sql
            return Result(
                (
                    None if self.missing_table else "alembic_version",
                    "base_tables",
                    None if self.missing_distributions else "fund_distribution_snapshots",
                    None if self.missing_receipts else "decision_receipts",
                    None if self.missing_incidents else "platform_incidents",
                    None if self.missing_incident_events else "platform_incident_events",
                    None if self.missing_task_capture else "platform_task_source_capture",
                    None if self.missing_task_events else "platform_task_source_events",
                    None if self.missing_task_deliveries else "platform_task_source_deliveries",
                    None if self.missing_profiles else "fund_profile_snapshots",
                    None if self.missing_stock_profiles else "stock_profile_snapshots",
                    None if self.missing_stock_receipts else "stock_profile_receipts",
                    None
                    if self.missing_distribution_query_snapshots
                    else "stock_distribution_query_snapshots",
                    None
                    if self.missing_distribution_query_receipts
                    else "stock_distribution_query_receipts",
                    None
                    if self.missing_confirmation_capture
                    else "platform_confirmation_source_capture",
                    None if self.missing_valuation_capture else "platform_valuation_source_capture",
                    None if self.missing_corporate_capture else "platform_corporate_source_capture",
                    None
                    if self.missing_comparison_capture
                    else "platform_comparison_source_capture",
                    None if self.missing_decision_capture else "platform_decision_source_capture",
                    None if self.missing_stock_daily_snapshots else "stock_daily_snapshots",
                    None if self.missing_stock_daily_receipts else "stock_daily_receipts",
                    None if self.missing_fund_cash_snapshots else "fund_cash_source_snapshots",
                    None if self.missing_fund_cash_receipts else "fund_cash_source_receipts",
                    None if self.missing_fund_cash_recovery else "fund_cash_recovery_events",
                    None if self.missing_security_audit else "platform_security_audit_events",
                    None if self.missing_exchange_schedule else "market_exchange_schedule_receipts",
                    None
                    if self.missing_stock_cash_evidence_snapshots
                    else "stock_cash_evidence_snapshots",
                    None
                    if self.missing_stock_cash_evidence_receipts
                    else "stock_cash_evidence_receipts",
                    None
                    if self.missing_calendar_collection_receipts
                    else "market_calendar_collection_receipts",
                    None
                    if self.missing_stock_share_evidence_snapshots
                    else "stock_share_evidence_snapshots",
                    None
                    if self.missing_stock_share_evidence_receipts
                    else "stock_share_evidence_receipts",
                    None if self.missing_operation_audit else "platform_operation_audit_events",
                    None if self.missing_sensitive_access else "platform_sensitive_access_events",
                    *(
                        None if table == self.missing_intraday_table else table
                        for table in (
                            "intraday_quotes",
                            "intraday_rules",
                            "intraday_events",
                            "intraday_commands",
                            "intraday_runtime",
                        )
                    ),
                )
            )
        if sql == "SELECT version_num FROM alembic_version":
            return Result(self.revisions)
        if "queue_schema_version" in sql:
            return Result(self.queue)
        raise AssertionError("unexpected health SQL")


def checked(monkeypatch, **options):
    connection = Connection(**options)
    monkeypatch.setattr(health, "version", lambda name: "test")
    result = health.database_health(SimpleNamespace(connect=lambda: connection))
    return result, connection


def test_current_schema_is_ready_with_only_read_queries(monkeypatch):
    assert health.SCHEMA_REVISION == "0051_intraday_monitor"
    result, connection = checked(monkeypatch)
    assert result.status == "ready" and result.reason_code is None
    assert all(sql.startswith("SELECT ") for sql in connection.queries)
    assert not any("runtime_" in sql for sql in connection.queries)


@pytest.mark.parametrize(
    "revisions",
    [
        [],
        [None],
        ["0016_benchmark_pairs"],
        ["0017_comparison_reports"],
        ["0018_runtime_confirmation"],
        ["0019_runtime_report_bindings"],
        ["0020_runtime_decision"],
        ["0025_runtime_product_actions"],
        ["0028_decision_receipts"],
        ["0029_alert_ledger"],
        ["0030_task_source_events"],
        ["0031_task_source_deliveries"],
        ["0032_fund_profiles"],
        ["0033_stock_profiles"],
        ["0034_stock_distribution_queries"],
        ["0035_confirmation_source_events"],
        ["0046_forward_simulation"],
        ["0036_valuation_source_events"],
        ["0037_corporate_source_events"],
        ["0038_comparison_source_events"],
        ["0039_decision_source_events"],
        ["0040_stock_daily_display"],
        ["0041_fund_cash_sources"],
        ["0042_fund_cash_recovery"],
        ["0043_security_audit"],
        ["0044_exchange_schedule"],
        ["0047_calendar_receipts"],
        ["0048_stock_share_evidence"],
        ["0049_operation_audit"],
        ["0050_sensitive_access"],
        ["latest"],
        [health.SCHEMA_REVISION] * 2,
        [health.SCHEMA_REVISION + " "],
        [health.SCHEMA_REVISION, "0018_runtime_confirmation"],
    ],
)
def test_old_experiment_unknown_or_ambiguous_schema_is_not_accepted(monkeypatch, revisions):
    result, _ = checked(monkeypatch, revisions=revisions)
    assert result.status == "schema_pending" and result.reason_code == "MIGRATIONS_REQUIRED"


@pytest.mark.parametrize(
    "options",
    [
        {"missing_table": True},
        {"missing_distributions": True},
        {"missing_receipts": True},
        {"missing_incidents": True},
        {"missing_incident_events": True},
        {"missing_task_capture": True},
        {"missing_task_events": True},
        {"missing_task_deliveries": True},
        {"missing_profiles": True},
        {"missing_stock_profiles": True},
        {"missing_stock_receipts": True},
        {"missing_distribution_query_snapshots": True},
        {"missing_distribution_query_receipts": True},
        {"missing_confirmation_capture": True},
        {"missing_valuation_capture": True},
        {"missing_corporate_capture": True},
        {"missing_comparison_capture": True},
        {"missing_decision_capture": True},
        {"missing_stock_daily_snapshots": True},
        {"missing_stock_daily_receipts": True},
        {"missing_fund_cash_snapshots": True},
        {"missing_fund_cash_receipts": True},
        {"missing_fund_cash_recovery": True},
        {"missing_security_audit": True},
        {"missing_exchange_schedule": True},
        {"missing_stock_cash_evidence_snapshots": True},
        {"missing_stock_cash_evidence_receipts": True},
        {"missing_calendar_collection_receipts": True},
        {"missing_stock_share_evidence_snapshots": True},
        {"missing_stock_share_evidence_receipts": True},
        {"missing_operation_audit": True},
        {"missing_sensitive_access": True},
        *(
            {"missing_intraday_table": table}
            for table in (
                "intraday_quotes",
                "intraday_rules",
                "intraday_events",
                "intraday_commands",
                "intraday_runtime",
            )
        ),
        {"queue": "other-package"},
    ],
)
def test_tables_and_queue_schema_are_still_required(monkeypatch, options):
    result, _ = checked(monkeypatch, **options)
    assert result.status == "schema_pending"


def test_missing_or_unreachable_database_never_exposes_credentials():
    assert health.database_health(None).status == "not_configured"

    def broken():
        raise OperationalError("secret SQL", {"secret": "credential"}, Exception("secret DSN"))

    result = health.database_health(SimpleNamespace(connect=broken))
    assert result.status == "unreachable" and result.reason_code == "DATABASE_UNAVAILABLE"
    assert "secret" not in result.model_dump_json()
