"""Immutable full source batches, with original 100ns collection-clock strings.

The database timestamp casts are a coarse monotonic guard only. Application
admission must compare exact ticks; reused snapshots retain their first batch.
Neither table is account cash, economic coverage or collection permission.
"""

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

UTC_PATTERN = "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,7})?(Z|[+]00:00)$"
TIMES_SQL = (
    "CAST(started_at AS timestamptz) <= CAST(completed_at AS timestamptz) "
    "AND CAST(completed_at AS timestamptz) <= recorded_at"
)


class FundCashSourceSnapshot(Base):
    __tablename__ = "fund_cash_source_snapshots"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("instrument_id = 'XSHG:510300'", name="exact_identity"),
        CheckConstraint("first_receipt_id ~ '^[0-9a-f]{64}$'", name="first_receipt_hash"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint("pg_column_size(payload) <= 16777216", name="payload_size"),
        CheckConstraint(f"started_at ~ '{UTC_PATTERN}'", name="started_utc"),
        CheckConstraint(f"completed_at ~ '{UTC_PATTERN}'", name="completed_utc"),
        CheckConstraint(TIMES_SQL, name="times"),
        UniqueConstraint("id", "instrument_id", name="uq_fund_cash_snapshot_identity"),
        ForeignKeyConstraint(
            ["first_receipt_id", "instrument_id"],
            ["fund_cash_source_receipts.id", "fund_cash_source_receipts.instrument_id"],
            name="fk_fund_cash_source_first_receipt",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("instruments.id", name="fk_fund_cash_snapshot_instrument"),
        nullable=False,
    )
    first_receipt_id: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[str] = mapped_column(String(33), nullable=False)
    completed_at: Mapped[str] = mapped_column(String(33), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class FundCashSourceReceipt(Base):
    __tablename__ = "fund_cash_source_receipts"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("instrument_id = 'XSHG:510300'", name="exact_identity"),
        CheckConstraint("ordinal > 0", name="ordinal_positive"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint("pg_column_size(payload) <= 16777216", name="payload_size"),
        CheckConstraint(f"started_at ~ '{UTC_PATTERN}'", name="started_utc"),
        CheckConstraint(f"completed_at ~ '{UTC_PATTERN}'", name="completed_utc"),
        CheckConstraint(TIMES_SQL, name="times"),
        UniqueConstraint("id", "instrument_id", name="uq_fund_cash_receipt_identity"),
        UniqueConstraint("instrument_id", "ordinal", name="uq_fund_cash_receipt_ordinal"),
        ForeignKeyConstraint(
            ["snapshot_id", "instrument_id"],
            ["fund_cash_source_snapshots.id", "fund_cash_source_snapshots.instrument_id"],
            name="fk_fund_cash_receipt_snapshot",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("instruments.id", name="fk_fund_cash_receipt_instrument"),
        nullable=False,
    )
    snapshot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ordinal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    started_at: Mapped[str] = mapped_column(String(33), nullable=False)
    completed_at: Mapped[str] = mapped_column(String(33), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
