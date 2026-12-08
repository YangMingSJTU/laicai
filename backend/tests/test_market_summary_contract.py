"""The pure list DTO is closed, arithmetic exact, and times independently named."""

from copy import deepcopy
from datetime import timedelta

import pytest
from market_summaries_test_support import example
from market_summaries_test_support import no_external_resources as no_external_resources

from laicai.market import summaries
from laicai.market.summary_contract import MarketSummaries


@pytest.fixture
def payload(monkeypatch):
    case = example()
    monkeypatch.setattr(summaries, "configured_instruments", lambda: case.configured)
    return summaries.load_summaries(case.session, checked_at=case.now)


def test_typed_round_trip_preserves_all_precise_original_wire_fields(payload):
    assert MarketSummaries.model_validate(payload).model_dump(mode="json") == payload


@pytest.mark.parametrize(
    "change",
    [
        "extra_top",
        "extra_item",
        "extra_identity",
        "extra_quote",
        "extra_comparison",
        "extra_quality",
        "extra_anchor",
        "zero_ttl",
        "long_ttl",
        "future_receipt",
        "float_price",
        "zero_price",
        "exponent_price",
        "plus_change",
        "negative_zero",
        "percent_float",
        "negative_zero_percent",
        "bad_percent",
        "bad_direction",
        "stock_baseline_date",
        "etf_baseline_date",
        "stock_unit",
        "stock_completed",
        "etf_recorded",
        "wrong_kind",
        "bool_ordinal",
        "unsafe_ordinal",
        "wrong_quality",
        "null_ready",
        "ready_reason",
        "missing_reason",
        "price_on_missing",
        "identity_asset",
        "identity_currency",
        "item_count",
        "duplicate_identity",
    ],
)
def test_contract_rejects_inconsistent_or_extended_projection(payload, change):
    from datetime import datetime

    raw = deepcopy(payload)
    etf, stock = raw["items"]
    quote = stock["quote"]
    if change.startswith("extra_"):
        owner = {
            "extra_top": raw,
            "extra_item": stock,
            "extra_identity": stock["instrument"],
            "extra_quote": quote,
            "extra_comparison": quote["comparison"],
            "extra_quality": stock["quality"],
            "extra_anchor": quote["anchors"],
        }[change]
        owner["unexpected"] = "unrecognized"
    elif change == "zero_ttl":
        raw["expires_at"] = raw["checked_at"]
    elif change == "long_ttl":
        raw["expires_at"] = (
            datetime.fromisoformat(raw["checked_at"]) + timedelta(seconds=61)
        ).isoformat()
    elif change == "future_receipt":
        quote["recorded_at"] = raw["expires_at"]
    elif change == "float_price":
        quote["price"] = 101.0
    elif change == "zero_price":
        quote["price"] = "0"
    elif change == "exponent_price":
        quote["price"] = "1.01e2"
    elif change == "plus_change":
        quote["comparison"]["change"] = "+1"
    elif change == "negative_zero":
        quote["comparison"]["change"] = "-0"
    elif change == "percent_float":
        quote["comparison"]["change_percent"] = 1.0
    elif change == "negative_zero_percent":
        quote["comparison"]["change_percent"] = "-0.00"
    elif change == "bad_percent":
        quote["comparison"]["change_percent"] = "0.99"
    elif change == "bad_direction":
        quote["comparison"]["direction"] = "flat"
    elif change == "stock_baseline_date":
        quote["comparison"]["reference_date"] = "2026-10-20"
    elif change == "etf_baseline_date":
        etf["quote"]["comparison"]["reference_date"] = etf["quote"]["trading_date"]
    elif change == "stock_unit":
        quote["unit"] = "fund_unit"
    elif change == "stock_completed":
        quote["completed_at"] = quote["received_at"]
    elif change == "etf_recorded":
        etf["quote"]["recorded_at"] = raw["checked_at"]
    elif change == "wrong_kind":
        quote["anchors"]["kind"] = "etf_snapshot"
    elif change == "bool_ordinal":
        quote["anchors"]["receipt_ordinal"] = True
    elif change == "unsafe_ordinal":
        quote["anchors"]["receipt_ordinal"] = 9_007_199_254_740_992
    elif change == "wrong_quality":
        stock["quality"]["reason_code"] = "NOT_COLLECTED"
    elif change == "null_ready":
        stock["quote"] = None
    elif change == "ready_reason":
        stock["reason_code"] = "MARKET_SUMMARY_NOT_COLLECTED"
    elif change == "missing_reason":
        stock.update(availability="not_collected", quote=None)
    elif change == "price_on_missing":
        stock.update(availability="not_collected", reason_code="MARKET_SUMMARY_NOT_COLLECTED")
    elif change == "identity_asset":
        stock["instrument"]["asset_type"] = "etf"
    elif change == "identity_currency":
        stock["instrument"]["currency"] = "USD"
    elif change == "item_count":
        raw["items"].pop()
    elif change == "duplicate_identity":
        stock["instrument"]["id"] = etf["instrument"]["id"]
    with pytest.raises(ValueError):
        MarketSummaries.model_validate(raw)
