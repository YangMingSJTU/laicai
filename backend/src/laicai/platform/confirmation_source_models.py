"""Independent installation boundary for confirmation-only SQL capture."""

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base

CONTRACT = "platform-confirmation-source/v1"


class PlatformConfirmationSourceCapture(Base):
    __tablename__ = "platform_confirmation_source_capture"
    __table_args__ = (
        CheckConstraint("singleton IS TRUE", name="confirmation_capture_singleton"),
        CheckConstraint(f"contract = '{CONTRACT}'", name="confirmation_capture_contract"),
    )

    singleton: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default="true")
    contract: Mapped[str] = mapped_column(String(32), nullable=False, server_default=CONTRACT)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
