"""Append-only evaluations of a frozen published strategy, not market MA facts."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class StrategyObservation(Base):
    __tablename__ = "strategy_observations"
    __table_args__ = (
        CheckConstraint("kind IN ('formal', 'initialization')", name="kind"),
        CheckConstraint("data_mode IN ('real', 'fixture')", name="data_mode"),
        CheckConstraint("attempt >= 1 AND instance_revision >= 1", name="attempt_revision"),
        CheckConstraint(
            "generated_at <= recorded_at AND recorded_at < valid_until", name="chronology"
        ),
        CheckConstraint(
            "COALESCE((status = 'valid' AND direction IN ('bullish','bearish','neutral') "
            "AND target_weight IS NOT NULL AND cash_weight IS NOT NULL "
            "AND target_weight BETWEEN 0 AND 1 AND cash_weight BETWEEN 0 AND 1 "
            "AND target_weight + cash_weight = 1 AND reason_code IS NULL) OR "
            "(status = 'insufficient' AND direction IS NULL AND target_weight IS NULL "
            "AND cash_weight IS NULL AND reason_code IS NOT NULL), FALSE)",
            name="result",
        ),
        Index(
            "uq_strategy_observations_effective_day",
            "release_id",
            "decision_date",
            unique=True,
            postgresql_where=text("status = 'valid'"),
        ),
        Index("ix_strategy_observations_release_sequence", "release_id", "sequence"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True, nullable=False)
    release_id: Mapped[str] = mapped_column(ForeignKey("strategy_releases.id"), nullable=False)
    strategy_version_id: Mapped[str] = mapped_column(
        ForeignKey("strategy_versions.id"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id"), unique=True, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    instance_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("data_snapshots.id"), nullable=False)
    source_observation_id: Mapped[str] = mapped_column(
        ForeignKey("observations.id"), nullable=False
    )
    decision_date: Mapped[date] = mapped_column(Date, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    data_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    direction: Mapped[str | None] = mapped_column(String(16))
    target_weight: Mapped[Decimal | None] = mapped_column(Numeric(12, 10))
    cash_weight: Mapped[Decimal | None] = mapped_column(Numeric(12, 10))
    reason_code: Mapped[str | None] = mapped_column(String(64))
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    metrics: Mapped[list] = mapped_column(JSONB, nullable=False)
    limitations: Mapped[list] = mapped_column(JSONB, nullable=False)
    input_refs: Mapped[dict] = mapped_column(JSONB, nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
