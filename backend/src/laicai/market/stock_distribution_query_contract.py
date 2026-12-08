"""Bounded SSE query evidence, never complete economic history or TTM approval."""

import hashlib
import json
import re
from datetime import UTC, date, datetime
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

MAX_PAGES = 8
PAGE_SIZE = 5
MAX_HTTP_BYTES = 65_536
MAX_TOTAL_BYTES = 524_288
TOTAL_SECONDS = 40
MAX_OUTPUT_BYTES = 800 * 1024
MAX_PARENT_SECONDS = 45
MAX_ADMISSION_SECONDS = 120
MAX_ROW_FIELDS = 64
MAX_FIELD_LENGTH = 1024
INSTRUMENT_ID = "XSHG:600519"
CONTRACT = "sse-stock-distribution-query/v1"
PARSER_VERSION = "600519-distribution-query/v1"
SQL_ID = "COMMON_SSE_CP_GPJCTPZ_GPLB_LRFP_FH_L"
BASE_URL = "https://query.sse.com.cn/commonQuery.do"
ZONE = ZoneInfo("Asia/Shanghai")
QUERY_SCOPE = (
    ("sqlId", SQL_ID),
    ("isPagination", "true"),
    ("COMPANY_CODE", "600519"),
    ("IS_STAR", "0"),
    ("CONDITION_ZBA", "1"),
    ("CONDITION_ZBB", ""),
)
ROW_FIELDS = frozenset(
    {
        "A_BEFR_TAX_DIV",
        "ISSUE_VOL",
        "B_BEFR_TAX_DIV",
        "A_STOCK_CODE",
        "COMPANY_ABBR",
        "EXCHANGE_RATE",
        "A_DIV_DATE",
        "NUM",
        "A_REG_DATE",
        "B_STOCK_CODE",
        "B_REG_DATE",
        "B_STOCK_VOL",
        "COMPANY_CODE",
        "FULL_NAME",
        "B_DIV_TOT",
        "OPEN_PRICE",
        "A_DIV_TOT",
        "A_AFTR_TAX_DIV",
        "B_AFTR_TAX_DIV",
        "PRE_CLOSE_PRICE",
        "A_STOCK_VOL",
        "B_DIV_DATE",
    }
)


class StockDistributionQueryRejected(ValueError):
    """Closed public failure: never expose upstream text or raw documents."""

    def __init__(self):
        super().__init__("STOCK_DISTRIBUTION_QUERY_PAYLOAD_INVALID")
        self.code = "STOCK_DISTRIBUTION_QUERY_PAYLOAD_INVALID"


def request_url(page_no):
    if type(page_no) is not int or not 1 <= page_no <= MAX_PAGES:
        raise StockDistributionQueryRejected()
    query = "&".join(f"{key}={value}" for key, value in QUERY_SCOPE)
    return (
        f"{BASE_URL}?{query}&pageHelp.pageSize={PAGE_SIZE}&pageHelp.pageNo={page_no}"
        f"&pageHelp.beginPage={page_no}&pageHelp.endPage={page_no}&pageHelp.cacheSize=1"
    )


def _digest(value):
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


def stable_metadata(page_no, total):
    """Exactly the reviewed envelope, without either duplicate row container."""
    return {
        "actionErrors": [],
        "actionMessages": [],
        "fieldErrors": {},
        "isPagination": "true",
        "jsonCallBack": None,
        "locale": "en_CN",
        "pageHelp": {
            "beginPage": page_no,
            "cacheSize": 1,
            "endDate": None,
            "endPage": page_no,
            "objectResult": None,
            "pageCount": (total + PAGE_SIZE - 1) // PAGE_SIZE,
            "pageNo": page_no,
            "pageSize": PAGE_SIZE,
            "pageSizeWithOutLimit": PAGE_SIZE,
            "searchDate": None,
            "sort": None,
            "startDate": None,
            "total": total,
        },
        "pageNo": None,
        "pageSize": None,
        "queryDate": "",
        "securityCode": "",
        "sqlId": SQL_ID,
        "texts": None,
        "type": "",
        "validateCode": "",
    }


def _receipt(value):
    if isinstance(value, str):
        if not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})",
            value,
        ):
            raise ValueError("QUERY_TIME_INVALID")
    elif not isinstance(value, datetime):
        raise ValueError("QUERY_TIME_INVALID")
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if parsed.utcoffset() is None:
        raise ValueError("QUERY_TIME_INVALID")
    parsed = parsed.astimezone(UTC)
    if parsed.year != 2026:
        raise ValueError("QUERY_REVIEW_PERIOD_INVALID")
    return parsed


def _day(value):
    if type(value) is date:
        return value
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("QUERY_DATE_INVALID")
    return date.fromisoformat(value)


def compact_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{8}", value):
        raise ValueError("QUERY_DATE_INVALID")
    return datetime.strptime(value, "%Y%m%d").date()


def _cash(value):
    if not isinstance(value, (str, Decimal)) or (
        isinstance(value, str) and not re.fullmatch(r"(?:0|[1-9]\d*)(?:\.\d+)?", value)
    ):
        raise ValueError("QUERY_CASH_INVALID")
    result = Decimal(value)
    if not result.is_finite() or not 0 < result <= 10_000:
        raise ValueError("QUERY_CASH_INVALID")
    return result


def _complete(value):
    if value is not True:
        raise ValueError("QUERY_LISTING_INVALID")
    return value


def _raw_fields(value):
    if not isinstance(value, (tuple, list)) or not len(ROW_FIELDS) <= len(value) <= MAX_ROW_FIELDS:
        raise ValueError("QUERY_ROW_INVALID")
    result = []
    for pair in value:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ValueError("QUERY_ROW_INVALID")
        key, item = pair
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", key)
            or not (item is None or isinstance(item, str))
            or (isinstance(item, str) and len(item) > MAX_FIELD_LENGTH)
        ):
            raise ValueError("QUERY_ROW_INVALID")
        result.append((key, item))
    names = [pair[0] for pair in result]
    if names != sorted(set(names)) or not ROW_FIELDS <= set(names):
        raise ValueError("QUERY_ROW_INVALID")
    if any(item is None for key, item in result if key in ROW_FIELDS):
        raise ValueError("QUERY_ROW_INVALID")
    return tuple(result)


Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Receipt = Annotated[AwareDatetime, BeforeValidator(_receipt)]
Day = Annotated[date, BeforeValidator(_day)]
Cash = Annotated[
    Decimal, BeforeValidator(_cash), Field(gt=0, le=10_000, max_digits=30, decimal_places=12)
]
Position = Annotated[int, Field(strict=True, ge=1, le=MAX_PAGES * PAGE_SIZE)]


class QueryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")


class StockDistributionQueryRecord(QueryModel):
    """A query row, not a deduplicated economic event or implemented action."""

    position: Position
    record_date: Day
    ex_date: Day
    gross_cash_per_share: Cash
    raw_fields: Annotated[tuple[tuple[str, str | None], ...], BeforeValidator(_raw_fields)]
    currency: Literal["CNY"] = "CNY"
    cash_unit: Literal["yuan_per_share"] = "yuan_per_share"

    @field_serializer("gross_cash_per_share", when_used="json")
    def plain_cash(self, value):
        return format(value, "f")

    @model_validator(mode="after")
    def checked(self):
        row = dict(self.raw_fields)
        if (
            row["COMPANY_CODE"] != "600519"
            or row["A_STOCK_CODE"] != "600519"
            or row["COMPANY_ABBR"] != "贵州茅台"
            or row["NUM"] != str(self.position)
            or compact_day(row["A_REG_DATE"]) != self.record_date
            or compact_day(row["A_DIV_DATE"]) != self.ex_date
            or self.record_date > self.ex_date
            or self.record_date < date(2001, 8, 27)
            or _cash(row["A_BEFR_TAX_DIV"]) != self.gross_cash_per_share
        ):
            raise ValueError("QUERY_ROW_INVALID")
        return self


class StockDistributionQueryPage(QueryModel):
    page_no: Annotated[int, Field(strict=True, ge=1, le=MAX_PAGES)]
    total: Position
    request_url: str
    raw_sha256: Hash
    raw_size: Annotated[int, Field(strict=True, ge=1, le=MAX_HTTP_BYTES)]
    received_at: Receipt
    metadata_digest: Hash
    records: tuple[StockDistributionQueryRecord, ...] = Field(min_length=1, max_length=PAGE_SIZE)

    @model_validator(mode="after")
    def checked(self):
        count = (self.total + PAGE_SIZE - 1) // PAGE_SIZE
        first = (self.page_no - 1) * PAGE_SIZE + 1
        expected = min(PAGE_SIZE, self.total - first + 1)
        if (
            self.page_no > count
            or self.request_url != request_url(self.page_no)
            or len(self.records) != expected
            or tuple(row.position for row in self.records) != tuple(range(first, first + expected))
            or self.metadata_digest != _digest(stable_metadata(self.page_no, self.total))
            or any(row.ex_date > self.received_at.astimezone(ZONE).date() for row in self.records)
        ):
            raise ValueError("QUERY_PAGE_INVALID")
        return self


class StockDistributionQueryRound(QueryModel):
    number: Annotated[int, Field(strict=True, ge=1, le=2)]
    pages: tuple[StockDistributionQueryPage, ...] = Field(min_length=1, max_length=MAX_PAGES)

    @model_validator(mode="after")
    def checked(self):
        total = self.pages[0].total
        if (
            len(self.pages) != (total + PAGE_SIZE - 1) // PAGE_SIZE
            or tuple(page.page_no for page in self.pages) != tuple(range(1, len(self.pages) + 1))
            or any(page.total != total for page in self.pages)
        ):
            raise ValueError("QUERY_ROUND_INVALID")
        return self


def _semantic_payload(value):
    return {
        key: value[key]
        for key in (
            "contract",
            "parser_version",
            "instrument_id",
            "query_scope",
            "total_reported",
            "records",
            "listing_complete_for_query",
            "economic_history_complete",
            "ttm_coverage",
            "ttm_cash_per_share",
            "ttm_yield",
            "server_snapshot_atomicity",
        )
    } | {
        "page_metadata": [
            {"page_no": page["page_no"], "metadata_digest": page["metadata_digest"]}
            for page in value["rounds"][0]["pages"]
        ]
    }


def _receipt_payload(value):
    return {key: item for key, item in value.items() if key != "receipt_digest"}


class StockDistributionQueryBatch(QueryModel):
    contract: Literal["sse-stock-distribution-query/v1"] = CONTRACT
    parser_version: Literal["600519-distribution-query/v1"] = PARSER_VERSION
    instrument_id: Literal["XSHG:600519"] = INSTRUMENT_ID
    query_scope: tuple[tuple[str, str], ...] = QUERY_SCOPE
    started_at: Receipt
    completed_at: Receipt
    total_reported: Position
    records: tuple[StockDistributionQueryRecord, ...] = Field(
        min_length=1, max_length=MAX_PAGES * PAGE_SIZE
    )
    rounds: tuple[StockDistributionQueryRound, StockDistributionQueryRound]
    listing_complete_for_query: Annotated[Literal[True], BeforeValidator(_complete)] = True
    economic_history_complete: Literal["unverified"] = "unverified"
    ttm_coverage: Literal["unverified"] = "unverified"
    ttm_cash_per_share: None = None
    ttm_yield: None = None
    server_snapshot_atomicity: Literal["unverified"] = "unverified"
    semantic_digest: Hash
    receipt_digest: Hash

    @model_validator(mode="after")
    def checked(self):
        pages = tuple(page for turn in self.rounds for page in turn.pages)
        receipts = tuple(page.received_at for page in pages)
        first, second = self.rounds
        all_records = tuple(row for page in first.pages for row in page.records)
        dates = tuple(row.ex_date for row in all_records)
        if (
            type(self.listing_complete_for_query) is not bool
            or self.query_scope != QUERY_SCOPE
            or (first.number, second.number) != (1, 2)
            or self.started_at > self.completed_at
            or (self.completed_at - self.started_at).total_seconds() > MAX_PARENT_SECONDS
            or receipts != tuple(sorted(receipts))
            or not self.started_at <= receipts[0] <= receipts[-1] <= self.completed_at
            or sum(page.raw_size for page in pages) > MAX_TOTAL_BYTES
            or self.total_reported != first.pages[0].total
            or second.pages[0].total != self.total_reported
            or self.records != all_records
            or len(self.records) != self.total_reported
            or dates != tuple(sorted(dates, reverse=True))
            or tuple((page.metadata_digest, page.records) for page in first.pages)
            != tuple((page.metadata_digest, page.records) for page in second.pages)
        ):
            raise ValueError("QUERY_BATCH_INVALID")
        raw = self.model_dump(mode="json")
        if self.semantic_digest != _digest(
            _semantic_payload(raw)
        ) or self.receipt_digest != _digest(_receipt_payload(raw)):
            raise ValueError("QUERY_DIGEST_INVALID")
        return self


def assemble(*, started_at, completed_at, rounds, now):
    """Construct once from independently validated pages, then fully admit."""
    try:
        records = tuple(row for page in rounds[0].pages for row in page.records)
        raw = {
            "contract": CONTRACT,
            "parser_version": PARSER_VERSION,
            "instrument_id": INSTRUMENT_ID,
            "query_scope": QUERY_SCOPE,
            "started_at": _receipt(started_at).isoformat(),
            "completed_at": _receipt(completed_at).isoformat(),
            "total_reported": rounds[0].pages[0].total,
            "records": [row.model_dump(mode="json") for row in records],
            "rounds": [turn.model_dump(mode="json") for turn in rounds],
            "listing_complete_for_query": True,
            "economic_history_complete": "unverified",
            "ttm_coverage": "unverified",
            "ttm_cash_per_share": None,
            "ttm_yield": None,
            "server_snapshot_atomicity": "unverified",
        }
        # Normalize timestamps to Pydantic's UTC JSON representation before hashing.
        raw["started_at"] = raw["started_at"].replace("+00:00", "Z")
        raw["completed_at"] = raw["completed_at"].replace("+00:00", "Z")
        raw["semantic_digest"] = _digest(_semantic_payload(raw))
        raw["receipt_digest"] = _digest(_receipt_payload(raw))
        return admit(raw, now=now)
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError):
        raise StockDistributionQueryRejected() from None


def _validated(value):
    raw = (
        value.model_dump(mode="json", warnings=False)
        if isinstance(value, StockDistributionQueryBatch)
        else value
    )
    return StockDistributionQueryBatch.model_validate(raw)


def validate_frozen(value):
    """Revalidate sealed content without pretending it was collected again.

    This is not new-publication admission. Storage separately proves the
    original registration fell within the unchanged 120-second admit window.
    """
    try:
        return _validated(value)
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError):
        raise StockDistributionQueryRejected() from None


def admit(value, *, now):
    """Revalidate all nested content, identities, chronology and both digests."""
    try:
        checked = _receipt(now)
        batch = _validated(value)
        if (
            not batch.completed_at <= checked
            or (checked - batch.completed_at).total_seconds() > MAX_ADMISSION_SECONDS
        ):
            raise ValueError("QUERY_ADMISSION_INVALID")
        return batch
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError):
        raise StockDistributionQueryRejected() from None


def semantic_digest(value):
    try:
        return _digest(_semantic_payload(_validated(value).model_dump(mode="json")))
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError):
        raise StockDistributionQueryRejected() from None


def receipt_digest(value):
    try:
        return _digest(_receipt_payload(_validated(value).model_dump(mode="json")))
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError):
        raise StockDistributionQueryRejected() from None
