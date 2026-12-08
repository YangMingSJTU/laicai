"""Pure synthetic SSE listings; never captured artifacts, network or database IO."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import date
from hashlib import sha256

import pytest

from laicai.market.providers.sse_distributions import SQL_ID, listing_url
from laicai.market.providers.sse_fund_cash_listing import (
    ListingRejected,
    parse_listing_page,
    validate_two_rounds,
)

END = date(2026, 10, 22)
RECEIPT = "2026-10-23T02:00:00.1234567Z"
LATER = "2026-10-23T02:00:00.1234568+00:00"


def source_row(year, position):
    published = f"{year}-06-01"
    return {
        "SSEDATE": published,
        "ORG_BULLETIN_TYPE_DESC": "合成收益分配",
        "BULLETIN_TYPE_DESC": "合成公告",
        "NUM": str(position),
        "TITLE": f"合成基金公告{position}",
        "FUND_EXPANSION_ABBR": "合成简称不冒充真实来源",
        "SECURITY_CODE": "510300",
        "URL": (
            f"/disclosure/fund/announcement/c/new/{published}/510300_{year}0601_{position:04X}.pdf"
        ),
    }


def payload(year=2026, page=1, total=26):
    count = max(0, min(25, total - (page - 1) * 25))
    rows = [source_row(year, (page - 1) * 25 + index + 1) for index in range(count)]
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
            "data": deepcopy(rows),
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
        "result": rows,
        "securityCode": "",
        "sqlId": SQL_ID,
        "texts": None,
        "type": "inParams",
        "validateCode": "",
    }


def encode(value, *, indent=None):
    return json.dumps(value, ensure_ascii=False, indent=indent).encode()


def parse(year=2026, page=1, total=26, *, body=None, raw=None, **changes):
    start = date(year, 1, 1)
    end = date(2025, 12, 31) if year == 2025 else END
    arguments = {"start": start, "end": end, "page": page, "received_at": RECEIPT}
    body = payload(year, page, total) if body is None else body
    return parse_listing_page(encode(body) if raw is None else raw, **(arguments | changes))


def rounds(totals=(26, 26)):
    first = tuple(
        parse(year, page, total)
        for year, total in zip((2025, 2026), totals, strict=True)
        for page in range(1, max(1, (total + 24) // 25) + 1)
    )
    second = tuple(
        parse(
            year, page, total, received_at=LATER, raw=encode(payload(year, page, total), indent=2)
        )
        for year, total in zip((2025, 2026), totals, strict=True)
        for page in range(1, max(1, (total + 24) // 25) + 1)
    )
    return first, second


def test_parse_preserves_all_eight_original_fields_and_exact_request_not_blank_echo():
    body = payload()
    result = parse(body=body)
    assert result.source_url == listing_url(date(2026, 1, 1), END, 1)
    assert (result.page, result.total_records, result.total_pages, result.page_size) == (
        1,
        26,
        2,
        25,
    )
    assert dict(result.rows[0].raw_fields) == body["result"][0]
    assert result.rows[0].position == 1 and result.rows[0].published_on == date(2026, 6, 1)
    assert result.rows[0].title == body["result"][0]["TITLE"]
    assert result.rows[0].document_url == "https://www.sse.com.cn" + body["result"][0]["URL"]
    assert result.received_at == RECEIPT
    assert result.raw_sha256 == sha256(encode(body)).hexdigest()
    assert result.raw_size == len(encode(body))
    assert json.loads(result.raw_metadata)["securityCode"] == ""


def test_two_year_two_round_enumeration_keeps_original_year_page_order_and_precise_receipts():
    first, second = rounds()
    result = validate_two_rounds(first, second)
    assert result.enumeration_status == "two_stable_rounds"
    assert len(result.rows) == 52 and result.round_one == first and result.round_two == second
    assert tuple(page.start.year for page in result.round_one) == (2025, 2025, 2026, 2026)
    assert result.rows[0].published_on.year == 2025 and result.rows[-1].published_on.year == 2026
    assert result.round_one[-1].received_at == RECEIPT and result.round_two[0].received_at == LATER
    assert first[0].raw_sha256 != second[0].raw_sha256
    assert not hasattr(result, "economic_complete") and not hasattr(result, "ttm_yield")


def test_empty_years_are_explicit_enumeration_zero_only():
    result = validate_two_rounds(*rounds((0, 0)))
    assert result.rows == () and len(result.round_one) == 2
    assert all(page.total_records == 0 and page.total_pages == 1 for page in result.round_one)


def test_maximum_two_year_1000_rows_and_20_pages_each():
    result = validate_two_rounds(*rounds((500, 500)))
    assert len(result.rows) == 1000 and len(result.round_one) == 40


@pytest.mark.parametrize(
    "changes",
    [
        {"start": "2026-01-01"},
        {"start": date(2026, 1, 2)},
        {"start": date(2024, 1, 1)},
        {"end": date(2026, 6, 29)},
        {"end": date(2026, 10, 23)},
        {"end": date(2027, 1, 1)},
        {"page": True},
        {"page": 0},
        {"page": 21},
        {"received_at": "2026-10-23T02:00:00"},
        {"received_at": "0001-01-01T00:00:00Z"},
        {"received_at": "9999-12-31T23:59:59.9999999Z"},
    ],
)
def test_fixed_range_page_and_receipt_constraints(changes):
    with pytest.raises(ListingRejected):
        parse(**changes)


def test_2025_must_include_the_full_calendar_year():
    with pytest.raises(ListingRejected):
        parse(2025, end=date(2025, 12, 30))


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        "{}",
        b"\xff",
        b"x" * (512 * 1024 + 1),
        b'{"result":[],"result":[]}',
        b'{"x":NaN}',
        b'{"x":1e9999}',
        b"[" * 33 + b"0" + b"]" * 33,
    ],
    ids=["empty", "not-bytes", "utf8", "oversize", "duplicate", "nan", "overflow", "deep"],
)
def test_bounded_json_rejects_duplicate_nonfinite_and_deep_inputs(raw):
    with pytest.raises(ListingRejected):
        parse(raw=raw)


def test_json_depth_guard_itself_rejects_before_unrecognized_envelope_semantics():
    with pytest.raises(ListingRejected, match="SSE_FUND_CASH_LISTING_JSON_INVALID"):
        parse(raw=b"[" * 33 + b"0" + b"]" * 33)


def test_complete_end_must_precede_the_actual_beijing_receipt_day_at_midnight_boundary():
    with pytest.raises(ListingRejected):
        parse(received_at="2026-10-22T15:59:59.9999999Z")
    assert parse(received_at="2026-10-22T16:00:00.0000000+00:00").end == END


def test_exact_512kib_raw_bound_is_inclusive_and_preserved():
    raw = encode(payload())
    padded = raw + b" " * (512 * 1024 - len(raw))
    result = parse(raw=padded)
    assert result.raw_size == 512 * 1024 and result.raw_sha256 == sha256(padded).hexdigest()


@pytest.mark.parametrize(
    "key,value",
    [
        ("isPagination", True),
        ("securityCode", "510300"),
        ("type", ""),
        ("sqlId", "OTHER"),
        ("pageNo", 1),
        ("actionErrors", ["bad"]),
        ("locale", "zh_CN"),
        ("extra", None),
    ],
)
def test_top_metadata_matches_observed_envelope_not_assumed_filter_echo(key, value):
    body = payload()
    body[key] = value
    with pytest.raises(ListingRejected):
        parse(body=body)


@pytest.mark.parametrize(
    "key,value",
    [
        ("pageNo", True),
        ("pageCount", 1),
        ("total", 501),
        ("beginPage", 2),
        ("endPage", 2),
        ("cacheSize", True),
        ("pageSize", 20),
        ("pageSizeWithOutLimit", 20),
        ("objectResult", {}),
        ("startDate", "2026-01-01"),
        ("extra", None),
    ],
)
def test_pagination_witnesses_and_types_must_all_agree(key, value):
    body = payload()
    body["pageHelp"][key] = value
    with pytest.raises(ListingRejected):
        parse(body=body)


@pytest.mark.parametrize(
    "key,value",
    [
        ("SECURITY_CODE", "600519"),
        ("NUM", "01"),
        ("TITLE", " "),
        ("TITLE", "长" * 301),
        ("BULLETIN_TYPE_DESC", ""),
        ("ORG_BULLETIN_TYPE_DESC", False),
        ("FUND_EXPANSION_ABBR", "长" * 61),
        ("SSEDATE", "2026-02-30"),
        ("extra", "x"),
        ("URL", "/disclosure/fund/announcement/c/new/2026-06-02/510300_20260602_0001.pdf"),
        ("URL", "https://other.example/510300.pdf"),
    ],
)
def test_all_original_row_fields_are_strict_with_fixed_identity_and_date_url_binding(key, value):
    body = payload()
    body["result"][0][key] = value
    body["pageHelp"]["data"] = deepcopy(body["result"])
    with pytest.raises(ListingRejected):
        parse(body=body)


def test_both_row_containers_and_exact_row_positions_are_required():
    body = payload()
    body["pageHelp"]["data"] = []
    with pytest.raises(ListingRejected):
        parse(body=body)
    body = payload(page=2)
    body["result"][0]["NUM"] = "1"
    body["pageHelp"]["data"] = deepcopy(body["result"])
    with pytest.raises(ListingRejected):
        parse(page=2, body=body)


def test_rows_are_not_sorted_or_deduplicated_to_hide_bad_enumeration():
    body = payload()
    body["result"][1] = deepcopy(body["result"][0])
    body["result"][1]["NUM"] = "2"
    body["pageHelp"]["data"] = deepcopy(body["result"])
    with pytest.raises(ListingRejected):
        parse(body=body)


@pytest.mark.parametrize(
    "case",
    [
        "reuse",
        "reverse",
        "backward",
        "missing-year",
        "page-gap",
        "year-order",
        "different-end",
        "changed-row",
    ],
)
def test_complete_two_year_rounds_reject_drift_gaps_reused_receipts_and_reordering(case):
    first, second = rounds()
    if case == "reuse":
        second = first
    elif case == "reverse":
        first, second = second, first
    elif case == "backward":
        first = (replace(first[0], received_at="2026-10-23T02:00:00.1234568Z"),) + first[1:]
    elif case == "missing-year":
        first = first[2:]
    elif case == "page-gap":
        first = first[:1] + first[2:]
    elif case == "year-order":
        first = first[2:] + first[:2]
    elif case == "different-end":
        second = tuple(
            replace(page, end=date(2026, 10, 21)) if page.start.year == 2026 else page
            for page in second
        )
    else:
        fields = dict(second[-1].rows[0].raw_fields)
        fields["TITLE"] = "另一合成公告"
        item = replace(second[-1].rows[0], raw_fields=tuple(sorted(fields.items())))
        second = second[:-1] + (replace(second[-1], rows=(item,)),)
    with pytest.raises(ListingRejected):
        validate_two_rounds(first, second)


@pytest.mark.parametrize(
    "case", ["metadata", "row-list", "source-url", "hash", "row-key", "row-duplicate-key"]
)
def test_forged_frozen_models_are_revalidated_even_when_both_rounds_share_the_bad_fields(case):
    first, second = rounds()

    def change(page):
        if case == "metadata":
            return replace(page, raw_metadata="{}")
        if case == "row-list":
            return replace(page, rows=list(page.rows))
        if case == "source-url":
            return replace(page, source_url=page.source_url + "&other=1")
        if case == "hash":
            return replace(page, raw_sha256="not-a-hash")
        fields = page.rows[0].raw_fields
        altered = (("OTHER", "x"),) + fields[1:] if case == "row-key" else fields + fields[:1]
        item = replace(page.rows[0], raw_fields=altered)
        return replace(page, rows=(item,) + page.rows[1:])

    with pytest.raises(ListingRejected):
        validate_two_rounds((change(first[0]),) + first[1:], (change(second[0]),) + second[1:])
