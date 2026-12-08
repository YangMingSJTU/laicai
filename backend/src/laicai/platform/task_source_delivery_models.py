"""One immutable platform delivery receipt per captured SQL row edge."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base

CONTRACT = "platform-task-delivery/v1"
CONFIRMATION_CONTRACT = "platform-task-delivery/v2"
VALUATION_CONTRACT = "platform-task-delivery/v3"
CORPORATE_CONTRACT = "platform-task-delivery/v4"
COMPARISON_CONTRACT = "platform-task-delivery/v5"
DECISION_CONTRACT = "platform-task-delivery/v6"


class PlatformTaskSourceDelivery(Base):
    __tablename__ = "platform_task_source_deliveries"
    __table_args__ = (
        CheckConstraint("source_event_id BETWEEN 1 AND 9007199254740991", name="delivery_id"),
        CheckConstraint(
            f"contract IN ('{CONTRACT}','{CONFIRMATION_CONTRACT}',"
            f"'{VALUATION_CONTRACT}','{CORPORATE_CONTRACT}','{COMPARISON_CONTRACT}',"
            f"'{DECISION_CONTRACT}')",
            name="delivery_contract",
        ),
        CheckConstraint("source_fingerprint ~ '^[0-9a-f]{64}$'", name="delivery_hash"),
        CheckConstraint("outcome IN ('ignored','observed')", name="delivery_outcome"),
        CheckConstraint(
            "(outcome = 'ignored' AND incident_id IS NULL AND event_id IS NULL) OR "
            "(outcome = 'observed' AND incident_id IS NOT NULL AND event_id IS NOT NULL)",
            name="delivery_reference",
        ),
        ForeignKeyConstraint(
            ["incident_id", "event_id"],
            ["platform_incident_events.incident_id", "platform_incident_events.id"],
        ),
        UniqueConstraint("event_id"),
    )

    source_event_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("platform_task_source_events.id"), primary_key=True
    )
    contract: Mapped[str] = mapped_column(String(32), nullable=False, server_default=CONTRACT)
    source_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(8), nullable=False)
    incident_id: Mapped[str | None] = mapped_column(ForeignKey("platform_incidents.id"))
    event_id: Mapped[str | None] = mapped_column(String(64))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
