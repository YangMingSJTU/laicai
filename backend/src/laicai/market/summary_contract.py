"""Closed list-quote DTOs; no collection, strategy evaluation or permissions."""

import re
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    model_validator,
)

CONTRACT = "market-summaries/v1"


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("MARKET_SUMMARY_TIME_INVALID")
    return value.astimezone(UTC)


def number(value):
    if (
        type(value) is not str
        or re.fullmatch(r"(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{0,9}[1-9])?", value) is None
    ):
        raise ValueError("MARKET_SUMMARY_NUMBER_INVALID")
    return value


Clock = Annotated[datetime, BeforeValidator(utc)]
Hash = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
Number = Annotated[StrictStr, BeforeValidator(number)]


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SummaryInstrument(Frozen):
    id: StrictStr
    symbol: StrictStr
    venue: StrictStr
    name: StrictStr
    asset_type: Literal["etf", "stock"]
    currency: Literal["CNY"]
    timezone: StrictStr


class Comparison(Frozen):
    basis: Literal["prior_completed_close", "source_preclose"]
    reference_price: Number
    reference_date: date | None
    change: StrictStr
    change_percent: StrictStr
    direction: Literal["up", "down", "flat"]

    @model_validator(mode="after")
    def exact_numbers(self):
        change = self.change.removeprefix("-")
        number(change)
        if (
            self.change == "-0"
            or re.fullmatch(r"-?(?:0|[1-9][0-9]{0,30})\.[0-9]{2}", self.change_percent) is None
            or self.change_percent == "-0.00"
        ):
            raise ValueError("MARKET_SUMMARY_NUMBER_INVALID")
        if scaled(self.reference_price) <= 0:
            raise ValueError("MARKET_SUMMARY_NUMBER_INVALID")
        return self


class EtfAnchors(Frozen):
    kind: Literal["etf_snapshot"]
    snapshot_id: Hash
    observation_id: Hash
    bar_id: Hash
    previous_bar_id: Hash | None


class StockAnchors(Frozen):
    kind: Literal["stock_daily_receipt"]
    snapshot_id: Hash
    receipt_id: Hash
    receipt_ordinal: Annotated[StrictInt, Field(ge=1, le=9_007_199_254_740_991)]
    row_hash: Hash


class Quote(Frozen):
    price: Number
    price_basis: Literal["unadjusted"]
    unit: Literal["fund_unit", "share"]
    trading_date: date
    completed_at: Clock | None
    received_at: Clock
    source_published_at: Clock | None
    recorded_at: Clock | None
    trade_status: Literal["trading", "suspended"] | None
    comparison: Comparison | None
    anchors: Annotated[EtfAnchors | StockAnchors, Field(discriminator="kind")]

    @model_validator(mode="after")
    def closed_comparison(self):
        if scaled(self.price) <= 0:
            raise ValueError("MARKET_SUMMARY_NUMBER_INVALID")
        if self.comparison is not None and self.comparison != compare(
            self.price,
            self.comparison.reference_price,
            basis=self.comparison.basis,
            reference_date=self.comparison.reference_date,
        ):
            raise ValueError("MARKET_SUMMARY_COMPARISON_INVALID")
        if self.anchors.kind == "etf_snapshot":
            if (
                self.unit != "fund_unit"
                or self.completed_at is None
                or self.recorded_at is not None
                or self.trade_status is not None
                or self.completed_at > self.received_at
            ):
                raise ValueError("MARKET_SUMMARY_ANCHOR_INVALID")
            if (
                self.source_published_at is not None
                and not self.completed_at <= self.source_published_at <= self.received_at
            ):
                raise ValueError("MARKET_SUMMARY_TIME_INVALID")
            if (self.anchors.previous_bar_id is None) != (self.comparison is None):
                raise ValueError("MARKET_SUMMARY_COMPARISON_INVALID")
            if self.comparison is not None and (
                self.comparison.basis != "prior_completed_close"
                or self.comparison.reference_date is None
                or self.comparison.reference_date >= self.trading_date
            ):
                raise ValueError("MARKET_SUMMARY_COMPARISON_INVALID")
        elif (
            self.unit != "share"
            or self.completed_at is not None
            or self.source_published_at is not None
            or self.recorded_at is None
            or self.received_at > self.recorded_at
            or self.trade_status is None
            or self.comparison is None
            or self.comparison.basis != "source_preclose"
            or self.comparison.reference_date is not None
        ):
            raise ValueError("MARKET_SUMMARY_ANCHOR_INVALID")
        return self


class SummaryQuality(Frozen):
    status: Literal["latest_completed", "older_snapshot", "unavailable"]
    reason_code: Literal[
        "LATEST_COMPLETED_SESSION",
        "LATER_COMPLETED_SESSION",
        "CALENDAR_COVERAGE_ENDED",
        "NOT_COLLECTED",
        "NOT_PERMITTED",
    ]


class SummaryItem(Frozen):
    instrument: SummaryInstrument
    availability: Literal["ready", "not_collected", "not_permitted"]
    reason_code: Literal["MARKET_SUMMARY_NOT_COLLECTED", "MARKET_SUMMARY_NOT_PERMITTED"] | None
    quote: Quote | None
    quality: SummaryQuality

    @model_validator(mode="after")
    def closed_availability(self):
        if self.availability != "ready":
            reason = "NOT_COLLECTED" if self.availability == "not_collected" else "NOT_PERMITTED"
            if (
                self.quote is not None
                or self.reason_code != "MARKET_SUMMARY_" + reason
                or self.quality != SummaryQuality(status="unavailable", reason_code=reason)
            ):
                raise ValueError("MARKET_SUMMARY_AVAILABILITY_INVALID")
        elif (
            self.quote is None
            or self.reason_code is not None
            or (
                self.quality.status == "latest_completed"
                and self.quality.reason_code != "LATEST_COMPLETED_SESSION"
            )
            or (
                self.quality.status == "older_snapshot"
                and self.quality.reason_code
                not in {"LATER_COMPLETED_SESSION", "CALENDAR_COVERAGE_ENDED"}
            )
            or self.quality.status == "unavailable"
        ):
            raise ValueError("MARKET_SUMMARY_AVAILABILITY_INVALID")
        if self.quote is not None:
            kind = "etf_snapshot" if self.instrument.asset_type == "etf" else "stock_daily_receipt"
            if (
                self.quote.anchors.kind != kind
                or self.quote.trading_date
                > self.quote.received_at.astimezone(ZoneInfo(self.instrument.timezone)).date()
            ):
                raise ValueError("MARKET_SUMMARY_IDENTITY_INVALID")
        return self


class MarketSummaries(Frozen):
    contract: Literal["market-summaries/v1"]
    checked_at: Clock
    expires_at: Clock
    items: Annotated[tuple[SummaryItem, ...], Field(min_length=2, max_length=2)]

    @model_validator(mode="after")
    def one_clock(self):
        if (
            not self.checked_at < self.expires_at <= self.checked_at + TTL
            or [item.instrument.asset_type for item in self.items] != ["etf", "stock"]
            or len({item.instrument.id for item in self.items}) != 2
        ):
            raise ValueError("MARKET_SUMMARY_TIME_INVALID")
        for item in self.items:
            if item.quote is not None and any(
                value is not None and value > self.checked_at
                for value in (
                    item.quote.completed_at,
                    item.quote.received_at,
                    item.quote.source_published_at,
                    item.quote.recorded_at,
                )
            ):
                raise ValueError("MARKET_SUMMARY_TIME_INVALID")
        return self


def plain_scaled(value):
    """Canonical decimal from a signed integer in 1e-10 units, without rounding."""
    sign = "-" if value < 0 else ""
    whole, fraction = divmod(abs(value), 10**10)
    tail = f"{fraction:010d}".rstrip("0")
    return f"{sign}{whole}" + (f".{tail}" if tail else "")


def scaled(value):
    number(value)
    whole, _, fraction = value.partition(".")
    return int(whole) * 10**10 + int(fraction.ljust(10, "0") or "0")


def compare(price, reference, *, basis, reference_date):
    """Exact integer rational HALF_UP percent; never depends on Decimal precision."""
    current, previous = scaled(price), scaled(reference)
    if current <= 0 or previous <= 0:
        raise ValueError("MARKET_SUMMARY_NUMBER_INVALID")
    delta = current - previous
    cents, remainder = divmod(abs(delta) * 10_000, previous)
    cents += remainder * 2 >= previous
    sign = "-" if delta < 0 and cents else ""
    return Comparison(
        basis=basis,
        reference_price=reference,
        reference_date=reference_date,
        change=plain_scaled(delta),
        change_percent=f"{sign}{cents // 100}.{cents % 100:02d}",
        direction="up" if delta > 0 else "down" if delta < 0 else "flat",
    )


TTL = timedelta(seconds=60)
