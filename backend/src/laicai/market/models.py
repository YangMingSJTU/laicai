from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class Instrument(Base):
    __tablename__ = "instruments"
    __table_args__ = (UniqueConstraint("venue", "symbol"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    venue: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    asset_type: Mapped[str] = mapped_column(String(16), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False)
    capabilities: Mapped[dict] = mapped_column(JSONB, nullable=False)


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"

    instrument_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("instruments.id", ondelete="RESTRICT"), primary_key=True
    )
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class CalendarSnapshot(Base):
    __tablename__ = "calendar_snapshots"
    __table_args__ = (CheckConstraint("covered_start <= covered_end", name="coverage_order"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    venue: Mapped[str] = mapped_column(String(16), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    data_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    covered_start: Mapped[date] = mapped_column(Date, nullable=False)
    covered_end: Mapped[date] = mapped_column(Date, nullable=False)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verified: Mapped[bool] = mapped_column(nullable=False)
    sessions: Mapped[list] = mapped_column(JSONB, nullable=False)
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False)


class BarRevision(Base):
    __tablename__ = "bar_revisions"
    __table_args__ = (
        UniqueConstraint("instrument_id", "trading_date", "content_hash"),
        CheckConstraint("data_mode IN ('real', 'fixture')", name="data_mode"),
        CheckConstraint(
            "open > 0 AND high >= open AND high >= close AND low <= open "
            "AND low <= close AND low > 0 AND close > 0 AND volume >= 0 AND turnover >= 0",
            name="ohlcv",
        ),
        Index("ix_bar_revisions_identity_date", "instrument_id", "trading_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    trading_date: Mapped[date] = mapped_column(Date, nullable=False)
    data_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    open: Mapped[object] = mapped_column(Numeric(28, 10), nullable=False)
    high: Mapped[object] = mapped_column(Numeric(28, 10), nullable=False)
    low: Mapped[object] = mapped_column(Numeric(28, 10), nullable=False)
    close: Mapped[object] = mapped_column(Numeric(28, 10), nullable=False)
    volume: Mapped[object] = mapped_column(Numeric(28, 10), nullable=False)
    turnover: Mapped[object] = mapped_column(Numeric(28, 10), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_evidence: Mapped[dict] = mapped_column(JSONB, nullable=False)
    normalization_version: Mapped[str] = mapped_column(String(64), nullable=False)
    price_basis: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    volume_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    raw_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revises_id: Mapped[str | None] = mapped_column(ForeignKey("bar_revisions.id"))


class StrategyVersion(Base):
    __tablename__ = "strategy_versions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    parameters: Mapped[dict] = mapped_column(JSONB, nullable=False)
    output_type: Mapped[str] = mapped_column(String(32), nullable=False)


class DataSnapshot(Base):
    __tablename__ = "data_snapshots"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    calendar_id: Mapped[str] = mapped_column(ForeignKey("calendar_snapshots.id"), nullable=False)
    data_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    decision_date: Mapped[date] = mapped_column(Date, nullable=False)
    cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    quality: Mapped[dict] = mapped_column(JSONB, nullable=False)


class SnapshotBar(Base):
    __tablename__ = "snapshot_bars"
    __table_args__ = (UniqueConstraint("snapshot_id", "bar_id"),)

    snapshot_id: Mapped[str] = mapped_column(ForeignKey("data_snapshots.id"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    bar_id: Mapped[str] = mapped_column(ForeignKey("bar_revisions.id"), nullable=False)


class Observation(Base):
    __tablename__ = "observations"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id", "strategy_version_id", "decision_date", "input_hash", "kind"
        ),
        CheckConstraint(
            "kind IN ('formal', 'initialization', 'backfill', 'revision')", name="kind"
        ),
        CheckConstraint("status IN ('bullish', 'neutral', 'unavailable')", name="status"),
        Index(
            "uq_observations_effective_day",
            "instrument_id",
            "strategy_version_id",
            "decision_date",
            unique=True,
            postgresql_where=text("kind IN ('formal', 'initialization')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True, nullable=False)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    strategy_version_id: Mapped[str] = mapped_column(
        ForeignKey("strategy_versions.id"), nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("data_snapshots.id"), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    decision_date: Mapped[date] = mapped_column(Date, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64))
    ma5: Mapped[object | None] = mapped_column(Numeric(38, 20))
    ma20: Mapped[object | None] = mapped_column(Numeric(38, 20))
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    revises_id: Mapped[str | None] = mapped_column(ForeignKey("observations.id"))
