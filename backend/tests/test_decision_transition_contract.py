"""Public window commitments and terminal scope, independent of financial IO."""

from copy import deepcopy
from datetime import timedelta

import pytest
from test_decision_source_contract import AT, RESUME, WINDOW, source

from laicai.platform.decision_source_contract import (
    DECISION_ERROR_CODES,
    DECISION_REASON_CODES,
    source_fingerprint,
    validate_decision_source_event,
)
from laicai.platform.decision_transition_contract import (
    DecisionFaultReference,
    DecisionFinancialReference,
    DecisionMissedReference,
    DecisionResultProof,
    DecisionSourceProjection,
    DecisionTransitionEvidence,
    DecisionTransitionSnapshot,
    DecisionVerifiedPrefix,
    _digest,
    actual_fault,
    assessment_state,
    no_trade_fingerprint,
    normal_wait,
    order_fingerprint,
    project_source,
    state_fingerprint,
    submit_fingerprint,
    validate_result_progress,
    validate_transition,
)


def captured(**kwargs):
    return validate_decision_source_event(source(**kwargs))


def proof(item, *, verified=True):
    projection = project_source(item)
    outcome = item.after.status
    reference = None
    if outcome == "submitted":
        reference = DecisionFinancialReference(
            kind="submit_fact",
            reference_fingerprint=submit_fingerprint(item, "3" * 64),
            original_revision=item.context.prefix_revision,
            original_processed_at=min(AT, item.context.window_end - timedelta(microseconds=1)),
            receipt_sequence=None,
            order_fingerprint=order_fingerprint(item, item.after.order_id),
        )
    elif outcome == "no_trade":
        anchor = item.context.no_trade
        reference = DecisionFinancialReference(
            kind="no_trade_receipt",
            reference_fingerprint=no_trade_fingerprint(item),
            original_revision=anchor.account_revision,
            original_processed_at=anchor.consumed_at,
            receipt_sequence=anchor.sequence,
            order_fingerprint=None,
        )
    return DecisionResultProof(
        status="verified" if verified else "unverified",
        reason="VERIFIED" if verified else "INPUT_UNVERIFIED",
        source_event_id=item.id,
        outcome=outcome if verified else None,
        source_checked_at=item.after.last_checked_at if verified else None,
        verification={
            "submitted": "submit_fact_and_command",
            "no_trade": "no_trade_receipt_and_command",
            "missed": "captured_terminal_and_binding",
            "superseded": "captured_terminal_and_binding",
        }[outcome]
        if verified
        else None,
        prefix=DecisionVerifiedPrefix(**projection.prefix.model_dump(), prefix_fingerprint="4" * 64)
        if verified
        else None,
        reference=reference if verified else None,
    )


def snapshot(item, *, result=None, fault=None, missed=None, assessment=None, basis=None):
    if assessment is None:
        assessment = "terminal_" + ("verified" if result.status == "verified" else "unverified")
    return DecisionTransitionSnapshot(
        contract="platform-decision-transition/v1",
        decision_transition=DecisionTransitionEvidence(
            source_projection=project_source(item),
            capture_started_at=AT - timedelta(hours=3),
            source_fingerprint=source_fingerprint(item),
            basis_event_id=basis,
            assessment=assessment,
            fault=fault,
            missed=missed,
            legacy_notice=None,
            historical=missed is not None or item.after.successor_reason_code is not None,
            result=result,
        ),
    )


def missed_reference(item):
    return DecisionMissedReference(
        origin="source",
        source_event_id=item.id,
        platform_event_id=None,
        reason_code=item.after.reason_code,
        occurred_at=item.after.last_checked_at,
    )


def test_projection_hides_private_keys_before_hash_and_retains_registered_prefix():
    item = captured(status="no_trade", reason="TARGET_ALREADY_MET")
    projected = project_source(item)
    wire = projected.model_dump_json()
    for hidden in (WINDOW, RESUME, "c" * 64, "d" * 64, "e" * 64, "f" * 64, "1" * 64):
        assert hidden not in wire
    for forbidden in ("command_key", "order_id", "resume_fact_id", "pair_id", "payload"):
        assert forbidden not in wire
    assert projected.identity.account_id == item.context.account_id
    assert projected.prefix.revision == item.context.prefix_revision
    assert projected.no_trade.consumed_at == item.context.no_trade.consumed_at
    assert len(DecisionSourceProjection.model_fields) == 11
    assert len(type(projected.after).model_fields) == 6
    assert state_fingerprint(item) == projected.prefix.state_fingerprint


@pytest.mark.parametrize("reason", sorted(DECISION_REASON_CODES))
def test_closed_reasons_remain_closed_in_public_projection(reason):
    item = captured(reason=reason)
    assert project_source(item).after.reason_code == reason
    assert actual_fault(item.after) == (reason in DECISION_ERROR_CODES)


@pytest.mark.parametrize(
    "status,reason",
    (
        ("submitted", None),
        ("no_trade", "TARGET_ALREADY_MET"),
        ("no_trade", "CASH_RESERVE_LIMIT"),
        ("no_trade", "BELOW_LOT_SIZE"),
        ("missed", "REGISTERED_VALIDITY_EXPIRED"),
        ("superseded", "RESUME_EPOCH_INACTIVE"),
    ),
)
def test_consumption_and_recorded_diagnosis_have_distinct_verification_scope(status, reason):
    item = captured(status=status, reason=reason)
    result = proof(item)
    value = snapshot(
        item, result=result, missed=missed_reference(item) if status == "missed" else None
    )
    validate_transition(None, None, value)
    assert assessment_state(value.decision_transition) == (
        "open" if status == "missed" else "closed"
    )
    assert (result.reference is None) == (status in {"missed", "superseded"})
    assert result.verification == (
        "captured_terminal_and_binding"
        if status in {"missed", "superseded"}
        else "submit_fact_and_command"
        if status == "submitted"
        else "no_trade_receipt_and_command"
    )


@pytest.mark.parametrize("status,reason", (("submitted", None), ("no_trade", "TARGET_ALREADY_MET")))
def test_late_repair_keeps_original_in_window_financial_reference(status, reason):
    raw = source(status=status, reason=reason)
    raw["after"]["last_checked_at"] = AT + timedelta(hours=1)
    raw["captured_at"] = AT + timedelta(hours=1, seconds=1)
    item = validate_decision_source_event(raw)
    value = snapshot(item, result=proof(item))
    assert value.decision_transition.result.source_checked_at > item.context.window_end
    assert (
        value.decision_transition.result.reference.original_processed_at < item.context.window_end
    )


def test_superseded_before_start_and_registered_validity_miss_before_end_are_not_retimed():
    raw = source(status="superseded", reason="RESUME_EPOCH_INACTIVE")
    raw["after"]["last_checked_at"] = AT - timedelta(minutes=90)
    item = validate_decision_source_event(raw)
    assert snapshot(item, result=proof(item)).decision_transition.result.source_checked_at < (
        item.context.window_start
    )
    item = captured(status="missed", reason="REGISTERED_VALIDITY_EXPIRED")
    value = snapshot(item, result=proof(item), missed=missed_reference(item))
    assert value.decision_transition.result.source_checked_at < item.context.window_end
    assert value.decision_transition.result.reference is None


@pytest.mark.parametrize(
    "status,reason",
    (
        ("submitted", None),
        ("no_trade", "TARGET_ALREADY_MET"),
        ("missed", "REGISTERED_VALIDITY_EXPIRED"),
    ),
)
def test_same_time_successor_gap_does_not_rewrite_result_or_create_new_clock(status, reason):
    item = captured(status=status, reason=reason)
    missed = missed_reference(item) if status == "missed" else None
    old = snapshot(item, result=proof(item), missed=missed)
    raw = item.model_dump(mode="python")
    raw["id"] += 1
    raw["captured_at"] += timedelta(seconds=1)
    raw["before"] = deepcopy(raw["after"])
    raw["after"]["successor_reason_code"] = "NEXT_COVERAGE_MISSING"
    newer = validate_decision_source_event(raw)
    current = snapshot(newer, result=proof(newer), missed=missed, basis="5" * 64)
    validate_transition(old, "5" * 64, current)
    assert current.decision_transition.result.reference == old.decision_transition.result.reference
    assert assessment_state(current.decision_transition) == "open"
    assert (
        current.decision_transition.result.source_checked_at
        == old.decision_transition.result.source_checked_at
    )


@pytest.mark.parametrize(
    "path,value",
    (
        (("outcome",), None),
        (("source_event_id",), True),
        (("prefix", "revision"), 5.0),
        (("verification",), "captured_terminal_and_binding"),
        (("reference",), None),
        (("reference", "kind"), "no_trade_receipt"),
        (("reference", "receipt_sequence"), 7),
        (("reference", "original_revision"), 999),
        (("reference", "order_fingerprint"), None),
    ),
)
def test_verified_submission_rejects_wrong_scope_and_numeric_aliases(path, value):
    item = captured(status="submitted")
    raw = proof(item).model_dump(mode="python")
    target = raw
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError):
        DecisionResultProof.model_validate(raw)


@pytest.mark.parametrize(
    "field", ("outcome", "source_checked_at", "verification", "prefix", "reference")
)
def test_unverified_withdraws_every_financial_anchor(field):
    item = captured(status="no_trade", reason="TARGET_ALREADY_MET")
    raw = proof(item, verified=False).model_dump(mode="python")
    raw[field] = proof(item).model_dump(mode="python")[field]
    with pytest.raises(ValueError):
        DecisionResultProof.model_validate(raw)


def test_reference_is_fixed_across_unknown_bridge_and_same_prefix_cannot_fork():
    item = captured(status="submitted")
    old = snapshot(item, result=proof(item))
    bad = deepcopy(old.model_dump(mode="python"))
    bad["decision_transition"]["result"]["prefix"]["prefix_fingerprint"] = "6" * 64
    changed = DecisionTransitionSnapshot.model_validate(bad)
    with pytest.raises(ValueError):
        validate_result_progress(old, changed)
    bad = deepcopy(old.model_dump(mode="python"))
    bad["decision_transition"]["result"]["reference"]["reference_fingerprint"] = "6" * 64
    changed = DecisionTransitionSnapshot.model_validate(bad)
    with pytest.raises(ValueError):
        validate_result_progress(old, changed)


def test_missed_marker_cannot_be_cleared_recovered_or_relabelled_as_another_reason():
    item = captured(status="missed", reason="REGISTERED_VALIDITY_EXPIRED")
    value = snapshot(item, result=proof(item), missed=missed_reference(item))
    for key, replacement in (("historical", False), ("missed", None)):
        raw = value.model_dump(mode="python")
        raw["decision_transition"][key] = replacement
        with pytest.raises(ValueError):
            DecisionTransitionSnapshot.model_validate(raw)
    raw = value.model_dump(mode="python")
    raw["decision_transition"]["missed"]["reason_code"] = "WINDOW_EXPIRED"
    with pytest.raises(ValueError):
        DecisionTransitionSnapshot.model_validate(raw)


def test_normal_wait_is_status_reason_pair_not_broad_reason_prefix():
    for status, reason, expected in (
        ("waiting_input", "REGISTERED_FORMAL_OBSERVATION_REQUIRED", True),
        ("blocked", "RESUME_EVIDENCE_MISSING", True),
        ("blocked", "REGISTERED_FORMAL_OBSERVATION_REQUIRED", False),
        ("waiting_input", "RESUME_EVIDENCE_MISSING", False),
        ("blocked", "DECISION_REASON_UNRECOGNIZED", False),
    ):
        item = captured(status=status, reason=reason)
        assert normal_wait(item.after) is expected


@pytest.mark.parametrize(
    "status,reason,expected",
    (
        ("submitted", None, "recovered"),
        ("no_trade", "TARGET_ALREADY_MET", "recovered"),
        ("missed", "REGISTERED_VALIDITY_EXPIRED", "open"),
        ("superseded", "RESUME_EPOCH_INACTIVE", "closed"),
    ),
)
def test_recorded_fault_does_not_turn_missed_or_superseded_into_recovery(status, reason, expected):
    item = captured(status=status, reason=reason)
    raw = item.model_dump(mode="python")
    raw["id"] = 3
    item = validate_decision_source_event(raw)
    fault = DecisionFaultReference(
        origin="source",
        source_event_id=2,
        platform_event_id=None,
        reason_code="DECISION_FAILED",
        occurred_at=AT - timedelta(seconds=1),
    )
    value = snapshot(
        item,
        result=proof(item),
        fault=fault,
        missed=missed_reference(item) if status == "missed" else None,
    )
    assert assessment_state(value.decision_transition) == expected


@pytest.mark.parametrize("status,reason", (("submitted", None), ("no_trade", "TARGET_ALREADY_MET")))
def test_same_clock_as_fault_cannot_claim_verified_recovery(status, reason):
    item = captured(status=status, reason=reason)
    fault = DecisionFaultReference(
        origin="source",
        source_event_id=item.id,
        platform_event_id=None,
        reason_code="DECISION_FAILED",
        occurred_at=AT,
    )
    with pytest.raises(ValueError):
        snapshot(item, result=proof(item), fault=fault)


def test_public_commitments_are_json_type_precise_and_aware_time_normalized():
    assert _digest({"r": 1}) != _digest({"r": True}) != _digest({"r": 1.0})
    item = captured()
    assert project_source(item).model_dump(mode="json")["captured_at"].endswith("Z")
    raw = project_source(item).model_dump(mode="python")
    raw["identity"]["data_mode"] = "real"
    with pytest.raises(ValueError):
        DecisionSourceProjection.model_validate(raw)
