"""Closed non-online registration badges and independently dated MA DTOs."""

from copy import deepcopy
from datetime import datetime, timedelta

import pytest
from analysis_markers_test_support import fixture_case
from market_summaries_test_support import no_external_resources as no_external_resources

from laicai.market import analysis_markers as views
from laicai.market.analysis_marker_contract import AnalysisMarkers


@pytest.fixture
def payload(monkeypatch):
    case = fixture_case(monkeypatch)
    return views.load_markers(case.session, checked_at=case.now)


def test_contract_round_trip_is_exact_and_has_no_runtime_or_account_fields(payload):
    assert AnalysisMarkers.model_validate(payload).model_dump(mode="json") == payload
    for item in payload["items"]:
        assert set(item) == {"instrument", "registered_release_count", "fixed_ma"}
        assert set(item["fixed_ma"]) == {"state", "observation", "quality"}


@pytest.mark.parametrize(
    "change",
    [
        "extra_top",
        "extra_item",
        "extra_ma",
        "extra_observation",
        "extra_quality",
        "capacity",
        "capacity_bool",
        "count_bool",
        "count_float",
        "count_negative",
        "sum_over_200",
        "zero_ttl",
        "long_ttl",
        "future_ma",
        "unavailable_formal",
        "valid_reason",
        "quality_unavailable",
        "quality_wrong_reason",
        "missing_observation",
        "hidden_observation",
        "stock_ma",
        "etf_not_applicable",
        "mixed_scope",
        "item_count",
        "duplicate_instrument",
    ],
)
def test_contract_rejects_unbound_markers_extended_fields_and_fake_counts(payload, change):
    raw = deepcopy(payload)
    etf, stock = raw["items"]
    ma = etf["fixed_ma"]
    if change.startswith("extra_"):
        owner = {
            "extra_top": raw,
            "extra_item": etf,
            "extra_ma": ma,
            "extra_observation": ma["observation"],
            "extra_quality": ma["quality"],
        }[change]
        owner["unrecognized"] = "not a public extension"
    elif change == "capacity":
        raw["capacity"] = 201
    elif change == "capacity_bool":
        raw["capacity"] = True
    elif change == "count_bool":
        etf["registered_release_count"] = False
    elif change == "count_float":
        etf["registered_release_count"] = 0.0
    elif change == "count_negative":
        etf["registered_release_count"] = -1
    elif change == "sum_over_200":
        etf["registered_release_count"], stock["registered_release_count"] = 200, 1
    elif change == "zero_ttl":
        raw["expires_at"] = raw["checked_at"]
    elif change == "long_ttl":
        raw["expires_at"] = (
            datetime.fromisoformat(raw["checked_at"]) + timedelta(seconds=61)
        ).isoformat()
    elif change == "future_ma":
        ma["observation"]["observed_at"] = raw["expires_at"]
    elif change == "unavailable_formal":
        ma["observation"].update(status="unavailable", reason_code="INSUFFICIENT_SAMPLES")
    elif change == "valid_reason":
        ma["observation"]["reason_code"] = "INSUFFICIENT_SAMPLES"
    elif change == "quality_unavailable":
        ma["quality"] = {"status": "unavailable", "reason_code": "NOT_COLLECTED"}
    elif change == "quality_wrong_reason":
        ma["quality"] = {"status": "latest_completed", "reason_code": "CALENDAR_COVERAGE_ENDED"}
    elif change == "missing_observation":
        ma["observation"] = None
    elif change == "hidden_observation":
        ma["state"] = "not_permitted"
    elif change == "stock_ma":
        stock["fixed_ma"] = ma
    elif change == "etf_not_applicable":
        ma.update(state="not_applicable", observation=None, quality=None)
    elif change == "mixed_scope":
        raw["scope"] = "real"
    elif change == "item_count":
        raw["items"].pop()
    elif change == "duplicate_instrument":
        stock["instrument"]["id"] = etf["instrument"]["id"]
    with pytest.raises(ValueError):
        AnalysisMarkers.model_validate(raw)
