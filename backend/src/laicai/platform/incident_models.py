"""Platform-only bindings and append-only observation/review events."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class PlatformIncident(Base):
    __tablename__ = "platform_incidents"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="incident_id"),
        CheckConstraint("source_scope IN ('real','fixture','shared')", name="incident_scope"),
        CheckConstraint("source_type IN ('task','scan','monitor')", name="incident_type"),
        CheckConstraint("source_key ~ '^[a-z_]{1,64}$'", name="incident_key"),
        CheckConstraint("source_id ~ '^[0-9a-f]{64}$'", name="incident_source_id"),
        CheckConstraint("source_scope != 'shared' OR source_type = 'scan'", name="incident_shared"),
        UniqueConstraint("source_scope", "source_type", "source_key", "source_id"),
        Index("ix_platform_incidents_scope", "source_scope", "id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)
    source_key: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument_id: Mapped[str | None] = mapped_column(String(64))
    first_detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PlatformIncidentEvent(Base):
    __tablename__ = "platform_incident_events"
    __table_args__ = (
        UniqueConstraint("sequence"),
        UniqueConstraint("incident_id", "id"),
        UniqueConstraint("incident_id", "ordinal"),
        UniqueConstraint("previous_event_id"),
        UniqueConstraint("request_id"),
        ForeignKeyConstraint(
            ["incident_id", "previous_event_id"],
            ["platform_incident_events.incident_id", "platform_incident_events.id"],
        ),
        ForeignKeyConstraint(
            ["incident_id", "acknowledged_event_id"],
            ["platform_incident_events.incident_id", "platform_incident_events.id"],
        ),
        CheckConstraint(
            "id ~ '^[0-9a-f]{64}$' AND signature ~ '^[0-9a-f]{64}$'", name="event_hash"
        ),
        CheckConstraint("ordinal BETWEEN 1 AND 9007199254740991", name="event_ordinal"),
        CheckConstraint("sequence BETWEEN 1 AND 9007199254740991", name="event_sequence"),
        CheckConstraint(
            "event_type IN ('observed','not_reported','acknowledged')", name="event_type"
        ),
        CheckConstraint(
            "state IN ('open','waiting','recovered','closed','unverified')", name="event_state"
        ),
        CheckConstraint("jsonb_typeof(snapshot) = 'object'", name="event_snapshot"),
        CheckConstraint(
            "detected_at <= recorded_at AND "
            "(source_occurred_at IS NULL OR source_occurred_at <= detected_at)",
            name="event_chronology",
        ),
        CheckConstraint(
            "(event_type = 'acknowledged') = "
            "(request_id IS NOT NULL AND acknowledged_event_id IS NOT NULL "
            "AND request_scope IS NOT NULL) "
            "AND ((event_type = 'acknowledged') OR "
            "(request_id IS NULL AND acknowledged_event_id IS NULL AND request_scope IS NULL))",
            name="event_acknowledgement",
        ),
        CheckConstraint(
            "request_scope IS NULL OR request_scope IN ('real','fixture')",
            name="event_request_scope",
        ),
        CheckConstraint(
            "request_id IS NULL OR request_id ~ "
            "'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
            name="event_request_id",
        ),
        Index("ix_platform_incident_events_head", "incident_id", "sequence"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    incident_id: Mapped[str] = mapped_column(ForeignKey("platform_incidents.id"), nullable=False)
    ordinal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    previous_event_id: Mapped[str | None] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(24), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    source_occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    signature: Mapped[str] = mapped_column(String(64), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(36))
    request_scope: Mapped[str | None] = mapped_column(String(16))
    acknowledged_event_id: Mapped[str | None] = mapped_column(String(64))
