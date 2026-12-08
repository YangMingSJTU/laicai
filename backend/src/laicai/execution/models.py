"""Frozen simulation openings, append-only commands/facts, and rebuildable heads."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class SimulationAccount(Base):
    __tablename__ = "simulation_accounts"
    __table_args__ = (
        CheckConstraint("initial_cash > 0", name="simulation_initial_cash"),
        CheckConstraint("revision >= 0", name="simulation_account_revision"),
        CheckConstraint("role IN ('strategy', 'benchmark')", name="simulation_account_role"),
        CheckConstraint(
            "jsonb_typeof(binding) = 'object' AND jsonb_typeof(projection) = 'object'",
            name="simulation_account_json",
        ),
        CheckConstraint(
            "(data_mode = 'fixture' AND instrument_id LIKE 'TEST:%') OR "
            "(data_mode = 'real' AND instrument_id NOT LIKE 'TEST:%')",
            name="simulation_mode_identity",
        ),
        Index("ix_simulation_accounts_release", "release_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    release_id: Mapped[str] = mapped_column(ForeignKey("strategy_releases.id"), nullable=False)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    data_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'strategy'"))
    initial_cash: Mapped[Decimal] = mapped_column(Numeric(38, 12), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    binding: Mapped[dict] = mapped_column(JSONB, nullable=False)
    binding_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    state_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    projection: Mapped[dict] = mapped_column(JSONB, nullable=False)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class SimulationFact(Base):
    __tablename__ = "simulation_facts"
    __table_args__ = (
        UniqueConstraint("account_id", "sequence"),
        CheckConstraint("sequence >= 1", name="simulation_fact_sequence"),
        CheckConstraint(
            "jsonb_typeof(payload) = 'object' AND jsonb_typeof(events) = 'array'",
            name="simulation_fact_json",
        ),
        CheckConstraint(
            "operation IN ('submit', 'cancel', 'state', 'archive', 'confirm', 'resume', 'action')",
            name="simulation_fact_operation",
        ),
        Index("ix_simulation_facts_operation_time", "operation", "processed_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("simulation_accounts.id"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    command_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    previous_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    result_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    events: Mapped[list] = mapped_column(JSONB, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SimulationCommand(Base):
    __tablename__ = "simulation_commands"
    __table_args__ = (
        CheckConstraint("jsonb_typeof(response) = 'object'", name="simulation_command_json"),
        CheckConstraint(
            "operation IN ('open', 'submit', 'cancel', 'state', 'archive', 'confirm', 'resume', "
            "'action')",
            name="simulation_command_operation",
        ),
        Index("ix_simulation_commands_account", "account_id"),
    )

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    account_id: Mapped[str] = mapped_column(ForeignKey("simulation_accounts.id"), nullable=False)
    response: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SimulationOpenEvidence(Base):
    __tablename__ = "simulation_open_evidence"
    __table_args__ = (
        CheckConstraint(
            "(data_mode = 'fixture' AND instrument_id LIKE 'TEST:%') OR "
            "(data_mode = 'real' AND instrument_id NOT LIKE 'TEST:%')",
            name="simulation_open_mode_identity",
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="simulation_open_json"),
        CheckConstraint("opens_at <= available_at", name="simulation_open_availability"),
        Index("ix_simulation_open_identity_time", "instrument_id", "opens_at", "available_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    data_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    opens_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class SimulationConfirmationRun(Base):
    __tablename__ = "confirmation_runs"
    __table_args__ = (
        CheckConstraint("attempt >= 0", name="confirmation_run_attempt"),
        CheckConstraint(
            "status IN ('waiting', 'queued', 'running', 'retry_wait', 'waiting_evidence', "
            "'succeeded', 'failed')",
            name="confirmation_run_status",
        ),
        CheckConstraint("created_at <= due_at", name="confirmation_run_due"),
        Index("ix_confirmation_runs_due", "status", "next_attempt_at", "due_at"),
        Index("ix_confirmation_runs_account", "account_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("simulation_accounts.id"), nullable=False)
    order_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    submit_fact_id: Mapped[str] = mapped_column(
        ForeignKey("simulation_facts.id"), nullable=False, unique=True
    )
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    token: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason_code: Mapped[str | None] = mapped_column(String(64))
    last_evidence_id: Mapped[str | None] = mapped_column(ForeignKey("simulation_open_evidence.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SimulationConfirmationAttempt(Base):
    __tablename__ = "confirmation_attempts"
    __table_args__ = (
        CheckConstraint("number >= 1", name="confirmation_attempt_number"),
        CheckConstraint(
            "status IN ('queued', 'running', 'waiting_evidence', 'succeeded', 'failed', 'expired')",
            name="confirmation_attempt_status",
        ),
    )

    run_id: Mapped[str] = mapped_column(ForeignKey("confirmation_runs.id"), primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(36), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason_code: Mapped[str | None] = mapped_column(String(64))
    evidence_id: Mapped[str | None] = mapped_column(ForeignKey("simulation_open_evidence.id"))


class SimulationDecisionWindow(Base):
    __tablename__ = "decision_windows"
    __table_args__ = (
        UniqueConstraint("account_id", "resume_fact_id", "decision_close"),
        CheckConstraint("jsonb_typeof(calendar) = 'object'", name="decision_window_calendar_json"),
        CheckConstraint(
            "created_at < decision_close AND decision_close <= window_start "
            "AND window_start < window_end AND window_end <= opens_at "
            "AND opens_at < execution_closes_at",
            name="decision_window_chronology",
        ),
        CheckConstraint(
            "status IN ('waiting', 'waiting_input', 'submitted', 'no_trade', 'missed', "
            "'blocked', 'superseded', 'coverage_missing')",
            name="decision_window_status",
        ),
        CheckConstraint(
            "successor_reason_code IS NULL OR successor_reason_code = 'NEXT_COVERAGE_MISSING'",
            name="decision_window_successor_reason",
        ),
        Index("ix_decision_windows_due", "next_check_at", "id"),
        Index("ix_decision_windows_account", "account_id", "decision_close"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("simulation_accounts.id"), nullable=False)
    resume_fact_id: Mapped[str] = mapped_column(ForeignKey("simulation_facts.id"), nullable=False)
    release_id: Mapped[str] = mapped_column(ForeignKey("strategy_releases.id"), nullable=False)
    calendar: Mapped[dict] = mapped_column(JSONB, nullable=False)
    calendar_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    decision_close: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    opens_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    execution_closes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason_code: Mapped[str | None] = mapped_column(String(64))
    successor_reason_code: Mapped[str | None] = mapped_column(String(64))
    order_id: Mapped[str | None] = mapped_column(String(64))
