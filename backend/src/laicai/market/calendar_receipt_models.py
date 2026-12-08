"""Independent immutable metadata captures, without changing old calendar seals."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.market.models import CalendarSnapshot
from laicai.platform.database import Base

MAX_PAYLOAD_BYTES = 4 * 1024 * 1024


class MarketCalendarCollectionReceipt(Base):
    __tablename__ = "market_calendar_collection_receipts"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("calendar_snapshot_id ~ '^[0-9a-f]{64}$'", name="calendar_id_hash"),
        CheckConstraint("isfinite(registered_at)", name="registered_finite"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint("octet_length(payload::text) <= 4194304", name="payload_size"),
        Index(
            "ix_market_calendar_receipts_calendar",
            "calendar_snapshot_id",
            "registered_at",
            "id",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    calendar_snapshot_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey(
            CalendarSnapshot.id,
            name="fk_market_calendar_receipt_snapshot",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    registered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
