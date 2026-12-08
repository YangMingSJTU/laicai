"""Independent personal-monitor contracts. No research or execution permission."""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from laicai.market.intraday_time import (
    COLLECTION_INTERVAL_SECONDS,
    SKEW_CLOCK_POLICY,
    SKEW_POLICY,
    SNAPSHOT_POLICY,
    clock_admitted,
    source_deadline,
)

INTERVAL_SECONDS = 60
MAX_AGE = timedelta(seconds=180)
MAX_BODY_BYTES = 128 * 1024
MAX_RULES = 100
ALERT_LIMIT = 50
INSTRUMENT = re.compile(r"[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}\Z", re.ASCII)
PRICE = re.compile(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,8})?\Z", re.ASCII)
UTC_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)\Z",
    re.ASCII,
)


class IntradayRejected(ValueError):
    def __init__(self, code="INTRADAY_UNAVAILABLE", status=503):
        self.code = code
        self.status = status
        super().__init__(code)


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def utc_now():
    return datetime.now(UTC)


def instant(value):
    if type(value) is str:
        if not UTC_TIME.fullmatch(value):
            raise ValueError("UTC timestamp required")
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError("UTC timestamp required")
    return value


def price(value):
    if type(value) is not str or not PRICE.fullmatch(value) or Decimal(value) <= 0:
        raise ValueError("Positive decimal string required")
    return value


def identity(value):
    if type(value) is not str or not INSTRUMENT.fullmatch(value):
        raise ValueError("Instrument identity required")
    return value


def request_identity(value):
    if type(value) is not str:
        raise ValueError("Canonical UUID required")
    try:
        if str(UUID(value)) != value:
            raise ValueError
    except (ValueError, AttributeError):
        raise ValueError("Canonical UUID required") from None
    return value


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    )


def digest(value):
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()


def source_url(value):
    """Only an explicitly configured local relay, with no ambient network authority."""
    if type(value) is not str or len(value) > 2048 or any(c in value for c in "\r\n\0\\"):
        raise ValueError("Invalid monitor relay")
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid monitor relay") from None
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "::1"}
        or type(port) is not int
        or not 1 <= port <= 65535
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith("/")
        or parsed.path.startswith("//")
        or parsed.netloc != (f"[::1]:{port}" if parsed.hostname == "::1" else f"127.0.0.1:{port}")
    ):
        raise ValueError("Invalid monitor relay")
    return value


def configured_source(settings):
    if not settings.intraday_monitor_enabled or settings.intraday_source_url is None:
        return None
    raw = settings.intraday_source_url
    return source_url(raw.get_secret_value() if hasattr(raw, "get_secret_value") else raw)


class SourceQuote(Closed):
    instrument_id: StrictStr
    name: Annotated[StrictStr, Field(min_length=1, max_length=80)]
    price: StrictStr
    previous_close: StrictStr | None
    quote_at: AwareDatetime
    market_status: Literal["trading", "closed"]

    _instrument = field_validator("instrument_id")(identity)
    _price = field_validator("price")(price)
    _time = field_validator("quote_at", mode="before")(instant)

    @field_validator("previous_close")
    @classmethod
    def previous(cls, value):
        return None if value is None else price(value)

    @field_validator("name")
    @classmethod
    def name_text(cls, value):
        if not value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("Invalid name")
        return value


class SourceBatch(Closed):
    contract: Literal["intraday-quotes/v1", "intraday-quotes/v2"]
    clock_policy: Literal["source-clock-skew-60s/v1"] | None = None
    source_id: Annotated[StrictStr, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]
    quotes: Annotated[tuple[SourceQuote, ...], Field(min_length=1, max_length=32)]

    @model_validator(mode="before")
    @classmethod
    def policy_version(cls, value):
        if isinstance(value, dict):
            if value.get("contract") == "intraday-quotes/v1" and "clock_policy" in value:
                raise ValueError("Original source contract has no clock policy")
            if (
                value.get("contract") == "intraday-quotes/v2"
                and value.get("clock_policy") != SKEW_CLOCK_POLICY
            ):
                raise ValueError("Explicit source clock policy required")
        return value

    @model_validator(mode="after")
    def unique(self):
        if len({q.instrument_id for q in self.quotes}) != len(self.quotes):
            raise ValueError("Repeated instrument")
        return self


class CreateRule(Closed):
    request_id: StrictStr
    instrument_id: StrictStr
    side: Literal["buy", "sell"]
    direction: Literal["cross_above", "cross_below"]
    threshold: StrictStr

    _request = field_validator("request_id")(request_identity)
    _instrument = field_validator("instrument_id")(identity)
    _threshold = field_validator("threshold")(price)


class SetRuleEnabled(Closed):
    request_id: StrictStr
    expected_version: Annotated[StrictInt, Field(ge=1, le=9007199254740990)]
    enabled: StrictBool

    _request = field_validator("request_id")(request_identity)


class RuleView(Closed):
    id: StrictStr
    version: Annotated[StrictInt, Field(ge=1, le=2147483647)]
    instrument_id: StrictStr
    side: Literal["buy", "sell"]
    direction: Literal["cross_above", "cross_below"]
    threshold: StrictStr
    enabled: StrictBool
    created_at: AwareDatetime
    updated_at: AwareDatetime

    _id = field_validator("id")(request_identity)
    _instrument = field_validator("instrument_id")(identity)
    _threshold = field_validator("threshold")(price)
    _times = field_validator("created_at", "updated_at", mode="before")(instant)

    @model_validator(mode="after")
    def ordered(self):
        if self.created_at > self.updated_at:
            raise ValueError("Rule clocks invalid")
        return self


class CommandView(Closed):
    contract: Literal["intraday-command/v1"]
    request_id: StrictStr
    status: Literal["confirmed"]
    rule: RuleView

    _request = field_validator("request_id")(request_identity)


Hash = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]


class SavedEvent(Closed):
    id: Hash
    rule_id: StrictStr
    instrument_id: StrictStr
    name: Annotated[StrictStr, Field(min_length=1, max_length=80)]
    side: Literal["buy", "sell"]
    direction: Literal["cross_above", "cross_below"]
    threshold: StrictStr
    price: StrictStr
    triggered_at: AwareDatetime
    quote_at: AwareDatetime
    valid_until: AwareDatetime
    source_id: Annotated[StrictStr, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]
    quote_id: Hash
    previous_quote_id: Hash
    rule_version: Annotated[StrictInt, Field(ge=1, le=2147483647)]
    rule_snapshot: RuleView
    # Absent on original immutable v1 events. Never infer a new policy for them.
    time_policy: Literal["five-minute-snapshot/v1", "five-minute-snapshot-skew60/v1"] | None = None

    _rule = field_validator("rule_id")(request_identity)
    _instrument = field_validator("instrument_id")(identity)
    _prices = field_validator("price", "threshold")(price)
    _times = field_validator("triggered_at", "quote_at", "valid_until", mode="before")(instant)

    @model_validator(mode="before")
    @classmethod
    def explicit_policy(cls, value):
        if isinstance(value, dict) and "time_policy" in value and value["time_policy"] is None:
            raise ValueError("An explicit time policy cannot be null")
        return value


class RuntimeEnvelope(Closed):
    contract: Literal["intraday-runtime/v2", "intraday-runtime/v3"] = "intraday-runtime/v2"
    time_policy: Literal["five-minute-snapshot/v1", "five-minute-snapshot-skew60/v1"] = (
        SNAPSHOT_POLICY
    )
    quote_ids: Annotated[tuple[Hash, ...], Field(max_length=32)]
    last_success_at: AwareDatetime | None
    next_expected_check_at: AwareDatetime

    @field_validator("last_success_at", "next_expected_check_at", mode="before")
    @classmethod
    def times(cls, value):
        return None if value is None else instant(value)

    @model_validator(mode="after")
    def ordered(self):
        if (self.contract == "intraday-runtime/v3") != (self.time_policy == SKEW_POLICY):
            raise ValueError("Runtime policy version mismatch")
        if len(set(self.quote_ids)) != len(self.quote_ids) or (
            self.last_success_at is not None
            and self.next_expected_check_at
            < self.last_success_at + timedelta(seconds=COLLECTION_INTERVAL_SECONDS)
        ):
            raise ValueError("Runtime chronology invalid")
        return self


def is_fresh(quote_at, received_at, now, clock_policy=None):
    return clock_admitted(
        quote_at, received_at, clock_policy
    ) and received_at <= now < source_deadline(quote_at, received_at, clock_policy)


def crossed(previous, current, threshold, direction):
    before, after, limit = Decimal(previous), Decimal(current), Decimal(threshold)
    return before < limit <= after if direction == "cross_above" else before > limit >= after
