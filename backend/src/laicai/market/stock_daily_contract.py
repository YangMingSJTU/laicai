"""Bounded, display-only 600519 daily facts and independent collection receipts.

Hashes bind normalized content, not source authenticity or an economic-use permit.
Admission never registers research evidence, observations, orders or account cash.
"""

import hashlib
import json
import re
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    model_validator,
)

from laicai.market.baostock_review import CALENDAR_EVIDENCE_HASH, CALENDAR_ID
from laicai.market.calendars import calendar_from_rows
from laicai.market.stock_daily_review import (
    NORMALIZATION_VERSION,
    REVIEW_HASH,
    REVIEWED_AT,
    SOURCE_ID,
    SOURCE_REFS,
    START_DATE,
)
from laicai.research.pipeline import PipelineRejected

CONTRACT = "stock-daily-collection/v1"
FACT_CONTRACT = "stock-daily-display/v1"
INSTRUMENT_ID = "XSHG:600519"
SOURCE_CODE = "sh.600519"
MAX_ROWS = 500
MAX_COLLECTION_SECONDS = 60
MAX_ADMISSION_SECONDS = 300
ZONE = ZoneInfo("Asia/Shanghai")
ERROR_CODES = frozenset(
    {
        "STOCK_DAILY_PAYLOAD_INVALID",
        "STOCK_DAILY_TIME_INVALID",
        "STOCK_DAILY_RANGE_INVALID",
        "STOCK_DAILY_IDENTITY_INVALID",
        "STOCK_DAILY_CALENDAR_INVALID",
        "STOCK_DAILY_ROWS_INVALID",
        "STOCK_DAILY_NUMBER_INVALID",
        "STOCK_DAILY_FACT_INVALID",
    }
)


class StockDailyRejected(ValueError):
    """Closed failure: upstream rows and parser diagnostics never escape."""

    def __init__(self, code="STOCK_DAILY_PAYLOAD_INVALID"):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "STOCK_DAILY_PAYLOAD_INVALID"
        )
        super().__init__(self.code)


def _utc(value):
    if type(value) is str:
        if (
            re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value)
            is None
        ):
            raise StockDailyRejected("STOCK_DAILY_TIME_INVALID")
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise StockDailyRejected("STOCK_DAILY_TIME_INVALID")
    return value.astimezone(UTC)


def _day(value):
    if type(value) is date:
        return value
    if type(value) is not str or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        raise StockDailyRejected("STOCK_DAILY_RANGE_INVALID")
    return date.fromisoformat(value)


def _number(value):
    if (
        type(value) is not str
        or re.fullmatch(r"(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,10})?", value) is None
    ):
        raise StockDailyRejected("STOCK_DAILY_NUMBER_INVALID")
    return Decimal(value)


def _integer(value):
    if type(value) is not str or re.fullmatch(r"(?:0|[1-9][0-9]{0,17})", value) is None:
        raise StockDailyRejected("STOCK_DAILY_NUMBER_INVALID")
    return value


def _raw_number(value):
    _number(value)
    return value


def _plain(value):
    text = format(Decimal(value), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _canonical_number(value):
    _number(value)
    if value != _plain(value):
        raise StockDailyRejected("STOCK_DAILY_FACT_INVALID")
    return value


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _hash(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


Instant = Annotated[AwareDatetime, BeforeValidator(_utc)]
Day = Annotated[date, BeforeValidator(_day)]
Hash = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
RawNumber = Annotated[StrictStr, BeforeValidator(_raw_number)]
RawInteger = Annotated[StrictStr, BeforeValidator(_integer)]
PlainNumber = Annotated[StrictStr, BeforeValidator(_canonical_number)]


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StockDailyBasic(FrozenModel):
    code: Literal["sh.600519"]
    code_name: Literal["贵州茅台"]
    ipoDate: StrictStr
    outDate: Literal[""]
    type: Literal["1"]
    status: Literal["1"]

    @model_validator(mode="after")
    def valid_ipo(self):
        if not date(1900, 1, 1) <= _day(self.ipoDate) <= _day(START_DATE):
            raise StockDailyRejected("STOCK_DAILY_IDENTITY_INVALID")
        return self


class StockDailyCalendarRow(FrozenModel):
    calendar_date: StrictStr
    is_trading_day: Literal["0", "1"]


class StockDailyRequest(FrozenModel):
    start_date: Day
    end_date: Day


class StockDailyMetadata(FrozenModel):
    basic: Annotated[tuple[StockDailyBasic, ...], Field(min_length=1, max_length=1)]
    calendar: Annotated[tuple[StockDailyCalendarRow, ...], Field(min_length=365, max_length=365)]


def _row_numbers(row, *, suspended):
    prices = {
        key: _number(getattr(row, key)) for key in ("open", "high", "low", "close", "preclose")
    }
    volume, amount = _number(row.volume), _number(row.amount)
    if any(value <= 0 for value in prices.values()) or not (
        prices["low"]
        <= min(prices["open"], prices["close"])
        <= max(prices["open"], prices["close"])
        <= prices["high"]
    ):
        raise StockDailyRejected("STOCK_DAILY_ROWS_INVALID")
    if suspended and (len(set(prices.values())) != 1 or volume != 0 or amount != 0):
        raise StockDailyRejected("STOCK_DAILY_ROWS_INVALID")


class StockDailyRawRow(FrozenModel):
    date: StrictStr
    code: Literal["sh.600519"]
    open: RawNumber
    high: RawNumber
    low: RawNumber
    close: RawNumber
    preclose: RawNumber
    volume: RawInteger
    amount: RawNumber
    adjustflag: Literal["3"]
    tradestatus: Literal["0", "1"]

    @model_validator(mode="after")
    def valid_values(self):
        _day(self.date)
        _row_numbers(self, suspended=self.tradestatus == "0")
        return self


def request_end(started_at):
    """The reviewed civil-date request end, never an inferred trading day."""
    local = _utc(started_at).astimezone(ZONE)
    if local.year != 2026:
        raise StockDailyRejected("STOCK_DAILY_RANGE_INVALID")
    end = local.date() if local.time() >= time(17, 30) else local.date() - timedelta(days=1)
    if not _day(START_DATE) <= end <= date(2026, 12, 31):
        raise StockDailyRejected("STOCK_DAILY_RANGE_INVALID")
    return end


def _calendar(batch):
    return calendar_from_rows(
        [row.model_dump(mode="json") for row in batch.metadata.calendar],
        now=batch.completed_at,
        year=2026,
        evidence_hash=CALENDAR_EVIDENCE_HASH,
        evidence_refs=tuple(SOURCE_REFS),
    )


class StockDailyCollection(FrozenModel):
    contract: Literal["stock-daily-collection/v1"]
    instrument_id: Literal["XSHG:600519"]
    source_id: StrictStr
    review_hash: Hash
    started_at: Instant
    completed_at: Instant
    request: StockDailyRequest
    metadata: StockDailyMetadata
    rows: Annotated[tuple[StockDailyRawRow, ...], Field(min_length=1, max_length=MAX_ROWS)]

    @model_validator(mode="after")
    def valid_collection(self):
        if (self.source_id, self.review_hash) != (SOURCE_ID, REVIEW_HASH):
            raise StockDailyRejected("STOCK_DAILY_IDENTITY_INVALID")
        if (
            not _utc(REVIEWED_AT)
            <= self.started_at
            <= self.completed_at
            <= self.started_at + timedelta(seconds=MAX_COLLECTION_SECONDS)
        ):
            raise StockDailyRejected("STOCK_DAILY_TIME_INVALID")
        if self.completed_at.astimezone(ZONE).year != 2026 or (
            self.request.start_date != _day(START_DATE)
            or self.request.end_date != request_end(self.started_at)
        ):
            raise StockDailyRejected("STOCK_DAILY_RANGE_INVALID")
        calendar = _calendar(self)
        expected = [
            item.trading_date.isoformat()
            for item in calendar.sessions
            if self.request.start_date <= item.trading_date <= self.request.end_date
        ]
        if [row.date for row in self.rows] != expected:
            raise StockDailyRejected("STOCK_DAILY_ROWS_INVALID")
        return self


def _check_models(value):
    if isinstance(value, BaseModel):
        if set(value.__dict__) != set(type(value).model_fields) or value.__pydantic_extra__:
            raise StockDailyRejected()
        for field in value.__dict__.values():
            _check_models(field)
    elif isinstance(value, (tuple, list)):
        for field in value:
            _check_models(field)
    elif isinstance(value, dict):
        for field in value.values():
            _check_models(field)


def _validated(value):
    if isinstance(value, StockDailyCollection):
        _check_models(value)
        value = value.model_dump(mode="python", warnings=False)
    return StockDailyCollection.model_validate(value)


_FAILURES = (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError)


def admit(value, *, now):
    """Rebuild nested models and validate the original five-minute registration window."""
    try:
        now = _utc(now)
        batch = _validated(value)
        if (
            not batch.completed_at
            <= now
            <= batch.completed_at + timedelta(seconds=MAX_ADMISSION_SECONDS)
        ):
            raise StockDailyRejected("STOCK_DAILY_TIME_INVALID")
        return batch
    except StockDailyRejected:
        raise
    except PipelineRejected:
        raise StockDailyRejected("STOCK_DAILY_CALENDAR_INVALID") from None
    except _FAILURES:
        raise StockDailyRejected() from None


class StockDailyFactRow(FrozenModel):
    date: Day
    open: PlainNumber
    high: PlainNumber
    low: PlainNumber
    close: PlainNumber
    preclose: PlainNumber
    volume: RawInteger
    amount: PlainNumber
    trade_status: Literal["trading", "suspended"]
    raw_hash: Hash

    @model_validator(mode="after")
    def valid_values(self):
        _row_numbers(self, suspended=self.trade_status == "suspended")
        return self


class StockDailyFactRange(FrozenModel):
    requested_start: Day
    requested_end: Day
    first_date: Day
    last_date: Day
    count: Annotated[StrictInt, Field(ge=1, le=MAX_ROWS)]


class StockDailyFactCalendar(FrozenModel):
    calendar_id: Literal["baostock-xshg-2026"]
    evidence_hash: Hash
    raw_hash: Hash
    covered_start: Literal["2026-01-01"]
    covered_end: Literal["2026-12-31"]


class StockDailyFact(FrozenModel):
    contract: Literal["stock-daily-display/v1"]
    instrument_id: Literal["XSHG:600519"]
    source_id: StrictStr
    source_review_hash: Hash
    normalization_version: StrictStr
    price_basis: Literal["unadjusted"]
    currency: Literal["CNY"]
    volume_unit: Literal["share"]
    identity: StockDailyBasic
    range: StockDailyFactRange
    calendar: StockDailyFactCalendar
    rows: Annotated[tuple[StockDailyFactRow, ...], Field(min_length=1, max_length=MAX_ROWS)]
    source_refs: tuple[StrictStr, ...]

    @model_validator(mode="after")
    def valid_fact(self):
        dates = [row.date for row in self.rows]
        if (
            (self.source_id, self.source_review_hash, self.normalization_version)
            != (SOURCE_ID, REVIEW_HASH, NORMALIZATION_VERSION)
            or self.calendar.evidence_hash != CALENDAR_EVIDENCE_HASH
            or self.source_refs != tuple(SOURCE_REFS)
            or self.range.count != len(self.rows)
            or dates != sorted(set(dates))
            or self.range.first_date != dates[0]
            or self.range.last_date != dates[-1]
            or self.range.requested_start != _day(START_DATE)
            or not self.range.requested_start
            <= dates[0]
            <= dates[-1]
            <= self.range.requested_end
            <= date(2026, 12, 31)
        ):
            raise StockDailyRejected("STOCK_DAILY_FACT_INVALID")
        return self


def fact_payload(batch):
    """Content-only projection; original receipt clocks remain outside the fact."""
    try:
        batch = _validated(batch)
        calendar = _calendar(batch)
        raw = batch.model_dump(mode="json")
        fact = {
            "contract": FACT_CONTRACT,
            "instrument_id": INSTRUMENT_ID,
            "source_id": SOURCE_ID,
            "source_review_hash": REVIEW_HASH,
            "normalization_version": NORMALIZATION_VERSION,
            "price_basis": "unadjusted",
            "currency": "CNY",
            "volume_unit": "share",
            "identity": raw["metadata"]["basic"][0],
            "range": {
                "requested_start": batch.request.start_date.isoformat(),
                "requested_end": batch.request.end_date.isoformat(),
                "first_date": batch.rows[0].date,
                "last_date": batch.rows[-1].date,
                "count": len(batch.rows),
            },
            "calendar": {
                "calendar_id": CALENDAR_ID,
                "evidence_hash": CALENDAR_EVIDENCE_HASH,
                "raw_hash": _hash(raw["metadata"]["calendar"]),
                "covered_start": calendar.covered_start.isoformat(),
                "covered_end": calendar.covered_end.isoformat(),
            },
            "rows": [
                {
                    "date": row["date"],
                    **{
                        key: _plain(row[key])
                        for key in ("open", "high", "low", "close", "preclose", "volume", "amount")
                    },
                    "trade_status": "trading" if row["tradestatus"] == "1" else "suspended",
                    "raw_hash": _hash(row),
                }
                for row in raw["rows"]
            ],
            "source_refs": list(SOURCE_REFS),
        }
        return StockDailyFact.model_validate(fact).model_dump(mode="json")
    except StockDailyRejected:
        raise
    except PipelineRejected:
        raise StockDailyRejected("STOCK_DAILY_CALENDAR_INVALID") from None
    except _FAILURES:
        raise StockDailyRejected() from None


def fact_digest(fact):
    """Hash exact typed fact structure, never bless arbitrary JSON as source evidence."""
    try:
        if isinstance(fact, StockDailyFact):
            _check_models(fact)
            fact = fact.model_dump(mode="python", warnings=False)
        fact = StockDailyFact.model_validate(fact).model_dump(mode="json")
        return _hash({"contract": "stock-daily-fact-digest/v1", "fact": fact})
    except StockDailyRejected:
        raise
    except _FAILURES:
        raise StockDailyRejected("STOCK_DAILY_FACT_INVALID") from None


def receipt_digest(batch):
    """A collection retry key, domain-separated from its reusable content fact."""
    try:
        raw = _validated(batch).model_dump(mode="json")
        return _hash({"contract": "stock-daily-receipt/v1", "collection": raw})
    except StockDailyRejected:
        raise
    except PipelineRejected:
        raise StockDailyRejected("STOCK_DAILY_CALENDAR_INVALID") from None
    except _FAILURES:
        raise StockDailyRejected() from None


def evidence_digest(batch):
    """Plain SHA256 of the complete normalized nine-field collection, not a signature."""
    try:
        return _hash(_validated(batch).model_dump(mode="json"))
    except StockDailyRejected:
        raise
    except PipelineRejected:
        raise StockDailyRejected("STOCK_DAILY_CALENDAR_INVALID") from None
    except _FAILURES:
        raise StockDailyRejected() from None
