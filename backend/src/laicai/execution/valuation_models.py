"""Independent immutable valuation reports; no changes to frozen v3 account history."""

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


class SimulationValuationReport(Base):
    __tablename__ = "account_valuations"
    __table_args__ = (
        UniqueConstraint("sequence", name="valuation_sequence"),
        UniqueConstraint(
            "account_id",
            "account_revision",
            "state_hash",
            "binding_hash",
            "as_of",
            "input_hash",
            "manifest_hash",
            name="valuation_semantic_identity",
        ),
        CheckConstraint("account_revision >= 0", name="valuation_revision"),
        CheckConstraint("(account_revision = 0) = (last_fact_id IS NULL)", name="valuation_anchor"),
        CheckConstraint(
            "as_of <= known_at AND known_at <= recorded_at", name="valuation_chronology"
        ),
        CheckConstraint("status IN ('complete', 'incomplete')", name="valuation_status"),
        CheckConstraint(
            "jsonb_typeof(account_payload) = 'object' AND jsonb_typeof(inputs) = 'object' "
            "AND jsonb_typeof(manifest) = 'object' AND jsonb_typeof(payload) = 'object'",
            name="valuation_json",
        ),
        Index("ix_account_valuations_account_time", "account_id", "as_of", "recorded_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    account_id: Mapped[str] = mapped_column(ForeignKey("simulation_accounts.id"), nullable=False)
    account_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    state_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    binding_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    last_fact_id: Mapped[str | None] = mapped_column(ForeignKey("simulation_facts.id"))
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    known_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    account_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    inputs: Mapped[dict] = mapped_column(JSONB, nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    manifest: Mapped[dict] = mapped_column(JSONB, nullable=False)
    manifest_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)


class SimulationValuationJob(Base):
    __tablename__ = "valuation_jobs"
    __table_args__ = (
        CheckConstraint(
            "last_seen_revision IS NULL OR last_seen_revision >= 0", name="valuation_job_revision"
        ),
        CheckConstraint(
            "status IN ('waiting', 'ready', 'incomplete', 'blocked')", name="valuation_job_status"
        ),
        CheckConstraint(
            "last_checked_at IS NULL OR last_checked_at <= next_check_at",
            name="valuation_job_chronology",
        ),
        Index("ix_valuation_jobs_due", "next_check_at", "account_id"),
    )

    account_id: Mapped[str] = mapped_column(ForeignKey("simulation_accounts.id"), primary_key=True)
    last_seen_revision: Mapped[int | None] = mapped_column(Integer)
    last_input_hash: Mapped[str | None] = mapped_column(String(64))
    last_report_id: Mapped[str | None] = mapped_column(ForeignKey("account_valuations.id"))
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64))
