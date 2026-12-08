"""Current metrics come from the same admitted profit row, never a new source read."""

from decimal import Decimal

import pytest
from test_stock_profile_contract import change_sdk, documents, parse

from laicai.market.stock_profile_v3_contract import StockProfileRejected


def test_existing_profit_row_preserves_eps_and_roe_raw_values_and_units():
    value = documents()
    batch = parse(value)
    assert batch.contract == "stock-profile/v3"
    assert batch.parser_version == "600519-display-profile/v3"
    financials = batch.model_dump(mode="json")["financials"]
    assert financials["eps_ttm"] == {"value": "65.142936", "unknown_reason": None}
    assert financials["eps_ttm_unit"] == "yuan_per_share"
    assert financials["roe_average"] == {"value": "0.179543", "unknown_reason": None}
    assert financials["roe_average_unit"] == "ratio"
    assert financials["period_end"] == "2026-06-30"
    assert financials["published_on"] == "2026-08-15"
    assert batch.financials.evidence.received_at == value["profit"]["received_at"]


@pytest.mark.parametrize("amount", ["-0.123456", "0", "0.000000", "123456.123456789012"])
def test_current_metrics_keep_signed_zero_and_exact_decimal_precision(amount):
    value = documents()
    change_sdk(value, "profit", "epsTTM", amount)
    change_sdk(value, "profit", "roeAvg", amount)
    result = parse(value).model_dump(mode="json")["financials"]
    for key in ("eps_ttm", "roe_average"):
        assert result[key] == {"value": amount, "unknown_reason": None}
        assert Decimal(result[key]["value"]) == Decimal(amount)


@pytest.mark.parametrize("missing", ["", "-"])
def test_present_report_missing_metrics_are_not_reported_not_zero(missing):
    value = documents()
    change_sdk(value, "profit", "epsTTM", missing)
    change_sdk(value, "profit", "roeAvg", missing)
    result = parse(value).model_dump(mode="json")["financials"]
    assert result["period_end"] == "2026-06-30"
    for key in ("eps_ttm", "roe_average"):
        assert result[key] == {"value": None, "unknown_reason": "not_reported"}


def test_absent_profit_row_does_not_invent_eps_or_roe():
    value = documents()
    value["profit"]["body"]["rows"] = []
    result = parse(value).model_dump(mode="json")["financials"]
    assert result["period_end"] is result["published_on"] is None
    for key in ("revenue", "net_profit", "eps_ttm", "roe_average"):
        assert result[key] == {"value": None, "unknown_reason": "no_rows"}


@pytest.mark.parametrize("field", ["epsTTM", "roeAvg"])
@pytest.mark.parametrize(
    "bad", ["NaN", "Infinity", "-Infinity", "1e-2", " 0.1", "1.1234567890123", None, 0.1]
)
def test_metrics_are_validated_from_original_sdk_strings_before_publication(field, bad):
    value = documents()
    change_sdk(value, "profit", field, bad)
    with pytest.raises(StockProfileRejected, match="^STOCK_PROFILE_PAYLOAD_INVALID$"):
        parse(value)


@pytest.mark.parametrize("field", ["epsTTM", "roeAvg"])
def test_source_field_omission_is_not_a_reported_missing_value(field):
    value = documents()
    body = value["profit"]["body"]
    index = body["fields"].index(field)
    body["fields"].pop(index)
    body["rows"][0].pop(index)
    with pytest.raises(StockProfileRejected, match="^STOCK_PROFILE_PAYLOAD_INVALID$"):
        parse(value)
