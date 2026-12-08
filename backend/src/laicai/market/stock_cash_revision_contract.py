"""Reviewed revision terms and their final notice, not financial admission.

Buyback cancellation changes the issuer's denominator; it is not a conversion
of a holder's shares. Neither this document nor a terms match proves actual
implementation, payment, public-time admission or complete economic coverage.
"""

import re
from datetime import date
from fractions import Fraction
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    model_validator,
)

from laicai.market.stock_cash_notice_contract import (
    ZONE,
    StockCashNotice,
    received_instant,
)

CONTRACT = "stock-cash-revision-notice/v1"
SOURCE_ID = "moutai-cash-revision-notice/v1"
PARSER_VERSION = "600519-cash-revision/v1"
INSTRUMENT_ID = "XSHG:600519"
ISSUER = "贵州茅台酒股份有限公司"
MAX_DOCUMENT_BYTES = 2 * 1024 * 1024
MAX_TEXT_CHARACTERS = 120_000
MAX_SHARES = 10**15

SOURCE_URL = (
    "https://www.moutaichina.com/mtgf/articleFileDir/2026-06/05/"
    "8b46ae8a649943878fa20662da4aa51d.pdf"
)
ERROR_CODES = frozenset(
    {
        "STOCK_CASH_REVISION_INPUT_INVALID",
        "STOCK_CASH_REVISION_SOURCE_INVALID",
        "STOCK_CASH_REVISION_TIME_INVALID",
        "STOCK_CASH_REVISION_TEMPLATE_UNSUPPORTED",
        "STOCK_CASH_REVISION_TERMS_INVALID",
        "STOCK_CASH_REVISION_NOTICE_MISMATCH",
    }
)


class StockCashRevisionRejected(ValueError):
    """Only closed codes escape a parser or matcher, never document contents."""

    def __init__(self, code="STOCK_CASH_REVISION_INPUT_INVALID"):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else "STOCK_CASH_REVISION_INPUT_INVALID"
        )
        super().__init__(self.code)


def _day(value):
    if type(value) is date:
        return value
    if type(value) is not str or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise ValueError("STOCK_CASH_REVISION_TIME_INVALID")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("STOCK_CASH_REVISION_TIME_INVALID") from None


def _received(value):
    try:
        received_instant(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("STOCK_CASH_REVISION_TIME_INVALID") from None
    return value


def _money(value, *, maximum):
    if (
        type(value) is not str
        or re.fullmatch(r"(?:0|[1-9][0-9]{0,18})(?:\.[0-9]{1,8})?", value) is None
        or "." in value
        and value.endswith("0")
        or not 0 < Fraction(value) <= maximum
    ):
        raise ValueError("STOCK_CASH_REVISION_TERMS_INVALID")
    return value


def _per_share(value):
    return _money(value, maximum=1000)


def _total_cash(value):
    return _money(value, maximum=10**18)


def _round_half_up(value: Fraction, digits: int) -> Fraction:
    """Positive rational rounding, independent of ambient Decimal precision."""
    scaled = value * 10**digits
    integer = (2 * scaled.numerator + scaled.denominator) // (2 * scaled.denominator)
    return Fraction(integer, 10**digits)


def _raw_instance(value):
    # model_dump discards unknown __dict__ entries created by model_copy. Do not
    # let such copies launder unknown permissions or implementation fields.
    raw = dict(value.__dict__)
    extra = value.__pydantic_extra__ or {}
    if raw.keys() & extra.keys():
        raise ValueError("STOCK_CASH_REVISION_INPUT_INVALID")
    return raw | extra


class _ClosedModel(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        validate_default=True,
        revalidate_instances="always",
    )

    @model_validator(mode="wrap")
    @classmethod
    def original_fields(cls, value, handler):
        if isinstance(value, BaseModel):
            if type(value) is not cls:
                raise ValueError("STOCK_CASH_REVISION_INPUT_INVALID")
            value = _raw_instance(value)
        return handler(value)


Day = Annotated[date, BeforeValidator(_day)]
Received = Annotated[StrictStr, BeforeValidator(_received)]
CashPerShare = Annotated[StrictStr, BeforeValidator(_per_share)]
TotalCash = Annotated[StrictStr, BeforeValidator(_total_cash)]
Shares = Annotated[StrictInt, Field(ge=1, le=MAX_SHARES)]
ExcludedShares = Annotated[StrictInt, Field(ge=0, le=MAX_SHARES)]


class StockCashRevision(_ClosedModel):
    contract: Literal["stock-cash-revision-notice/v1"] = CONTRACT
    source_id: Literal["moutai-cash-revision-notice/v1"] = SOURCE_ID
    parser_version: Literal["600519-cash-revision/v1"] = PARSER_VERSION
    instrument_id: Literal["XSHG:600519"] = INSTRUMENT_ID
    issuer_name: Literal["贵州茅台酒股份有限公司"] = ISSUER
    notice_id: Literal["临2026-022"] = "临2026-022"
    published_on: Day
    fiscal_year: Annotated[StrictInt, Field(ge=2025, le=2025)] = 2025
    fiscal_period: Literal["annual"] = "annual"
    prior_basis_on: Day
    board_approved_on: Day
    cancellation_on: Day
    original_cash_per_share: CashPerShare
    original_total_shares: Shares
    original_excluded_shares: ExcludedShares
    original_eligible_shares: Shares
    original_intended_total_cash: TotalCash
    cancelled_shares: Shares
    adjusted_cash_per_share: CashPerShare
    adjusted_total_shares: Shares
    adjusted_excluded_shares: ExcludedShares
    adjusted_eligible_shares: Shares
    adjusted_rounded_total_cash: TotalCash
    currency: Literal["CNY"] = "CNY"
    cash_unit: Literal["yuan_per_share"] = "yuan_per_share"
    terms_status: Literal["revision_notice"] = "revision_notice"
    implementation_status: Literal["unverified"] = "unverified"
    payment_status: Literal["unverified"] = "unverified"
    economic_coverage: Literal["unverified"] = "unverified"
    document_url: Literal[SOURCE_URL]
    document_sha256: Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
    document_size: Annotated[StrictInt, Field(ge=1, le=MAX_DOCUMENT_BYTES)]
    received_at: Received

    @model_validator(mode="after")
    def checked(self):
        if (
            self.published_on != date(2026, 6, 3)
            or not self.prior_basis_on
            <= self.board_approved_on
            <= self.cancellation_on
            <= self.published_on
            or any(
                value.year != self.published_on.year
                for value in (self.prior_basis_on, self.board_approved_on, self.cancellation_on)
            )
            or self.published_on > received_instant(self.received_at).astimezone(ZONE).date()
        ):
            raise ValueError("STOCK_CASH_REVISION_TIME_INVALID")
        if (
            self.original_total_shares - self.original_excluded_shares
            != self.original_eligible_shares
            or self.original_total_shares - self.cancelled_shares != self.adjusted_total_shares
            or self.adjusted_excluded_shares != 0
            or self.adjusted_total_shares - self.adjusted_excluded_shares
            != self.adjusted_eligible_shares
        ):
            raise ValueError("STOCK_CASH_REVISION_TERMS_INVALID")
        intended = Fraction(self.original_intended_total_cash)
        adjusted = Fraction(self.adjusted_cash_per_share)
        if (
            _round_half_up(
                Fraction(self.original_cash_per_share) * self.original_eligible_shares, 2
            )
            != intended
            or _round_half_up(intended / self.adjusted_eligible_shares, 5) != adjusted
            or _round_half_up(adjusted * self.adjusted_eligible_shares, 2)
            != Fraction(self.adjusted_rounded_total_cash)
        ):
            raise ValueError("STOCK_CASH_REVISION_TERMS_INVALID")
        return self


def _notice(value):
    if type(value) is StockCashNotice:
        value = _raw_instance(value)
    elif type(value) is not dict:
        raise ValueError("STOCK_CASH_REVISION_NOTICE_MISMATCH")
    # The legacy notice model does not revalidate an instance by itself.
    return StockCashNotice.model_validate(value)


class MatchedCashRevision(_ClosedModel):
    """Two complete immutable term receipts; no derived financial event."""

    revision: StockCashRevision
    notice: Annotated[StockCashNotice, BeforeValidator(_notice)]

    @model_validator(mode="after")
    def checked(self):
        revision, notice = self.revision, self.notice
        if (
            notice.notice_id != "临2026-027"
            or (notice.instrument_id, notice.issuer_name, notice.fiscal_year, notice.fiscal_period)
            != (
                revision.instrument_id,
                revision.issuer_name,
                revision.fiscal_year,
                revision.fiscal_period,
            )
            or notice.published_on <= revision.published_on
            or Fraction(notice.gross_cash_per_ex_date_share)
            != Fraction(revision.adjusted_cash_per_share)
        ):
            raise ValueError("STOCK_CASH_REVISION_NOTICE_MISMATCH")
        return self


def match_notice(revision, notice) -> MatchedCashRevision:
    """Revalidate both original terms; matching does not upgrade either status."""
    try:
        if type(revision) is not StockCashRevision or type(notice) is not StockCashNotice:
            raise ValueError
        return MatchedCashRevision(revision=revision, notice=notice)
    except (ValueError, TypeError, ArithmeticError, AttributeError):
        raise StockCashRevisionRejected("STOCK_CASH_REVISION_NOTICE_MISMATCH") from None
