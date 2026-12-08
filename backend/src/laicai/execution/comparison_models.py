"""Immutable interval-report references and independent pair-level scan state."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class SimulationComparisonReport(Base):
    __tablename__ = "account_comparisons"
    __table_args__ = (
        UniqueConstraint("sequence", name="comparison_sequence"),
        UniqueConstraint(
            "pair_id", "input_hash", "manifest_hash", name="comparison_semantic_identity"
        ),
        CheckConstraint(
            "strategy_watermark >= 0 AND benchmark_watermark >= 0", name="comparison_watermarks"
        ),
        CheckConstraint(
            "start_at <= end_at AND end_at <= known_at AND known_at <= recorded_at",
            name="comparison_chronology",
        ),
        CheckConstraint("status IN ('complete', 'incomplete')", name="comparison_status"),
        CheckConstraint(
            "jsonb_typeof(inputs) = 'object' AND jsonb_typeof(manifest) = 'object' "
            "AND jsonb_typeof(payload) = 'object'",
            name="comparison_json",
        ),
        CheckConstraint(
            "id ~ '^[0-9a-f]{64}$' AND input_hash ~ '^[0-9a-f]{64}$' "
            "AND manifest_hash ~ '^[0-9a-f]{64}$' AND payload_hash ~ '^[0-9a-f]{64}$'",
            name="comparison_hashes",
        ),
        Index("ix_account_comparisons_pair_sequence", "pair_id", "sequence"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    pair_id: Mapped[str] = mapped_column(
        ForeignKey("simulation_benchmark_pairs.id"), nullable=False
    )
    strategy_watermark: Mapped[int] = mapped_column(BigInteger, nullable=False)
    benchmark_watermark: Mapped[int] = mapped_column(BigInteger, nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    known_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    inputs: Mapped[dict] = mapped_column(JSONB, nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    manifest: Mapped[dict] = mapped_column(JSONB, nullable=False)
    manifest_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)


class SimulationComparisonJob(Base):
    __tablename__ = "comparison_jobs"
    __table_args__ = (
        CheckConstraint(
            "(last_strategy_revision IS NULL OR last_strategy_revision >= 0) AND "
            "(last_benchmark_revision IS NULL OR last_benchmark_revision >= 0)",
            name="comparison_job_revisions",
        ),
        CheckConstraint(
            "(last_strategy_valuation_sequence IS NULL OR last_strategy_valuation_sequence >= 0) "
            "AND (last_benchmark_valuation_sequence IS NULL "
            "OR last_benchmark_valuation_sequence >= 0)",
            name="comparison_job_sequences",
        ),
        CheckConstraint(
            "status IN ('waiting', 'ready', 'incomplete', 'blocked')", name="comparison_job_status"
        ),
        CheckConstraint(
            "last_checked_at IS NULL OR last_checked_at <= next_check_at",
            name="comparison_job_chronology",
        ),
        CheckConstraint(
            "last_input_hash IS NULL OR last_input_hash ~ '^[0-9a-f]{64}$'",
            name="comparison_job_hash",
        ),
        Index("ix_comparison_jobs_due", "next_check_at", "pair_id"),
    )

    pair_id: Mapped[str] = mapped_column(
        ForeignKey("simulation_benchmark_pairs.id"), primary_key=True
    )
    last_strategy_revision: Mapped[int | None] = mapped_column(Integer)
    last_benchmark_revision: Mapped[int | None] = mapped_column(Integer)
    last_strategy_valuation_sequence: Mapped[int | None] = mapped_column(BigInteger)
    last_benchmark_valuation_sequence: Mapped[int | None] = mapped_column(BigInteger)
    last_input_hash: Mapped[str | None] = mapped_column(String(64))
    last_report_id: Mapped[str | None] = mapped_column(ForeignKey("account_comparisons.id"))
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64))
