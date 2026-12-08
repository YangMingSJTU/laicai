"""Append-only SQL row-edge capture; not incident delivery or business snapshots."""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Identity, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base

CONTRACT = "platform-task-source/v1"
CONFIRMATION_CONTRACT = "platform-confirmation-source/v1"
VALUATION_CONTRACT = "platform-valuation-source/v1"
CORPORATE_CONTRACT = "platform-corporate-source/v1"
COMPARISON_CONTRACT = "platform-comparison-source/v1"
DECISION_CONTRACT = "platform-decision-source/v1"
SOURCE_RELATIONS = ("research_runs", "research_attempts", "backtest_runs", "backtest_attempts")
CONFIRMATION_SOURCE_RELATIONS = ("confirmation_runs", "confirmation_attempts")
VALUATION_SOURCE_RELATIONS = ("valuation_jobs",)
CORPORATE_SOURCE_RELATIONS = ("action_jobs",)
COMPARISON_SOURCE_RELATIONS = ("comparison_jobs",)
DECISION_SOURCE_RELATIONS = ("decision_windows",)
ALL_SOURCE_RELATIONS = (
    *SOURCE_RELATIONS,
    *CONFIRMATION_SOURCE_RELATIONS,
    *VALUATION_SOURCE_RELATIONS,
    *CORPORATE_SOURCE_RELATIONS,
    *COMPARISON_SOURCE_RELATIONS,
    *DECISION_SOURCE_RELATIONS,
)


class PlatformTaskSourceCapture(Base):
    __tablename__ = "platform_task_source_capture"
    __table_args__ = (
        CheckConstraint("singleton IS TRUE", name="task_capture_singleton"),
        CheckConstraint(f"contract = '{CONTRACT}'", name="task_capture_contract"),
    )

    singleton: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default="true")
    contract: Mapped[str] = mapped_column(String(32), nullable=False, server_default=CONTRACT)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )


class PlatformTaskSourceEvent(Base):
    __tablename__ = "platform_task_source_events"
    __table_args__ = (
        CheckConstraint("id BETWEEN 1 AND 9007199254740991", name="task_source_safe_id"),
        CheckConstraint(
            f"(contract = '{CONTRACT}' AND source_relation IN "
            "('research_runs','research_attempts','backtest_runs','backtest_attempts')) OR "
            f"(contract = '{CONFIRMATION_CONTRACT}' AND source_relation IN "
            "('confirmation_runs','confirmation_attempts')) OR "
            f"(contract = '{VALUATION_CONTRACT}' AND source_relation = 'valuation_jobs') OR "
            f"(contract = '{CORPORATE_CONTRACT}' AND source_relation = 'action_jobs') OR "
            f"(contract = '{COMPARISON_CONTRACT}' AND source_relation = 'comparison_jobs') OR "
            f"(contract = '{DECISION_CONTRACT}' AND source_relation = 'decision_windows')",
            name="task_source_contract",
        ),
        CheckConstraint(
            "source_relation IN "
            "('research_runs','research_attempts','backtest_runs','backtest_attempts',"
            "'confirmation_runs','confirmation_attempts','valuation_jobs','action_jobs',"
            "'comparison_jobs','decision_windows')",
            name="task_source_relation",
        ),
        CheckConstraint("operation IN ('insert','update')", name="task_source_operation"),
        CheckConstraint("jsonb_typeof(\"after\") = 'object'", name="task_source_after"),
        CheckConstraint(
            "(operation = 'insert' AND \"before\" IS NULL) OR "
            "(operation = 'update' AND \"before\" IS NOT NULL "
            "AND jsonb_typeof(\"before\") = 'object')",
            name="task_source_before",
        ),
        CheckConstraint(
            f"(contract = '{CONTRACT}' AND source_relation IN "
            "('research_runs','backtest_runs') AND context IS NULL) OR "
            f"(contract = '{CONTRACT}' AND source_relation IN "
            "('research_attempts','backtest_attempts') AND context IS NOT NULL "
            "AND jsonb_typeof(context) = 'object') OR "
            f"(contract = '{CONFIRMATION_CONTRACT}' AND source_relation IN "
            "('confirmation_runs','confirmation_attempts') AND context IS NOT NULL "
            "AND jsonb_typeof(context) = 'object') OR "
            f"(contract = '{VALUATION_CONTRACT}' AND source_relation = 'valuation_jobs' "
            "AND context IS NOT NULL AND jsonb_typeof(context) = 'object') OR "
            f"(contract = '{CORPORATE_CONTRACT}' AND source_relation = 'action_jobs' "
            "AND context IS NOT NULL AND jsonb_typeof(context) = 'object') OR "
            f"(contract = '{COMPARISON_CONTRACT}' AND source_relation = 'comparison_jobs' "
            "AND context IS NOT NULL AND jsonb_typeof(context) = 'object') OR "
            f"(contract = '{DECISION_CONTRACT}' AND source_relation = 'decision_windows' "
            "AND context IS NOT NULL AND jsonb_typeof(context) = 'object')",
            name="task_source_context",
        ),
        Index("ix_platform_task_source_events_run", "source_relation", "run_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    contract: Mapped[str] = mapped_column(String(32), nullable=False, server_default=CONTRACT)
    source_relation: Mapped[str] = mapped_column(String(32), nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
    operation: Mapped[str] = mapped_column(String(8), nullable=False)
    context: Mapped[dict | None] = mapped_column(JSONB)
    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict] = mapped_column(JSONB, nullable=False)
