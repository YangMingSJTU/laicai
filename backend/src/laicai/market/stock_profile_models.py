"""Stock facts and collection receipts are separate immutable display records."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class StockProfileSnapshot(Base):
    __tablename__ = "stock_profile_snapshots"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("instrument_id = 'XSHG:600519'", name="exact_identity"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        UniqueConstraint("id", "instrument_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class StockProfileReceipt(Base):
    __tablename__ = "stock_profile_receipts"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("instrument_id = 'XSHG:600519'", name="exact_identity"),
        CheckConstraint("ordinal > 0", name="ordinal_positive"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        UniqueConstraint("instrument_id", "ordinal"),
        ForeignKeyConstraint(
            ["snapshot_id", "instrument_id"],
            ["stock_profile_snapshots.id", "stock_profile_snapshots.instrument_id"],
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ordinal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
