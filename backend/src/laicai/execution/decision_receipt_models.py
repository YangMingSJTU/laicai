"""Append-only evidence of a registered decision that did not create an order."""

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


class SimulationDecisionReceipt(Base):
    __tablename__ = "decision_receipts"
    __table_args__ = (
        UniqueConstraint("sequence", name="decision_receipt_sequence"),
        UniqueConstraint("window_id", name="decision_receipt_window"),
        UniqueConstraint("account_id", "decision_close", name="decision_receipt_close"),
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="decision_receipt_id"),
        CheckConstraint("state_hash ~ '^[0-9a-f]{64}$'", name="decision_receipt_state_hash"),
        CheckConstraint("account_revision >= 1", name="decision_receipt_revision"),
        CheckConstraint("decision_close < consumed_at", name="decision_receipt_chronology"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="decision_receipt_payload"),
        Index("ix_decision_receipts_account_sequence", "account_id", "sequence"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    account_id: Mapped[str] = mapped_column(ForeignKey("simulation_accounts.id"), nullable=False)
    window_id: Mapped[str] = mapped_column(ForeignKey("decision_windows.id"), nullable=False)
    resume_fact_id: Mapped[str] = mapped_column(ForeignKey("simulation_facts.id"), nullable=False)
    release_id: Mapped[str] = mapped_column(ForeignKey("strategy_releases.id"), nullable=False)
    registered_observation_id: Mapped[str] = mapped_column(
        ForeignKey("strategy_observations.id"), nullable=False
    )
    decision_close: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    account_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    head_fact_id: Mapped[str] = mapped_column(ForeignKey("simulation_facts.id"), nullable=False)
    state_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)

    @property
    def reason_code(self) -> str:
        return self.payload["plan"]["reason_code"]
