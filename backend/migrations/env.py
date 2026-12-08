from alembic import context

from laicai.execution import (
    benchmark_models,  # noqa: F401
    comparison_models,  # noqa: F401
    corporate_models,  # noqa: F401
    decision_receipt_models,  # noqa: F401
    valuation_models,  # noqa: F401
)
from laicai.execution import models as execution_models  # noqa: F401
from laicai.market import (  # noqa: F401
    calendar_receipt_models,
    distribution_models,
    exchange_schedule_models,
    fund_cash_recovery_models,
    fund_cash_source_models,
    intraday_models,
    profile_models,
    stock_cash_evidence_models,
    stock_daily_models,
    stock_distribution_query_models,
    stock_profile_models,
    stock_share_evidence_models,
)
from laicai.market.models import Instrument, WatchlistItem  # noqa: F401
from laicai.platform import (  # noqa: F401
    comparison_source_models,
    confirmation_source_models,
    corporate_source_models,
    decision_source_models,
    incident_models,
    operation_audit_models,
    security_audit_models,
    sensitive_access_models,
    task_source_delivery_models,
    task_source_models,
    valuation_source_models,
)
from laicai.platform.config import Settings
from laicai.platform.database import Base, create_database_engine
from laicai.platform.models import PlatformMetadata, WorkerCheck  # noqa: F401
from laicai.research.backtests import models as backtest_models  # noqa: F401
from laicai.research.predictions import models as prediction_models  # noqa: F401
from laicai.research.strategies import models as strategy_models  # noqa: F401
from laicai.research.strategies import observation_models  # noqa: F401


def run_migrations_offline() -> None:
    context.configure(
        url=Settings().require_database_url(),
        target_metadata=Base.metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_database_engine(Settings())
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=Base.metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
