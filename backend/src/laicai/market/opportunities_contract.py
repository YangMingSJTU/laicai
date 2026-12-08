"""Closed, independent stock-screen contracts; a score is never a win probability."""

import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from laicai.market.intraday_contract import instant, price

STRATEGY = "trend-pullback/v1"
MAX_INPUT_BYTES = 8 * 1024 * 1024
HASH = r"^[0-9a-f]{64}$"
Hash = Annotated[StrictStr, Field(pattern=HASH)]
Text = Annotated[StrictStr, Field(min_length=1, max_length=120)]
ID = Annotated[StrictStr, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")]
REASONS = frozenset(
    {
        "TREND_ABOVE_MA60",
        "MA20_ABOVE_MA60",
        "POSITIVE_20_SESSION_RETURN",
        "LIQUIDITY_SCREEN_PASSED",
        "RISK_SCREEN_PASSED",
        "UNCONFIGURED",
        "NO_ANALYSIS",
        "SOURCE_USE_UNVERIFIED",
        "SOURCE_USE_DENIED",
        "PUBLIC_USE_NOT_APPROVED",
        "TEST_DATA_NOT_PUBLIC",
        "NO_QUALIFIED_CANDIDATES",
        "INSUFFICIENT_DATA",
        "ANALYSIS_EXPIRED",
        "QUOTE_NOT_CONFIGURED",
        "QUOTE_UNAVAILABLE",
        "QUOTE_EXPIRED",
        "QUOTE_NOT_TRADING",
        "ENTRY_BAND_NOT_REACHED",
        "ENTRY_BAND_REACHED",
        "INVALIDATION_PRICE_REACHED",
        "PREVIOUS_INVALIDATION",
        "STORE_UNAVAILABLE",
        "RISK_STATUS_UNKNOWN",
        "RISK_WARNING",
        "SUSPENDED",
        "NOT_LISTED",
        "PRICE_DISCONTINUITY",
        "TREND_NOT_QUALIFIED",
        "LIQUIDITY_TOO_LOW",
        "RISK_TOO_HIGH",
    }
)
RISK_FLAGS = frozenset(
    {"UNADJUSTED_PRICES", "RULE_BASED_NOT_PROBABILITY", "SAMPLED_QUOTES_NOT_TICKS"}
)


class Rejected(ValueError):
    def __init__(self, code="STORE_UNAVAILABLE"):
        self.code = code if code in REASONS else "STORE_UNAVAILABLE"
        super().__init__(self.code)


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)


def now_utc():
    return datetime.now(UTC)


def canonical(value):
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value):
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()


def decode(raw):
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_INPUT_BYTES:
        raise ValueError("Bounded original bytes required")

    def pairs(values):
        out = {}
        for key, value in values:
            if key in out:
                raise ValueError("Duplicate JSON key")
            out[key] = value
        return out

    return json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid number")),
    )


def day(value):
    if type(value) is date:
        return value
    if type(value) is not str or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        raise ValueError("Calendar date required")
    return date.fromisoformat(value)


def number(value):
    if (
        type(value) is not str
        or len(value) > 40
        or re.fullmatch(r"-?(?:0|[1-9]\d{0,23})(?:\.\d{1,8})?", value) is None
    ):
        raise ValueError("Exact decimal string required")
    if not Decimal(value).is_finite():
        raise ValueError("Finite decimal required")
    return value


class Document(Closed):
    name: Annotated[StrictStr, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")]
    source_uri: Annotated[StrictStr, Field(min_length=8, max_length=2048)]
    sha256: Hash
    bytes: Annotated[StrictInt, Field(ge=1, le=4 * 1024 * 1024)]

    @field_validator("source_uri")
    @classmethod
    def uri(cls, value):
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or any(ord(c) < 33 or ord(c) == 127 for c in value)
        ):
            raise ValueError("Explicit original HTTPS document URI required")
        return value


class UseReview(Closed):
    contract: Literal["opportunities-use-review/v1"]
    source_id: ID
    decision: Literal["unverified", "approved", "denied"]
    local_analysis: StrictBool
    public_display: StrictBool
    reviewed_at: datetime
    reviewer: Text
    scope: Literal["stock_daily_screening"]
    note: Annotated[StrictStr, Field(min_length=10, max_length=2000)]
    documents: Annotated[tuple[Document, ...], Field(min_length=1, max_length=8)]
    _time = field_validator("reviewed_at", mode="before")(instant)

    @model_validator(mode="after")
    def coherent(self):
        if self.public_display and not self.local_analysis:
            raise ValueError("Public use cannot imply missing local-analysis permission")
        if self.decision != "approved" and (self.local_analysis or self.public_display):
            raise ValueError("Unverified/denied review grants no capability")
        if len({x.name for x in self.documents}) != len(self.documents):
            raise ValueError("Repeated document")
        return self


class Session(Closed):
    trading_date: date
    close_at: datetime
    _day = field_validator("trading_date", mode="before")(day)
    _time = field_validator("close_at", mode="before")(instant)


class DailyBar(Closed):
    trading_date: date
    close: StrictStr
    amount: StrictStr
    completed_at: datetime
    received_at: datetime
    is_complete: StrictBool
    _day = field_validator("trading_date", mode="before")(day)
    _close = field_validator("close")(price)
    _amount = field_validator("amount")(number)
    _times = field_validator("completed_at", "received_at", mode="before")(instant)

    @model_validator(mode="after")
    def ordered(self):
        if Decimal(self.amount) < 0 or self.completed_at > self.received_at:
            raise ValueError("Bar clock/amount invalid")
        return self


class Security(Closed):
    instrument_id: ID
    name: Text
    venue: Literal["SH", "SZ"]
    code: Annotated[StrictStr, Field(pattern=r"^[0-9]{6}$")]
    asset_type: Literal["stock"]
    listed_at: date
    listed: StrictBool | None
    risk_warning: StrictBool | None
    suspended: StrictBool | None
    status_as_of: date
    status_received_at: datetime
    bars: Annotated[tuple[DailyBar, ...], Field(max_length=500)]
    _days = field_validator("listed_at", "status_as_of", mode="before")(day)
    _time = field_validator("status_received_at", mode="before")(instant)

    @field_validator("name")
    @classmethod
    def text(cls, value):
        if not value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("Name invalid")
        return value


class InputSnapshot(Closed):
    contract: Literal["opportunities-input/v1"]
    data_mode: Literal["real", "test"]
    source_id: ID
    review_id: Hash
    universe_id: ID
    universe_version: ID
    as_of: date
    cutoff: datetime
    price_basis: Literal["unadjusted"]
    calendar_verified: StrictBool
    calendar_source_ref: Text
    sessions: Annotated[tuple[Session, ...], Field(min_length=62, max_length=600)]
    securities: Annotated[tuple[Security, ...], Field(min_length=1, max_length=100)]
    _day = field_validator("as_of", mode="before")(day)
    _time = field_validator("cutoff", mode="before")(instant)

    @model_validator(mode="after")
    def identities(self):
        ids = [x.instrument_id for x in self.securities]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate security")
        for security in self.securities:
            expected = (
                "STOCK:" if self.data_mode == "real" else "TEST:"
            ) + f"{security.venue}.{security.code}"
            if security.instrument_id != expected:
                raise ValueError("Canonical instrument identity required")
        dates = [x.trading_date for x in self.sessions]
        clocks = [x.close_at for x in self.sessions]
        if dates != sorted(set(dates)) or clocks != sorted(set(clocks)):
            raise ValueError("Calendar must be ordered and unique")
        return self


class Coverage(Closed):
    universe_count: Annotated[StrictInt, Field(ge=1, le=100)]
    evaluated_count: Annotated[StrictInt, Field(ge=0, le=100)]
    eligible_count: Annotated[StrictInt, Field(ge=0, le=100)]
    insufficient_count: Annotated[StrictInt, Field(ge=0, le=100)]
    excluded_count: Annotated[StrictInt, Field(ge=0, le=100)]

    @model_validator(mode="after")
    def partition(self):
        if (
            self.evaluated_count + self.insufficient_count != self.universe_count
            or self.eligible_count + self.excluded_count != self.evaluated_count
        ):
            raise ValueError("Coverage partition invalid")
        return self


class Analysis(Closed):
    id: Hash
    as_of: date
    created_at: datetime
    valid_until: datetime
    universe_id: ID
    universe_version: ID
    strategy_id: Literal["trend-pullback/v1"]
    input_hash: Hash
    public_eligible: StrictBool
    coverage: Coverage
    _day = field_validator("as_of", mode="before")(day)
    _times = field_validator("created_at", "valid_until", mode="before")(instant)

    @model_validator(mode="after")
    def clocks(self):
        if self.created_at >= self.valid_until:
            raise ValueError("Analysis lifetime invalid")
        return self


class Metrics(Closed):
    ma20: StrictStr
    ma60: StrictStr
    return20: StrictStr
    return60: StrictStr
    volatility20: StrictStr
    max_drawdown60: StrictStr
    average_amount20: StrictStr
    _all = field_validator("*", mode="before")(number)

    @model_validator(mode="after")
    def bounded(self):
        if (
            Decimal(self.ma20) <= 0
            or Decimal(self.ma60) <= 0
            or Decimal(self.return20) <= -1
            or Decimal(self.return60) <= -1
            or Decimal(self.volatility20) < 0
            or not 0 <= Decimal(self.max_drawdown60) < 1
            or Decimal(self.average_amount20) < 0
        ):
            raise ValueError("Metric bounds invalid")
        return self


class Quote(Closed):
    price: StrictStr
    quote_at: datetime
    received_at: datetime
    fresh_until: datetime
    snapshot_expires_at: datetime
    source_id: Annotated[StrictStr, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]
    clock_policy: Literal["strict-source-clock/v1", "source-clock-skew-60s/v1"]
    _price = field_validator("price")(price)
    _times = field_validator(
        "quote_at", "received_at", "fresh_until", "snapshot_expires_at", mode="before"
    )(instant)

    @model_validator(mode="after")
    def clocks(self):
        skew = timedelta(seconds=60 if self.clock_policy == "source-clock-skew-60s/v1" else 0)
        anchor = min(self.quote_at, self.received_at) if skew else self.quote_at
        if (
            self.quote_at > self.received_at + skew
            or self.fresh_until != anchor + timedelta(seconds=180)
            or not self.received_at
            < self.snapshot_expires_at
            <= self.received_at + timedelta(seconds=330)
        ):
            raise ValueError("Quote policy/deadline invalid")
        return self


class Candidate(Closed):
    id: Hash
    instrument_id: ID
    name: Text
    rank: Annotated[StrictInt, Field(ge=1, le=5)]
    reference_close: StrictStr
    entry_low: StrictStr
    entry_high: StrictStr
    invalidation_below: StrictStr
    metrics: Metrics
    reasons: Annotated[tuple[StrictStr, ...], Field(max_length=10)]
    risk_flags: Annotated[tuple[StrictStr, ...], Field(max_length=10)]
    state: Literal["watch", "entry_condition_met", "invalidated", "waiting_quote", "expired"]
    state_reason: StrictStr | None
    quote: Quote | None
    state_valid_until: datetime | None
    _prices = field_validator("reference_close", "entry_low", "entry_high", "invalidation_below")(
        price
    )
    _name = field_validator("name")(Security.text.__func__)

    @field_validator("state_valid_until", mode="before")
    @classmethod
    def optional_time(cls, value):
        return None if value is None else instant(value)

    @model_validator(mode="after")
    def closed_reason(self):
        if (
            any(x not in REASONS for x in self.reasons)
            or any(x not in RISK_FLAGS for x in self.risk_flags)
            or self.state_reason is not None
            and self.state_reason not in REASONS
        ):
            raise ValueError("Unknown reason")
        if (
            not Decimal(self.invalidation_below)
            < Decimal(self.entry_low)
            <= Decimal(self.entry_high)
        ):
            raise ValueError("Entry and invalidation bounds invalid")
        if self.state in {"watch", "entry_condition_met"} and (
            self.quote is None or self.state_valid_until is None
        ):
            raise ValueError("Current state needs its quote deadline")
        if self.state not in {"watch", "entry_condition_met"} and (
            self.quote is not None or self.state_valid_until is not None
        ):
            raise ValueError("Inactive state must withdraw current quote")
        reasons = {
            "watch": {"ENTRY_BAND_NOT_REACHED"},
            "entry_condition_met": {"ENTRY_BAND_REACHED"},
            "invalidated": {"INVALIDATION_PRICE_REACHED", "PREVIOUS_INVALIDATION"},
            "waiting_quote": {
                "QUOTE_NOT_CONFIGURED",
                "QUOTE_UNAVAILABLE",
                "QUOTE_EXPIRED",
                "QUOTE_NOT_TRADING",
            },
            "expired": {"ANALYSIS_EXPIRED"},
        }
        if self.state_reason not in reasons[self.state]:
            raise ValueError("State reason differs")
        if self.quote is not None:
            value = Decimal(self.quote.price)
            inside = Decimal(self.entry_low) <= value <= Decimal(self.entry_high)
            if value < Decimal(self.invalidation_below) or inside != (
                self.state == "entry_condition_met"
            ):
                raise ValueError("Quote does not satisfy declared state")
        return self


class Snapshot(Closed):
    contract: Literal["opportunities/v1"]
    checked_at: datetime
    status: Literal["ready", "no_candidates", "not_ready", "expired", "restricted", "unavailable"]
    reason_code: StrictStr | None
    analysis: Analysis | None
    candidates: Annotated[tuple[Candidate, ...], Field(max_length=5)]
    _time = field_validator("checked_at", mode="before")(instant)

    @model_validator(mode="after")
    def coherent(self):
        if self.reason_code is not None and self.reason_code not in REASONS:
            raise ValueError("Unknown reason")
        if (
            self.analysis is None
            and self.candidates
            or self.status in {"not_ready", "restricted", "unavailable"}
            and self.candidates
        ):
            raise ValueError("Unavailable analysis has no candidates")
        if (
            len({x.id for x in self.candidates}) != len(self.candidates)
            or len({x.instrument_id for x in self.candidates}) != len(self.candidates)
        ) or [x.rank for x in self.candidates] != list(range(1, len(self.candidates) + 1)):
            raise ValueError("Candidate order invalid")
        if self.analysis is not None and self.analysis.created_at > self.checked_at:
            raise ValueError("Future analysis")
        if self.status in {"ready", "no_candidates", "expired"}:
            if self.analysis is None:
                raise ValueError("Analysis identity missing")
            if (
                (self.status == "expired") != (self.checked_at >= self.analysis.valid_until)
                or self.status == "ready"
                and not self.candidates
                or self.status == "no_candidates"
                and self.candidates
            ):
                raise ValueError("Snapshot status differs")
            if len(self.candidates) != min(5, self.analysis.coverage.eligible_count):
                raise ValueError("Candidate coverage differs")
        for item in self.candidates:
            if item.state_valid_until is not None and (
                self.analysis is None or item.state_valid_until > self.analysis.valid_until
            ):
                raise ValueError("State outlives recommendation")
            if item.quote is not None and item.state_valid_until != min(
                self.analysis.valid_until, item.quote.fresh_until, item.quote.snapshot_expires_at
            ):
                raise ValueError("State deadline differs from original facts")
            if self.status == "expired" and item.state not in {"expired", "invalidated"}:
                raise ValueError("Expired analysis retains current state")
            if (
                item.state in {"watch", "entry_condition_met"}
                and not item.quote.received_at <= self.checked_at < item.state_valid_until
            ):
                raise ValueError("Stale current state")
        return self


class HistoryItem(Analysis):
    candidate_count: Annotated[StrictInt, Field(ge=0, le=5)]


class History(Closed):
    contract: Literal["opportunities-history/v1"]
    checked_at: datetime
    items: Annotated[tuple[HistoryItem, ...], Field(max_length=20)]
    has_more: StrictBool
    _time = field_validator("checked_at", mode="before")(instant)

    @model_validator(mode="after")
    def coherent(self):
        if (
            len({x.id for x in self.items}) != len(self.items)
            or any(x.created_at > self.checked_at for x in self.items)
            or [x.created_at for x in self.items]
            != sorted((x.created_at for x in self.items), reverse=True)
        ):
            raise ValueError("History order or clocks invalid")
        return self


def parse_public_snapshot(value, *, now=None):
    parsed = Snapshot.model_validate(value)
    if parsed.analysis is not None and (
        not parsed.analysis.public_eligible
        or any(c.instrument_id.startswith("TEST:") for c in parsed.candidates)
    ):
        raise ValueError("Not approved for shared publication")
    if now is not None:
        at = instant(now)
        if parsed.checked_at > at or parsed.status == "ready" and parsed.analysis.valid_until <= at:
            raise ValueError("Snapshot expired")
        if any(
            c.state in {"watch", "entry_condition_met"} and c.state_valid_until <= at
            for c in parsed.candidates
        ):
            raise ValueError("Current state expired")
    return parsed


def parse_public_history(value, *, now=None):
    parsed = History.model_validate(value)
    if any(not item.public_eligible for item in parsed.items):
        raise ValueError("Not approved for shared publication")
    if now is not None and parsed.checked_at > instant(now):
        raise ValueError("Future history snapshot")
    return parsed
