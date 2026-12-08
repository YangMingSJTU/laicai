"""Reviewed 510300 report facts, not full cash/conversion coverage or payment proof.

Metadata binds caller-supplied text to a receipt; a hash does not authenticate
or decode a PDF. A reported market ex-date is distinct from personal cash arrival.
"""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from fractions import Fraction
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

MAX_DOCUMENT_BYTES = 4 * 1024 * 1024
MAX_PAGE_CHARACTERS = 20_000
MAX_TEXT_CHARACTERS = 300_000
FULL_NAME = "华泰柏瑞沪深300交易型开放式指数证券投资基金"
MANAGER = "华泰柏瑞基金管理有限公司"
CUSTODIAN = "中国工商银行股份有限公司"
ANNUAL_URL = (
    "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-03-31/510300_20260331_W6CZ.pdf"
)
INTERIM_URL = (
    "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-08-29/510300_20260829_2Q86.pdf"
)
NUMBER_PATTERN = r"(?:0|[1-9][0-9]{0,14}|[1-9][0-9]{0,2}(?:,[0-9]{3})+)(?:\.[0-9]{1,8})?"
ERROR_CODES = frozenset(
    {
        "FUND_CASH_REPORT_INPUT_INVALID",
        "FUND_CASH_REPORT_SOURCE_INVALID",
        "FUND_CASH_REPORT_TEMPLATE_UNSUPPORTED",
        "FUND_CASH_REPORT_TERMS_INVALID",
    }
)


class FundCashReportRejected(ValueError):
    def __init__(self, code="FUND_CASH_REPORT_INPUT_INVALID"):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "FUND_CASH_REPORT_INPUT_INVALID"
        )
        super().__init__(self.code)


@dataclass(frozen=True)
class ReviewedReport:
    url: str
    kind: Literal["annual", "interim"]
    year: int
    end: date
    published: date
    page_count: int
    manager_pages: tuple[int, int]
    cash_pages: tuple[int, ...]
    unit_page: int

    @property
    def label(self):
        return f"{self.year}年" + ("年度报告" if self.kind == "annual" else "中期报告")


REVIEWED_REPORTS = (
    ReviewedReport(
        ANNUAL_URL,
        "annual",
        2025,
        date(2025, 12, 31),
        date(2026, 3, 31),
        83,
        (14, 15),
        (45, 46),
        76,
    ),
    ReviewedReport(
        INTERIM_URL,
        "interim",
        2026,
        date(2026, 6, 30),
        date(2026, 8, 29),
        67,
        (11, 12),
        (32,),
        60,
    ),
)


def reviewed_report(url):
    if type(url) is str:
        for report in REVIEWED_REPORTS:
            if url == report.url:
                return report
    raise FundCashReportRejected("FUND_CASH_REPORT_SOURCE_INVALID")


def number(value):
    if type(value) is not str or len(value) > 32 or re.fullmatch(NUMBER_PATTERN, value) is None:
        raise ValueError("FUND_CASH_REPORT_TERMS_INVALID")
    result = Fraction(Decimal(value.replace(",", "")))
    if not 0 <= result <= 10**15:
        raise ValueError("FUND_CASH_REPORT_TERMS_INVALID")
    return result


def _day(value):
    if type(value) is date:
        return value
    if type(value) is not str or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise ValueError("FUND_CASH_REPORT_TERMS_INVALID")
    return date.fromisoformat(value)


def _received(value):
    if (
        type(value) is not str
        or re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]{1,7})?(?:Z|\+00:00)",
            value,
        )
        is None
    ):
        raise ValueError("FUND_CASH_REPORT_TERMS_INVALID")
    datetime.fromisoformat(value).astimezone(UTC)
    return value  # Preserve the original, including a seventh fractional digit.


def _number_string(value):
    number(value)
    return value


Day = Annotated[date, BeforeValidator(_day)]
SourceNumber = Annotated[StrictStr, BeforeValidator(_number_string)]
Received = Annotated[StrictStr, BeforeValidator(_received)]
Hash = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]


class FrozenModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        validate_default=True,
        revalidate_instances="always",
    )


class FundCashReportEvent(FrozenModel):
    event_id: StrictStr
    declaration_year: StrictInt
    distribution_number: Annotated[StrictInt, Field(ge=1, le=1)]
    row_number: Annotated[StrictInt, Field(ge=1, le=1)] = 1
    declared_on: Day
    record_date: Day
    ex_date: Day
    status: Literal["reported_ex_dividend"] = "reported_ex_dividend"
    cash_per_ten_units: SourceNumber
    cash_total_cny: SourceNumber
    distribution_total_cny: SourceNumber
    currency: Literal["CNY"] = "CNY"
    payment_date: Literal[None] = None
    payment_status: Literal["unverified"] = "unverified"

    @model_validator(mode="after")
    def checked(self):
        if (
            self.declaration_year not in (2025, 2026)
            or self.event_id != f"XSHG:510300:{self.declaration_year}:distribution:1"
            or not self.declared_on <= self.record_date < self.ex_date
            or any(
                day.year != self.declaration_year
                for day in (self.declared_on, self.record_date, self.ex_date)
            )
            or not 0 < number(self.cash_per_ten_units) <= 10_000
            or not 0 < number(self.cash_total_cny) == number(self.distribution_total_cny)
        ):
            raise ValueError("FUND_CASH_REPORT_TERMS_INVALID")
        return self


class FundUnitMovement(FrozenModel):
    reported_split_marker: Literal["-"]
    opening_units: SourceNumber
    subscriptions: SourceNumber
    redemptions: SourceNumber
    closing_units: SourceNumber

    @model_validator(mode="after")
    def checked(self):
        if (
            number(self.opening_units) <= 0
            or number(self.closing_units) <= 0
            or number(self.opening_units) + number(self.subscriptions) - number(self.redemptions)
            != number(self.closing_units)
        ):
            raise ValueError("FUND_CASH_REPORT_TERMS_INVALID")
        return self


class FundCashReport(FrozenModel):
    contract: Literal["fund-cash-report/v1"] = "fund-cash-report/v1"
    parser_version: Literal["sse-510300-cash-report/v1"] = "sse-510300-cash-report/v1"
    instrument_id: Literal["XSHG:510300"] = "XSHG:510300"
    fund_name: Literal["华泰柏瑞沪深300交易型开放式指数证券投资基金"] = FULL_NAME
    report_kind: Literal["annual", "interim"]
    report_year: StrictInt
    period_start: Day
    period_end: Day
    published_on: Day
    events: Annotated[tuple[FundCashReportEvent, ...], Field(min_length=1, max_length=1)]
    unit_movement: FundUnitMovement
    economic_coverage: Literal["unverified"] = "unverified"
    conversion_coverage: Literal["unverified"] = "unverified"
    document_url: StrictStr
    document_sha256: Hash
    document_size: Annotated[StrictInt, Field(ge=1, le=MAX_DOCUMENT_BYTES)]
    page_count: StrictInt
    received_at: Received

    @model_validator(mode="after")
    def checked(self):
        report = reviewed_report(self.document_url)
        received_day = (
            datetime.fromisoformat(self.received_at).astimezone(ZoneInfo("Asia/Shanghai")).date()
        )
        if (
            self.report_kind != report.kind
            or self.report_year != report.year
            or self.period_start != date(report.year, 1, 1)
            or self.period_end != report.end
            or self.published_on != report.published
            or self.page_count != report.page_count
            or self.published_on > received_day
            or any(
                event.declaration_year != report.year
                or not self.period_start <= event.declared_on <= event.ex_date <= self.period_end
                for event in self.events
            )
        ):
            raise ValueError("FUND_CASH_REPORT_TERMS_INVALID")
        return self
