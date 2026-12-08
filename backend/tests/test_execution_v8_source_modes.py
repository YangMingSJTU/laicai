"""Synthetic mode-branch contracts only; no source approval or resource IO."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_comparison_source_contract import source as comparison
from test_confirmation_source_contract import source as confirmation
from test_corporate_source_contract import source as corporate
from test_decision_source_contract import source as decision
from test_execution_readiness import inputs
from test_valuation_source_contract import source as valuation

from laicai.execution import benchmark_sources, corporate_sources, readiness, replay, subjects
from laicai.execution.resume_gate import registry_payload
from laicai.platform import comparison_source_contract as comparison_source
from laicai.platform import comparison_transition_contract as comparison_public
from laicai.platform import confirmation_source_contract as confirmation_source
from laicai.platform import confirmation_transition_contract as confirmation_public
from laicai.platform import corporate_source_contract as corporate_source
from laicai.platform import corporate_transition_contract as corporate_public
from laicai.platform import decision_source_contract as decision_source
from laicai.platform import decision_transition_contract as decision_public
from laicai.platform import valuation_source_contract as valuation_source
from laicai.platform import valuation_transition_contract as valuation_public


def prepared(mode):
    request, bundle, registry = inputs(mode)
    report = readiness.check_readiness(request, bundle, registry)
    assert subjects.ready_report(report, mode)
    sample = bundle.market.samples[-1]
    proof = {
        "contract": "benchmark-readiness/v1",
        "instrument_id": request.instrument_id,
        "currency": request.currency,
        "data_mode": mode,
        "checked_at": request.checked_at,
        "valid_until": report.valid_until,
        "snapshot_id": "a" * 64,
        "snapshot_hash": "b" * 64,
        "observation_id": "c" * 64,
        "calendar_id": "d" * 64,
        "evidence_hashes": {
            key: readiness.evidence_digest(getattr(bundle, key)) for key in readiness.CATEGORIES
        },
        "registry_hash": replay.digest(registry_payload(registry)),
        "execution_code_hash": readiness.EXECUTION_CODE_HASH,
        "inputs": benchmark_sources.evidence_payload(
            {"request": request, "bundle": bundle, "registry": registry}
        ),
    }
    result = replay.encode(
        {
            "calendar": bundle.calendar.calendar,
            "proof": proof,
            "reference": {
                "snapshot_id": proof["snapshot_id"],
                "input_hash": proof["snapshot_hash"],
                "bar_id": "e" * 64,
                "source_id": bundle.market.proof.source_id,
                "close": sample.close,
                "volume": sample.volume,
                "closes_at": sample.closes_at,
                "available_at": sample.available_at,
                "recorded_at": sample.recorded_at,
            },
        }
    )
    return result, request


@pytest.mark.parametrize("mode", ["fixture", "real"])
def test_benchmark_frozen_authority_requires_original_bound_mode_and_identity(mode):
    value, request = prepared(mode)
    original = deepcopy(value)
    got, _, _ = benchmark_sources.verify_prepared(
        value, expected_mode=mode, expected_instrument_id=request.instrument_id
    )
    assert got == request and value == original
    with pytest.raises(benchmark_sources.SourceRejected):
        benchmark_sources.verify_prepared(
            value,
            expected_mode="real" if mode == "fixture" else "fixture",
            expected_instrument_id=request.instrument_id,
        )
    with pytest.raises(benchmark_sources.SourceRejected):
        benchmark_sources.verify_prepared(
            value,
            expected_mode=mode,
            expected_instrument_id="XTEST:OTHER" if mode == "real" else "TEST:OTHER",
        )
    if mode == "real":
        with pytest.raises(benchmark_sources.SourceRejected):
            benchmark_sources.verify_prepared(value, expected_mode="real")


@pytest.mark.parametrize("category", readiness.CATEGORIES)
def test_real_benchmark_cannot_promote_a_fixture_approval(category):
    value, request = prepared("real")
    policy = next(
        item
        for item in value["proof"]["inputs"]["registry"]["approvals"]
        if item["category"] == category
    )
    policy["data_mode"] = "fixture"
    value["proof"]["registry_hash"] = replay.digest(value["proof"]["inputs"]["registry"])
    with pytest.raises(benchmark_sources.SourceRejected):
        benchmark_sources.verify_prepared(
            value, expected_mode="real", expected_instrument_id=request.instrument_id
        )


@pytest.mark.parametrize("mode", ["fixture", "real"])
def test_corporate_source_checks_matching_mode_without_installing_production_approval(mode):
    request, bundle, registry = inputs(mode)
    supplied = corporate_sources.CorporateInput(bundle.actions, ())
    row = SimpleNamespace(
        instrument_id=request.instrument_id,
        currency=request.currency,
        data_mode=mode,
        created_at=request.history_start,
    )
    identity = SimpleNamespace(
        id=request.instrument_id,
        venue=request.venue,
        currency=request.currency,
        timezone=request.timezone,
    )
    policy = corporate_sources.FinalizationApproval(
        corporate_sources.input_digest(supplied),
        bundle.actions.proof.source_id,
        request.instrument_id,
        request.currency,
        request.history_start,
        request.history_start,
        request.execution_end,
    )
    result, payload = corporate_sources.validate(
        supplied,
        row=row,
        identity=identity,
        now=request.checked_at,
        registry=registry,
        finalization_approvals=(policy,),
    )
    assert result == supplied and payload["supplied"]["evidence"]["proof"]["data_mode"] == mode
    wrong = replace(
        registry,
        approvals=tuple(
            replace(item, data_mode="real" if mode == "fixture" else "fixture")
            if item.category == "actions"
            else item
            for item in registry.approvals
        ),
    )
    with pytest.raises(corporate_sources.SourceRejected):
        corporate_sources.validate(
            supplied,
            row=row,
            identity=identity,
            now=request.checked_at,
            registry=wrong,
            finalization_approvals=(policy,),
        )


FAMILIES = [
    (
        confirmation,
        confirmation_source.validate_confirmation_source_event,
        confirmation_public.project_source,
    ),
    (decision, decision_source.validate_decision_source_event, decision_public.project_source),
    (corporate, corporate_source.validate_corporate_source_event, corporate_public.project_source),
    (valuation, valuation_source.validate_valuation_source_event, valuation_public.project_source),
    (
        comparison,
        comparison_source.validate_comparison_source_event,
        comparison_public.project_source,
    ),
]


@pytest.mark.parametrize("factory,admit,project", FAMILIES)
@pytest.mark.parametrize("mode", ["fixture", "real"])
def test_captured_and_public_identities_retain_mode_without_granting_source_permission(
    factory, admit, project, mode
):
    raw = factory()
    context = raw["context"]
    # These private captures are synthetic identity contract inputs, never
    # converted economic evidence or declarations of real approval.
    context.update(instrument_id="TEST:MODE" if mode == "fixture" else "XTEST:MODE", data_mode=mode)
    if "venue" in context:
        context["venue"] = context["instrument_id"].split(":", 1)[0]
    captured = admit(raw)
    public = project(captured)
    assert public.identity.instrument_id == context["instrument_id"]
    assert public.identity.data_mode == mode
    with pytest.raises(ValueError):
        admit(
            {**raw, "context": {**context, "data_mode": "real" if mode == "fixture" else "fixture"}}
        )
    with pytest.raises(ValueError):
        type(public.identity).model_validate(
            {
                **public.identity.model_dump(mode="json"),
                "data_mode": "real" if mode == "fixture" else "fixture",
            }
        )


@pytest.mark.parametrize("factory,admit,project", [FAMILIES[1], FAMILIES[2], FAMILIES[4]])
def test_real_capture_venue_must_match_exact_instrument_prefix(factory, admit, project):
    raw = factory()
    raw["context"].update(instrument_id="XTEST:MODE", data_mode="real", venue="TEST")
    with pytest.raises(ValueError):
        admit(raw)
