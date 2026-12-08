"""Bounded cash-yield arithmetic only; no economic coverage or source admission."""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Literal
from zoneinfo import ZoneInfo

MAX_DISTRIBUTIONS = 1000
MAX_CONVERSIONS = 100
MAX_RATIONAL_BITS = 4096
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9:._/-]{0,127}\Z")
_SHANGHAI = ZoneInfo("Asia/Shanghai")


class CashYieldMathRejected(ValueError):
    """A static diagnostic, never arbitrary input or exception text."""


@dataclass(frozen=True, kw_only=True)
class CashDistribution:
    """Ex-date units; available_at covers all terms and implementation evidence."""

    event_id: str
    instrument_id: str
    scope: Literal["real", "fixture"]
    ex_date: date
    cash_per_unit: Decimal
    available_at: datetime
    implemented_at: datetime | None
    kind: Literal["ordinary", "special"]
    currency: str = "CNY"
    unit: str = "per_ex_date_unit"
    implemented_on: date | None = None


@dataclass(frozen=True, kw_only=True)
class ShareConversion:
    """Admitted new/old units; available_at includes implementation evidence."""

    conversion_id: str
    instrument_id: str
    scope: Literal["real", "fixture"]
    effective_date: date
    new_units: Decimal
    old_units: Decimal
    available_at: datetime
    implemented_at: datetime | None
    implemented_on: date | None = None


@dataclass(frozen=True)
class IncludedCash:
    event_id: str
    kind: str
    cash_on_price_units: Fraction
    conversion_ids: tuple[str, ...]


@dataclass(frozen=True)
class ExcludedCash:
    event_id: str
    reason: str


@dataclass(frozen=True)
class CashYieldMath:
    window_start_exclusive: date
    window_end_inclusive: date
    cash_sum: Fraction
    yield_ratio: Fraction
    included: tuple[IncludedCash, ...]
    excluded: tuple[ExcludedCash, ...]

    @property
    def included_ids(self) -> tuple[str, ...]:
        return tuple(row.event_id for row in self.included)


def _reject(code: str):
    raise CashYieldMathRejected(code)


def _identifier(value):
    if type(value) is not str or not _IDENTIFIER.fullmatch(value):
        _reject("INVALID_ID")


def _identity(instrument_id, scope):
    _identifier(instrument_id)
    if scope not in ("real", "fixture") or (scope == "fixture") != instrument_id.startswith(
        "TEST:"
    ):
        _reject("INVALID_SCOPE")


def _day(value):
    if type(value) is not date:
        _reject("INVALID_DATE")


def _utc(value):
    if type(value) is not datetime:
        _reject("INVALID_UTC_TIME")
    try:
        offset = value.utcoffset()
    except (TypeError, ValueError, OverflowError):
        _reject("INVALID_UTC_TIME")
    if offset != timedelta(0):
        _reject("INVALID_UTC_TIME")


def _decimal(value):
    if type(value) is not Decimal or not value.is_finite():
        _reject("INVALID_DECIMAL")
    parts = value.as_tuple()
    if len(parts.digits) > 38 or not -18 <= parts.exponent <= 18 or value <= 0:
        _reject("DECIMAL_LIMIT")
    return Fraction(value)


def _bounded(value):
    if max(value.numerator.bit_length(), value.denominator.bit_length()) > MAX_RATIONAL_BITS:
        _reject("RATIONAL_LIMIT")
    return value


def _rows(values, expected_type, limit):
    if type(values) not in (tuple, list) or len(values) > limit:
        _reject("COLLECTION_LIMIT")
    if any(type(row) is not expected_type for row in values):
        _reject("INVALID_ROW")
    return tuple(values)


def _common(row, instrument_id, scope, row_id, seen, effective_day):
    _identifier(row_id)
    if row_id in seen:
        _reject("DUPLICATE_ID")
    seen.add(row_id)
    _identity(row.instrument_id, row.scope)
    if (row.instrument_id, row.scope) != (instrument_id, scope):
        _reject("IDENTITY_MISMATCH")
    _day(effective_day)
    _utc(row.available_at)
    implementation_day = row.implemented_on
    if implementation_day is not None:
        _day(implementation_day)
        if row.implemented_at is not None:
            _reject("IMPLEMENTATION_PRECISION_CONFLICT")
    if row.implemented_at is not None:
        _utc(row.implemented_at)
        try:
            implementation_day = row.implemented_at.astimezone(_SHANGHAI).date()
        except (ValueError, OverflowError):
            _reject("INVALID_IMPLEMENTATION_CLOCK")
    if implementation_day is not None and implementation_day < effective_day:
        _reject("IMPLEMENTATION_PRECEDES_EFFECTIVE_DATE")
    if row.implemented_at is not None and row.available_at < row.implemented_at:
        _reject("PUBLIC_EVIDENCE_PRECEDES_IMPLEMENTATION")
    if row.implemented_on is not None:
        try:
            public_day = row.available_at.astimezone(_SHANGHAI).date()
        except (ValueError, OverflowError):
            _reject("INVALID_PUBLIC_EVIDENCE_CLOCK")
        if public_day < row.implemented_on:
            _reject("PUBLIC_EVIDENCE_PRECEDES_IMPLEMENTATION")


def _implementation_reason(row, price_date, price_cutoff):
    if row.implemented_on is not None:
        if row.implemented_on > price_date:
            return "implementation_after_cutoff"
        if row.implemented_on == price_date:
            return "implementation_time_unverified_at_cutoff"
    elif row.implemented_at is None:
        return "not_implemented"
    elif row.implemented_at > price_cutoff:
        return "implementation_after_cutoff"
    return None


def calculate_cash_yield(
    *,
    instrument_id: str,
    scope: Literal["real", "fixture"],
    currency: str,
    price: Decimal,
    price_date: date,
    price_cutoff: datetime,
    price_basis: str,
    distributions: tuple[CashDistribution, ...] | list[CashDistribution],
    conversions: tuple[ShareConversion, ...] | list[ShareConversion],
) -> CashYieldMath:
    """Compute exact cash/price, not complete TTM availability, payment or cash arrival.

    The caller must independently admit identity, source rights, revisions and complete
    economic/conversion coverage before any production TTM label. The source adapter
    must reconcile announcement revisions and cash units to the ex_date's units first;
    pre-ex conversions are not applied again here. Cash is positive gross cash per
    ex-date unit; conversion ratios are new/old units. An empty selection produces only
    mathematical zero. Dates delimit (price_date - 12 months, price_date].
    implemented_at is the source-confirmed actual implementation of this ex/unit event,
    not the implementation announcement, payment or a timestamp inferred from elapsed
    dates. implemented_on instead preserves a source-confirmed implementation day's
    date-only precision, not an announcement day; never synthesize a UTC time for it.
    At most one form is allowed; either day cannot precede the event's effective day.
    Exact times must be <=price_cutoff; date-only must be earlier than Beijing price_date.
    available_at is the conservative UTC upper bound for public knowledge of all input
    evidence, including implementation, not necessarily an exact announcement timestamp.
    It cannot precede exact implementation, or its Beijing day for date-only evidence.
    Exclusion priority is outside-window, implementation reason, then public knowledge;
    already-implemented but not-yet-public evidence remains not_known_at_cutoff.
    UTC zero-offset cutoffs must fall on price_date in Beijing. Every row is validated,
    including excluded/future rows; unknown conversions affecting a cash unit reject.
    No provider, database, fallback, rounding or Decimal-context arithmetic occurs here.
    """
    _identity(instrument_id, scope)
    if currency != "CNY" or price_basis != "unadjusted":
        _reject("UNSUPPORTED_PRICE_UNIT")
    _day(price_date)
    _utc(price_cutoff)
    try:
        matches_day = price_cutoff.astimezone(_SHANGHAI).date() == price_date
        start = date(
            price_date.year - 1,
            price_date.month,
            min(price_date.day, monthrange(price_date.year - 1, price_date.month)[1]),
        )
    except (ValueError, OverflowError):
        _reject("INVALID_PRICE_CLOCK")
    if not matches_day:
        _reject("INVALID_PRICE_CLOCK")
    raw_price = _decimal(price)
    events = _rows(distributions, CashDistribution, MAX_DISTRIBUTIONS)
    splits = _rows(conversions, ShareConversion, MAX_CONVERSIONS)
    cash_values, ratios = {}, {}
    seen: set[str] = set()
    for event in events:
        _common(event, instrument_id, scope, event.event_id, seen, event.ex_date)
        if event.currency != currency or event.unit != "per_ex_date_unit":
            _reject("UNSUPPORTED_CASH_UNIT")
        if event.kind not in ("ordinary", "special"):
            _reject("INVALID_CASH_KIND")
        cash_values[event.event_id] = _decimal(event.cash_per_unit)
    seen = set()
    for split in splits:
        _common(split, instrument_id, scope, split.conversion_id, seen, split.effective_date)
        ratios[split.conversion_id] = _decimal(split.old_units) / _decimal(split.new_units)
    included, excluded = [], []
    total = Fraction(0)
    for event in events:
        reason = None
        if not start < event.ex_date <= price_date:
            reason = "outside_window"
        else:
            reason = _implementation_reason(event, price_date, price_cutoff)
            if reason is None and event.available_at > price_cutoff:
                reason = "not_known_at_cutoff"
        if reason:
            excluded.append(ExcludedCash(event.event_id, reason))
            continue
        cash, applied = cash_values[event.event_id], []
        for split in splits:
            if split.effective_date == event.ex_date:
                _reject("AMBIGUOUS_SAME_DAY_CONVERSION")
            if not event.ex_date < split.effective_date <= price_date:
                continue
            if split.available_at > price_cutoff or _implementation_reason(
                split, price_date, price_cutoff
            ):
                _reject("UNRESOLVED_CONVERSION")
            cash = _bounded(cash * ratios[split.conversion_id])
            applied.append(split.conversion_id)
        total = _bounded(total + cash)
        included.append(IncludedCash(event.event_id, event.kind, cash, tuple(applied)))
    return CashYieldMath(
        start, price_date, total, _bounded(total / raw_price), tuple(included), tuple(excluded)
    )
