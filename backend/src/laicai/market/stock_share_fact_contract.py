"""Two display-only issuer share facts; no current value or coverage admission."""

import re
from datetime import UTC, date, datetime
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

INSTRUMENT_ID = "XSHG:600519"
ISSUER = "贵州茅台酒股份有限公司"
BOARD_URL = (
    "https://www.moutaichina.com/mtgf/articleFileDir/2026-06/12/"
    "d7a4edcf1975466585f4c631bfa3296f.pdf"
)
REPORT_URL = (
    "https://www.moutaichina.com/mtgf/articleFileDir/2026-08/17/"
    "4e7fcb11527a431daae2e84ef6f5864f.pdf"
)
MAX_SHARES = 10**15
MAX_PAGE_CHARACTERS = 20_000
ZONE = ZoneInfo("Asia/Shanghai")
_UTC = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.([0-9]{1,7}))?(?:Z|\+00:00)"
)


class StockShareFactsRejected(ValueError):
    def __init__(self):
        super().__init__("STOCK_SHARE_FACTS_REJECTED")


def received_instant(value):
    if type(value) is not str or _UTC.fullmatch(value) is None:
        raise StockShareFactsRejected()
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if instant < datetime(1970, 1, 1, tzinfo=UTC):
            raise ValueError
        return instant
    except ValueError:
        raise StockShareFactsRejected() from None


def received_ticks(value):
    instant = received_instant(value)
    fraction = _UTC.fullmatch(value)[2] or ""
    seconds = (
        (instant.date().toordinal() * 24 + instant.hour) * 60 + instant.minute
    ) * 60 + instant.second
    return seconds * 10_000_000 + int(fraction.ljust(7, "0") or "0")


def _received(value):
    received_instant(value)
    return value


def _day(value):
    if type(value) is date:
        return value
    if type(value) is not str or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise StockShareFactsRejected()
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise StockShareFactsRejected() from None


def _shares(value):
    if (
        type(value) is not str
        or re.fullmatch(r"[1-9][0-9]{0,15}", value) is None
        or not 1 <= int(value) <= MAX_SHARES
    ):
        raise StockShareFactsRejected()
    return value


def _hash(value):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise StockShareFactsRejected()
    return value


def _main_total(value):
    if type(value) is not str or not value.endswith(".00"):
        raise StockShareFactsRejected()
    _shares(value[:-3])
    return value


Day = Annotated[date, BeforeValidator(_day)]
Shares = Annotated[StrictStr, BeforeValidator(_shares)]
Hash = Annotated[StrictStr, BeforeValidator(_hash)]
Received = Annotated[StrictStr, BeforeValidator(_received)]
MainTotal = Annotated[StrictStr, BeforeValidator(_main_total)]


class _Closed(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        revalidate_instances="always",
        validate_default=True,
        hide_input_in_errors=True,
    )

    @model_validator(mode="wrap")
    @classmethod
    def original_fields(cls, value, handler):
        if isinstance(value, BaseModel):
            if type(value) is not cls:
                raise StockShareFactsRejected()
            fields, extra = dict(value.__dict__), value.__pydantic_extra__
            if set(fields) != set(cls.model_fields) or value.__pydantic_private__ is not None:
                raise StockShareFactsRejected()
            if extra is not None and type(extra) is not dict:
                raise StockShareFactsRejected()
            extra = extra or {}
            if fields.keys() & extra.keys():
                raise StockShareFactsRejected()
            # Do not model_dump: it can hide model_copy extras or dirty values.
            # Leave nested instances intact so their exact types also revalidate.
            value = fields | extra
        return handler(value)


class StockShareCancellationConfirmation(_Closed):
    contract: Literal["stock-share-cancellation-confirmation/v1"] = (
        "stock-share-cancellation-confirmation/v1"
    )
    source_id: Literal["moutai-share-cancellation/v1"] = "moutai-share-cancellation/v1"
    parser_version: Literal["600519-share-board/v1"] = "600519-share-board/v1"
    instrument_id: Literal["XSHG:600519"] = INSTRUMENT_ID
    issuer_name: Literal["贵州茅台酒股份有限公司"] = ISSUER
    notice_id: Literal["临2026-025"] = "临2026-025"
    meeting_on: Day
    published_on: Day
    cancelled_on: Day
    prior_total_shares: Shares
    cancelled_shares: Shares
    result_total_shares: Shares
    unit: Literal["share"] = "share"
    confirmation_status: Literal["reported_completed"] = "reported_completed"
    date_precision: Literal["day"] = "day"
    registration_completion: Literal["unverified"] = "unverified"
    share_history_coverage: Literal["unverified"] = "unverified"
    holder_conversion_coverage: Literal["unverified"] = "unverified"
    document_url: Literal[BOARD_URL]
    document_sha256: Hash
    document_size: Annotated[StrictInt, Field(ge=1, le=1024 * 1024)]
    received_at: Received

    @model_validator(mode="after")
    def checked(self):
        if (
            self.published_on != date(2026, 6, 12)
            or self.meeting_on != date(2026, 6, 11)
            or not date(2026, 1, 1) <= self.cancelled_on <= self.meeting_on
            or self.published_on > received_instant(self.received_at).astimezone(ZONE).date()
            or int(self.prior_total_shares) - int(self.cancelled_shares)
            != int(self.result_total_shares)
        ):
            raise StockShareFactsRejected()
        return self


class ReportedStockShares(_Closed):
    contract: Literal["stock-share-report-fact/v1"] = "stock-share-report-fact/v1"
    source_id: Literal["moutai-share-report/v1"] = "moutai-share-report/v1"
    parser_version: Literal["600519-share-report/v1"] = "600519-share-report/v1"
    instrument_id: Literal["XSHG:600519"] = INSTRUMENT_ID
    issuer_name: Literal["贵州茅台酒股份有限公司"] = ISSUER
    report_period_start: Day
    report_period_end: Day
    prior_as_of: Day
    prior_total_shares: Shares
    reported_cancelled_shares: Shares
    period_end_total_shares: Shares
    main_table_period_end_total: MainTotal
    main_table_prior_total: MainTotal
    referenced_notice_id: Literal["临2026-021"] = "临2026-021"
    referenced_notice_published_on: Day
    cancelled_on: Literal[None] = None
    cancellation_status: Literal["reported_completed"] = "reported_completed"
    unit: Literal["share"] = "share"
    date_precision: Literal["day"] = "day"
    document_published_on: Literal[None] = None
    share_history_coverage: Literal["unverified"] = "unverified"
    holder_conversion_coverage: Literal["unverified"] = "unverified"
    document_url: Literal[REPORT_URL]
    document_sha256: Hash
    document_size: Annotated[StrictInt, Field(ge=1, le=2 * 1024 * 1024)]
    received_at: Received

    @model_validator(mode="after")
    def checked(self):
        if (
            self.report_period_start != date(2026, 1, 1)
            or self.report_period_end != date(2026, 6, 30)
            or self.prior_as_of != date(2025, 12, 31)
            or self.referenced_notice_published_on != date(2026, 5, 28)
            or self.report_period_end > received_instant(self.received_at).astimezone(ZONE).date()
            or int(self.prior_total_shares) - int(self.reported_cancelled_shares)
            != int(self.period_end_total_shares)
            or self.main_table_period_end_total[:-3] != self.period_end_total_shares
            or self.main_table_prior_total[:-3] != self.prior_total_shares
        ):
            raise StockShareFactsRejected()
        return self


class MatchedStockShareFacts(_Closed):
    contract: Literal["stock-share-matched-facts/v1"] = "stock-share-matched-facts/v1"
    purpose: Literal["display_only"] = "display_only"
    cancellation: StockShareCancellationConfirmation
    report: ReportedStockShares
    share_history_coverage: Literal["unverified"] = "unverified"
    holder_conversion_coverage: Literal["unverified"] = "unverified"

    @model_validator(mode="after")
    def checked(self):
        left, right = self.cancellation, self.report
        if (
            left.prior_total_shares != right.prior_total_shares
            or left.cancelled_shares != right.reported_cancelled_shares
            or left.result_total_shares != right.period_end_total_shares
            or not right.report_period_start <= left.cancelled_on <= right.report_period_end
        ):
            raise StockShareFactsRejected()
        return self
