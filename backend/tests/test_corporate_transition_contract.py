"""Independent public corporate contracts; detached synthetic DTOs, no resources."""

import copy
import hashlib
import json
from datetime import timedelta, timezone

import pytest
from pydantic import ValidationError
from test_corporate_source_contract import ACCOUNT, AT, OWNER, source

from laicai.platform.alert_schemas import AlertItem
from laicai.platform.corporate_source_contract import (
    CORPORATE_ERROR_CODES,
    CORPORATE_WAIT_CODES,
    stable_context,
    validate_corporate_source_event,
)
from laicai.platform.corporate_transition_contract import (
    CONTRACT,
    PROJECTION_CONTRACT,
    CorporateFaultReference,
    CorporateLegacyCheckReference,
    CorporatePhaseCounts,
    CorporatePublicPhaseReference,
    CorporatePublicReceiptReference,
    CorporateResultProof,
    CorporateSourceProjection,
    CorporateTransitionEvidence,
    CorporateTransitionSnapshot,
    actual_fault,
    assessment_state,
    head_fingerprint,
    legacy_check_reference,
    normal_wait,
    project_source,
    reference_change,
    sampled_fault,
    subject_reference,
    validate_transition,
)
from laicai.platform.incident_schemas import CorporateSnapshot, IncidentSnapshot

START = AT - timedelta(hours=1)
EVENT = "8" * 64


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def captured(
    *,
    index=1,
    status="blocked",
    reason="CORPORATE_PROVIDER_UNAVAILABLE",
    revision=2,
    initial=False,
    role="strategy",
    before=None,
    seconds=0,
):
    raw = source(initial=initial, revision=revision, role=role)
    raw["id"] = index
    raw["captured_at"] += timedelta(seconds=seconds)
    if not initial:
        raw["after"].update(
            status=status, reason_code=reason, last_checked_at=AT + timedelta(seconds=seconds)
        )
    if before is not None:
        raw.update(operation="update", before=before.after.model_dump(mode="python"))
    return validate_corporate_source_event(raw)


def fault(projection, *, origin="source", earlier=False):
    row = projection.after
    return CorporateFaultReference(
        origin=origin,
        source_event_id=projection.id if origin == "source" else None,
        platform_event_id=EVENT if origin == "sample" else None,
        status=row.status if origin == "source" else "sampled_notice",
        reason_code=row.reason_code if origin == "source" else "ACCOUNT_JOB_BLOCKED",
        occurred_at=row.last_checked_at - timedelta(seconds=1) if earlier else row.last_checked_at,
        head_revision=projection.head_revision,
        checked_revision=row.last_seen_revision,
    )


def proof(projection, *, progress=False):
    row = projection.after
    return CorporateResultProof(
        status="verified",
        reason="VERIFIED",
        source_event_id=projection.id,
        outcome="check_progress" if progress else "check_ready",
        source_checked_at=row.last_checked_at,
        checked_revision=projection.head_revision,
        reference_change=reference_change(projection),
        receipt=CorporatePublicReceiptReference(
            receipt_id="f" * 64,
            input_hash=row.last_input_hash,
            covered_from=AT - timedelta(days=1),
            covered_through=AT + timedelta(days=1),
            available_at=AT - timedelta(minutes=10),
            recorded_at=AT - timedelta(minutes=1),
            valid_until=AT + timedelta(hours=1),
            verification="frozen_source_gate",
        ),
        phase_counts=CorporatePhaseCounts(
            record=int(progress), accrue=0, pay=0, split=int(not progress)
        ),
        latest_phase=CorporatePublicPhaseReference(
            fact_reference="1" * 64,
            revision=1,
            action_reference="2" * 64,
            phase="record" if progress else "split",
            terms_fingerprint="3" * 64,
            receipt_reference="4" * 64,
            effective_at=AT - timedelta(days=1),
            processed_at=AT - timedelta(minutes=1),
        ),
        remaining_phase_count=2 if progress else 0,
        phases_fingerprint="5" * 64,
        head_fingerprint=projection.head_fingerprint,
        prefix_fingerprint="6" * 64,
        verification="captured_check_frozen_inputs_and_replayed_phases",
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
    return CorporateTransitionSnapshot(
        contract=CONTRACT,
        corporate_transition=CorporateTransitionEvidence(
            source_projection=projection,
            capture_started_at=START,
            source_fingerprint="7" * 64,
            basis_event_id=previous_id,
            assessment=assessment,
            fault=fault(projection) if assessment == "fault" else previous_fault,
            legacy_check=legacy,
            historical=historical,
            result=proof(projection, progress=assessment == "progress_verified")
            if assessment in {"ready_verified", "progress_verified"}
            else None,
        ),
    )


def sampled(*, waiting=False, role="strategy"):
    owner = OWNER if role == "benchmark" else ACCOUNT
    task = AlertItem.model_validate(
        {
            "id": "9" * 64,
            "kind": "corporate_action",
            "object_id": owner,
            "instrument_id": "TEST:CORPORATE_SOURCE",
            "occurred_at": AT - timedelta(minutes=2),
            "severity": "info" if waiting else "error",
            "state": "waiting" if waiting else "active",
            "reason_code": "ACCOUNT_JOB_WAITING_INPUT" if waiting else "ACCOUNT_JOB_BLOCKED",
            "message": "合成估值检查",
            "suggested_action": "仅核验原记录",
            "attempt": None,
            "source_status": "blocked",
            "recovery": None,
            "confirmation": None,
            "account_job": {
                "account_id": owner,
                "account_role": role,
                "currency": "CNY",
                "current_revision": 2,
                "last_seen_revision": 2,
                "next_check_at": AT + timedelta(minutes=1),
            },
        }
    )
    return IncidentSnapshot(task=task, scan=None, monitor=None)


def old_check(*, verified=True, role="strategy"):
    return CorporateSnapshot.model_validate(
        {
            "contract": "platform-corporate-check/v1",
            "corporate": {
                "basis_event_id": "a" * 64,
                "object_id": OWNER if role == "benchmark" else ACCOUNT,
                "account_role": role,
                "currency": "CNY",
                "reference_kind": "source_check" if verified else "platform_observation",
                "reference_at": AT - timedelta(minutes=3),
                "record_fingerprint": "b" * 64,
                "verification": "verified" if verified else "unverified",
                "reason_code": "CORPORATE_RECEIPT_VERIFIED"
                if verified
                else "CORPORATE_RECOVERY_UNVERIFIED",
                "source_checked_at": AT - timedelta(minutes=2) if verified else None,
                "next_check_at": AT + timedelta(minutes=1) if verified else None,
                "checked_revision": 2 if verified else None,
                "receipt": {
                    "receipt_id": "f" * 64,
                    "input_hash": "e" * 64,
                    "covered_from": AT - timedelta(days=1),
                    "covered_through": AT + timedelta(days=1),
                    "available_at": AT - timedelta(minutes=11),
                    "recorded_at": AT - timedelta(minutes=10),
                    "valid_until": AT + timedelta(hours=1),
                    "verification": "hash_and_metadata",
                }
                if verified
                else None,
            },
        }
    )


@pytest.mark.parametrize("role", ["strategy", "benchmark"])
def test_projection_exposes_visible_identity_without_hidden_run_or_raw_context(role):
    private = captured(role=role)
    projection = project_source(private)
    public = projection.model_dump(mode="json")
    assert projection.contract == PROJECTION_CONTRACT
    assert projection.identity.account_id == (OWNER if role == "benchmark" else ACCOUNT)
    assert projection.identity.account_role == role
    assert (
        not {"run_id", "context", "binding_hash", "pair_id", "head_fact_id", "head_state_hash"}
        & public.keys()
    )
    assert "account_id" not in public["after"]
    assert len(public["identity"]) == 6
    assert not {"venue", "timezone"} & public["identity"].keys()
    if role == "benchmark":
        encoded = json.dumps(public)
        assert ACCOUNT not in encoded
        for raw in (
            private.context.binding_hash,
            private.context.pair_id,
            private.context.head_state_hash,
            private.context.head_fact_id,
        ):
            assert raw not in encoded
    assert (
        projection.subject_reference
        == hashlib.sha256(f"alerts/v1:corporate_action:{private.run_id}".encode()).hexdigest()
    )


def test_binding_digest_stays_fixed_when_only_captured_head_advances():
    first = captured()
    later = captured(index=2, status="ready", reason=None, revision=3, before=first, seconds=1)
    one, two = project_source(first), project_source(later)
    assert stable_context(first.context) == stable_context(later.context)
    assert one.identity == two.identity
    assert one.subject_reference == two.subject_reference == subject_reference(first)
    assert one.identity.binding_fingerprint == digest(
        {"contract": "corporate-public-binding/v1", "identity": stable_context(first.context)}
    )
    assert one.head_fingerprint != two.head_fingerprint
    assert two.head_fingerprint == head_fingerprint(later)
    assert two.head_fingerprint == digest(
        {
            "contract": "corporate-captured-head/v1",
            "identity": stable_context(later.context),
            "revision": later.context.head_revision,
            "state_hash": later.context.head_state_hash,
            "fact_id": later.context.head_fact_id,
        }
    )
    old = snapshot(first)
    new = snapshot(
        later,
        assessment="ready_verified",
        previous_id=EVENT,
        previous_fault=old.corporate_transition.fault,
    )
    validate_transition(old, EVENT, new)
    assert assessment_state(new.corporate_transition) == "recovered"


def test_initial_wait_has_no_invented_occurrence_or_fault():
    value = snapshot(captured(initial=True), assessment="waiting")
    evidence = value.corporate_transition
    assert evidence.source_projection.after.last_checked_at is None
    assert evidence.fault is evidence.result is None
    assert assessment_state(evidence) == "waiting"
    validate_transition(None, None, value)


@pytest.mark.parametrize("reason", sorted(CORPORATE_WAIT_CODES))
def test_input_dependencies_are_waits_not_processing_faults(reason):
    private = captured(reason=reason)
    projection = project_source(private)
    assert normal_wait(projection.after) and not actual_fault(projection.after)
    value = snapshot(private, assessment="waiting")
    validate_transition(None, None, value)
    with pytest.raises(ValidationError):
        fault(projection)


@pytest.mark.parametrize("reason", sorted(CORPORATE_ERROR_CODES))
def test_known_processing_errors_are_actual_faults_not_input_waits(reason):
    private = captured(reason=reason)
    projection = project_source(private)
    assert actual_fault(projection.after) and not normal_wait(projection.after)
    value = snapshot(private)
    assert assessment_state(value.corporate_transition) == "open"
    validate_transition(None, None, value)


def test_unknown_source_cannot_claim_fault_ready_or_trusted_anchors():
    private = captured(reason="CORPORATE_REASON_UNRECOGNIZED")
    projection = project_source(private)
    assert not actual_fault(projection.after) and not normal_wait(projection.after)
    value = snapshot(private, assessment="source_unverified")
    assert assessment_state(value.corporate_transition) == "unverified"
    validate_transition(None, None, value)
    with pytest.raises(ValidationError):
        fault(projection)


@pytest.mark.parametrize("role", ["strategy", "benchmark"])
@pytest.mark.parametrize("waiting", [False, True])
def test_sampled_handoff_keeps_exact_fault_or_information_only_semantics(role, waiting):
    previous = sampled(waiting=waiting, role=role)
    expected = sampled_fault(previous.task, EVENT)
    assert (expected is None) == waiting
    private = captured(status="ready", reason=None, role=role)
    current = snapshot(
        private, assessment="ready_verified", previous_id=EVENT, previous_fault=expected
    )
    validate_transition(previous, EVENT, current)
    assert assessment_state(current.corporate_transition) == ("closed" if waiting else "recovered")
    assert current.corporate_transition.fault == expected


@pytest.mark.parametrize(
    "field", ["platform_event_id", "occurred_at", "head_revision", "checked_revision"]
)
def test_sampled_fault_handoff_cannot_replace_its_original_reference(field):
    previous = sampled()
    original = sampled_fault(previous.task, EVENT)
    raw = original.model_dump(mode="python")
    raw[field] = (
        AT - timedelta(minutes=1)
        if field == "occurred_at"
        else "a" * 64
        if field == "platform_event_id"
        else 3
    )
    changed = CorporateFaultReference.model_validate(raw)
    current = snapshot(
        captured(status="ready", reason=None, revision=4),
        assessment="ready_verified",
        previous_id=EVENT,
        previous_fault=changed,
    )
    with pytest.raises(ValueError):
        validate_transition(previous, EVENT, current)


@pytest.mark.parametrize("verified", [False, True])
def test_old_corporate_check_is_preserved_without_inventing_an_original_fault(verified):
    previous = old_check(verified=verified)
    before = previous.model_dump(mode="json")
    ref = legacy_check_reference(previous, EVENT)
    assert ref.verification == ("verified" if verified else "unverified")
    value = snapshot(
        captured(status="ready", reason=None),
        assessment="ready_verified",
        previous_id=EVENT,
        legacy=ref,
    )
    validate_transition(previous, EVENT, value)
    assert value.corporate_transition.fault is None
    assert assessment_state(value.corporate_transition) == "closed"
    assert previous.model_dump(mode="json") == before
    assert value.corporate_transition.legacy_check == ref


@pytest.mark.parametrize(
    "field", ["platform_event_id", "record_fingerprint", "checked_revision", "receipt_id"]
)
def test_old_check_handoff_rejects_substitution_of_valid_shaped_anchors(field):
    previous = old_check()
    ref = legacy_check_reference(previous, EVENT).model_dump(mode="python")
    ref[field] = 3 if field == "checked_revision" else "3" * 64
    changed = CorporateLegacyCheckReference.model_validate(ref)
    # Keep current check beyond any modified minimum, so transition validation
    # must compare the actual old reference, not just accept a valid new shape.
    private = captured(status="ready", reason=None, revision=4)
    value = snapshot(private, assessment="ready_verified", previous_id=EVENT, legacy=changed)
    with pytest.raises(ValueError):
        validate_transition(previous, EVENT, value)


@pytest.mark.parametrize(
    "where,key",
    [
        ("source_projection", "captured_at"),
        ("after", "last_checked_at"),
        ("after", "next_check_at"),
        ("receipt", "covered_from"),
        ("receipt", "covered_through"),
        ("receipt", "available_at"),
        ("receipt", "recorded_at"),
        ("receipt", "valid_until"),
    ],
)
@pytest.mark.parametrize("bad", ["naive", "offset", "epoch"])
def test_public_clocks_require_explicit_utc_not_browser_or_epoch_coercion(where, key, bad):
    value = snapshot(captured(status="ready", reason=None), assessment="ready_verified")
    raw = value.model_dump(mode="python")
    evidence = raw["corporate_transition"]
    target = (
        evidence["source_projection"]
        if where == "source_projection"
        else (
            evidence["source_projection"]["after"]
            if where == "after"
            else evidence["result"]["receipt"]
        )
    )
    clock = target[key]
    target[key] = (
        clock.replace(tzinfo=None)
        if bad == "naive"
        else (
            clock.astimezone(timezone(timedelta(hours=8))) if bad == "offset" else clock.timestamp()
        )
    )
    with pytest.raises(ValidationError):
        CorporateTransitionSnapshot.model_validate(raw)


@pytest.mark.parametrize(
    "path,value",
    [
        (("source_event_id",), 99),
        (("checked_revision",), 3),
        (("source_checked_at",), AT - timedelta(microseconds=1)),
        (("head_fingerprint",), "1" * 64),
        (("reference_change",), "changed"),
        (("receipt", "input_hash"), "3" * 64),
    ],
)
def test_verified_result_must_bind_this_source_head_check_and_report(path, value):
    raw = snapshot(captured(status="ready", reason=None), assessment="ready_verified").model_dump(
        mode="python"
    )
    target = raw["corporate_transition"]["result"]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValidationError):
        CorporateTransitionSnapshot.model_validate(raw)


@pytest.mark.parametrize(
    "key",
    [
        "outcome",
        "source_checked_at",
        "checked_revision",
        "reference_change",
        "receipt",
        "phase_counts",
        "latest_phase",
        "remaining_phase_count",
        "phases_fingerprint",
        "head_fingerprint",
        "prefix_fingerprint",
    ],
)
def test_unverified_result_withdraws_every_financial_anchor(key):
    raw = proof(project_source(captured(status="ready", reason=None))).model_dump(mode="python")
    raw.update(status="unverified", reason="INPUT_UNVERIFIED")
    kept = raw[key]
    for name in (
        "outcome",
        "source_checked_at",
        "checked_revision",
        "reference_change",
        "receipt",
        "phase_counts",
        "latest_phase",
        "remaining_phase_count",
        "phases_fingerprint",
        "head_fingerprint",
        "prefix_fingerprint",
    ):
        raw[name] = kept if name == key else None
    with pytest.raises(ValidationError):
        CorporateResultProof.model_validate(raw)


@pytest.mark.parametrize("field", ["head_revision", "checked_revision"])
def test_verified_check_cannot_move_behind_either_known_fault_revision(field):
    current = captured(index=2, status="ready", reason=None, revision=2)
    prior = {
        "origin": "sample",
        "source_event_id": None,
        "platform_event_id": EVENT,
        "status": "sampled_notice",
        "reason_code": "ACCOUNT_JOB_BLOCKED",
        "occurred_at": AT - timedelta(minutes=1),
        "head_revision": None,
        "checked_revision": None,
    }
    prior[field] = 3
    with pytest.raises(ValidationError):
        snapshot(
            current, assessment="ready_verified", previous_fault=CorporateFaultReference(**prior)
        )


@pytest.mark.parametrize("origin", ["source", "sample"])
def test_fault_assessment_needs_the_current_fault_not_an_inherited_reference(origin):
    private = captured(index=2)
    raw = snapshot(private).model_dump(mode="python")
    item = raw["corporate_transition"]["fault"]
    if origin == "source":
        item["source_event_id"] = 1
    else:
        item.update(
            origin="sample",
            source_event_id=None,
            platform_event_id=EVENT,
            status="sampled_notice",
            reason_code="ACCOUNT_JOB_BLOCKED",
        )
    with pytest.raises(ValidationError):
        CorporateTransitionSnapshot.model_validate(raw)


@pytest.mark.parametrize(
    "field",
    [
        "subject_reference",
        "identity",
        "capture_started_at",
        "head_revision",
        "same-revision-head",
        "historical",
        "legacy_check",
        "basis_event_id",
    ],
)
def test_transition_links_reject_identity_head_and_history_tampering(field):
    old = snapshot(captured(), historical=True)
    private = captured(index=2, status="ready", reason=None, before=captured(), seconds=1)
    new = snapshot(
        private,
        assessment="ready_verified",
        previous_id=EVENT,
        previous_fault=old.corporate_transition.fault,
        historical=True,
    )
    raw = new.model_dump(mode="python")
    evidence = raw["corporate_transition"]
    projection = evidence["source_projection"]
    if field == "subject_reference":
        projection[field] = "1" * 64
    elif field == "identity":
        projection[field]["account_id"] = OWNER
    elif field == "capture_started_at":
        evidence[field] -= timedelta(seconds=1)
    elif field == "head_revision":
        # Shape remains legal and its result is moved together: the link must
        # still reject a revision behind the prior captured head.
        projection[field] = 1
        projection["before"]["last_seen_revision"] = 1
        projection["after"]["last_seen_revision"] = 1
        evidence["result"]["checked_revision"] = 1
    elif field == "same-revision-head":
        projection["head_fingerprint"] = "1" * 64
        evidence["result"]["head_fingerprint"] = "1" * 64
    elif field == "historical":
        evidence[field] = False
    elif field == "legacy_check":
        evidence[field] = legacy_check_reference(old_check(verified=False), EVENT).model_dump(
            mode="python"
        )
    else:
        evidence[field] = "1" * 64
    with pytest.raises((ValueError, ValidationError)):
        validate_transition(old, EVENT, CorporateTransitionSnapshot.model_validate(raw))


def test_initial_healthy_ready_is_not_a_first_recovery_and_reused_report_preserves_time():
    initial = captured(status="ready", reason=None)
    value = snapshot(initial, assessment="ready_verified")
    with pytest.raises(ValueError):
        validate_transition(None, None, value)
    later = captured(index=2, status="ready", reason=None, before=initial, seconds=1)
    projection = project_source(later)
    assert reference_change(projection) == "unchanged"
    result = proof(projection)
    assert result.receipt.recorded_at < result.source_checked_at
    assert reference_change(project_source(initial)) == "first"


@pytest.mark.parametrize("change", ["before", "operation"])
def test_continuous_family_requires_the_exact_observed_update_edge(change):
    first = captured()
    old = snapshot(first)
    later = captured(index=2, status="ready", reason=None, before=first, seconds=1)
    raw = snapshot(
        later,
        assessment="ready_verified",
        previous_id=EVENT,
        previous_fault=old.corporate_transition.fault,
    ).model_dump(mode="python")
    evidence = raw["corporate_transition"]
    projection = evidence["source_projection"]
    if change == "before":
        # A valid closed reason still cannot replace the actual previous NEW.
        projection["before"]["reason_code"] = "CORPORATE_INPUT_INVALID"
    else:
        # Keep the standalone projection/result valid: only the continuous
        # history link establishes that this cannot be another first INSERT.
        projection.update(operation="insert", before=None)
        evidence["result"]["reference_change"] = "first"
    current = CorporateTransitionSnapshot.model_validate(raw)
    with pytest.raises(ValueError):
        validate_transition(old, EVENT, current)


def test_ack_basis_advances_without_changing_the_previous_source_edge():
    first = captured()
    old = snapshot(first)
    acknowledged_event_id = "c" * 64
    later = captured(index=2, status="ready", reason=None, before=first, seconds=1)
    current = snapshot(
        later,
        assessment="ready_verified",
        previous_id=acknowledged_event_id,
        previous_fault=old.corporate_transition.fault,
    )
    validate_transition(old, acknowledged_event_id, current)
    assert (
        current.corporate_transition.source_projection.before
        == old.corporate_transition.source_projection.after
    )
    assert current.corporate_transition.fault == old.corporate_transition.fault


@pytest.mark.parametrize(
    "name", ["run_id", "context", "account_id", "binding_hash", "head_fact_id"]
)
def test_closed_public_projection_rejects_reintroduced_private_keys(name):
    raw = project_source(captured(role="benchmark")).model_dump(mode="python")
    raw[name] = ACCOUNT
    with pytest.raises(ValidationError):
        CorporateSourceProjection.model_validate(raw)


def test_roundtrip_and_models_are_frozen_without_implicit_null_private_fields():
    value = snapshot(captured())
    raw = value.model_dump(mode="json")
    assert CorporateTransitionSnapshot.model_validate(raw) == value
    assert set(raw) == {"contract", "corporate_transition"}
    with pytest.raises(ValidationError):
        value.corporate_transition.source_projection.identity.account_id = OWNER
    assert copy.deepcopy(raw) == raw


def test_private_timezone_is_committed_but_not_publicly_relabelled():
    one = captured()
    raw = one.model_dump(mode="python")
    raw["context"]["timezone"] = "Asia/Shanghai"
    two = validate_corporate_source_event(raw)
    first, later = project_source(one), project_source(two)
    assert first.identity.model_dump(exclude={"binding_fingerprint"}) == later.identity.model_dump(
        exclude={"binding_fingerprint"}
    )
    assert first.identity.binding_fingerprint != later.identity.binding_fingerprint
    assert "Asia/Shanghai" not in later.model_dump_json()


def test_progress_proof_preserves_fault_and_waiting_not_a_ready_recovery():
    first = captured()
    old = snapshot(first)
    later = captured(index=2, status="waiting", reason=None, revision=3, before=first, seconds=1)
    current = snapshot(
        later,
        assessment="progress_verified",
        previous_id=EVENT,
        previous_fault=old.corporate_transition.fault,
    )
    validate_transition(old, EVENT, current)
    evidence = current.corporate_transition
    assert assessment_state(evidence) == "waiting"
    assert evidence.fault == old.corporate_transition.fault
    assert evidence.result.outcome == "check_progress"
    assert evidence.result.remaining_phase_count == 2
    assert evidence.result.phase_counts.record == 1


def test_first_progress_does_not_invent_a_previous_fault():
    value = snapshot(captured(status="waiting", reason=None), assessment="progress_verified")
    validate_transition(None, None, value)
    assert value.corporate_transition.fault is None
    assert assessment_state(value.corporate_transition) == "waiting"


@pytest.mark.parametrize("progress", [False, True])
def test_remaining_work_matches_progress_or_ready_not_just_source_status(progress):
    raw = proof(
        project_source(captured(status="waiting" if progress else "ready", reason=None)),
        progress=progress,
    ).model_dump(mode="python")
    raw["remaining_phase_count"] = 0 if progress else 1
    with pytest.raises(ValidationError):
        CorporateResultProof.model_validate(raw)


@pytest.mark.parametrize("field", ["record", "accrue", "pay", "split"])
@pytest.mark.parametrize("bad", [True, -1, 9007199254740992])
def test_phase_counters_are_bounded_strict_integers(field, bad):
    raw = {"record": 1, "accrue": 1, "pay": 1, "split": 1}
    raw[field] = bad
    with pytest.raises(ValidationError):
        CorporatePhaseCounts.model_validate(raw)


@pytest.mark.parametrize(
    "counts",
    [
        {"record": 0, "accrue": 1, "pay": 0, "split": 0},
        {"record": 1, "accrue": 0, "pay": 1, "split": 0},
    ],
)
def test_dividend_phase_counts_cannot_outrun_record_or_accrual(counts):
    with pytest.raises(ValidationError):
        CorporatePhaseCounts.model_validate(counts)


@pytest.mark.parametrize(
    "change",
    [
        "empty-latest",
        "missing-latest",
        "future-processed",
        "future-revision",
        "uncounted-kind",
        "over-head",
    ],
)
def test_phase_summary_is_bound_to_the_current_fixed_prefix(change):
    raw = proof(project_source(captured(status="ready", reason=None))).model_dump(mode="python")
    if change == "empty-latest":
        raw["phase_counts"]["split"] = 0
    elif change == "missing-latest":
        raw["latest_phase"] = None
    elif change == "future-processed":
        raw["latest_phase"]["processed_at"] = AT + timedelta(seconds=1)
    elif change == "future-revision":
        raw["latest_phase"]["revision"] = 3
    elif change == "uncounted-kind":
        raw["latest_phase"]["phase"] = "record"
    else:
        raw["phase_counts"]["split"] = 3
    with pytest.raises(ValidationError):
        CorporateResultProof.model_validate(raw)


def test_zero_phase_ready_prefix_retains_null_latest_without_inventing_a_phase():
    raw = proof(project_source(captured(status="ready", reason=None))).model_dump(mode="python")
    raw.update(
        checked_revision=0, phase_counts=dict(record=0, accrue=0, pay=0, split=0), latest_phase=None
    )
    value = CorporateResultProof.model_validate(raw)
    assert value.latest_phase is None and value.remaining_phase_count == 0


def progress_edge(*, revision=4):
    first = captured(status="waiting", reason=None, revision=3)
    previous = snapshot(first, assessment="progress_verified")
    later = captured(
        index=2, status="waiting", reason=None, revision=revision, before=first, seconds=1
    )
    current = snapshot(later, assessment="progress_verified", previous_id=EVENT)
    return previous, current.model_dump(mode="python")


@pytest.mark.parametrize(
    "change",
    [
        "counts-decrease",
        "same-head-counts",
        "same-head-latest",
        "same-head-fingerprint",
        "same-counts-latest",
        "same-counts-fingerprint",
        "increase-old-latest",
        "increase-same-fingerprint",
    ],
)
def test_verified_link_cannot_rewrite_the_previously_replayed_phase_prefix(change):
    previous, raw = progress_edge(revision=3 if change.startswith("same-head") else 4)
    result = raw["corporate_transition"]["result"]
    if change == "counts-decrease":
        result.update(phase_counts=dict(record=0, accrue=0, pay=0, split=0), latest_phase=None)
    elif change in {"same-head-counts", "increase-old-latest", "increase-same-fingerprint"}:
        result["phase_counts"]["record"] = 2
        if change != "increase-same-fingerprint":
            result["phases_fingerprint"] = "a" * 64
        if change == "increase-same-fingerprint":
            result["latest_phase"]["revision"] = 4
    elif change.endswith("latest"):
        result["latest_phase"]["fact_reference"] = "a" * 64
    else:
        result["phases_fingerprint"] = "a" * 64
    # Every mutation is a valid standalone current proof. Its immutable prefix
    # only becomes contradictory when linked with the actual previous proof.
    current = CorporateTransitionSnapshot.model_validate(raw)
    with pytest.raises(ValueError):
        validate_transition(previous, EVENT, current)


def test_nonaction_head_growth_preserves_the_entire_old_phase_summary():
    previous, raw = progress_edge()
    current = CorporateTransitionSnapshot.model_validate(raw)
    validate_transition(previous, EVENT, current)
    old, new = previous.corporate_transition.result, current.corporate_transition.result
    assert old.checked_revision < new.checked_revision
    assert old.phase_counts == new.phase_counts
    assert old.latest_phase == new.latest_phase
    assert old.phases_fingerprint == new.phases_fingerprint


def test_phase_growth_after_old_head_is_valid_progress_not_recovery():
    previous, raw = progress_edge()
    result = raw["corporate_transition"]["result"]
    result["phase_counts"]["record"] = 2
    result["latest_phase"].update(revision=4, fact_reference="a" * 64)
    result["phases_fingerprint"] = "b" * 64
    current = CorporateTransitionSnapshot.model_validate(raw)
    validate_transition(previous, EVENT, current)
    assert assessment_state(current.corporate_transition) == "waiting"


def test_progress_to_ready_can_add_actual_later_dividend_phases():
    first = captured(status="waiting", reason=None, revision=3)
    previous = snapshot(first, assessment="progress_verified")
    later = captured(index=2, status="ready", reason=None, revision=5, before=first, seconds=1)
    raw = snapshot(later, assessment="ready_verified", previous_id=EVENT).model_dump(mode="python")
    result = raw["corporate_transition"]["result"]
    result["phase_counts"] = dict(record=1, accrue=1, pay=1, split=0)
    result["latest_phase"].update(phase="pay", revision=5, fact_reference="a" * 64)
    result["phases_fingerprint"] = "b" * 64
    current = CorporateTransitionSnapshot.model_validate(raw)
    validate_transition(previous, EVENT, current)
    assert assessment_state(current.corporate_transition) == "closed"
