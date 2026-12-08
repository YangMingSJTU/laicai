"""Offline only: no DB, SDK, subprocess, HTTP or captured-success assertion."""

import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError
from stock_distribution_query_support import (
    START,
    change_page,
    change_row,
    encode,
    query_documents,
)

from laicai.market.providers.stock_distribution_query import parse_query
from laicai.market.stock_distribution_query_contract import (
    MAX_HTTP_BYTES,
    MAX_OUTPUT_BYTES,
    MAX_PAGES,
    MAX_TOTAL_BYTES,
    PAGE_SIZE,
    TOTAL_SECONDS,
    StockDistributionQueryBatch,
    StockDistributionQueryRejected,
    admit,
    receipt_digest,
    request_url,
    semantic_digest,
)


def rejected(parts):
    with pytest.raises(StockDistributionQueryRejected) as caught:
        parse_query(**parts)
    assert str(caught.value) == "STOCK_DISTRIBUTION_QUERY_PAYLOAD_INVALID"


def test_explicit_budgets_and_exact_fixed_urls():
    assert (MAX_PAGES, PAGE_SIZE, TOTAL_SECONDS) == (8, 5, 40)
    assert (MAX_HTTP_BYTES, MAX_TOTAL_BYTES, MAX_OUTPUT_BYTES) == (65_536, 524_288, 819_200)
    assert request_url(2) == (
        "https://query.sse.com.cn/commonQuery.do"
        "?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_LRFP_FH_L&isPagination=true&COMPANY_CODE=600519"
        "&IS_STAR=0&CONDITION_ZBA=1&CONDITION_ZBB=&pageHelp.pageSize=5&pageHelp.pageNo=2"
        "&pageHelp.beginPage=2&pageHelp.endPage=2&pageHelp.cacheSize=1"
    )


@pytest.mark.parametrize("page", [True, False, 0, -1, 9, 1.0, "1", None])
def test_url_builder_rejects_non_exact_page(page):
    with pytest.raises(StockDistributionQueryRejected):
        request_url(page)


@pytest.mark.parametrize("total", [1, 5, 6, 9, 10, 40])
def test_complete_two_round_listing_preserves_full_rows_without_ttm(total):
    parts = query_documents(total)
    batch = parse_query(**parts)
    assert len(batch.records) == batch.total_reported == total
    assert tuple(row.position for row in batch.records) == tuple(range(1, total + 1))
    assert tuple(turn.number for turn in batch.rounds) == (1, 2)
    assert batch.records[0].gross_cash_per_share == Decimal("1.23450")
    assert dict(batch.records[0].raw_fields)["A_AFTR_TAX_DIV"] == "1.2345或0.9876"
    assert batch.listing_complete_for_query is True
    assert batch.economic_history_complete == batch.ttm_coverage == "unverified"
    assert batch.server_snapshot_atomicity == "unverified"
    assert batch.ttm_cash_per_share is batch.ttm_yield is None
    for turn in batch.rounds:
        for page in turn.pages:
            document = parts["documents"][(turn.number - 1) * len(turn.pages) + page.page_no - 1]
            assert page.raw_sha256 == hashlib.sha256(document["body"]).hexdigest()
            assert page.raw_size == len(document["body"])
            assert page.received_at == document["received_at"]
    assert semantic_digest(batch) == batch.semantic_digest
    assert receipt_digest(batch) == batch.receipt_digest
    assert admit(batch, now=parts["now"]) == batch
    assert StockDistributionQueryBatch.model_validate_json(batch.model_dump_json()) == batch


def test_nested_content_is_frozen_tuples_and_input_mutation_cannot_change_it():
    parts = query_documents()
    batch = parse_query(**parts)
    assert isinstance(batch.records, tuple)
    assert isinstance(batch.rounds, tuple)
    assert isinstance(batch.rounds[0].pages, tuple)
    assert all(isinstance(pair, tuple) for pair in batch.records[0].raw_fields)
    with pytest.raises(ValidationError):
        batch.records[0].position = 2
    with pytest.raises(TypeError):
        batch.records[0].raw_fields[0][1] = "changed"
    parts["documents"][0]["body"] = b"changed after parsing"
    assert admit(batch, now=parts["now"]).semantic_digest == batch.semantic_digest


def test_json_whitespace_changes_raw_receipt_but_not_semantic_identity():
    parts = query_documents()
    first = parse_query(**parts)
    for document in parts["documents"]:
        document["body"] = encode(json.loads(document["body"]), indent=1)
    second = parse_query(**parts)
    assert first.semantic_digest == second.semantic_digest
    assert first.receipt_digest != second.receipt_digest
    assert first.rounds[0].pages[0].raw_sha256 != second.rounds[0].pages[0].raw_sha256


def test_later_receipts_preserve_semantic_identity_and_exact_retry_identity():
    parts = query_documents()
    first = parse_query(**parts)
    assert parse_query(**parts).receipt_digest == first.receipt_digest
    for key in ("started_at", "completed_at", "now"):
        parts[key] += timedelta(seconds=60)
    for document in parts["documents"]:
        document["received_at"] += timedelta(seconds=60)
    later = parse_query(**parts)
    assert later.semantic_digest == first.semantic_digest
    assert later.receipt_digest != first.receipt_digest


def test_same_day_same_amount_rows_are_preserved_not_deduplicated():
    parts = query_documents()
    for index in (0, 2):
        source = json.loads(parts["documents"][index]["body"])["result"][0]
        change_row(
            parts,
            index,
            lambda row, source=source: row.update(
                A_REG_DATE=source["A_REG_DATE"], A_DIV_DATE=source["A_DIV_DATE"]
            ),
            row_index=1,
        )
    batch = parse_query(**parts)
    assert len(batch.records) == 9
    assert batch.records[0].ex_date == batch.records[1].ex_date
    assert batch.records[0].gross_cash_per_share == batch.records[1].gross_cash_per_share
    assert batch.records[0].position != batch.records[1].position


@pytest.mark.parametrize("value", [None, "source extension", ""])
def test_unknown_raw_fields_preserved_immutable_and_material(value):
    parts = query_documents()
    before = parse_query(**parts)
    for index in (0, 2):
        change_row(parts, index, lambda row: row.update(EXTRA_REVIEWED=value))
    after = parse_query(**parts)
    assert dict(after.records[0].raw_fields)["EXTRA_REVIEWED"] == value
    assert before.semantic_digest != after.semantic_digest


@pytest.mark.parametrize("name", ["", "未经额外身份核验的来源原文"])
def test_full_name_is_preserved_material_text_not_an_unreviewed_identity_pin(name):
    parts = query_documents()
    before = parse_query(**parts)
    for index in (0, 2):
        change_row(parts, index, lambda row: row.update(FULL_NAME=name))
    after = parse_query(**parts)
    assert dict(after.records[0].raw_fields)["FULL_NAME"] == name
    assert before.semantic_digest != after.semantic_digest


@pytest.mark.parametrize("field", ["A_AFTR_TAX_DIV", "ISSUE_VOL", "A_STOCK_VOL", "EXTRA_FIELD"])
def test_all_raw_fields_material_to_two_round_comparison(field):
    parts = query_documents()
    change_row(parts, 2, lambda row: row.update({field: "changed"}))
    rejected(parts)


def test_first_page_stable_second_page_drift_rejects_entire_listing():
    parts = query_documents()
    change_row(parts, 3, lambda row: row.update(A_AFTR_TAX_DIV="changed"))
    rejected(parts)


def test_second_page_global_num_does_not_restart_from_one():
    parts = query_documents()
    change_row(parts, 1, lambda row: row.update(NUM="1"))
    rejected(parts)


def test_extra_entire_page_rounds_cannot_exceed_eight_pages():
    parts = query_documents(40)
    parts["documents"].extend(deepcopy(parts["documents"][:2]))
    rejected(parts)


@pytest.mark.parametrize(
    "change",
    [
        lambda parts: parts["documents"].pop(),
        lambda parts: parts["documents"].append(deepcopy(parts["documents"][0])),
        lambda parts: parts["documents"].__setitem__(1, deepcopy(parts["documents"][0])),
        lambda parts: parts["documents"].reverse(),
        lambda parts: parts["documents"].__setitem__(slice(1, 3), parts["documents"][1:3][::-1]),
    ],
)
def test_exact_two_round_order_no_missing_repeated_or_interleaved_pages(change):
    parts = query_documents()
    change(parts)
    rejected(parts)


@pytest.mark.parametrize("suffix", ["&extra=1", "&COMPANY_CODE=600519", "#fragment", " "])
def test_request_url_identity_cannot_be_widened(suffix):
    parts = query_documents()
    parts["documents"][0]["request_url"] += suffix
    rejected(parts)


@pytest.mark.parametrize(
    "key,value",
    [
        ("total", True),
        ("total", 0),
        ("total", 41),
        ("total", "9"),
        ("total", 9.0),
        ("pageNo", True),
        ("pageNo", 2),
        ("pageCount", 1),
        ("pageCount", 2.0),
        ("pageSize", True),
        ("pageSize", 6),
        ("pageSizeWithOutLimit", 10),
        ("beginPage", True),
        ("endPage", 2),
        ("cacheSize", True),
        ("startDate", "20250101"),
        ("endDate", "20261231"),
        ("sort", "desc"),
        ("searchDate", "2026"),
        ("objectResult", {}),
    ],
)
def test_closed_strict_page_metadata(key, value):
    parts = query_documents()
    change_page(parts, 0, lambda body: body["pageHelp"].update({key: value}))
    rejected(parts)


@pytest.mark.parametrize(
    "key,value",
    [
        ("actionErrors", ["PRIVATE_UPSTREAM"]),
        ("actionMessages", ["secret"]),
        ("fieldErrors", []),
        ("isPagination", True),
        ("jsonCallBack", "callback"),
        ("locale", "zh_CN"),
        ("pageNo", 1),
        ("pageSize", 5),
        ("queryDate", "2026"),
        ("securityCode", "600519"),
        ("sqlId", "OTHER"),
        ("texts", []),
        ("type", None),
        ("validateCode", "x"),
        ("start", 0),
        ("end", 5),
    ],
)
def test_closed_top_metadata_and_no_invented_start_end(key, value):
    parts = query_documents()
    change_page(parts, 0, lambda body: body.update({key: value}))
    rejected(parts)


@pytest.mark.parametrize(
    "change",
    [
        lambda body: body.pop("texts"),
        lambda body: body["pageHelp"].pop("sort"),
        lambda body: body["pageHelp"].update(extra=None),
        lambda body: body["pageHelp"].update(data=[]),
        lambda body: body["result"].pop(),
        lambda body: body["result"].append(deepcopy(body["result"][0])),
    ],
)
def test_missing_or_extra_metadata_and_inexact_page_membership_rejected(change):
    parts = query_documents()
    change_page(parts, 0, change)
    rejected(parts)


@pytest.mark.parametrize(
    "field,value",
    [
        ("COMPANY_CODE", "600518"),
        ("A_STOCK_CODE", "600518"),
        ("COMPANY_ABBR", "other"),
        ("NUM", "01"),
        ("NUM", "2"),
        ("A_REG_DATE", "20261019"),
        ("A_DIV_DATE", "20261021"),
        ("A_DIV_DATE", "20260230"),
        ("A_DIV_DATE", "2026-10-18"),
        ("A_BEFR_TAX_DIV", "NaN"),
        ("A_BEFR_TAX_DIV", "Infinity"),
        ("A_BEFR_TAX_DIV", "0"),
        ("A_BEFR_TAX_DIV", "-1"),
        ("A_BEFR_TAX_DIV", "10000.1"),
        ("A_BEFR_TAX_DIV", "1e2"),
        ("A_BEFR_TAX_DIV", "1.1234567890123"),
        ("A_AFTR_TAX_DIV", None),
        ("EXTRA", {}),
        ("EXTRA", True),
        ("EXTRA", "x" * 1025),
    ],
)
def test_bad_identity_date_num_cash_and_nonbounded_raw_fields(field, value):
    parts = query_documents()
    change_row(parts, 0, lambda row: row.update({field: value}))
    rejected(parts)


def test_missing_original_field_and_unbounded_extra_fields_rejected():
    parts = query_documents()
    change_row(parts, 0, lambda row: row.pop("PRE_CLOSE_PRICE"))
    rejected(parts)
    parts = query_documents()
    change_row(parts, 0, lambda row: row.update({f"EXTRA_{index}": "" for index in range(43)}))
    rejected(parts)


def test_cross_page_date_order_is_checked_before_any_sort():
    parts = query_documents()
    for index in (1, 3):
        change_row(
            parts, index, lambda row: row.update(A_REG_DATE="20261017", A_DIV_DATE="20261018")
        )
    rejected(parts)


@pytest.mark.parametrize(
    "raw",
    [
        b"{}",
        b"{",
        b"\xff",
        b"[]",
        b"NaN",
        b'{"result": [], "result": []}',
    ],
)
def test_invalid_utf8_json_types_duplicates_and_constants_rejected(raw):
    parts = query_documents()
    parts["documents"][0]["body"] = raw
    rejected(parts)


def test_duplicate_original_row_key_rejected_before_json_can_hide_it():
    parts = query_documents()
    raw = parts["documents"][0]["body"]
    parts["documents"][0]["body"] = raw.replace(b'"NUM": "1"', b'"NUM": "1", "NUM": "1"')
    rejected(parts)


def test_nested_json_recursion_is_a_closed_rejection():
    parts = query_documents()
    parts["documents"][0]["body"] = b"[" * 2000 + b"0" + b"]" * 2000
    rejected(parts)


@pytest.mark.parametrize(
    "body",
    [bytearray(b"{}"), "{}", b"", b" " * (MAX_HTTP_BYTES + 1)],
    ids=["mutable", "text", "empty", "oversize"],
)
def test_only_original_bounded_bytes_accepted(body):
    parts = query_documents()
    parts["documents"][0]["body"] = body
    rejected(parts)


def test_total_raw_budget_shared_by_both_rounds_and_boundaries_exact():
    parts = query_documents(40)
    # JSON whitespace is material to the raw byte budget, not the semantic rows.
    for document in parts["documents"]:
        document["body"] += b" " * (32_768 - len(document["body"]))
    batch = parse_query(**parts)
    assert sum(page.raw_size for turn in batch.rounds for page in turn.pages) == MAX_TOTAL_BYTES
    parts["documents"][-1]["body"] += b" "
    rejected(parts)


def test_exact_single_response_byte_limit_is_not_truncation():
    parts = query_documents(1)
    for document in parts["documents"]:
        document["body"] += b" " * (MAX_HTTP_BYTES - len(document["body"]))
    assert parse_query(**parts).total_reported == 1
    parts["documents"][0]["body"] += b" "
    rejected(parts)


@pytest.mark.parametrize(
    "kind",
    [
        "naive_start",
        "naive_source",
        "naive_completed",
        "naive_now",
        "numeric_source",
        "start_after_source",
        "source_regression",
        "source_after_completed",
        "completed_future",
        "parent_over_45",
        "admission_over_120",
        "review_start_2025",
        "review_now_2027",
    ],
)
def test_explicit_chronology_review_and_admission_budgets(kind):
    parts = query_documents()
    if kind == "naive_start":
        parts["started_at"] = START.replace(tzinfo=None)
    elif kind == "naive_source":
        parts["documents"][0]["received_at"] = START.replace(tzinfo=None)
    elif kind == "naive_completed":
        parts["completed_at"] = parts["completed_at"].replace(tzinfo=None)
    elif kind == "naive_now":
        parts["now"] = parts["now"].replace(tzinfo=None)
    elif kind == "numeric_source":
        parts["documents"][0]["received_at"] = START.timestamp()
    elif kind == "start_after_source":
        parts["started_at"] = START + timedelta(seconds=2)
    elif kind == "source_regression":
        parts["documents"][1]["received_at"] = START
    elif kind == "source_after_completed":
        parts["documents"][-1]["received_at"] = parts["completed_at"] + timedelta(microseconds=1)
    elif kind == "completed_future":
        parts["now"] = parts["completed_at"] - timedelta(microseconds=1)
    elif kind == "parent_over_45":
        parts["completed_at"] = parts["now"] = START + timedelta(seconds=45, microseconds=1)
    elif kind == "admission_over_120":
        parts["now"] = parts["completed_at"] + timedelta(seconds=120, microseconds=1)
    elif kind == "review_start_2025":
        parts["started_at"] = datetime(2025, 12, 31, 23, 59, tzinfo=UTC)
    elif kind == "review_now_2027":
        parts["now"] = datetime(2027, 1, 1, tzinfo=UTC)
    rejected(parts)


def test_exact_parent_and_admission_boundaries_and_iso_receipts():
    parts = query_documents()
    for document in parts["documents"]:
        document["received_at"] = document["received_at"].isoformat()
    parts["completed_at"] = START + timedelta(seconds=45)
    parts["now"] = parts["completed_at"] + timedelta(seconds=120)
    assert parse_query(**parts).completed_at == parts["completed_at"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("semantic_digest", "a" * 64),
        ("receipt_digest", "b" * 64),
        ("instrument_id", "XSHG:600518"),
        ("listing_complete_for_query", False),
        ("listing_complete_for_query", 1),
        ("listing_complete_for_query", "true"),
        ("economic_history_complete", "verified"),
        ("ttm_coverage", "verified"),
        ("server_snapshot_atomicity", "verified"),
        ("ttm_cash_per_share", "1"),
        ("ttm_yield", "0.01"),
    ],
)
def test_admission_reconstructs_copies_and_never_promotes_coverage(key, value):
    parts = query_documents()
    batch = parse_query(**parts).model_copy(update={key: value})
    with pytest.raises(StockDistributionQueryRejected):
        admit(batch, now=parts["now"])


@pytest.mark.parametrize("kind", ["raw_field", "page_member", "reordered_rounds", "missing_page"])
def test_constructed_nested_models_cannot_bypass_admission(kind):
    parts = query_documents()
    batch = parse_query(**parts)
    first, second = batch.rounds
    if kind == "raw_field":
        row = first.pages[0].records[0]
        altered = dict(row.raw_fields) | {"EXTRA": "forged"}
        bad_row = row.model_copy(update={"raw_fields": tuple(sorted(altered.items()))})
        page = first.pages[0].model_copy(update={"records": (bad_row, *first.pages[0].records[1:])})
        turn = first.model_copy(update={"pages": (page, *first.pages[1:])})
        forged = batch.model_copy(update={"rounds": (turn, second)})
    elif kind == "page_member":
        page = first.pages[0].model_copy(update={"records": first.pages[0].records[::-1]})
        turn = first.model_copy(update={"pages": (page, *first.pages[1:])})
        forged = batch.model_copy(update={"rounds": (turn, second)})
    elif kind == "reordered_rounds":
        forged = batch.model_copy(update={"rounds": (second, first)})
    else:
        turn = first.model_copy(update={"pages": first.pages[:1]})
        forged = batch.model_copy(update={"rounds": (turn, second)})
    forged = StockDistributionQueryBatch.model_construct(**forged.__dict__)
    with pytest.raises(StockDistributionQueryRejected):
        admit(forged, now=parts["now"])


@pytest.mark.parametrize(
    "kind", ["duplicated_key", "reordered_keys", "non_string", "mutable_value"]
)
def test_admission_revalidates_constructed_original_field_tuples(kind):
    parts = query_documents()
    batch = parse_query(**parts)
    row = batch.records[0]
    fields = list(row.raw_fields)
    if kind == "duplicated_key":
        fields.append(fields[0])
    elif kind == "reordered_keys":
        fields.reverse()
    elif kind == "non_string":
        fields.append(("EXTRA", 1))
    else:
        fields.append(("EXTRA", {}))
    bad = row.model_construct(**(row.__dict__ | {"raw_fields": fields}))
    forged = batch.model_copy(update={"records": (bad, *batch.records[1:])})
    with pytest.raises(StockDistributionQueryRejected):
        admit(forged, now=parts["now"])


@pytest.mark.parametrize("digest", [semantic_digest, receipt_digest])
def test_digest_helpers_revalidate_instead_of_trusting_copied_fields(digest):
    parts = query_documents()
    forged = parse_query(**parts).model_copy(update={"receipt_digest": "f" * 64})
    with pytest.raises(StockDistributionQueryRejected):
        digest(forged)


def test_public_failures_never_echo_source_or_caller_content():
    parts = query_documents()
    change_page(parts, 0, lambda body: body.update(actionErrors=["PRIVATE_UPSTREAM_SECRET"]))
    with pytest.raises(StockDistributionQueryRejected) as caught:
        parse_query(**parts)
    assert "PRIVATE" not in str(caught.value)
    assert caught.value.code == str(caught.value)
