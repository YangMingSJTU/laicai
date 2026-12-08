"""Independent immutable security facts, never incident or financial state."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base

LOCK_KEY = (91817, 20261024)


class SecurityAuditEvent(Base):
    __tablename__ = "platform_security_audit_events"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("ordinal BETWEEN 1 AND 9007199254740991", name="ordinal_range"),
        CheckConstraint(
            "(ordinal = 1 AND previous_id IS NULL) OR "
            "(ordinal > 1 AND previous_id IS NOT NULL AND previous_id ~ '^[0-9a-f]{64}$')",
            name="predecessor",
        ),
        CheckConstraint("occurrence_id ~ '^[0-9a-f]{32}$'", name="occurrence_uuid"),
        CheckConstraint(
            "isfinite(occurred_at) AND isfinite(recorded_at) AND occurred_at <= recorded_at",
            name="chronology",
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint("pg_column_size(payload) <= 4096", name="payload_size"),
        UniqueConstraint("ordinal", name="uq_security_audit_ordinal"),
        UniqueConstraint("previous_id", name="uq_security_audit_successor"),
        UniqueConstraint("occurrence_id", name="uq_security_audit_occurrence"),
        ForeignKeyConstraint(
            ["previous_id"],
            ["platform_security_audit_events.id"],
            name="fk_security_audit_previous",
        ),
        Index(
            "uq_security_audit_root",
            text("(true)"),
            unique=True,
            postgresql_where=text("previous_id IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ordinal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    previous_id: Mapped[str | None] = mapped_column(String(64))
    occurrence_id: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
