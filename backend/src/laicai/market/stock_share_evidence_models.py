"""Independent display-only stock share evidence; no account or yield facts.

Source clock strings retain their original 100ns precision. Timestamp casts in
SQL are only a coarse guard; admission compares exact ticks and original bytes.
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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base

MAX_ORDINAL = 9_007_199_254_740_991
MAX_PAYLOAD_BYTES = 6 * 1024 * 1024
UTC_PATTERN = "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,7})?(Z|[+]00:00)$"
TIMES_SQL = (
    "CAST(started_at AS timestamptz) <= CAST(completed_at AS timestamptz) "
    "AND CAST(completed_at AS timestamptz) <= recorded_at"
)


class StockShareEvidenceSnapshot(Base):
    __tablename__ = "stock_share_evidence_snapshots"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("instrument_id = 'XSHG:600519'", name="exact_identity"),
        CheckConstraint("first_receipt_id ~ '^[0-9a-f]{64}$'", name="first_receipt_hash"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint(f"octet_length(payload::text) <= {MAX_PAYLOAD_BYTES}", name="payload_size"),
        CheckConstraint(f"started_at ~ '{UTC_PATTERN}'", name="started_utc"),
        CheckConstraint(f"completed_at ~ '{UTC_PATTERN}'", name="completed_utc"),
        CheckConstraint("isfinite(recorded_at)", name="recorded_finite"),
        CheckConstraint(TIMES_SQL, name="times"),
        UniqueConstraint("id", "instrument_id", name="uq_stock_share_evidence_snapshot_identity"),
        ForeignKeyConstraint(
            ["first_receipt_id", "instrument_id", "id"],
            [
                "stock_share_evidence_receipts.id",
                "stock_share_evidence_receipts.instrument_id",
                "stock_share_evidence_receipts.snapshot_id",
            ],
            name="fk_stock_share_evidence_first_receipt",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("instruments.id", name="fk_stock_share_evidence_snapshot_instrument"),
        nullable=False,
    )
    first_receipt_id: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[str] = mapped_column(String(33), nullable=False)
    completed_at: Mapped[str] = mapped_column(String(33), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class StockShareEvidenceReceipt(Base):
    __tablename__ = "stock_share_evidence_receipts"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("instrument_id = 'XSHG:600519'", name="exact_identity"),
        CheckConstraint(f"ordinal BETWEEN 1 AND {MAX_ORDINAL}", name="ordinal_safe_positive"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint(f"octet_length(payload::text) <= {MAX_PAYLOAD_BYTES}", name="payload_size"),
        CheckConstraint(f"started_at ~ '{UTC_PATTERN}'", name="started_utc"),
        CheckConstraint(f"completed_at ~ '{UTC_PATTERN}'", name="completed_utc"),
        CheckConstraint("isfinite(recorded_at)", name="recorded_finite"),
        CheckConstraint(TIMES_SQL, name="times"),
        UniqueConstraint("id", "instrument_id", name="uq_stock_share_evidence_receipt_identity"),
        UniqueConstraint(
            "id",
            "instrument_id",
            "snapshot_id",
            name="uq_stock_share_evidence_receipt_snapshot_identity",
        ),
        UniqueConstraint(
            "instrument_id", "ordinal", name="uq_stock_share_evidence_receipt_ordinal"
        ),
        ForeignKeyConstraint(
            ["snapshot_id", "instrument_id"],
            ["stock_share_evidence_snapshots.id", "stock_share_evidence_snapshots.instrument_id"],
            name="fk_stock_share_evidence_receipt_snapshot",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("instruments.id", name="fk_stock_share_evidence_receipt_instrument"),
        nullable=False,
    )
    snapshot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ordinal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    started_at: Mapped[str] = mapped_column(String(33), nullable=False)
    completed_at: Mapped[str] = mapped_column(String(33), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
