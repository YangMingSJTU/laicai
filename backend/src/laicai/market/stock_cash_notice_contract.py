"""Reviewed 600519 cash-notice terms, not implementation or economic coverage.

Document metadata binds the supplied text to a caller's receipt; a hash alone
does not authenticate an issuer, decode a PDF, or admit a financial action.
"""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    model_validator,
)

CONTRACT = "stock-cash-implementation-notice/v1"
SOURCE_ID = "moutai-cash-implementation-notice/v1"
PARSER_VERSION = "600519-cash-notice/v1"
INSTRUMENT_ID = "XSHG:600519"
ISSUER = "贵州茅台酒股份有限公司"
MAX_TEXT_CHARACTERS = 120_000
MAX_DOCUMENT_BYTES = 2 * 1024 * 1024
INTERIM_SOURCE_URL = (
    "https://www.moutaichina.com/mtgf/articleFileDir/2025-12/24/"
    "ae7bce82cd4d48328d993c00ac6f6882.pdf"
)
ANNUAL_SOURCE_URLS = (
    "https://www.moutaichina.com/mtgf/attachDir/2026/06/2026062214215259014.pdf",
    "https://www.moutaichina.com/mtgf/articleFileDir/2026-06/22/"
    "f7c1dbdf7142475d84269482757fd72d.pdf",
)
ERROR_CODES = frozenset(
    {
        "STOCK_CASH_NOTICE_INPUT_INVALID",
        "STOCK_CASH_NOTICE_SOURCE_INVALID",
        "STOCK_CASH_NOTICE_TIME_INVALID",
        "STOCK_CASH_NOTICE_TEMPLATE_UNSUPPORTED",
        "STOCK_CASH_NOTICE_TERMS_INVALID",
    }
)
ZONE = ZoneInfo("Asia/Shanghai")


class StockCashNoticeRejected(ValueError):
    """Closed failure; neither document contents nor arbitrary diagnostics escape."""

    def __init__(self, code="STOCK_CASH_NOTICE_INPUT_INVALID"):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else ("STOCK_CASH_NOTICE_INPUT_INVALID")
        )
        super().__init__(self.code)


@dataclass(frozen=True)
class ReviewedNotice:
    notice_id: str
    published_on: date
    fiscal_year: int
    fiscal_period: Literal["interim", "annual"]
    urls: tuple[str, ...]


REVIEWED_NOTICES = (
    ReviewedNotice("临2025-053", date(2025, 12, 11), 2025, "interim", (INTERIM_SOURCE_URL,)),
    ReviewedNotice("临2026-027", date(2026, 6, 22), 2025, "annual", ANNUAL_SOURCE_URLS),
)


def reviewed_notice(url) -> ReviewedNotice:
    if type(url) is str:
        for notice in REVIEWED_NOTICES:
            if url in notice.urls:
                return notice
    raise StockCashNoticeRejected("STOCK_CASH_NOTICE_SOURCE_INVALID")


def _day(value):
    if type(value) is date:
        return value
    if type(value) is not str or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise ValueError("STOCK_CASH_NOTICE_TIME_INVALID")
    return date.fromisoformat(value)


def received_instant(value: str) -> datetime:
    # Keep the original string: the actual receipts may have seven fractional
    # digits, which Python datetime alone would silently truncate to six.
    if (
        type(value) is not str
        or re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]{1,7})?(?:Z|\+00:00)",
            value,
        )
        is None
    ):
        raise ValueError("STOCK_CASH_NOTICE_TIME_INVALID")
    return datetime.fromisoformat(value).astimezone(UTC)


def _received(value):
    received_instant(value)
    return value


def _cash(value):
    if (
        type(value) is not str
        or re.fullmatch(r"(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,8})?", value) is None
        or not Decimal(0) < Decimal(value) <= Decimal(1000)
    ):
        raise ValueError("STOCK_CASH_NOTICE_TERMS_INVALID")
    if "." in value and value.endswith("0"):
        raise ValueError("STOCK_CASH_NOTICE_TERMS_INVALID")
    return value


Day = Annotated[date, BeforeValidator(_day)]
Cash = Annotated[StrictStr, BeforeValidator(_cash)]
Received = Annotated[StrictStr, BeforeValidator(_received)]
Hash = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]


class StockCashNotice(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, validate_default=True)

    contract: Literal["stock-cash-implementation-notice/v1"] = CONTRACT
    source_id: Literal["moutai-cash-implementation-notice/v1"] = SOURCE_ID
    parser_version: Literal["600519-cash-notice/v1"] = PARSER_VERSION
    instrument_id: Literal["XSHG:600519"] = INSTRUMENT_ID
    issuer_name: Literal["贵州茅台酒股份有限公司"] = ISSUER
    notice_id: StrictStr
    published_on: Day
    fiscal_year: StrictInt
    fiscal_period: Literal["interim", "annual"]
    scheduled_record_date: Day
    scheduled_ex_date: Day
    scheduled_payment_date: Day
    gross_cash_per_ex_date_share: Cash
    currency: Literal["CNY"] = "CNY"
    cash_unit: Literal["yuan_per_ex_date_share"] = "yuan_per_ex_date_share"
    differential_distribution: StrictBool
    terms_status: Literal["implementation_notice"] = "implementation_notice"
    implementation_status: Literal["unverified"] = "unverified"
    payment_status: Literal["unverified"] = "unverified"
    economic_coverage: Literal["unverified"] = "unverified"
    document_url: StrictStr
    document_sha256: Hash
    document_size: Annotated[StrictInt, Field(ge=1, le=MAX_DOCUMENT_BYTES)]
    received_at: Received

    @model_validator(mode="after")
    def checked(self):
        notice = reviewed_notice(self.document_url)
        if (
            self.notice_id != notice.notice_id
            or self.published_on != notice.published_on
            or self.fiscal_year != notice.fiscal_year
            or self.fiscal_period != notice.fiscal_period
            or self.differential_distribution is not False
            or not self.published_on
            <= self.scheduled_record_date
            < self.scheduled_ex_date
            <= self.scheduled_payment_date
            or any(
                value.year != self.published_on.year
                for value in (
                    self.scheduled_record_date,
                    self.scheduled_ex_date,
                    self.scheduled_payment_date,
                )
            )
            or self.published_on > received_instant(self.received_at).astimezone(ZONE).date()
        ):
            raise ValueError("STOCK_CASH_NOTICE_TERMS_INVALID")
        return self
