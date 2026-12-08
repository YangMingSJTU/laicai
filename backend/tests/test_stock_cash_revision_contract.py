"""Synthetic pure contracts: no original artifacts, source IO or event admission."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal, Inexact, Rounded, localcontext

import pytest

from laicai.market.stock_cash_notice_contract import (
    ANNUAL_SOURCE_URLS,
    INTERIM_SOURCE_URL,
    StockCashNotice,
)
from laicai.market.stock_cash_revision_contract import (
    ERROR_CODES,
    MAX_DOCUMENT_BYTES,
    MAX_SHARES,
    SOURCE_URL,
    MatchedCashRevision,
    StockCashRevision,
    StockCashRevisionRejected,
    match_notice,
)


def revision_data(**updates):
    return {
        "notice_id": "临2026-022",
        "published_on": date(2026, 6, 3),
        "fiscal_year": 2025,
        "fiscal_period": "annual",
        "prior_basis_on": date(2026, 3, 31),
        "board_approved_on": date(2026, 4, 15),
        "cancellation_on": date(2026, 5, 28),
        "original_cash_per_share": "27.993",
        "original_total_shares": 1252270215,
        "original_excluded_shares": 794176,
        "original_eligible_shares": 1251476039,
        "original_intended_total_cash": "35032568759.73",
        "cancelled_shares": 2188614,
        "adjusted_cash_per_share": "28.02423",
        "adjusted_total_shares": 1250081601,
        "adjusted_excluded_shares": 0,
        "adjusted_eligible_shares": 1250081601,
        "adjusted_rounded_total_cash": "35032574305.19",
        "document_url": SOURCE_URL,
        "document_sha256": "a" * 64,
        "document_size": 94853,
        "received_at": "2026-10-23T13:11:12.1234567Z",
    } | updates


def notice_data(**updates):
    return {
        "notice_id": "临2026-027",
        "published_on": date(2026, 6, 22),
        "fiscal_year": 2025,
        "fiscal_period": "annual",
        "scheduled_record_date": date(2026, 6, 25),
        "scheduled_ex_date": date(2026, 6, 26),
        "scheduled_payment_date": date(2026, 6, 26),
        "gross_cash_per_ex_date_share": "28.02423",
        "differential_distribution": False,
        "document_url": ANNUAL_SOURCE_URLS[0],
        "document_sha256": "b" * 64,
        "document_size": 123456,
        "received_at": "2026-10-23T13:11:13.7654321Z",
    } | updates


def revision(**updates):
    return StockCashRevision.model_validate(revision_data(**updates))


def notice(**updates):
    return StockCashNotice.model_validate(notice_data(**updates))


def test_revision_keeps_distinct_exact_cash_totals_and_unverified_semantics():
    result = StockCashRevision.model_validate(revision_data())
    assert result.original_intended_total_cash == "35032568759.73"
    assert result.adjusted_rounded_total_cash == "35032574305.19"
    assert result.received_at == "2026-10-23T13:11:12.1234567Z"
    assert result.implementation_status == result.payment_status == "unverified"
    assert result.economic_coverage == "unverified"
    assert result.terms_status == "revision_notice"
    assert result.cash_unit == "yuan_per_share"
    assert result.cancelled_shares > result.original_excluded_shares
    assert (
        result.original_eligible_shares - result.cancelled_shares != result.adjusted_eligible_shares
    )
    assert result.original_intended_total_cash != result.adjusted_rounded_total_cash
    assert set(result.model_dump()) == set(revision_data()) | {
        "contract",
        "source_id",
        "parser_version",
        "instrument_id",
        "issuer_name",
        "currency",
        "cash_unit",
        "terms_status",
        "implementation_status",
        "payment_status",
        "economic_coverage",
    }
    for forbidden in (
        "available_at",
        "implemented_on",
        "conversion_ratio",
        "event_id",
        "yield_ratio",
        "source_admission",
    ):
        assert not hasattr(result, forbidden)


ROUNDING_CASES = [
    # Original product is 1.005: round to cents before deriving the new rate.
    {
        "original_cash_per_share": "0.335",
        "original_total_shares": 4,
        "original_excluded_shares": 1,
        "original_eligible_shares": 3,
        "original_intended_total_cash": "1.01",
        "cancelled_shares": 1,
        "adjusted_cash_per_share": "0.33667",
        "adjusted_total_shares": 3,
        "adjusted_excluded_shares": 0,
        "adjusted_eligible_shares": 3,
        "adjusted_rounded_total_cash": "1.01",
    },
    # 1.01 / 2000 = 0.000505, HALF_UP to five digits, not HALF_EVEN.
    {
        "original_cash_per_share": "0.01",
        "original_total_shares": 2001,
        "original_excluded_shares": 1900,
        "original_eligible_shares": 101,
        "original_intended_total_cash": "1.01",
        "cancelled_shares": 1,
        "adjusted_cash_per_share": "0.00051",
        "adjusted_total_shares": 2000,
        "adjusted_excluded_shares": 0,
        "adjusted_eligible_shares": 2000,
        "adjusted_rounded_total_cash": "1.02",
    },
    # The new product is 1.005: the final independent cents step is HALF_UP.
    {
        "original_cash_per_share": "0.001",
        "original_total_shares": 1501,
        "original_excluded_shares": 501,
        "original_eligible_shares": 1000,
        "original_intended_total_cash": "1",
        "cancelled_shares": 1,
        "adjusted_cash_per_share": "0.00067",
        "adjusted_total_shares": 1500,
        "adjusted_excluded_shares": 0,
        "adjusted_eligible_shares": 1500,
        "adjusted_rounded_total_cash": "1.01",
    },
]


@pytest.mark.parametrize("updates", ROUNDING_CASES)
def test_three_independent_rounding_steps_allow_consistent_synthetic_amounts(updates):
    result = revision(**updates)
    assert result.original_intended_total_cash == updates["original_intended_total_cash"]
    assert result.adjusted_cash_per_share == updates["adjusted_cash_per_share"]
    assert result.adjusted_rounded_total_cash == updates["adjusted_rounded_total_cash"]
    match_notice(result, notice(gross_cash_per_ex_date_share=result.adjusted_cash_per_share))


@pytest.mark.parametrize(
    "case,updates",
    [
        (0, {"original_intended_total_cash": "1"}),
        (0, {"original_intended_total_cash": "1.005"}),
        (0, {"adjusted_cash_per_share": "0.335", "adjusted_rounded_total_cash": "1.01"}),
        (0, {"adjusted_cash_per_share": "0.33666"}),
        (1, {"adjusted_cash_per_share": "0.0005", "adjusted_rounded_total_cash": "1"}),
        (1, {"adjusted_rounded_total_cash": "1.01"}),
        (2, {"adjusted_rounded_total_cash": "1"}),
        (2, {"adjusted_rounded_total_cash": "1.005"}),
    ],
)
def test_truncation_bankers_rounding_and_combined_steps_reject(case, updates):
    with pytest.raises(ValueError):
        revision(**(ROUNDING_CASES[case] | updates))


def test_fraction_relations_ignore_hostile_decimal_context():
    with localcontext() as context:
        context.prec = 1
        context.traps[Inexact] = True
        context.traps[Rounded] = True
        result = revision()
        assert match_notice(result, notice()).revision == result
        for updates in ROUNDING_CASES:
            assert revision(**updates).adjusted_cash_per_share == updates["adjusted_cash_per_share"]


@pytest.mark.parametrize(
    "updates",
    [
        {"original_cash_per_share": "27.994"},
        {"original_intended_total_cash": "35032568759.727"},
        {"original_intended_total_cash": "35032568759.74"},
        {"adjusted_cash_per_share": "28.02424"},
        {"adjusted_rounded_total_cash": "35032574305.18"},
        {"adjusted_rounded_total_cash": "35032568759.73"},
        {"original_total_shares": 1252270216},
        {"original_excluded_shares": 794175},
        {"original_eligible_shares": 1251476038},
        {"cancelled_shares": 2188613},
        {"adjusted_total_shares": 1250081600},
        {"adjusted_excluded_shares": 1, "adjusted_eligible_shares": 1250081600},
        {"adjusted_eligible_shares": 1250081600},
        {"adjusted_eligible_shares": 1249287425},
        {"original_excluded_shares": 1252270216},
        {"cancelled_shares": 1252270215},
    ],
)
def test_exact_share_and_cash_relationships_reject(updates):
    with pytest.raises(ValueError):
        revision(**updates)


@pytest.mark.parametrize(
    "field",
    [
        "original_cash_per_share",
        "original_intended_total_cash",
        "adjusted_cash_per_share",
        "adjusted_rounded_total_cash",
    ],
)
@pytest.mark.parametrize(
    "value",
    [
        1,
        1.0,
        True,
        Decimal("1"),
        None,
        "0",
        "-0",
        "-1",
        "+1",
        "01",
        "1.0",
        "1e0",
        "1,000",
        " 1",
        "1 ",
        "１",
        ".5",
        "5.",
        "NaN",
        "Infinity",
        "0.123456789",
        "1" * 1000,
    ],
)
def test_money_requires_bounded_canonical_original_strings(field, value):
    with pytest.raises(ValueError):
        revision(**{field: value})


SHARE_FIELDS = [
    "original_total_shares",
    "original_excluded_shares",
    "original_eligible_shares",
    "cancelled_shares",
    "adjusted_total_shares",
    "adjusted_excluded_shares",
    "adjusted_eligible_shares",
]


@pytest.mark.parametrize("field", SHARE_FIELDS)
@pytest.mark.parametrize("value", [True, 1.0, "1", Decimal("1"), -1, MAX_SHARES + 1])
def test_shares_are_bounded_strict_integers(field, value):
    with pytest.raises(ValueError):
        revision(**{field: value})


@pytest.mark.parametrize(
    "updates",
    [
        {"prior_basis_on": "2026-04-16"},
        {"board_approved_on": "2026-05-29"},
        {"cancellation_on": "2026-06-04"},
        {"published_on": "2026-06-04"},
        {"prior_basis_on": "2026-02-30"},
        {"prior_basis_on": "2026-3-31"},
        {"prior_basis_on": datetime(2026, 3, 31, tzinfo=UTC)},
        {"prior_basis_on": "2026-03-31T00:00:00Z"},
        {"prior_basis_on": 20260331},
        {"received_at": "2026-06-02T15:59:59.9999999Z"},
        {"received_at": "2026-10-23T13:11:12.12345678Z"},
        {"received_at": "2026-10-23T13:11:12+08:00"},
        {"received_at": "2026-10-23T13:11:12"},
        {"received_at": "2026-10-23 13:11:12Z"},
        {"received_at": datetime(2026, 10, 23, tzinfo=UTC)},
        {"received_at": "2026-10-32T00:00:00Z"},
    ],
)
def test_date_chain_and_original_receipt_clock_reject(updates):
    with pytest.raises(ValueError):
        revision(**updates)


def test_date_chain_allows_equal_dates_and_original_seven_digits():
    result = revision(
        prior_basis_on="2026-06-03",
        board_approved_on="2026-06-03",
        cancellation_on="2026-06-03",
        published_on="2026-06-03",
        received_at="2026-06-02T16:00:00.1234567+00:00",
    )
    assert result.prior_basis_on == result.cancellation_on == date(2026, 6, 3)
    assert result.received_at == "2026-06-02T16:00:00.1234567+00:00"


@pytest.mark.parametrize("field", ["prior_basis_on", "board_approved_on", "cancellation_on"])
def test_reviewed_2026_revision_does_not_admit_an_earlier_business_year(field):
    data = {
        "prior_basis_on": date(2025, 3, 31),
        "board_approved_on": date(2025, 4, 15),
        "cancellation_on": date(2025, 5, 28),
    }
    # Keep the date chain ordered so that the year boundary is independently
    # tested, rather than rejected merely by a later/earlier adjacent date.
    fields = ["prior_basis_on", "board_approved_on", "cancellation_on"]
    updates = {key: data[key] for key in fields[: fields.index(field) + 1]}
    with pytest.raises(ValueError):
        revision(**updates)


def test_exact_bounded_maximum_cash_and_share_counts_are_not_truncated():
    result = revision(
        original_cash_per_share="1000",
        original_total_shares=MAX_SHARES,
        original_excluded_shares=0,
        original_eligible_shares=MAX_SHARES,
        original_intended_total_cash="1000000000000000000",
        cancelled_shares=1,
        adjusted_cash_per_share="1000",
        adjusted_total_shares=MAX_SHARES - 1,
        adjusted_eligible_shares=MAX_SHARES - 1,
        adjusted_rounded_total_cash="999999999999999000",
    )
    assert result.original_intended_total_cash == "1000000000000000000"


@pytest.mark.parametrize(
    "updates",
    [
        {"contract": "stock-cash-revision-notice/v2"},
        {"source_id": "another-source/v1"},
        {"parser_version": "600519-cash-revision/v2"},
        {"instrument_id": "XSHG:600518"},
        {"issuer_name": "贵州茅台"},
        {"notice_id": "临2026-023"},
        {"fiscal_year": 2024},
        {"fiscal_year": 2025.0},
        {"fiscal_period": "interim"},
        {"currency": "USD"},
        {"cash_unit": "yuan_per_10_shares"},
        {"terms_status": "implementation_notice"},
        {"implementation_status": "implemented"},
        {"payment_status": "paid"},
        {"economic_coverage": "complete"},
        {"document_url": SOURCE_URL + "?x=1"},
        {"document_url": SOURCE_URL.replace("https://", "http://")},
        {"document_url": ANNUAL_SOURCE_URLS[0]},
        {"document_sha256": "A" * 64},
        {"document_sha256": "a" * 63},
        {"document_sha256": 123},
        {"document_size": True},
        {"document_size": 94853.0},
        {"document_size": 0},
        {"document_size": MAX_DOCUMENT_BYTES + 1},
        {"available_at": "2026-06-03T00:00:00Z"},
        {"implemented_on": "2026-06-26"},
        {"conversion_ratio": "1.1"},
    ],
)
def test_reviewed_identity_receipt_and_unverified_boundary_reject(updates):
    with pytest.raises(ValueError):
        revision(**updates)


def test_json_roundtrip_frozen_and_bounded_document_size():
    result = revision(document_size=MAX_DOCUMENT_BYTES)
    assert StockCashRevision.model_validate_json(result.model_dump_json()) == result
    assert result.model_config["revalidate_instances"] == "always"
    with pytest.raises(ValueError):
        result.adjusted_cash_per_share = "28"


def test_match_preserves_two_full_original_receipts_and_no_admission():
    original_revision, original_notice = revision(), notice()
    result = match_notice(original_revision, original_notice)
    assert result.revision.model_dump() == original_revision.model_dump()
    assert result.notice.model_dump() == original_notice.model_dump()
    assert result.revision.received_at == "2026-10-23T13:11:12.1234567Z"
    assert result.notice.received_at == "2026-10-23T13:11:13.7654321Z"
    assert result.revision.document_sha256 != result.notice.document_sha256
    assert result.revision.document_size != result.notice.document_size
    assert set(result.model_dump()) == {"revision", "notice"}
    assert (
        result.revision.implementation_status == result.notice.implementation_status == "unverified"
    )
    assert result.revision.payment_status == result.notice.payment_status == "unverified"
    assert result.revision.economic_coverage == result.notice.economic_coverage == "unverified"
    with pytest.raises(ValueError):
        result.notice = original_notice
    assert not hasattr(result, "available_at")
    assert not hasattr(result, "event")
    assert MatchedCashRevision.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("url", ANNUAL_SOURCE_URLS)
def test_match_allows_each_reviewed_final_notice_url(url):
    assert match_notice(revision(), notice(document_url=url)).notice.document_url == url


def test_same_amount_different_valid_interim_notice_is_not_the_final_notice():
    interim = notice(
        notice_id="临2025-053",
        published_on="2025-12-11",
        fiscal_period="interim",
        scheduled_record_date="2025-12-18",
        scheduled_ex_date="2025-12-19",
        scheduled_payment_date="2025-12-19",
        document_url=INTERIM_SOURCE_URL,
    )
    with pytest.raises(StockCashRevisionRejected, match="^STOCK_CASH_REVISION_NOTICE_MISMATCH$"):
        match_notice(revision(), interim)


def test_match_rejects_valid_final_notice_with_different_gross():
    with pytest.raises(StockCashRevisionRejected):
        match_notice(revision(), notice(gross_cash_per_ex_date_share="28.02424"))


@pytest.mark.parametrize(
    "updates",
    [
        {"original_cash_per_share": "27"},
        {"adjusted_cash_per_share": "28"},
        {"original_total_shares": True},
        {"adjusted_total_shares": 1250081602},
        {"published_on": date(2026, 6, 23)},
        {"received_at": "not-a-clock"},
        {"document_size": True},
        {"fiscal_year": 2025.0},
        {"implementation_status": "implemented"},
        {"economic_coverage": "complete"},
        {"available_at": "2026-06-03T00:00:00Z"},
        {"arbitrary_field": "secret arbitrary text"},
    ],
)
def test_revision_copied_and_constructed_pollution_is_revalidated(updates):
    clean = revision()
    forged_copy = clean.model_copy(update=updates)
    forged_construct = StockCashRevision.model_construct(**(clean.model_dump() | updates))
    for forged in (forged_copy, forged_construct):
        # construct(extra=forbid) discards unknown keys; copied extras must not
        # disappear through model_dump at a trust boundary.
        if (
            all(key not in StockCashRevision.model_fields for key in updates)
            and forged is forged_construct
        ):
            continue
        with pytest.raises(ValueError):
            StockCashRevision.model_validate(forged)
        with pytest.raises(StockCashRevisionRejected):
            match_notice(forged, notice())


@pytest.mark.parametrize(
    "updates",
    [
        {"notice_id": "临2026-028"},
        {"instrument_id": "XSHG:600518"},
        {"issuer_name": "other"},
        {"fiscal_year": 2025.0},
        {"fiscal_year": 2024},
        {"fiscal_period": "interim"},
        {"published_on": date(2026, 6, 3)},
        {"published_on": date(2026, 6, 2)},
        {"currency": "USD"},
        {"cash_unit": "yuan_per_10_shares"},
        {"gross_cash_per_ex_date_share": "28.024230"},
        {"differential_distribution": True},
        {"implementation_status": "implemented"},
        {"payment_status": "paid"},
        {"economic_coverage": "complete"},
        {"document_url": ANNUAL_SOURCE_URLS[0] + "?x=1"},
        {"document_sha256": "bad"},
        {"document_size": True},
        {"received_at": "not-a-clock"},
        {"available_at": "2026-06-26T00:00:00Z"},
        {"arbitrary_field": "secret arbitrary text"},
    ],
)
def test_match_revalidates_legacy_notice_copy_including_dropped_extra_fields(updates):
    forged = notice().model_copy(update=updates)
    with pytest.raises(StockCashRevisionRejected) as error:
        match_notice(revision(), forged)
    assert str(error.value) == "STOCK_CASH_REVISION_NOTICE_MISMATCH"
    assert "secret" not in str(error.value)


def test_match_revalidates_legacy_notice_constructed_and_missing_required_fields():
    for forged in (
        StockCashNotice.model_construct(**(notice().model_dump() | {"document_size": True})),
        StockCashNotice.model_construct(),
    ):
        with pytest.raises(StockCashRevisionRejected):
            match_notice(revision(), forged)
    with pytest.raises(StockCashRevisionRejected):
        match_notice(StockCashRevision.model_construct(), notice())


@pytest.mark.parametrize("field", ["revision", "notice"])
def test_matched_wrapper_revalidates_nested_copies_on_every_entry(field):
    result = match_notice(revision(), notice())
    forged_nested = getattr(result, field).model_copy(update={"available_at": "invented"})
    forged = result.model_copy(update={field: forged_nested})
    with pytest.raises(ValueError):
        MatchedCashRevision.model_validate(forged)
    inputs = {"revision": result.revision, "notice": result.notice} | {field: forged_nested}
    with pytest.raises(ValueError):
        MatchedCashRevision(**inputs)


def test_matched_wrapper_forbids_own_copied_permissions():
    result = match_notice(revision(), notice())
    with pytest.raises(ValueError):
        MatchedCashRevision.model_validate(result.model_copy(update={"source_admitted": True}))
    with pytest.raises(ValueError):
        MatchedCashRevision.model_validate(result.model_dump() | {"event_id": "invented"})


@pytest.mark.parametrize("which", ["revision", "notice"])
@pytest.mark.parametrize("value", [None, {}, "not-a-model", 1])
def test_match_requires_the_two_explicit_parsed_models(which, value):
    inputs = {"revision": revision(), "notice": notice()} | {which: value}
    with pytest.raises(StockCashRevisionRejected):
        match_notice(**inputs)


def test_model_extra_storage_cannot_override_admitted_fields():
    forged = revision()
    object.__setattr__(forged, "__pydantic_extra__", {"fiscal_year": 2025})
    with pytest.raises(ValueError):
        StockCashRevision.model_validate(forged)
    with pytest.raises(StockCashRevisionRejected):
        match_notice(forged, notice())


@pytest.mark.parametrize("code", sorted(ERROR_CODES))
def test_rejection_codes_are_closed(code):
    rejected = StockCashRevisionRejected(code)
    assert rejected.code == str(rejected) == code


@pytest.mark.parametrize("code", ["raw source text", "", None, 123, True, [], {}])
def test_unknown_rejection_diagnostics_are_never_rendered(code):
    assert str(StockCashRevisionRejected(code)) == "STOCK_CASH_REVISION_INPUT_INVALID"


def test_model_json_is_terms_only_not_cash_event_admission():
    result = match_notice(revision(), notice())
    payload = json.loads(result.model_dump_json())
    assert payload["revision"]["published_on"] == "2026-06-03"
    assert payload["notice"]["published_on"] == "2026-06-22"
    assert payload["revision"]["received_at"].endswith("1234567Z")
    assert payload["notice"]["received_at"].endswith("7654321Z")
    assert set(payload) == {"revision", "notice"}
