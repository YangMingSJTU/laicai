"""Independent immutable stock display snapshots and original collection receipts."""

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


class StockDailySnapshot(Base):
    __tablename__ = "stock_daily_snapshots"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("instrument_id = 'XSHG:600519'", name="exact_identity"),
        CheckConstraint("first_receipt_id ~ '^[0-9a-f]{64}$'", name="first_receipt_hash"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint("pg_column_size(payload) <= 2097152", name="payload_size"),
        CheckConstraint("started_at <= completed_at AND completed_at <= recorded_at", name="times"),
        UniqueConstraint("id", "instrument_id"),
        ForeignKeyConstraint(
            ["first_receipt_id", "instrument_id"],
            ["stock_daily_receipts.id", "stock_daily_receipts.instrument_id"],
            name="fk_stock_daily_first_receipt",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    first_receipt_id: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class StockDailyReceipt(Base):
    __tablename__ = "stock_daily_receipts"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("instrument_id = 'XSHG:600519'", name="exact_identity"),
        CheckConstraint("ordinal > 0", name="ordinal_positive"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint("pg_column_size(payload) <= 2097152", name="payload_size"),
        CheckConstraint("started_at <= completed_at AND completed_at <= recorded_at", name="times"),
        UniqueConstraint("id", "instrument_id"),
        UniqueConstraint("instrument_id", "ordinal"),
        ForeignKeyConstraint(
            ["snapshot_id", "instrument_id"],
            ["stock_daily_snapshots.id", "stock_daily_snapshots.instrument_id"],
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ordinal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
