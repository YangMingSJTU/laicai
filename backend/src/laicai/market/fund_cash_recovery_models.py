"""One append-only recovery chain; neither source facts nor financial history."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class FundCashRecoveryEvent(Base):
    __tablename__ = "fund_cash_recovery_events"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("instrument_id = 'XSHG:510300'", name="exact_identity"),
        CheckConstraint("ordinal > 0", name="ordinal_positive"),
        CheckConstraint("kind IN ('started','rearmed','consumed')", name="kind"),
        CheckConstraint("attempt_id ~ '^[0-9a-f]{32}$'", name="attempt_uuid"),
        CheckConstraint("event_digest ~ '^[0-9a-f]{64}$'", name="event_hash"),
        CheckConstraint(
            "(ordinal = 1 AND previous_id IS NULL) OR "
            "(ordinal > 1 AND previous_id IS NOT NULL AND previous_id ~ '^[0-9a-f]{64}$')",
            name="predecessor",
        ),
        CheckConstraint(
            "(kind = 'started' AND request_id IS NULL) OR "
            "(kind IN ('rearmed','consumed') AND request_id IS NOT NULL "
            "AND request_id ~ '^[0-9a-f]{32}$')",
            name="request_uuid",
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint("pg_column_size(payload) <= 8192", name="payload_size"),
        UniqueConstraint("id", "instrument_id", name="uq_fund_cash_recovery_identity"),
        UniqueConstraint("instrument_id", "ordinal", name="uq_fund_cash_recovery_ordinal"),
        UniqueConstraint("instrument_id", "previous_id", name="uq_fund_cash_recovery_successor"),
        UniqueConstraint("kind", "attempt_id", name="uq_fund_cash_recovery_attempt_kind"),
        UniqueConstraint("kind", "request_id", name="uq_fund_cash_recovery_request_kind"),
        ForeignKeyConstraint(
            ["previous_id", "instrument_id"],
            ["fund_cash_recovery_events.id", "fund_cash_recovery_events.instrument_id"],
            name="fk_fund_cash_recovery_previous",
        ),
        Index(
            "uq_fund_cash_recovery_root",
            "instrument_id",
            unique=True,
            postgresql_where=text("previous_id IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("instruments.id", name="fk_fund_cash_recovery_instrument")
    )
    ordinal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    previous_id: Mapped[str | None] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    attempt_id: Mapped[str] = mapped_column(String(32), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(32))
    event_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
