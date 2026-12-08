"""Separate monitor storage; no legacy market, account, strategy or permission writes."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class IntradayQuote(Base):
    __tablename__ = "intraday_quotes"
    __table_args__ = (
        UniqueConstraint("source_key", "instrument_id", "quote_at"),
        Index("ix_intraday_quotes_instrument_clock", "instrument_id", "quote_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_key: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument_id: Mapped[str] = mapped_column(String(64), nullable=False)
    quote_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # NULL is the original immutable, strict source-clock policy.
    clock_policy: Mapped[str | None] = mapped_column(String(40))


class IntradayRule(Base):
    __tablename__ = "intraday_rules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    instrument_id: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[bool] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    last_quote_id: Mapped[str | None] = mapped_column(ForeignKey("intraday_quotes.id"))


class IntradayEvent(Base):
    __tablename__ = "intraday_events"
    __table_args__ = (
        UniqueConstraint("rule_id", "quote_id"),
        Index("ix_intraday_events_clock", "triggered_at", "id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    rule_id: Mapped[str] = mapped_column(ForeignKey("intraday_rules.id"), nullable=False)
    quote_id: Mapped[str] = mapped_column(ForeignKey("intraday_quotes.id"), nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class IntradayCommand(Base):
    __tablename__ = "intraday_commands"

    request_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class IntradayRuntime(Base):
    __tablename__ = "intraday_runtime"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    source_key: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[str | None] = mapped_column(String(64))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    quote_ids: Mapped[list] = mapped_column(JSONB, nullable=False)
