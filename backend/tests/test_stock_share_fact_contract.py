"""Pure model admission, precision and dirty-instance regression boundaries."""

from datetime import date, datetime

import pytest
from pydantic import BaseModel

from laicai.market.stock_share_fact_contract import (
    BOARD_URL,
    REPORT_URL,
    MatchedStockShareFacts,
    ReportedStockShares,
    StockShareCancellationConfirmation,
    received_ticks,
)


def board_data():
    return dict(
        meeting_on="2026-06-11",
        published_on="2026-06-12",
        cancelled_on="2026-05-28",
        prior_total_shares="1252270215",
        cancelled_shares="2188614",
        result_total_shares="1250081601",
        document_url=BOARD_URL,
        document_sha256="a" * 64,
        document_size=144231,
        received_at="2026-10-26T13:35:13.0533521+00:00",
    )


def report_data():
    return dict(
        report_period_start="2026-01-01",
        report_period_end="2026-06-30",
        prior_as_of="2025-12-31",
        prior_total_shares="1252270215",
        reported_cancelled_shares="2188614",
        period_end_total_shares="1250081601",
        main_table_period_end_total="1250081601.00",
        main_table_prior_total="1252270215.00",
        referenced_notice_published_on="2026-05-28",
        document_url=REPORT_URL,
        document_sha256="b" * 64,
        document_size=832321,
        received_at="2026-10-26T13:35:13.2758002Z",
    )


def board(**updates):
    return StockShareCancellationConfirmation.model_validate(board_data() | updates)


def report(**updates):
    return ReportedStockShares.model_validate(report_data() | updates)


def test_closed_facts_keep_dates_quantities_and_original_utc_strings():
    left, right = board(), report()
    result = MatchedStockShareFacts(cancellation=left, report=right)
    assert left.received_at == board_data()["received_at"]
    assert right.received_at == report_data()["received_at"]
    assert type(left.cancelled_on) is date
    assert type(right.period_end_total_shares) is str
    assert right.cancelled_on is right.document_published_on is None
    assert result.purpose == "display_only"
    assert result.share_history_coverage == result.holder_conversion_coverage == "unverified"
    assert left.registration_completion == "unverified"
    assert not hasattr(result, "market_cap_cny")
    assert not hasattr(result, "yield_ttm")


@pytest.mark.parametrize(
    "factory,fields",
    [
        (board, ["prior_total_shares", "cancelled_shares", "result_total_shares"]),
        (report, ["prior_total_shares", "reported_cancelled_shares", "period_end_total_shares"]),
    ],
)
@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        1250081601,
        1250081601.0,
        "0",
        "-1",
        "+1",
        "01",
        "1.0",
        "1e3",
        "1,000",
        "1 ",
        " 1",
        "１２３",
        "1000000000000001",
        "1\n",
    ],
)
def test_integer_share_strings_are_canonical_and_bounded(factory, fields, value):
    for field in fields:
        with pytest.raises(ValueError):
            factory(**{field: value})


@pytest.mark.parametrize(
    "updates",
    [
        {"cancelled_on": "2026-06-12"},
        {"cancelled_on": "2025-12-31"},
        {"cancelled_on": "2026-02-30"},
        {"cancelled_on": "2026-5-28"},
        {"meeting_on": "2026-06-12"},
        {"published_on": "2026-06-13"},
        {"cancelled_on": datetime(2026, 5, 28)},
        {"cancelled_on": True},
        {"received_at": "2026-06-11T15:59:59.9999999Z"},
        {"result_total_shares": "1250081602"},
        {"cancelled_shares": "2188615"},
        {"document_url": REPORT_URL},
        {"document_size": True},
        {"document_size": 1024 * 1024 + 1},
        {"document_sha256": "a" * 64 + "\n"},
        {"confirmation_status": "planned"},
        {"registration_completion": "completed"},
    ],
)
def test_notice_date_source_formula_and_completion_semantics_reject(updates):
    with pytest.raises(ValueError):
        board(**updates)


@pytest.mark.parametrize(
    "updates",
    [
        {"report_period_start": "2025-01-01"},
        {"report_period_end": "2026-07-01"},
        {"prior_as_of": "2026-05-28"},
        {"referenced_notice_published_on": "2026-05-29"},
        {"cancelled_on": "2026-05-28"},
        {"document_published_on": "2026-08-15"},
        {"main_table_period_end_total": "1250081601.01"},
        {"main_table_period_end_total": "1250081601.0"},
        {"main_table_period_end_total": "1250081602.00"},
        {"main_table_prior_total": "1252270216.00"},
        {"main_table_prior_total": 1252270215},
        {"reported_cancelled_shares": "2188615"},
        {"received_at": "2026-06-29T15:59:59.9999999Z"},
        {"document_url": BOARD_URL},
        {"document_size": 2 * 1024 * 1024 + 1},
        {"unit": "yuan"},
        {"share_history_coverage": "complete"},
        {"holder_conversion_coverage": "complete"},
    ],
)
def test_report_reference_date_is_not_actual_cancellation_or_publication(updates):
    with pytest.raises(ValueError):
        report(**updates)


@pytest.mark.parametrize("factory", [board, report])
@pytest.mark.parametrize(
    "key",
    [
        "available_at",
        "market_cap_cny",
        "yield_ttm",
        "payment_status",
        "conversion_ratio",
        "zero_new_issues",
        "financial_permission",
        "extra",
    ],
)
def test_extra_fields_never_smuggle_financial_or_complete_coverage_meaning(factory, key):
    with pytest.raises(ValueError):
        factory(**{key: True})


@pytest.mark.parametrize(
    "factory,model",
    [
        (board, StockShareCancellationConfirmation),
        (report, ReportedStockShares),
    ],
)
def test_actual_instances_revalidate_dirty_dict_extra_overlap_and_unknown_fields(factory, model):
    instance = factory()
    for dirty in (
        instance.model_copy(update={"prior_total_shares": True}),
        instance.model_copy(update={"unreviewed_clause": True}),
    ):
        with pytest.raises(ValueError):
            model.model_validate(dirty)
    dirty = instance.model_copy()
    object.__setattr__(dirty, "__pydantic_extra__", {"prior_total_shares": "1252270215"})
    with pytest.raises(ValueError):
        model.model_validate(dirty)
    missing_default = instance.model_copy()
    del missing_default.__dict__["unit"]
    with pytest.raises(ValueError):
        model.model_validate(missing_default)
    private = instance.model_copy()
    object.__setattr__(private, "__pydantic_private__", {"hidden_clause": "unreviewed"})
    with pytest.raises(ValueError):
        model.model_validate(private)


def test_nested_dirty_instances_and_wrong_model_types_are_revalidated():
    left, right = board(), report()
    clean = MatchedStockShareFacts(cancellation=left, report=right)
    dirty = clean.model_copy(update={"report": right.model_copy(update={"unit": "yuan"})})
    with pytest.raises(ValueError):
        MatchedStockShareFacts.model_validate(dirty)

    class Other(BaseModel):
        pass

    wrong = Other.model_construct(**right.__dict__)
    with pytest.raises(ValueError):
        MatchedStockShareFacts(cancellation=left, report=wrong)


def test_consistent_individual_facts_still_need_cross_source_match():
    right = report(
        prior_total_shares="1252270225",
        period_end_total_shares="1250081611",
        main_table_prior_total="1252270225.00",
        main_table_period_end_total="1250081611.00",
    )
    with pytest.raises(ValueError):
        MatchedStockShareFacts(cancellation=board(), report=right)


def test_100ns_receipt_order_preserves_last_digit_beyond_datetime_microseconds():
    earlier = "2026-10-26T13:35:13.1234566Z"
    later = "2026-10-26T13:35:13.1234567+00:00"
    assert received_ticks(later) - received_ticks(earlier) == 1
    assert received_ticks("2026-10-26T13:35:13Z") == received_ticks(
        "2026-10-26T13:35:13.0000000+00:00"
    )


@pytest.mark.parametrize(
    "clock",
    [
        "2026-10-26T13:35:13+08:00",
        "2026-10-26T13:35:13.12345678Z",
        "2026-10-26 13:35:13Z",
        "2026-02-30T13:35:13Z",
        "1969-12-31T23:59:59Z",
        "2026-10-26T13:35:60Z",
        "2026-10-26T13:35:13Z\n",
        None,
        True,
    ],
)
def test_clock_admission_is_strict_and_closed(clock):
    with pytest.raises(ValueError):
        received_ticks(clock)
