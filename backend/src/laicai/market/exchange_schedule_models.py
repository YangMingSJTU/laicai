"""Immutable official schedule source receipts, not executable calendar approval."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class MarketExchangeScheduleReceipt(Base):
    __tablename__ = "market_exchange_schedule_receipts"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("isfinite(recorded_at)", name="recorded_finite"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint("octet_length(payload::text) <= 1048576", name="payload_size"),
        Index("ix_market_exchange_schedule_receipts_latest", "recorded_at", "id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
