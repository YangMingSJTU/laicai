"""Pure MA fixture kernel, not a complete M1 observation publication pipeline."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext
from typing import Literal
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class DailyClose:
    trading_date: date
    close: Decimal
    completed_at: datetime
    received_at: datetime
    is_complete: bool


@dataclass(frozen=True)
class TrendResult:
    status: Literal["bullish", "neutral", "unavailable"]
    reason_code: str | None = None
    ma5: Decimal | None = None
    ma20: Decimal | None = None


def observe_trend(
    bars: list[DailyClose],
    *,
    expected_trading_dates: list[date],
    decision_date: date,
    cutoff: datetime,
    calendar_verified: bool,
    market_timezone: str,
    session_close_by_date: dict[date, datetime],
) -> TrendResult:
    """Calendar dates and session closes must come from a validated market calendar.

    received_at constrains what this run actually knew; it does not assert historical
    source publication time. All dates and datetimes are explicit caller inputs.
    """
    if cutoff.utcoffset() is None:
        raise ValueError("cutoff must be timezone-aware")
    market_zone = ZoneInfo(market_timezone)
    if decision_date > cutoff.astimezone(market_zone).date():
        return TrendResult("unavailable", "FUTURE_INPUT")
    if not calendar_verified:
        return TrendResult("unavailable", "CALENDAR_UNVERIFIED")
    if len(expected_trading_dates) < 20:
        return TrendResult("unavailable", "INSUFFICIENT_SAMPLES")
    window = expected_trading_dates[-20:]
    if expected_trading_dates != sorted(set(expected_trading_dates)) or window[-1] != decision_date:
        return TrendResult("unavailable", "INVALID_CALENDAR_WINDOW")
    if len(bars) < 20:
        return TrendResult("unavailable", "INSUFFICIENT_SAMPLES")
    dates = [bar.trading_date for bar in bars]
    if dates != sorted(set(dates)):
        return TrendResult("unavailable", "UNORDERED_OR_DUPLICATE_INPUT")
    if dates[-1] > decision_date:
        return TrendResult("unavailable", "FUTURE_INPUT")
    if dates[-20:] != window:
        return TrendResult("unavailable", "TRADING_DAY_GAP")
    selected = bars[-20:]
    for bar in selected:
        if bar.completed_at.utcoffset() is None or bar.received_at.utcoffset() is None:
            raise ValueError("bar times must be timezone-aware")
        if not bar.is_complete:
            return TrendResult("unavailable", "INCOMPLETE_BAR")
        if bar.completed_at > cutoff or bar.received_at > cutoff:
            return TrendResult("unavailable", "FUTURE_INPUT")
        if bar.completed_at.astimezone(market_zone).date() < bar.trading_date:
            return TrendResult("unavailable", "INVALID_COMPLETION_TIME")
        session_close = session_close_by_date.get(bar.trading_date)
        if session_close is None:
            return TrendResult("unavailable", "SESSION_CLOSE_UNKNOWN")
        if session_close.utcoffset() is None:
            raise ValueError("session close times must be timezone-aware")
        if session_close.astimezone(market_zone).date() != bar.trading_date:
            return TrendResult("unavailable", "INVALID_SESSION_CLOSE")
        if bar.completed_at < session_close:
            return TrendResult("unavailable", "BEFORE_SESSION_CLOSE")
        if bar.received_at < bar.completed_at:
            return TrendResult("unavailable", "INVALID_RECEIPT_TIME")
        if not bar.close.is_finite() or bar.close <= 0:
            return TrendResult("unavailable", "INVALID_PRICE")
    with localcontext() as decimal_context:
        decimal_context.prec = 50
        ma5 = sum((bar.close for bar in selected[-5:]), Decimal(0)) / Decimal(5)
        ma20 = sum((bar.close for bar in selected), Decimal(0)) / Decimal(20)
    return TrendResult("bullish" if ma5 > ma20 else "neutral", ma5=ma5, ma20=ma20)
