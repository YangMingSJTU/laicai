"""Immutable server access observations, independent of financial command sources."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    FetchedValue,
    Identity,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class SensitiveAccessEvent(Base):
    __tablename__ = "platform_sensitive_access_events"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("ordinal BETWEEN 1 AND 9007199254740991", name="ordinal_range"),
        CheckConstraint("occurrence_id ~ '^[0-9a-f]{32}$'", name="occurrence_uuid"),
        CheckConstraint("source_kind = 'server_access_decision'", name="source_kind"),
        CheckConstraint("isfinite(occurred_at) AND isfinite(recorded_at)", name="clocks"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint("octet_length(payload::text) <= 8192", name="payload_size"),
        UniqueConstraint("ordinal", name="uq_sensitive_access_ordinal"),
        UniqueConstraint("occurrence_id", name="uq_sensitive_access_occurrence"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, server_default=FetchedValue())
    ordinal: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True, maxvalue=9_007_199_254_740_991), nullable=False
    )
    occurrence_id: Mapped[str] = mapped_column(String(32), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
