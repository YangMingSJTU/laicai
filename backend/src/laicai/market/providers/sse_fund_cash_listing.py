"""Pure fixed 510300 two-year directory enumeration, not economic cash coverage."""

import json
import re
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from typing import Literal

from laicai.market.providers.sse_distributions import SQL_ID, ZONE, listing_url
from laicai.market.stock_cash_notice_contract import received_instant

MAX_BYTES = 512 * 1024
MAX_PAGES_PER_YEAR = 20
MAX_ROWS = 1000
PAGE_SIZE = 25
ROW_FIELDS = tuple(
    sorted(
        (
            "SSEDATE",
            "ORG_BULLETIN_TYPE_DESC",
            "BULLETIN_TYPE_DESC",
            "NUM",
            "TITLE",
            "FUND_EXPANSION_ABBR",
            "SECURITY_CODE",
            "URL",
        )
    )
)
_PDF = re.compile(
    r"/disclosure/fund/announcement/c/new/([0-9]{4}-[0-9]{2}-[0-9]{2})/"
    r"510300_([0-9]{8})_[A-Z0-9]{4}\.pdf\Z"
)
_CATEGORIES = frozenset({"INPUT", "JSON", "TIME", "RANGE", "ROW", "PAGE", "ENUMERATION"})


class ListingRejected(ValueError):
    def __init__(self, category="INPUT"):
        category = category if type(category) is str and category in _CATEGORIES else "INPUT"
        self.code = "SSE_FUND_CASH_LISTING_" + category + "_INVALID"
        super().__init__(self.code)


@dataclass(frozen=True)
class ListingRow:
    raw_fields: tuple[tuple[str, str], ...]

    @property
    def published_on(self) -> date:
        return date.fromisoformat(dict(self.raw_fields)["SSEDATE"])

    @property
    def position(self) -> int:
        return int(dict(self.raw_fields)["NUM"])

    @property
    def document_url(self) -> str:
        return "https://www.sse.com.cn" + dict(self.raw_fields)["URL"]

    @property
    def title(self) -> str:
        return dict(self.raw_fields)["TITLE"]


@dataclass(frozen=True)
class ListingPage:
    start: date
    end: date
    source_url: str
    page: int
    total_records: int
    total_pages: int
    page_size: int
    rows: tuple[ListingRow, ...]
    raw_metadata: str
    raw_sha256: str
    raw_size: int
    received_at: str


@dataclass(frozen=True)
class ListingEnumeration:
    rows: tuple[ListingRow, ...]
    round_one: tuple[ListingPage, ...]
    round_two: tuple[ListingPage, ...]
    enumeration_status: Literal["two_stable_rounds"] = "two_stable_rounds"


def _dump(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _metadata(page, total):
    """Observed envelope only; blank fields are not echoed code/date filters."""
    return {
        "actionErrors": [],
        "actionMessages": [],
        "fieldErrors": {},
        "isPagination": "true",
        "jsonCallBack": None,
        "locale": "en_CN",
        "pageHelp": {
            "beginPage": page,
            "cacheSize": 1,
            "endDate": None,
            "endPage": page,
            "objectResult": None,
            "pageCount": max(1, (total + 24) // 25),
            "pageNo": page,
            "pageSize": 25,
            "pageSizeWithOutLimit": 25,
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
        "type": "inParams",
        "validateCode": "",
    }


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ListingRejected("JSON")
        result[key] = value
    return result


def _not_number(_value):
    raise ListingRejected("JSON")


def _depth(value, level=0):
    if level > 32:
        raise ListingRejected("JSON")
    children = value.values() if type(value) is dict else value if type(value) is list else ()
    for child in children:
        _depth(child, level + 1)


def _receipt(value):
    try:
        local_day = received_instant(value).astimezone(ZONE).date()
    except (ValueError, TypeError, OverflowError):
        raise ListingRejected("TIME") from None
    stamp = value[:-1] if value.endswith("Z") else value[:-6]
    whole, _separator, fraction = stamp.partition(".")
    key = (*map(int, re.split("[-T:]", whole)), int(fraction.ljust(7, "0")))
    return local_day, key


def _range(start, end, received_day):
    if type(start) is not date or type(end) is not date:
        raise ListingRejected("RANGE")
    if (
        start not in (date(2025, 1, 1), date(2026, 1, 1))
        or end >= received_day
        or (start.year == 2025 and end != date(2025, 12, 31))
        or (start.year == 2026 and not date(2026, 6, 30) <= end <= date(2026, 12, 31))
    ):
        raise ListingRejected("RANGE")


def _row(item, start, end, position, received_day):
    if (
        type(item) is not ListingRow
        or type(item.raw_fields) is not tuple
        or len(item.raw_fields) != 8
    ):
        raise ListingRejected("ROW")
    if any(
        type(pair) is not tuple or len(pair) != 2 or any(type(value) is not str for value in pair)
        for pair in item.raw_fields
    ):
        raise ListingRejected("ROW")
    if tuple(key for key, _value in item.raw_fields) != ROW_FIELDS:
        raise ListingRejected("ROW")
    raw = dict(item.raw_fields)
    for key, limit in (
        ("TITLE", 300),
        ("ORG_BULLETIN_TYPE_DESC", 300),
        ("BULLETIN_TYPE_DESC", 300),
        ("FUND_EXPANSION_ABBR", 60),
    ):
        if (
            not 1 <= len(raw[key]) <= limit
            or not raw[key].strip()
            or any(ord(c) < 32 for c in raw[key])
        ):
            raise ListingRejected("ROW")
    if raw["SECURITY_CODE"] != "510300" or raw["NUM"] != str(position):
        raise ListingRejected("ROW")
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw["SSEDATE"]) is None:
        raise ListingRejected("ROW")
    try:
        published = date.fromisoformat(raw["SSEDATE"])
    except ValueError:
        raise ListingRejected("ROW") from None
    match = _PDF.fullmatch(raw["URL"])
    if (
        match is None
        or match[1] != raw["SSEDATE"]
        or match[2] != published.strftime("%Y%m%d")
        or not start <= published <= end
        or published > received_day
    ):
        raise ListingRejected("ROW")


def _page(value):
    if type(value) is not ListingPage:
        raise ListingRejected("PAGE")
    day, _key = _receipt(value.received_at)
    _range(value.start, value.end, day)
    if any(
        type(number) is not int
        for number in (
            value.page,
            value.total_records,
            value.total_pages,
            value.page_size,
            value.raw_size,
        )
    ):
        raise ListingRejected("PAGE")
    if (
        not 0 <= value.total_records <= 500
        or value.page_size != PAGE_SIZE
        or value.total_pages != max(1, (value.total_records + 24) // 25)
        or not 1 <= value.page <= value.total_pages <= MAX_PAGES_PER_YEAR
        or not 1 <= value.raw_size <= MAX_BYTES
        or type(value.source_url) is not str
        or value.source_url != listing_url(value.start, value.end, value.page)
        or type(value.raw_metadata) is not str
        or value.raw_metadata != _dump(_metadata(value.page, value.total_records))
        or type(value.raw_sha256) is not str
        or re.fullmatch(r"[0-9a-f]{64}", value.raw_sha256) is None
    ):
        raise ListingRejected("PAGE")
    expected = max(0, min(25, value.total_records - (value.page - 1) * 25))
    if type(value.rows) is not tuple or len(value.rows) != expected:
        raise ListingRejected("PAGE")
    for position, item in enumerate(value.rows, (value.page - 1) * 25 + 1):
        _row(item, value.start, value.end, position, day)
    if len({item.document_url for item in value.rows}) != len(value.rows) or any(
        left.published_on < right.published_on
        for left, right in zip(value.rows, value.rows[1:], strict=False)
    ):
        raise ListingRejected("ROW")


def parse_listing_page(
    raw: bytes, *, start: date, end: date, page: int, received_at: str
) -> ListingPage:
    """Read original JSON only; no network, source authentication or cash admission.

    Preserve all eight original row fields. Blank top-level filters are not request
    echoes; identity comes from each fixed-code row and bound relative document URL.
    Empty page1/pageCount1/total0 proves enumeration zero only, never economic zero.
    """
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_BYTES:
        raise ListingRejected()
    day, _key = _receipt(received_at)
    _range(start, end, day)
    if type(page) is not int or not 1 <= page <= MAX_PAGES_PER_YEAR:
        raise ListingRejected("PAGE")
    try:
        body = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique,
            parse_constant=_not_number,
            parse_float=_not_number,
        )
        _depth(body)
    except ListingRejected:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ListingRejected("JSON") from None
    if type(body) is not dict or type(body.get("pageHelp")) is not dict:
        raise ListingRejected("PAGE")
    paging, rows = body["pageHelp"], body.get("result")
    total = paging.get("total")
    if type(total) is not int or not 0 <= total <= 500 or type(rows) is not list:
        raise ListingRejected("PAGE")
    expected = _metadata(page, total)
    if (
        set(body) != set(expected) | {"result"}
        or set(paging) != set(expected["pageHelp"]) | {"data"}
        or type(paging["data"]) is not list
        or paging["data"] != rows
    ):
        raise ListingRejected("PAGE")
    metadata = {key: value for key, value in body.items() if key != "result"}
    metadata["pageHelp"] = {key: value for key, value in paging.items() if key != "data"}
    canonical = _dump(metadata)
    if canonical != _dump(expected):
        raise ListingRejected("PAGE")
    records = []
    for row in rows:
        if type(row) is not dict or set(row) != set(ROW_FIELDS):
            raise ListingRejected("ROW")
        records.append(ListingRow(tuple(sorted(row.items()))))
    result = ListingPage(
        start,
        end,
        listing_url(start, end, page),
        page,
        total,
        max(1, (total + 24) // 25),
        25,
        tuple(records),
        canonical,
        sha256(raw).hexdigest(),
        len(raw),
        received_at,
    )
    _page(result)
    return result


def _round(values):
    if type(values) not in (tuple, list) or not 2 <= len(values) <= 2 * MAX_PAGES_PER_YEAR:
        raise ListingRejected("ENUMERATION")
    pages = tuple(values)
    previous = None
    for page in pages:
        _page(page)
        _day, key = _receipt(page.received_at)
        if previous is not None and key < previous:
            raise ListingRejected("ENUMERATION")
        previous = key
    ordered = []
    for year in (2025, 2026):
        group = tuple(page for page in pages if page.start.year == year)
        if not group or len(group) != group[0].total_pages:
            raise ListingRejected("ENUMERATION")
        for index, page in enumerate(group, 1):
            if (
                page.page != index
                or page.start != group[0].start
                or page.end != group[0].end
                or page.total_records != group[0].total_records
            ):
                raise ListingRejected("ENUMERATION")
        rows = tuple(item for page in group for item in page.rows)
        if len(rows) != group[0].total_records or any(
            left.published_on < right.published_on
            for left, right in zip(rows, rows[1:], strict=False)
        ):
            raise ListingRejected("ENUMERATION")
        ordered.extend(group)
    if tuple(ordered) != pages:
        raise ListingRejected("ENUMERATION")
    rows = tuple(item for page in pages for item in page.rows)
    if len(rows) > MAX_ROWS or len({item.document_url for item in rows}) != len(rows):
        raise ListingRejected("ENUMERATION")
    return pages, rows


def validate_two_rounds(round_one, round_two) -> ListingEnumeration:
    """Only stable full 2025/2026 query enumeration, not economic completeness/TTM.

    Preserve year-then-page order, check dates descending within each year, and retain
    both original receipt sets. UTC order uses all seven fractional digits, not floats
    or truncated datetimes. The second traversal must start strictly after the first.
    """
    first, rows = _round(round_one)
    second, second_rows = _round(round_two)
    if _receipt(second[0].received_at)[1] <= _receipt(first[-1].received_at)[1] or len(
        first
    ) != len(second):
        raise ListingRejected("ENUMERATION")
    for left, right in zip(first, second, strict=True):
        names = (
            "start",
            "end",
            "source_url",
            "page",
            "total_records",
            "total_pages",
            "page_size",
            "raw_metadata",
            "rows",
        )
        if any(getattr(left, name) != getattr(right, name) for name in names):
            raise ListingRejected("ENUMERATION")
    if rows != second_rows:
        raise ListingRejected("ENUMERATION")
    return ListingEnumeration(rows, first, second)
