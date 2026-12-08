"""Append-only predictions and evidence-versioned evaluations."""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class PredictionRecord(Base):
    __tablename__ = "predictions"
    __table_args__ = (
        UniqueConstraint("release_id", "kind", "decision_date"),
        CheckConstraint("data_mode IN ('real', 'fixture')", name="prediction_data_mode"),
        CheckConstraint("kind IN ('formal', 'backfill')", name="prediction_kind"),
        CheckConstraint(
            "(data_mode = 'fixture') = (instrument_id LIKE 'TEST:%')",
            name="prediction_fixture_identity",
        ),
        Index("ix_predictions_release_sequence", "release_id", "sequence"),
        Index("ix_predictions_matures_at", "matures_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    release_id: Mapped[str] = mapped_column(ForeignKey("strategy_releases.id"), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("data_snapshots.id"), nullable=False)
    calendar_id: Mapped[str] = mapped_column(ForeignKey("calendar_snapshots.id"), nullable=False)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    data_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    decision_date: Mapped[date] = mapped_column(Date, nullable=False)
    matures_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class PredictionEvaluationRecord(Base):
    __tablename__ = "prediction_evaluations"
    __table_args__ = (
        UniqueConstraint("prediction_id", "version"),
        UniqueConstraint("prediction_id", "evidence_hash"),
        CheckConstraint("version >= 1", name="prediction_evaluation_version"),
        CheckConstraint(
            "status IN ('pending', 'evaluated', 'missing', 'anomalous')",
            name="prediction_evaluation_status",
        ),
        CheckConstraint(
            "(version = 1 AND revises_id IS NULL AND revision_reason IS NULL) OR "
            "(version > 1 AND revises_id IS NOT NULL AND revision_reason IS NOT NULL "
            "AND revision_reason ~ '[^[:space:]]')",
            name="prediction_evaluation_revision",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    prediction_id: Mapped[str] = mapped_column(ForeignKey("predictions.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64))
    evidence_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    revises_id: Mapped[str | None] = mapped_column(ForeignKey("prediction_evaluations.id"))
    revision_reason: Mapped[str | None] = mapped_column(String(512))
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
