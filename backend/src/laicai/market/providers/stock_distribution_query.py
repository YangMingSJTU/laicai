"""Pure original-byte parsing of two complete bounded SSE query traversals."""

import hashlib
import json

from laicai.market.stock_distribution_query_contract import (
    MAX_HTTP_BYTES,
    MAX_PAGES,
    MAX_TOTAL_BYTES,
    PAGE_SIZE,
    StockDistributionQueryPage,
    StockDistributionQueryRecord,
    StockDistributionQueryRejected,
    StockDistributionQueryRound,
    _digest,
    assemble,
    compact_day,
    request_url,
    stable_metadata,
)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _constant(_):
    raise ValueError


def _page(document, page_no):
    if not isinstance(document, dict) or set(document) != {"request_url", "body", "received_at"}:
        raise ValueError
    raw = document["body"]
    if (
        not isinstance(raw, bytes)
        or not 1 <= len(raw) <= MAX_HTTP_BYTES
        or document["request_url"] != request_url(page_no)
    ):
        raise ValueError
    body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_constant)
    if not isinstance(body, dict) or not isinstance(body.get("pageHelp"), dict):
        raise ValueError
    page = body["pageHelp"]
    total = page.get("total")
    if type(total) is not int or not 1 <= total <= MAX_PAGES * PAGE_SIZE:
        raise ValueError
    expected = stable_metadata(page_no, total)
    if set(body) != set(expected) | {"result"} or set(page) != set(expected["pageHelp"]) | {"data"}:
        raise ValueError
    rows = body["result"]
    if not isinstance(rows, list) or not isinstance(page["data"], list) or page["data"] != rows:
        raise ValueError
    for key, value in expected.items():
        if key != "pageHelp" and (type(body[key]) is not type(value) or body[key] != value):
            raise ValueError
    for key, value in expected["pageHelp"].items():
        if type(page[key]) is not type(value) or page[key] != value:
            raise ValueError
    first = (page_no - 1) * PAGE_SIZE + 1
    if len(rows) != min(PAGE_SIZE, total - first + 1):
        raise ValueError
    records = []
    for index, row in enumerate(rows, first):
        if not isinstance(row, dict):
            raise ValueError
        records.append(
            StockDistributionQueryRecord(
                position=index,
                record_date=compact_day(row["A_REG_DATE"]),
                ex_date=compact_day(row["A_DIV_DATE"]),
                gross_cash_per_share=row["A_BEFR_TAX_DIV"],
                raw_fields=tuple(sorted(row.items())),
            )
        )
    return StockDistributionQueryPage(
        page_no=page_no,
        total=total,
        request_url=document["request_url"],
        raw_sha256=hashlib.sha256(raw).hexdigest(),
        raw_size=len(raw),
        received_at=document["received_at"],
        metadata_digest=_digest(expected),
        records=tuple(records),
    )


def parse_query(documents, *, started_at, completed_at, now):
    """Fail the whole query on any gap, drift, invalid field or exceeded budget."""
    try:
        if not isinstance(documents, list) or not 2 <= len(documents) <= 2 * MAX_PAGES:
            raise ValueError
        first = _page(documents[0], 1)
        count = (first.total + PAGE_SIZE - 1) // PAGE_SIZE
        if len(documents) != 2 * count:
            raise ValueError
        pages = [first]
        total_bytes = first.raw_size
        for index, document in enumerate(documents[1:], 1):
            page = _page(document, index % count + 1)
            total_bytes += page.raw_size
            if total_bytes > MAX_TOTAL_BYTES:
                raise ValueError
            pages.append(page)
        return assemble(
            started_at=started_at,
            completed_at=completed_at,
            rounds=tuple(
                StockDistributionQueryRound(
                    number=number + 1, pages=tuple(pages[offset : offset + count])
                )
                for number, offset in enumerate((0, count))
            ),
            now=now,
        )
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        ArithmeticError,
        UnicodeError,
        RecursionError,
    ):
        raise StockDistributionQueryRejected() from None
