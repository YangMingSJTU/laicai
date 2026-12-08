"""Exact, display-only stock facts with independent source and receipt timelines.

The evidence digest is not an economic-fact deduplication key. In particular,
rounded reported shares cannot authorize a market-cap or dividend-yield estimate.
"""

import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_serializer,
    model_validator,
)

from laicai.market.distribution_contract import digest

INSTRUMENT_ID = "XSHG:600519"
SOURCE_CODE = "sh.600519"
CONTRACT = "stock-profile/v1"
PARSER_VERSION = "600519-display-profile/v1"
ZONE = ZoneInfo("Asia/Shanghai")
SSE_REQUEST_URLS = {
    "company": (
        "https://query.sse.com.cn/commonQuery.do"
        "?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_GPGK_GSGK_C&isPagination=false&COMPANY_CODE=600519"
    ),
    "shares": (
        "https://query.sse.com.cn/commonQuery.do"
        "?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_GPGK_GBJG_C&isPagination=false&COMPANY_CODE=600519"
    ),
    "distributions": (
        "https://query.sse.com.cn/commonQuery.do"
        "?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_LRFP_FH_L&isPagination=true&COMPANY_CODE=600519"
        "&IS_STAR=0&CONDITION_ZBA=1&CONDITION_ZBB=&pageHelp.pageSize=5&pageHelp.pageNo=1"
        "&pageHelp.beginPage=1&pageHelp.endPage=1&pageHelp.cacheSize=1"
    ),
}
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
UnknownReason = Literal["not_reported", "no_rows", "tax_treatment_varies", "coverage_unverified"]


def _decimal(value):
    if not isinstance(value, (str, Decimal)) or isinstance(value, bool):
        raise ValueError("STOCK_PROFILE_NUMBER_INVALID")
    if isinstance(value, str) and not re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?", value):
        raise ValueError("STOCK_PROFILE_NUMBER_INVALID")
    result = Decimal(value)
    if not result.is_finite() or abs(result) > Decimal("100000000000000000000"):
        raise ValueError("STOCK_PROFILE_NUMBER_INVALID")
    return result


Number = Annotated[Decimal, BeforeValidator(_decimal), Field(max_digits=30, decimal_places=12)]


def _day(value):
    if type(value) is date:
        return value
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return value
    raise ValueError("STOCK_PROFILE_DATE_INVALID")


def _receipt(value):
    if not isinstance(value, (datetime, str)):
        raise ValueError("STOCK_PROFILE_RECEIPT_INVALID")
    if isinstance(value, str) and not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})", value
    ):
        raise ValueError("STOCK_PROFILE_RECEIPT_INVALID")
    return value


Day = Annotated[date, BeforeValidator(_day)]
Receipt = Annotated[AwareDatetime, BeforeValidator(_receipt)]


class StockModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StockNumber(StockModel):
    value: Number | None
    unknown_reason: UnknownReason | None

    @field_serializer("value", when_used="json")
    def plain_decimal(self, value):
        return None if value is None else format(value, "f")

    @model_validator(mode="after")
    def checked(self):
        if (self.value is None) != (self.unknown_reason is not None):
            raise ValueError("STOCK_PROFILE_NUMBER_INVALID")
        return self


class StockEvidence(StockModel):
    source_id: Literal[
        "sse-stock-company/v1",
        "sse-stock-shares/v1",
        "sse-stock-distributions/v1",
        "baostock-stock-basic/v1",
        "baostock-stock-quote/v1",
        "baostock-stock-profit/v1",
        "baostock-stock-industry/v1",
    ]
    parser_version: Literal["600519-display-profile/v1"] = PARSER_VERSION
    evidence_url: str = Field(min_length=1, max_length=512)
    body_sha256: Hash
    received_at: Receipt

    @model_validator(mode="after")
    def checked(self):
        expected = {
            "sse-stock-company/v1": SSE_REQUEST_URLS["company"],
            "sse-stock-shares/v1": SSE_REQUEST_URLS["shares"],
            "sse-stock-distributions/v1": SSE_REQUEST_URLS["distributions"],
            "baostock-stock-basic/v1": "https://www.baostock.com/mainContent?file=stockBasic.md",
            "baostock-stock-quote/v1": "https://www.baostock.com/mainContent?file=stockKData.md",
            "baostock-stock-profit/v1": "https://www.baostock.com/mainContent?file=pythonAPI.md",
            "baostock-stock-industry/v1": "https://www.baostock.com/mainContent?file=stockIndustry.md",
        }
        if self.evidence_url != expected[self.source_id]:
            raise ValueError("STOCK_PROFILE_EVIDENCE_INVALID")
        return self


def _label(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 160
        or value != value.strip()
        or re.search(r"[\x00-\x1f\x7f]", value)
    ):
        raise ValueError("STOCK_PROFILE_LABEL_INVALID")
    return value


Label = Annotated[str, BeforeValidator(_label)]


class StockCompany(StockModel):
    full_name: Literal["贵州茅台酒股份有限公司"]
    short_name: Literal["贵州茅台"]
    listing_date: Day
    market_board: Literal["主板A"]
    region: Label
    industry: Label
    industry_classification: Literal["中国上市公司协会行业分类"]
    industry_updated_on: None = None
    industry_date_unknown_reason: Literal["not_reported"] = "not_reported"
    evidence: StockEvidence
    identity_evidence: StockEvidence

    @model_validator(mode="after")
    def checked(self):
        if (
            self.listing_date != date(2001, 8, 27)
            or self.evidence.source_id != "sse-stock-company/v1"
            or self.identity_evidence.source_id != "baostock-stock-basic/v1"
        ):
            raise ValueError("STOCK_PROFILE_COMPANY_INVALID")
        return self


class StockIndustry(StockModel):
    name: Label | None
    code: Label | None
    classification: Literal["证监会行业分类"]
    updated_on: Day | None
    unknown_reason: Literal["not_reported", "no_rows"] | None
    evidence: StockEvidence

    @model_validator(mode="after")
    def checked(self):
        absent = self.name is None and self.code is None and self.updated_on is None
        if (
            self.evidence.source_id != "baostock-stock-industry/v1"
            or (absent != (self.unknown_reason is not None))
            or (not absent and any(v is None for v in (self.name, self.code, self.updated_on)))
        ):
            raise ValueError("STOCK_PROFILE_INDUSTRY_INVALID")
        return self


class StockShares(StockModel):
    as_of: Day
    reported_total: StockNumber
    unit: Literal["ten_thousand_shares"] = "ten_thousand_shares"
    precision: Literal["rounded_two_decimal_places"] = "rounded_two_decimal_places"
    exact_total_shares: None = None
    market_cap_cny: None = None
    evidence: StockEvidence

    @model_validator(mode="after")
    def checked(self):
        if self.evidence.source_id != "sse-stock-shares/v1" or (
            self.reported_total.value is not None
            and (
                self.reported_total.value <= 0 or self.reported_total.value.as_tuple().exponent < -2
            )
        ):
            raise ValueError("STOCK_PROFILE_SHARES_INVALID")
        if self.reported_total.unknown_reason not in {None, "not_reported"}:
            raise ValueError("STOCK_PROFILE_SHARES_INVALID")
        return self


class StockQuote(StockModel):
    trade_date: Day | None
    price_basis: Literal["unadjusted"] = "unadjusted"
    adjustment_flag: Literal["3"] = "3"
    currency: Literal["CNY"] = "CNY"
    close: StockNumber
    price_unit: Literal["yuan_per_share"] = "yuan_per_share"
    pe_ttm: StockNumber
    pb_mrq: StockNumber
    valuation_unit: Literal["times"] = "times"
    volume: StockNumber
    volume_unit: Literal["shares"] = "shares"
    turnover: StockNumber
    turnover_unit: Literal["percent"] = "percent"
    evidence: StockEvidence

    @model_validator(mode="after")
    def checked(self):
        numbers = (self.close, self.pe_ttm, self.pb_mrq, self.volume, self.turnover)
        if (
            self.evidence.source_id != "baostock-stock-quote/v1"
            or (
                self.trade_date is None
                and any(item.unknown_reason != "no_rows" for item in numbers)
            )
            or (self.close.value is not None and self.close.value <= 0)
            or (
                self.volume.value is not None
                and (
                    self.volume.value < 0
                    or self.volume.value != self.volume.value.to_integral_value()
                )
            )
            or (self.turnover.value is not None and not 0 <= self.turnover.value <= 100)
            or (
                self.trade_date is not None
                and any(item.unknown_reason not in {None, "not_reported"} for item in numbers)
            )
        ):
            raise ValueError("STOCK_PROFILE_QUOTE_INVALID")
        return self


class StockFinancials(StockModel):
    queried_year: Literal[2026] = 2026
    queried_quarter: Literal[2] = 2
    period_end: Day | None
    published_on: Day | None
    reporting_basis: Literal["source_reported"] = "source_reported"
    currency: Literal["CNY"] = "CNY"
    monetary_unit: Literal["yuan"] = "yuan"
    revenue: StockNumber
    revenue_basis: Literal["main_business_revenue"] = "main_business_revenue"
    net_profit: StockNumber
    evidence: StockEvidence

    @model_validator(mode="after")
    def checked(self):
        if (
            self.evidence.source_id != "baostock-stock-profit/v1"
            or (self.period_end is None) != (self.published_on is None)
            or (
                self.period_end is None
                and any(
                    item.unknown_reason != "no_rows" for item in (self.revenue, self.net_profit)
                )
            )
            or (
                self.period_end is not None
                and (
                    self.period_end > self.published_on
                    or (self.period_end.month, self.period_end.day)
                    not in {(3, 31), (6, 30), (9, 30), (12, 31)}
                )
            )
            or (self.revenue.value is not None and self.revenue.value < 0)
            or (self.period_end is not None and self.period_end != date(2026, 6, 30))
            or (
                self.period_end is not None
                and any(
                    item.unknown_reason not in {None, "not_reported"}
                    for item in (self.revenue, self.net_profit)
                )
            )
        ):
            raise ValueError("STOCK_PROFILE_FINANCIALS_INVALID")
        return self


class StockDistribution(StockModel):
    record_date: Day
    ex_date: Day
    announced_on: None = None
    announced_unknown_reason: Literal["not_reported"] = "not_reported"
    payment_date: None = None
    payment_unknown_reason: Literal["not_reported"] = "not_reported"
    gross_cash_per_share: Number = Field(gt=0, le=10000)
    net_cash_per_share: StockNumber
    currency: Literal["CNY"] = "CNY"
    cash_unit: Literal["yuan_per_share"] = "yuan_per_share"
    status: Literal["implemented"] = "implemented"

    @field_serializer("gross_cash_per_share", when_used="json")
    def plain_decimal(self, value):
        return format(value, "f")

    @model_validator(mode="after")
    def checked(self):
        if (
            self.record_date > self.ex_date
            or self.net_cash_per_share.value is not None
            or self.net_cash_per_share.unknown_reason != "tax_treatment_varies"
        ):
            raise ValueError("STOCK_PROFILE_DISTRIBUTION_INVALID")
        return self


class StockDistributions(StockModel):
    records: tuple[StockDistribution, ...] = Field(max_length=5)
    total_reported: int = Field(ge=0, le=1000, strict=True)
    page: Literal[1] = 1
    page_size: Literal[5] = 5
    coverage: Literal["partial"] = "partial"
    ttm_yield: StockNumber
    evidence: StockEvidence

    @model_validator(mode="after")
    def checked(self):
        dates = tuple(item.ex_date for item in self.records)
        if (
            self.evidence.source_id != "sse-stock-distributions/v1"
            or len(self.records) != min(self.total_reported, 5)
            or dates != tuple(sorted(set(dates), reverse=True))
            or self.ttm_yield.value is not None
            or self.ttm_yield.unknown_reason != "coverage_unverified"
        ):
            raise ValueError("STOCK_PROFILE_DISTRIBUTIONS_INVALID")
        return self


class StockProfileBatch(StockModel):
    contract: Literal["stock-profile/v1"] = CONTRACT
    instrument_id: Literal["XSHG:600519"] = INSTRUMENT_ID
    asset_type: Literal["stock"] = "stock"
    currency: Literal["CNY"] = "CNY"
    timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"
    data_mode: Literal["real"] = "real"
    parser_version: Literal["600519-display-profile/v1"] = PARSER_VERSION
    received_at: Receipt
    company: StockCompany
    shares: StockShares
    quote: StockQuote
    financials: StockFinancials
    industry: StockIndustry
    distributions: StockDistributions

    @model_validator(mode="after")
    def checked(self):
        for section in (
            self.company,
            self.shares,
            self.quote,
            self.financials,
            self.industry,
            self.distributions,
        ):
            if section.evidence.received_at > self.received_at:
                raise ValueError("STOCK_PROFILE_RECEIPT_INVALID")
        if self.company.identity_evidence.received_at > self.received_at:
            raise ValueError("STOCK_PROFILE_RECEIPT_INVALID")
        return self


class StockProfileRejected(ValueError):
    def __init__(self, code="STOCK_PROFILE_PAYLOAD_INVALID"):
        self.code = code
        super().__init__(code)


def admit(value, *, now: datetime) -> StockProfileBatch:
    """Revalidate copies/constructed models against an explicit admission clock."""
    try:
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError
        raw = (
            value.model_dump(mode="json", warnings=False)
            if isinstance(value, StockProfileBatch)
            else value
        )
        batch = StockProfileBatch.model_validate(raw)
        if batch.received_at > now:
            raise ValueError
        if batch.received_at.astimezone(ZONE).year != 2026:
            raise ValueError
        dated = (
            (batch.company.listing_date, batch.company.evidence.received_at),
            (batch.company.listing_date, batch.company.identity_evidence.received_at),
            (batch.shares.as_of, batch.shares.evidence.received_at),
            (batch.quote.trade_date, batch.quote.evidence.received_at),
            (batch.financials.published_on, batch.financials.evidence.received_at),
            (batch.industry.updated_on, batch.industry.evidence.received_at),
        )
        if any(day is not None and day > receipt.astimezone(ZONE).date() for day, receipt in dated):
            raise ValueError
        if any(day is not None and day < batch.company.listing_date for day, _ in dated):
            raise ValueError
        if any(
            not batch.company.listing_date
            <= record.record_date
            <= record.ex_date
            <= batch.distributions.evidence.received_at.astimezone(ZONE).date()
            for record in batch.distributions.records
        ):
            raise ValueError
        if batch.quote.trade_date is not None and (
            datetime.combine(batch.quote.trade_date, time(17, 30), ZONE)
            > batch.quote.evidence.received_at
        ):
            raise ValueError
        if batch.quote.trade_date is not None:
            end = batch.quote.evidence.received_at.astimezone(ZONE).date() - timedelta(days=1)
            start = max(end - timedelta(days=30), date(2026, 1, 1))
            if not start <= batch.quote.trade_date <= end:
                raise ValueError
        return batch
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise StockProfileRejected() from None


def evidence_digest(batch: StockProfileBatch) -> str:
    """Evidence-content digest, excluding receipts, retaining raw response hashes."""

    def without_receipts(value):
        if isinstance(value, dict):
            return {
                key: without_receipts(item) for key, item in value.items() if key != "received_at"
            }
        if isinstance(value, list):
            return [without_receipts(item) for item in value]
        return value

    try:
        batch = StockProfileBatch.model_validate(batch.model_dump(mode="json", warnings=False))
        return digest(without_receipts(batch.model_dump(mode="json")))
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise StockProfileRejected() from None


def semantic_digest(batch: StockProfileBatch) -> str:
    """Display-fact identity; source versions, units and dates remain material.

    A changed HTTP envelope or a later collection receipt is not a new reported
    fact. Original evidence hashes are still retained in each immutable receipt.
    """

    def facts(value):
        if isinstance(value, dict):
            return {
                key: facts(item)
                for key, item in value.items()
                if key not in {"received_at", "body_sha256"}
            }
        if isinstance(value, list):
            return [facts(item) for item in value]
        return value

    try:
        batch = StockProfileBatch.model_validate(batch.model_dump(mode="json", warnings=False))
        return digest(facts(batch.model_dump(mode="json")))
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise StockProfileRejected() from None


def receipt_id(batch: StockProfileBatch) -> str:
    """Exact collected-batch retry identity, including all seven source receipts."""
    try:
        batch = StockProfileBatch.model_validate(batch.model_dump(mode="json", warnings=False))
        return digest(
            {
                "contract": "stock-profile-receipt/v1",
                "snapshot_id": semantic_digest(batch),
                "payload": batch.model_dump(mode="json"),
            }
        )
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise StockProfileRejected() from None
