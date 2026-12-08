"""Independent public pair-check models; synthetic detached proofs, no resources."""

import copy
import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from test_comparison_source_contract import AT, BENCHMARK, PAIR, STRATEGY, source
from test_extended_alert_contract import comparison_record

from laicai.platform.alert_schemas import AlertItem
from laicai.platform.comparison_source_contract import (
    COMPARISON_ERROR_CODES,
    COMPARISON_REASON_CODES,
    COMPARISON_WAIT_CODES,
    stable_context,
    validate_comparison_source_event,
)
from laicai.platform.comparison_transition_contract import (
    CONTRACT,
    PROJECTION_CONTRACT,
    ComparisonFaultReference,
    ComparisonLegacyCheckReference,
    ComparisonPointCounts,
    ComparisonPublicReportReference,
    ComparisonQualitySummary,
    ComparisonResultProof,
    ComparisonSourceProjection,
    ComparisonTransitionEvidence,
    ComparisonTransitionSnapshot,
    ComparisonVerifiedSide,
    actual_fault,
    assessment_state,
    head_fingerprint,
    legacy_check_reference,
    normal_wait,
    project_source,
    reference_change,
    sampled_fault,
    subject_reference,
    validate_report_reuse,
    validate_result_progress,
    validate_transition,
    valuation_fingerprint,
)
from laicai.platform.incident_schemas import ComparisonSnapshot, IncidentSnapshot

START = AT - timedelta(hours=1)
EVENT = "8" * 64


def digest(value):
    def clock(item):
        assert isinstance(item, datetime) and item.utcoffset() is not None
        return item.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")

    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
            default=clock,
        ).encode()
    ).hexdigest()


def captured(
    *,
    index=1,
    status="blocked",
    reason="COMPARISON_PROVIDER_UNAVAILABLE",
    revision=3,
    before=None,
    seconds=0,
    initial=False,
):
    raw = source(initial=initial, revision=revision, status=status, reason=reason)
    raw["id"] = index
    raw["captured_at"] += timedelta(seconds=seconds)
    if not initial:
        raw["after"]["last_checked_at"] += timedelta(seconds=seconds)
        raw["after"]["next_check_at"] += timedelta(seconds=seconds)
    if before is not None:
        raw.update(operation="update", before=before.after.model_dump(mode="python"))
    return validate_comparison_source_event(raw)


def quality(*, complete=True):
    return ComparisonQualitySummary(
        point_count=3,
        comparable_points=3 if complete else 1,
        price_mismatch_points=0,
        strategy=ComparisonPointCounts(
            complete=3 if complete else 1, missing=0 if complete else 2, incomplete=0, invalid=0
        ),
        benchmark=ComparisonPointCounts(
            complete=3 if complete else 1,
            missing=0,
            incomplete=0 if complete else 1,
            invalid=0 if complete else 1,
        ),
    )


def proof(projection, *, complete=True):
    row = projection.after
    return ComparisonResultProof(
        status="verified",
        reason="VERIFIED",
        source_event_id=projection.id,
        outcome="complete_report" if complete else "incomplete_report",
        source_checked_at=row.last_checked_at,
        reference_change=reference_change(projection),
        **{
            side: ComparisonVerifiedSide(
                **getattr(projection, side).model_dump(), prefix_fingerprint="7" * 64
            )
            for side in ("strategy", "benchmark")
        },
        report=ComparisonPublicReportReference(
            report_id=row.last_report_id,
            sequence=7,
            status="complete" if complete else "incomplete",
            strategy_revision=projection.strategy.head_revision,
            benchmark_revision=projection.benchmark.head_revision,
            strategy_valuation_sequence=projection.strategy.valuation_sequence,
            benchmark_valuation_sequence=projection.benchmark.valuation_sequence,
            input_hash=row.last_input_hash,
            manifest_hash="9" * 64,
            payload_hash="0" * 64,
            start_at=AT - timedelta(days=1),
            end_at=AT - timedelta(minutes=5),
            known_at=AT - timedelta(minutes=4),
            recorded_at=AT - timedelta(minutes=3),
        ),
        quality=quality(complete=complete),
        verification="captured_check_reproduced_comparison_and_valuations",
    )


def fault(projection):
    return ComparisonFaultReference(
        origin="source",
        source_event_id=projection.id,
        platform_event_id=None,
        status=projection.after.status,
        reason_code=projection.after.reason_code,
        occurred_at=projection.after.last_checked_at,
        **{
            f"{side}_{field}": getattr(projection.after, f"last_{side}_{field}")
            for side in ("strategy", "benchmark")
            for field in ("revision", "valuation_sequence")
        },
    )


def snapshot(
    private,
    *,
    assessment="fault",
    previous_id=None,
    previous_fault=None,
    legacy=None,
    historical=False,
):
    projection = project_source(private)
    return ComparisonTransitionSnapshot(
        contract=CONTRACT,
        comparison_transition=ComparisonTransitionEvidence(
            source_projection=projection,
            capture_started_at=START,
            source_fingerprint="e" * 64,
            basis_event_id=previous_id,
            assessment=assessment,
            fault=fault(projection) if assessment == "fault" else previous_fault,
            legacy_check=legacy,
            historical=historical,
            result=proof(projection, complete=assessment.startswith("ready_"))
            if assessment in {"ready_verified", "incomplete_verified"}
            else None,
        ),
    )


def sampled(*, waiting=False):
    raw = comparison_record(state="waiting" if waiting else "active")
    raw.update(
        object_id=STRATEGY,
        instrument_id="TEST:COMPARISON_SOURCE",
        occurred_at=AT - timedelta(minutes=2),
    )
    raw["comparison_job"].update(account_id=STRATEGY, next_check_at=AT + timedelta(minutes=15))
    for side, watermark in (("strategy", 9), ("benchmark", 14)):
        raw["comparison_job"][side].update(
            current_revision=3,
            last_seen_revision=2,
            current_valuation_sequence=watermark,
            last_seen_valuation_sequence=watermark - 1,
            valuation_checked_at=AT - timedelta(minutes=3),
        )
    return IncidentSnapshot(task=AlertItem.model_validate(raw), scan=None, monitor=None)


def old_check(*, verified=True):
    report = dict(
        report_id="f" * 64,
        strategy_revision=2,
        benchmark_revision=2,
        strategy_state_hash="b" * 64,
        benchmark_state_hash="c" * 64,
        strategy_watermark=8,
        benchmark_watermark=13,
        input_hash="d" * 64,
        manifest_hash="e" * 64,
        payload_hash="f" * 64,
        start_at=AT - timedelta(days=1),
        end_at=AT - timedelta(minutes=5),
        known_at=AT - timedelta(minutes=4),
        recorded_at=AT - timedelta(minutes=3),
        verification="hash_and_heads",
    )
    return ComparisonSnapshot.model_validate(
        dict(
            contract="platform-comparison-check/v1",
            comparison=dict(
                basis_event_id="a" * 64,
                object_id=STRATEGY,
                currency="CNY",
                reference_kind="source_check" if verified else "platform_observation",
                reference_at=AT - timedelta(minutes=2),
                record_fingerprint="b" * 64,
                verification="verified" if verified else "unverified",
                reason_code="COMPARISON_REFERENCE_VERIFIED"
                if verified
                else "COMPARISON_RECOVERY_UNVERIFIED",
                source_checked_at=AT - timedelta(minutes=1) if verified else None,
                next_check_at=AT + timedelta(minutes=15) if verified else None,
                checked_strategy_revision=2 if verified else None,
                checked_benchmark_revision=2 if verified else None,
                checked_strategy_valuation_sequence=8 if verified else None,
                checked_benchmark_valuation_sequence=13 if verified else None,
                report=report if verified else None,
            ),
        )
    )


def test_real_private_model_projection_has_no_hidden_pair_account_or_raw_witness():
    private = captured()
    public = project_source(private)
    encoded = json.dumps(public.model_dump(mode="json"))
    assert public.contract == PROJECTION_CONTRACT
    assert public.identity.account_id == STRATEGY
    assert (
        public.subject_reference
        == hashlib.sha256(f"alerts/v1:account_comparison:{PAIR}".encode()).hexdigest()
    )
    for value in (
        PAIR,
        BENCHMARK,
        private.context.strategy_binding_hash,
        private.context.benchmark_binding_hash,
        private.context.policy_hash,
        private.context.strategy.head_fact_id,
        private.context.strategy.head_state_hash,
    ):
        assert value not in encoded
    assert set(public.identity.model_dump()) == {
        "account_id",
        "instrument_id",
        "currency",
        "data_mode",
        "binding_fingerprint",
    }
    assert "pair_id" not in public.after.model_dump() and "run_id" not in encoded
    assert public.identity.binding_fingerprint == digest(
        dict(contract="comparison-public-binding/v1", identity=stable_context(private.context))
    )
    assert head_fingerprint(private, "strategy") != head_fingerprint(private, "benchmark")
    assert valuation_fingerprint(private, "strategy") != valuation_fingerprint(private, "benchmark")
    assert subject_reference(private) == public.subject_reference


def test_dynamic_heads_and_blockers_do_not_change_the_stable_binding():
    first = captured()
    raw = source(revision=4, status="blocked", reason="COMPARISON_PROVIDER_UNAVAILABLE")
    raw["context"]["strategy"]["valuation_block"] = dict(
        status="blocked",
        reason_code="PRICE_MISSING",
        last_checked_at=AT - timedelta(seconds=1),
        last_seen_revision=3,
        last_report_id="d" * 64,
    )
    changed = validate_comparison_source_event(raw)
    old, new = project_source(first), project_source(changed)
    assert old.identity == new.identity
    assert old.strategy.head_fingerprint != new.strategy.head_fingerprint
    assert old.strategy.valuation_fingerprint == new.strategy.valuation_fingerprint


@pytest.mark.parametrize("reason", sorted(COMPARISON_REASON_CODES))
def test_all_fifty_seven_closed_reasons_keep_wait_error_unknown_distinctions(reason):
    row = captured(reason=reason).after
    assert normal_wait(row) == (reason in COMPARISON_WAIT_CODES)
    assert actual_fault(row) == (reason in COMPARISON_ERROR_CODES)


@pytest.mark.parametrize("complete", (False, True))
def test_verified_original_report_keeps_its_clocks_quality_and_four_current_anchors(complete):
    private = captured(
        status="ready" if complete else "incomplete",
        reason=None if complete else "COMPARISON_INCOMPLETE",
    )
    value = snapshot(private, assessment="ready_verified" if complete else "incomplete_verified")
    result = value.comparison_transition.result
    assert result.source_checked_at > result.report.recorded_at > result.report.known_at
    assert result.quality.comparable_points == (3 if complete else 1)
    assert assessment_state(value.comparison_transition) == ("closed" if complete else "waiting")
    assert ComparisonTransitionSnapshot.model_validate_json(value.model_dump_json()) == value


@pytest.mark.parametrize(
    "change",
    (
        "zero_inception",
        "side_total",
        "over_comparable",
        "side_below_comparable",
        "negative",
        "boolean",
        "price_mismatch_over_missing",
        "only_inception",
        "unexplained_noncomparable",
        "insufficient_mismatch_union",
    ),
)
def test_quality_counts_cannot_hide_inception_or_invent_points(change):
    raw = quality(complete=False).model_dump()
    if change == "zero_inception":
        raw.update(
            comparable_points=0,
            strategy=dict(complete=0, missing=3, incomplete=0, invalid=0),
            benchmark=dict(complete=0, missing=3, incomplete=0, invalid=0),
        )
    elif change == "side_total":
        raw["strategy"]["missing"] = 1
    elif change == "over_comparable":
        raw["comparable_points"] = 4
    elif change == "side_below_comparable":
        raw["comparable_points"] = 2
    elif change == "negative":
        raw["strategy"]["invalid"] = -1
    elif change == "boolean":
        raw["benchmark"]["complete"] = True
    elif change == "price_mismatch_over_missing":
        raw["price_mismatch_points"] = 3
    elif change in {"unexplained_noncomparable", "insufficient_mismatch_union"}:
        raw.update(
            strategy=dict(complete=3, missing=0, incomplete=0, invalid=0),
            benchmark=dict(complete=3, missing=0, incomplete=0, invalid=0),
            price_mismatch_points=int(change == "insufficient_mismatch_union"),
        )
    else:
        raw["point_count"] = 1
    with pytest.raises(ValidationError):
        ComparisonQualitySummary.model_validate(raw)


def test_complete_valuations_with_two_real_price_mismatches_still_form_incomplete_quality():
    raw = quality().model_dump()
    raw.update(comparable_points=1, price_mismatch_points=2)
    summary = ComparisonQualitySummary.model_validate(raw)
    assert summary.strategy.complete == summary.benchmark.complete == summary.point_count
    assert summary.comparable_points + summary.price_mismatch_points == summary.point_count
    private = captured(status="incomplete", reason="COMPARISON_INCOMPLETE")
    result = proof(project_source(private), complete=False).model_dump(mode="python")
    result["quality"] = summary.model_dump()
    value = ComparisonResultProof.model_validate(result)
    assert value.report.status == "incomplete" and value.outcome == "incomplete_report"


def test_a_first_healthy_ready_notice_cannot_invent_a_prior_recovery():
    private = captured(status="ready", reason=None)
    value = snapshot(private, assessment="ready_verified")
    with pytest.raises(ValueError):
        validate_transition(None, None, value)
    initial = captured(status="waiting", reason=None, initial=True)
    validate_transition(None, None, snapshot(initial, assessment="waiting"))


@pytest.mark.parametrize("side", ("strategy", "benchmark"))
@pytest.mark.parametrize(
    "kind", ("head_fork", "watermark_fork", "revision_regress", "watermark_regress")
)
def test_linked_current_side_cannot_fork_or_regress_at_same_anchor(side, kind):
    first = captured()
    old = snapshot(first)
    later = captured(index=2, before=first, seconds=1)
    raw = snapshot(later, previous_id=EVENT).model_dump(mode="python")
    witness = raw["comparison_transition"]["source_projection"][side]
    if kind == "head_fork":
        witness["head_fingerprint"] = "a" * 64
    elif kind == "watermark_fork":
        witness["valuation_fingerprint"] = "a" * 64
    else:
        field = "head_revision" if kind == "revision_regress" else "valuation_sequence"
        witness[field] -= 1
        rowfield = "revision" if kind == "revision_regress" else "valuation_sequence"
        projection = raw["comparison_transition"]["source_projection"]
        for edge in ("before", "after"):
            projection[edge][f"last_{side}_{rowfield}"] = witness[field]
        raw["comparison_transition"]["fault"][f"{side}_{rowfield}"] = witness[field]
    current = ComparisonTransitionSnapshot.model_validate(raw)
    with pytest.raises(ValueError):
        validate_transition(old, EVENT, current)


@pytest.mark.parametrize(
    "change",
    ("before", "operation", "basis", "subject", "identity", "erase_fault", "erase_historical"),
)
def test_every_observed_family_edge_preserves_the_actual_prior_source(change):
    first = captured()
    old = snapshot(first, historical=True)
    later = captured(index=2, before=first, seconds=1)
    raw = snapshot(later, previous_id=EVENT, historical=True).model_dump(mode="python")
    evidence = raw["comparison_transition"]
    projection = evidence["source_projection"]
    if change == "before":
        projection["before"]["reason_code"] = "COMPARISON_REPORT_INVALID"
    elif change == "operation":
        projection.update(operation="insert", before=None)
    elif change == "basis":
        evidence["basis_event_id"] = "c" * 64
    elif change == "subject":
        projection["subject_reference"] = "c" * 64
    elif change == "identity":
        projection["identity"]["binding_fingerprint"] = "c" * 64
    elif change == "erase_historical":
        evidence["historical"] = False
    else:
        evidence.update(assessment="source_unverified", fault=None)
    current = ComparisonTransitionSnapshot.model_validate(raw)
    with pytest.raises(ValueError):
        validate_transition(old, EVENT, current)


@pytest.mark.parametrize("waiting", (False, True))
@pytest.mark.parametrize("complete", (False, True))
def test_legacy_sample_handoff_retains_fault_or_wait_without_false_incomplete_recovery(
    waiting, complete
):
    old = sampled(waiting=waiting)
    first = captured(
        status="ready" if complete else "incomplete",
        reason=None if complete else "COMPARISON_INCOMPLETE",
    )
    expected = sampled_fault(old.task, EVENT)
    value = snapshot(
        first,
        assessment="ready_verified" if complete else "incomplete_verified",
        previous_id=EVENT,
        previous_fault=expected,
    )
    validate_transition(old, EVENT, value)
    assert value.comparison_transition.fault == expected
    assert assessment_state(value.comparison_transition) == (
        "waiting" if not complete else "closed" if waiting else "recovered"
    )


@pytest.mark.parametrize("verified", (False, True))
def test_old_hash_and_heads_check_reference_is_exact_not_manufactured_as_failure(verified):
    old = old_check(verified=verified)
    reference = legacy_check_reference(old, EVENT)
    assert reference.verification == ("verified" if verified else "unverified")
    assert reference.report_id == ("f" * 64 if verified else None)
    current = snapshot(
        captured(status="incomplete", reason="COMPARISON_INCOMPLETE"),
        assessment="incomplete_verified",
        previous_id=EVENT,
        legacy=reference,
    )
    validate_transition(old, EVENT, current)
    assert current.comparison_transition.fault is None
    assert assessment_state(current.comparison_transition) == "waiting"
    raw = current.model_dump(mode="python")
    raw["comparison_transition"]["legacy_check"]["record_fingerprint"] = "c" * 64
    with pytest.raises(ValueError):
        validate_transition(old, EVENT, ComparisonTransitionSnapshot.model_validate(raw))


@pytest.mark.parametrize(
    "change",
    (
        "source_id",
        "checked_at",
        "report_id",
        "input_hash",
        "reference_change",
        "head",
        "watermark",
        "report_quality",
        "report_clock",
        "future_knowledge",
    ),
)
def test_verified_proof_is_bound_to_original_report_and_exact_source(change):
    value = snapshot(captured(status="ready", reason=None), assessment="ready_verified")
    raw = value.model_dump(mode="python")
    result = raw["comparison_transition"]["result"]
    if change == "source_id":
        result["source_event_id"] = 2
    elif change == "checked_at":
        result["source_checked_at"] += timedelta(microseconds=1)
    elif change == "report_id":
        result["report"]["report_id"] = "c" * 64
    elif change == "input_hash":
        result["report"]["input_hash"] = "c" * 64
    elif change == "reference_change":
        result["reference_change"] = "unchanged"
    elif change == "head":
        result["strategy"]["head_fingerprint"] = "c" * 64
    elif change == "watermark":
        result["benchmark"]["valuation_sequence"] += 1
    elif change == "report_quality":
        result["quality"] = quality(complete=False).model_dump()
    elif change == "report_clock":
        result["report"]["recorded_at"] = AT + timedelta(seconds=1)
    else:
        result["report"]["known_at"] = AT + timedelta(seconds=1)
    with pytest.raises(ValidationError):
        ComparisonTransitionSnapshot.model_validate(raw)


@pytest.mark.parametrize(
    "field",
    (
        "outcome",
        "source_checked_at",
        "reference_change",
        "strategy",
        "benchmark",
        "report",
        "quality",
    ),
)
def test_unverified_proof_exposes_no_partial_financial_anchors(field):
    original = proof(project_source(captured(status="ready", reason=None))).model_dump(
        mode="python"
    )
    raw = {name: None for name in ComparisonResultProof.model_fields}
    raw.update(
        status="unverified",
        reason="INPUT_UNVERIFIED",
        source_event_id=1,
        verification="captured_check_reproduced_comparison_and_valuations",
    )
    raw[field] = original[field]
    with pytest.raises(ValidationError):
        ComparisonResultProof.model_validate(raw)


@pytest.mark.parametrize(
    "value", (True, 0, AT.replace(tzinfo=None), AT.astimezone(timezone(timedelta(hours=8))))
)
def test_public_report_clocks_are_explicit_utc(value):
    raw = proof(project_source(captured(status="ready", reason=None))).report.model_dump(
        mode="python"
    )
    raw["recorded_at"] = value
    with pytest.raises(ValidationError):
        ComparisonPublicReportReference.model_validate(raw)


@pytest.mark.parametrize(
    "name",
    ("run_id", "context", "pair_id", "benchmark_account_id", "valuation_block", "head_fact_id"),
)
def test_closed_projection_cannot_reintroduce_private_fields(name):
    raw = project_source(captured()).model_dump(mode="python")
    raw[name] = BENCHMARK
    with pytest.raises(ValidationError):
        ComparisonSourceProjection.model_validate(raw)


def test_ack_changes_only_basis_and_preserves_the_exact_next_source_edge():
    first = captured()
    old = snapshot(first)
    later = captured(index=2, status="ready", reason=None, before=first, seconds=1)
    current = snapshot(
        later,
        assessment="ready_verified",
        previous_id="c" * 64,
        previous_fault=old.comparison_transition.fault,
    )
    validate_transition(old, "c" * 64, current)
    assert (
        current.comparison_transition.source_projection.before
        == old.comparison_transition.source_projection.after
    )
    assert current.comparison_transition.fault == old.comparison_transition.fault


def test_same_report_id_retains_all_original_clocks_quality_and_prefix_across_later_checks():
    first = captured(status="incomplete", reason="COMPARISON_INCOMPLETE")
    old = snapshot(first, assessment="incomplete_verified")
    later = captured(
        index=2, status="incomplete", reason="COMPARISON_INCOMPLETE", before=first, seconds=1
    )
    current = snapshot(later, assessment="incomplete_verified", previous_id=EVENT)
    validate_transition(old, EVENT, current)
    assert current.comparison_transition.result.report == old.comparison_transition.result.report
    assert (
        current.comparison_transition.result.source_checked_at
        > old.comparison_transition.result.source_checked_at
    )
    raw = current.model_dump(mode="python")
    raw["comparison_transition"]["result"]["report"]["recorded_at"] += timedelta(microseconds=1)
    forged = ComparisonTransitionSnapshot.model_validate(raw)
    with pytest.raises(ValueError):
        validate_report_reuse(old, forged)
    with pytest.raises(ValueError):
        validate_transition(old, EVENT, forged)


def test_verified_prefix_cannot_fork_across_a_nonverified_result_gap():
    first = captured(status="incomplete", reason="COMPARISON_INCOMPLETE")
    old = snapshot(first, assessment="incomplete_verified")
    later = captured(
        index=3, status="incomplete", reason="COMPARISON_INCOMPLETE", before=first, seconds=2
    )
    current = snapshot(later, assessment="incomplete_verified", previous_id=EVENT)
    raw = current.model_dump(mode="python")
    raw["comparison_transition"]["result"]["strategy"]["prefix_fingerprint"] = "c" * 64
    forged = ComparisonTransitionSnapshot.model_validate(raw)
    with pytest.raises(ValueError):
        validate_result_progress(old, forged)


def test_legacy_reference_validators_reject_impossible_verified_and_unverified_anchors():
    verified = legacy_check_reference(old_check(), EVENT).model_dump(mode="python")
    verified["source_checked_at"] = verified["reference_at"]
    with pytest.raises(ValidationError):
        ComparisonLegacyCheckReference.model_validate(verified)
    unverified = legacy_check_reference(old_check(verified=False), EVENT).model_dump(mode="python")
    unverified["report_id"] = "a" * 64
    with pytest.raises(ValidationError):
        ComparisonLegacyCheckReference.model_validate(unverified)


def test_models_are_frozen_and_dumps_detached():
    value = snapshot(captured())
    raw = value.model_dump(mode="python")
    original = copy.deepcopy(raw)
    raw["comparison_transition"]["source_projection"]["identity"]["account_id"] = BENCHMARK
    assert value.model_dump(mode="python") == original
    with pytest.raises(ValidationError):
        value.comparison_transition.source_projection.id = 2
