"""Independent v3 financial admission, receipt identity and historical isolation."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from stock_profile_semantics_support import versioned_batch
from stock_profile_v3_test_support import NOW, batch

from laicai.market import stock_profile_v3_contract as current
from laicai.market.distribution_contract import digest

METRICS = ("eps_ttm", "roe_average")
NEW_KEYS = (*METRICS, "eps_ttm_unit", "roe_average_unit")
PATHS = (
    ("company", "evidence"),
    ("company", "identity_evidence"),
    ("shares", "evidence"),
    ("quote", "evidence"),
    ("financials", "evidence"),
    ("industry", "evidence"),
    ("distributions", "evidence"),
)


def test_v3_roundtrip_preserves_one_report_and_all_seven_original_evidence_ids():
    value = batch()
    raw = value.model_dump(mode="json")
    assert current.admit(raw, now=NOW) == value
    assert current.admit(value, now=NOW) == value
    assert current.StockProfileBatch.model_validate_json(value.model_dump_json()) == value
    assert raw["contract"] == "stock-profile/v3"
    assert raw["financials"]["eps_ttm_unit"] == "yuan_per_share"
    assert raw["financials"]["roe_average_unit"] == "ratio"
    assert len(PATHS) == 7
    for section, key in PATHS:
        assert raw[section][key]["parser_version"] == current.PARSER_VERSION
        assert raw[section][key]["source_id"].endswith("/v1")
    assert value.distributions.ttm_yield.unknown_reason == "coverage_unverified"
    assert all(row.status == "reported" for row in value.distributions.records)


@pytest.mark.parametrize("field", NEW_KEYS)
def test_every_new_financial_field_is_required_even_for_empty_report(field):
    for value in (batch(), batch(no_rows=True)):
        raw = value.model_dump(mode="json")
        raw["financials"].pop(field)
        with pytest.raises(current.StockProfileRejected):
            current.admit(raw, now=NOW)


@pytest.mark.parametrize(
    ("field", "wrong"),
    [
        ("eps_ttm_unit", "yuan"),
        ("eps_ttm_unit", "percent"),
        ("roe_average_unit", "percent"),
        ("roe_average_unit", "annualized_ratio"),
        ("roe_average_unit", None),
    ],
)
def test_metric_units_cannot_be_guessed_or_rescaled(field, wrong):
    raw = batch().model_dump(mode="json")
    raw["financials"][field] = wrong
    with pytest.raises(current.StockProfileRejected):
        current.admit(raw, now=NOW)


@pytest.mark.parametrize("key", METRICS)
@pytest.mark.parametrize(
    "bad",
    ["NaN", "Infinity", "-Infinity", "1e-2", " 0.1", "+1", 0.1, 0, True, "1.1234567890123"],
)
def test_metrics_reject_nonfinite_coerced_or_out_of_contract_precision(key, bad):
    raw = batch().model_dump(mode="json")
    raw["financials"][key]["value"] = bad
    with pytest.raises(current.StockProfileRejected):
        current.admit(raw, now=NOW)


@pytest.mark.parametrize("key", METRICS)
@pytest.mark.parametrize("reason", ["no_rows", "coverage_unverified", "tax_treatment_varies"])
def test_present_report_cannot_claim_unrelated_unknown_reason(key, reason):
    raw = batch().model_dump(mode="json")
    raw["financials"][key] = {"value": None, "unknown_reason": reason}
    with pytest.raises(current.StockProfileRejected):
        current.admit(raw, now=NOW)


@pytest.mark.parametrize("key", METRICS)
@pytest.mark.parametrize(
    "number",
    [{"value": "0", "unknown_reason": None}, {"value": None, "unknown_reason": "not_reported"}],
)
def test_empty_report_requires_no_rows_for_each_new_metric(key, number):
    raw = batch(no_rows=True).model_dump(mode="json")
    raw["financials"][key] = number
    with pytest.raises(current.StockProfileRejected):
        current.admit(raw, now=NOW)


@pytest.mark.parametrize("key", METRICS)
def test_unknown_value_and_reason_are_mutually_exclusive(key):
    for number in (
        {"value": "0", "unknown_reason": "not_reported"},
        {"value": None, "unknown_reason": None},
    ):
        raw = batch().model_dump(mode="json")
        raw["financials"][key] = number
        with pytest.raises(current.StockProfileRejected):
            current.admit(raw, now=NOW)


@pytest.mark.parametrize("path", [None, *PATHS])
@pytest.mark.parametrize("version", ["v1", "v2"])
def test_current_batch_cannot_mix_historical_evidence_generations(path, version):
    raw = batch().model_dump(mode="json")
    target = raw if path is None else raw[path[0]][path[1]]
    target["parser_version"] = f"600519-display-profile/{version}"
    with pytest.raises(current.StockProfileRejected):
        current.admit(raw, now=NOW)


@pytest.mark.parametrize("version", [1, 2])
def test_historical_inputs_cannot_be_upgraded_by_current_admission(version):
    value = versioned_batch(version)
    with pytest.raises(current.StockProfileRejected):
        current.admit(value, now=NOW)
    with pytest.raises(current.StockProfileRejected):
        current.admit(value.model_dump(mode="json"), now=NOW)


def test_receipt_and_content_identities_bind_metrics_units_and_original_report_evidence():
    value = batch()
    expected = digest(
        {
            "contract": "stock-profile-receipt/v3",
            "snapshot_id": current.semantic_digest(value),
            "payload": value.model_dump(mode="json"),
        }
    )
    assert current.receipt_id(value) == expected
    later = batch(minutes=1)
    assert current.semantic_digest(later) == current.semantic_digest(value)
    assert current.evidence_digest(later) == current.evidence_digest(value)
    assert current.receipt_id(later) != current.receipt_id(value)
    for metric in METRICS:
        raw = value.model_dump(mode="json")
        raw["financials"][metric]["value"] = "0"
        changed = current.admit(raw, now=NOW)
        assert current.semantic_digest(changed) != current.semantic_digest(value)
        assert current.evidence_digest(changed) != current.evidence_digest(value)
    raw = value.model_dump(mode="json")
    raw["financials"]["evidence"]["body_sha256"] = "a" * 64
    changed = current.admit(raw, now=NOW)
    assert current.semantic_digest(changed) == current.semantic_digest(value)
    assert current.evidence_digest(changed) != current.evidence_digest(value)


@pytest.mark.parametrize("section", [None, "financials", "eps_ttm"])
@pytest.mark.parametrize(
    "function",
    [current.admit, current.evidence_digest, current.semantic_digest, current.receipt_id],
)
def test_copied_models_cannot_launder_unknown_authority_fields(section, function):
    value = batch()
    if section is None:
        value = value.model_copy(update={"simulation_enabled": True})
    elif section == "financials":
        value = value.model_copy(
            update={"financials": value.financials.model_copy(update={"derived_pe": "20"})}
        )
    else:
        metric = value.financials.eps_ttm.model_copy(update={"permission": "allowed"})
        value = value.model_copy(
            update={"financials": value.financials.model_copy(update={"eps_ttm": metric})}
        )
    with pytest.raises(current.StockProfileRejected):
        function(value, **({"now": NOW} if function is current.admit else {}))


def test_copied_metric_and_source_clocks_are_revalidated_before_hashing():
    value = batch()
    bad = value.financials.eps_ttm.model_copy(update={"value": Decimal("NaN")})
    copied = value.model_copy(
        update={"financials": value.financials.model_copy(update={"eps_ttm": bad})}
    )
    with pytest.raises(current.StockProfileRejected):
        current.admit(copied, now=NOW)
    raw = value.model_dump(mode="json")
    raw["financials"]["evidence"]["received_at"] = (NOW + timedelta(seconds=1)).isoformat()
    with pytest.raises(current.StockProfileRejected):
        current.admit(raw, now=NOW)


@pytest.mark.parametrize("field", ["period_end", "published_on"])
def test_report_identity_and_published_clock_constraints_remain_material(field):
    raw = batch().model_dump(mode="json")
    raw["financials"][field] = "2026-12-31"
    with pytest.raises(current.StockProfileRejected):
        current.admit(raw, now=NOW)


def test_historical_contract_source_bytes_are_unchanged():
    import hashlib

    root = Path(current.__file__).parent
    expected = {
        "stock_profile_contract.py": (
            "3d50c5e8618793a823a82a9df150b645c03f7b40f7cbdad81cd15fa9d8239048"
        ),
        "stock_profile_current_contract.py": (
            "6cd92f065d62216de32a8e6a49a402389e784b266944b8e7ebac161fb8b21e4a"
        ),
    }
    for filename, checksum in expected.items():
        assert hashlib.sha256((root / filename).read_bytes()).hexdigest() == checksum
