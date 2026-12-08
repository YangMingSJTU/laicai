from datetime import UTC, datetime
from importlib.metadata import version
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

router = APIRouter(tags=["platform"])
SCHEMA_REVISION = "0052_intraday_clock_skew"


class DependencyHealth(BaseModel):
    status: Literal["ready", "not_configured", "unreachable", "schema_pending"]
    reason_code: str | None = None


class HealthResponse(BaseModel):
    status: Literal["alive"] = "alive"
    stage: Literal["M0"] = "M0"
    database: DependencyHealth
    collection_enabled: bool = False
    simulation_enabled: Literal[False] = False


def database_health(engine: Engine | None) -> DependencyHealth:
    if engine is None:
        return DependencyHealth(status="not_configured", reason_code="DATABASE_NOT_CONFIGURED")
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            tables = conn.execute(
                text(
                    "SELECT to_regclass('public.alembic_version'), "
                    "to_regclass('public.instruments'), "
                    "to_regclass('public.worker_checks'), "
                    "to_regclass('public.platform_metadata'), "
                    "to_regclass('public.watchlist_items'), "
                    "to_regclass('public.procrastinate_jobs'), "
                    "to_regclass('public.observations'), "
                    "to_regclass('public.data_snapshots'), "
                    "to_regclass('public.research_runs'), "
                    "to_regclass('public.research_attempts'), "
                    "to_regclass('public.strategy_drafts'), "
                    "to_regclass('public.strategy_releases'), "
                    "to_regclass('public.strategy_instances'), "
                    "to_regclass('public.strategy_commands'), "
                    "to_regclass('public.strategy_release_visibility'), "
                    "to_regclass('public.backtest_datasets'), "
                    "to_regclass('public.backtest_runs'), "
                    "to_regclass('public.backtest_attempts'), "
                    "to_regclass('public.backtest_reports'), "
                    "to_regclass('public.predictions'), "
                    "to_regclass('public.prediction_evaluations'), "
                    "to_regclass('public.simulation_accounts'), "
                    "to_regclass('public.simulation_facts'), "
                    "to_regclass('public.simulation_commands'), "
                    "to_regclass('public.simulation_open_evidence'), "
                    "to_regclass('public.confirmation_runs'), "
                    "to_regclass('public.confirmation_attempts'), "
                    "to_regclass('public.decision_windows'), "
                    "to_regclass('public.account_valuations'), "
                    "to_regclass('public.valuation_jobs'), "
                    "to_regclass('public.simulation_action_evidence'), "
                    "to_regclass('public.action_jobs'), "
                    "to_regclass('public.simulation_benchmark_pairs'), "
                    "to_regclass('public.account_comparisons'), "
                    "to_regclass('public.comparison_jobs'), "
                    "to_regclass('public.strategy_observations'), "
                    "to_regclass('public.fund_distribution_snapshots'), "
                    "to_regclass('public.decision_receipts'), "
                    "to_regclass('public.platform_incidents'), "
                    "to_regclass('public.platform_incident_events'), "
                    "to_regclass('public.platform_task_source_capture'), "
                    "to_regclass('public.platform_task_source_events'), "
                    "to_regclass('public.platform_task_source_deliveries'), "
                    "to_regclass('public.fund_profile_snapshots'), "
                    "to_regclass('public.stock_profile_snapshots'), "
                    "to_regclass('public.stock_profile_receipts'), "
                    "to_regclass('public.stock_distribution_query_snapshots'), "
                    "to_regclass('public.stock_distribution_query_receipts'), "
                    "to_regclass('public.platform_confirmation_source_capture'), "
                    "to_regclass('public.platform_valuation_source_capture'), "
                    "to_regclass('public.platform_corporate_source_capture'), "
                    "to_regclass('public.platform_comparison_source_capture'), "
                    "to_regclass('public.platform_decision_source_capture'), "
                    "to_regclass('public.stock_daily_snapshots'), "
                    "to_regclass('public.stock_daily_receipts'), "
                    "to_regclass('public.fund_cash_source_snapshots'), "
                    "to_regclass('public.fund_cash_source_receipts'), "
                    "to_regclass('public.fund_cash_recovery_events'), "
                    "to_regclass('public.platform_security_audit_events'), "
                    "to_regclass('public.market_exchange_schedule_receipts'), "
                    "to_regclass('public.stock_cash_evidence_snapshots'), "
                    "to_regclass('public.stock_cash_evidence_receipts'), "
                    "to_regclass('public.market_calendar_collection_receipts'), "
                    "to_regclass('public.stock_share_evidence_snapshots'), "
                    "to_regclass('public.stock_share_evidence_receipts'), "
                    "to_regclass('public.platform_operation_audit_events'), "
                    "to_regclass('public.platform_sensitive_access_events'), "
                    "to_regclass('public.intraday_quotes'), "
                    "to_regclass('public.intraday_rules'), "
                    "to_regclass('public.intraday_events'), "
                    "to_regclass('public.intraday_commands'), "
                    "to_regclass('public.intraday_runtime')"
                )
            ).one()
            if any(table is None for table in tables):
                return DependencyHealth(status="schema_pending", reason_code="MIGRATIONS_REQUIRED")
            revisions = (
                conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
            )
            if revisions != [SCHEMA_REVISION]:
                return DependencyHealth(status="schema_pending", reason_code="MIGRATIONS_REQUIRED")
            queue_version = conn.execute(
                text("SELECT value FROM platform_metadata WHERE key = 'queue_schema_version'")
            ).scalar()
            if queue_version != version("procrastinate"):
                return DependencyHealth(status="schema_pending", reason_code="MIGRATIONS_REQUIRED")
    except SQLAlchemyError:
        # Never expose the connection URL, credentials, host or driver exception to clients.
        return DependencyHealth(status="unreachable", reason_code="DATABASE_UNAVAILABLE")
    return DependencyHealth(status="ready")


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    engine = request.app.state.engine
    database = database_health(engine)
    enabled = False
    if database.status == "ready":
        from laicai.market.collection import collection_state

        try:
            state = collection_state(
                engine,
                enabled=request.app.state.settings.market_collection_enabled,
                now=datetime.now(UTC),
            )
            enabled = state["status"] == "configured"
        except SQLAlchemyError:
            database = DependencyHealth(status="unreachable", reason_code="DATABASE_UNAVAILABLE")
    return HealthResponse(database=database, collection_enabled=enabled)


@router.get("/ready", response_model=HealthResponse)
def ready(request: Request, response: Response) -> HealthResponse:
    result = health(request)
    if result.database.status != "ready":
        response.status_code = 503
    return result
