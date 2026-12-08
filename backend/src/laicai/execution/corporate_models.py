"""Immutable account-bound action coverage and nonfinancial scanner cursors."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.execution.models import SimulationFact
from laicai.platform.database import Base

# The action-specific metadata lives with this feature; existing account models
# retain their table ownership and the migration installs the same constraints.
SimulationFact.__table__.append_constraint(
    CheckConstraint(
        "operation <> 'action' OR COALESCE("
        "jsonb_typeof(payload->'action_key') = 'string' "
        "AND length(btrim(payload->>'action_key')) > 0 "
        "AND jsonb_typeof(payload->'phase') = 'string' "
        "AND payload->>'phase' IN ('record', 'accrue', 'pay', 'split') "
        "AND jsonb_typeof(payload->'terms_hash') = 'string' "
        "AND payload->>'terms_hash' ~ '^[0-9a-f]{64}$', FALSE)",
        name="simulation_action_payload",
    )
)
Index(
    "uq_simulation_action_phase",
    SimulationFact.account_id,
    SimulationFact.payload["action_key"].astext,
    SimulationFact.payload["phase"].astext,
    unique=True,
    postgresql_where=SimulationFact.operation == "action",
)


class SimulationActionEvidence(Base):
    __tablename__ = "simulation_action_evidence"
    __table_args__ = (
        CheckConstraint(
            "(data_mode = 'fixture' AND instrument_id LIKE 'TEST:%') OR "
            "(data_mode = 'real' AND instrument_id NOT LIKE 'TEST:%')",
            name="action_evidence_mode_identity",
        ),
        CheckConstraint(
            "covered_from <= covered_through AND available_at <= recorded_at",
            name="action_evidence_chronology",
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="action_evidence_json"),
        CheckConstraint(
            "id ~ '^[0-9a-f]{64}$' AND input_hash ~ '^[0-9a-f]{64}$'",
            name="action_evidence_hashes",
        ),
        CheckConstraint("length(btrim(source_id)) > 0", name="action_evidence_source"),
        Index("ix_action_evidence_account", "account_id", "recorded_at", "id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("simulation_accounts.id"), nullable=False)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    data_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    covered_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    covered_through: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class CorporateActionJob(Base):
    __tablename__ = "action_jobs"
    __table_args__ = (
        CheckConstraint(
            "last_seen_revision IS NULL OR last_seen_revision >= 0", name="action_job_revision"
        ),
        CheckConstraint("status IN ('waiting', 'ready', 'blocked')", name="action_job_status"),
        CheckConstraint(
            "last_checked_at IS NULL OR last_checked_at <= next_check_at",
            name="action_job_chronology",
        ),
        CheckConstraint(
            "last_input_hash IS NULL OR last_input_hash ~ '^[0-9a-f]{64}$'",
            name="action_job_input_hash",
        ),
        Index("ix_action_jobs_due", "next_check_at", "account_id"),
    )

    account_id: Mapped[str] = mapped_column(ForeignKey("simulation_accounts.id"), primary_key=True)
    last_seen_revision: Mapped[int | None] = mapped_column(Integer)
    last_input_hash: Mapped[str | None] = mapped_column(String(64))
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64))
