"""Independent public valuation contracts; detached synthetic DTOs, no resources."""

import copy
import hashlib
import json
from datetime import timedelta, timezone

import pytest
from pydantic import ValidationError
from test_valuation_source_contract import ACCOUNT, AT, OWNER, source

from laicai.platform.alert_schemas import AlertItem
from laicai.platform.incident_schemas import IncidentSnapshot, ValuationSnapshot
from laicai.platform.valuation_source_contract import (
    VALUATION_ERROR_CODES,
    VALUATION_WAIT_CODES,
    stable_context,
    validate_valuation_source_event,
)
from laicai.platform.valuation_transition_contract import (
    CONTRACT,
    PROJECTION_CONTRACT,
    ValuationFaultReference,
    ValuationLegacyCheckReference,
    ValuationPublicReportReference,
    ValuationResultProof,
    ValuationSourceProjection,
    ValuationTransitionEvidence,
    ValuationTransitionSnapshot,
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
    reason="VALUATION_PROVIDER_UNAVAILABLE",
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
    return validate_valuation_source_event(raw)


def fault(projection, *, origin="source", earlier=False):
    row = projection.after
    return ValuationFaultReference(
        origin=origin,
        source_event_id=projection.id if origin == "source" else None,
        platform_event_id=EVENT if origin == "sample" else None,
        status=row.status if origin == "source" else "sampled_notice",
        reason_code=row.reason_code if origin == "source" else "ACCOUNT_JOB_BLOCKED",
        occurred_at=row.last_checked_at - timedelta(seconds=1) if earlier else row.last_checked_at,
        head_revision=projection.head_revision,
        checked_revision=row.last_seen_revision,
    )


def proof(projection):
    row = projection.after
    return ValuationResultProof(
        status="verified",
        reason="VERIFIED",
        source_event_id=projection.id,
        outcome="ready_report",
        source_checked_at=row.last_checked_at,
        checked_revision=projection.head_revision,
        reference_change=reference_change(projection),
        report=ValuationPublicReportReference(
            report_id=row.last_report_id,
            sequence=7,
            account_revision=max(0, projection.head_revision - 1),
            state_hash="3" * 64,
            input_hash=row.last_input_hash,
            manifest_hash="4" * 64,
            payload_hash="5" * 64,
            as_of=AT - timedelta(days=1),
            known_at=AT - timedelta(minutes=10),
            recorded_at=AT - timedelta(minutes=1),
        ),
        head_fingerprint=projection.head_fingerprint,
        prefix_fingerprint="6" * 64,
        verification="captured_check_and_reproduced_report",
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
    return ValuationTransitionSnapshot(
        contract=CONTRACT,
        valuation_transition=ValuationTransitionEvidence(
            source_projection=projection,
            capture_started_at=START,
            source_fingerprint="7" * 64,
            basis_event_id=previous_id,
            assessment=assessment,
            fault=fault(projection) if assessment == "fault" else previous_fault,
            legacy_check=legacy,
            historical=historical,
            result=proof(projection) if assessment == "ready_verified" else None,
        ),
    )


def sampled(*, waiting=False, role="strategy"):
    owner = OWNER if role == "benchmark" else ACCOUNT
    task = AlertItem.model_validate(
        {
            "id": "9" * 64,
            "kind": "account_valuation",
            "object_id": owner,
            "instrument_id": "TEST:VALUATION_SOURCE",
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
    return ValuationSnapshot.model_validate(
        {
            "contract": "platform-valuation-check/v1",
            "valuation": {
                "basis_event_id": "a" * 64,
                "object_id": OWNER if role == "benchmark" else ACCOUNT,
                "account_role": role,
                "currency": "CNY",
                "reference_kind": "source_check" if verified else "platform_observation",
                "reference_at": AT - timedelta(minutes=3),
                "record_fingerprint": "b" * 64,
                "verification": "verified" if verified else "unverified",
                "reason_code": "VALUATION_REPORT_VERIFIED"
                if verified
                else "VALUATION_RECOVERY_UNVERIFIED",
                "source_checked_at": AT - timedelta(minutes=2) if verified else None,
                "next_check_at": AT + timedelta(minutes=1) if verified else None,
                "checked_revision": 2 if verified else None,
                "report": {
                    "report_id": "f" * 64,
                    "account_revision": 1,
                    "last_fact_id": "c" * 64,
                    "state_hash": "d" * 64,
                    "binding_hash": "e" * 64,
                    "input_hash": "f" * 64,
                    "manifest_hash": "1" * 64,
                    "payload_hash": "2" * 64,
                    "as_of": AT - timedelta(days=1),
                    "known_at": AT - timedelta(minutes=20),
                    "recorded_at": AT - timedelta(minutes=10),
                    "verification": "hash_and_anchor",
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
        == hashlib.sha256(f"alerts/v1:account_valuation:{private.run_id}".encode()).hexdigest()
    )


def test_binding_digest_stays_fixed_when_only_captured_head_advances():
    first = captured()
    later = captured(index=2, status="ready", reason=None, revision=3, before=first, seconds=1)
    one, two = project_source(first), project_source(later)
    assert stable_context(first.context) == stable_context(later.context)
    assert one.identity == two.identity
    assert one.subject_reference == two.subject_reference == subject_reference(first)
    assert one.identity.binding_fingerprint == digest(
        {"contract": "valuation-public-binding/v1", "identity": stable_context(first.context)}
    )
    assert one.head_fingerprint != two.head_fingerprint
    assert two.head_fingerprint == head_fingerprint(later)
    assert two.head_fingerprint == digest(
        {
            "contract": "valuation-captured-head/v1",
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
        previous_fault=old.valuation_transition.fault,
    )
    validate_transition(old, EVENT, new)
    assert assessment_state(new.valuation_transition) == "recovered"


def test_initial_wait_has_no_invented_occurrence_or_fault():
    value = snapshot(captured(initial=True), assessment="waiting")
    evidence = value.valuation_transition
    assert evidence.source_projection.after.last_checked_at is None
    assert evidence.fault is evidence.result is None
    assert assessment_state(evidence) == "waiting"
    validate_transition(None, None, value)


@pytest.mark.parametrize("reason", sorted(VALUATION_WAIT_CODES))
def test_input_dependencies_are_waits_not_processing_faults(reason):
    private = captured(reason=reason)
    projection = project_source(private)
    assert normal_wait(projection.after) and not actual_fault(projection.after)
    value = snapshot(private, assessment="waiting")
    validate_transition(None, None, value)
    with pytest.raises(ValidationError):
        fault(projection)


@pytest.mark.parametrize("reason", sorted(VALUATION_ERROR_CODES))
def test_known_processing_errors_are_actual_faults_not_input_waits(reason):
    private = captured(reason=reason)
    projection = project_source(private)
    assert actual_fault(projection.after) and not normal_wait(projection.after)
    value = snapshot(private)
    assert assessment_state(value.valuation_transition) == "open"
    validate_transition(None, None, value)


def test_unknown_source_cannot_claim_fault_ready_or_trusted_anchors():
    private = captured(reason="VALUATION_REASON_UNRECOGNIZED")
    projection = project_source(private)
    assert not actual_fault(projection.after) and not normal_wait(projection.after)
    value = snapshot(private, assessment="source_unverified")
    assert assessment_state(value.valuation_transition) == "unverified"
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
    assert assessment_state(current.valuation_transition) == ("closed" if waiting else "recovered")
    assert current.valuation_transition.fault == expected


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
    changed = ValuationFaultReference.model_validate(raw)
    current = snapshot(
        captured(status="ready", reason=None, revision=4),
        assessment="ready_verified",
        previous_id=EVENT,
        previous_fault=changed,
    )
    with pytest.raises(ValueError):
        validate_transition(previous, EVENT, current)


@pytest.mark.parametrize("verified", [False, True])
def test_old_valuation_check_is_preserved_without_inventing_an_original_fault(verified):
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
    assert value.valuation_transition.fault is None
    assert assessment_state(value.valuation_transition) == "closed"
    assert previous.model_dump(mode="json") == before
    assert value.valuation_transition.legacy_check == ref


@pytest.mark.parametrize(
    "field", ["platform_event_id", "record_fingerprint", "checked_revision", "report_id"]
)
def test_old_check_handoff_rejects_substitution_of_valid_shaped_anchors(field):
    previous = old_check()
    ref = legacy_check_reference(previous, EVENT).model_dump(mode="python")
    ref[field] = 3 if field == "checked_revision" else "3" * 64
    changed = ValuationLegacyCheckReference.model_validate(ref)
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
        ("report", "as_of"),
        ("report", "known_at"),
        ("report", "recorded_at"),
    ],
)
@pytest.mark.parametrize("bad", ["naive", "offset", "epoch"])
def test_public_clocks_require_explicit_utc_not_browser_or_epoch_coercion(where, key, bad):
    value = snapshot(captured(status="ready", reason=None), assessment="ready_verified")
    raw = value.model_dump(mode="python")
    evidence = raw["valuation_transition"]
    target = (
        evidence["source_projection"]
        if where == "source_projection"
        else (
            evidence["source_projection"]["after"]
            if where == "after"
            else evidence["result"]["report"]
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
        ValuationTransitionSnapshot.model_validate(raw)


@pytest.mark.parametrize(
    "path,value",
    [
        (("source_event_id",), 99),
        (("checked_revision",), 3),
        (("source_checked_at",), AT - timedelta(microseconds=1)),
        (("head_fingerprint",), "1" * 64),
        (("reference_change",), "changed"),
        (("report", "report_id"), "2" * 64),
        (("report", "input_hash"), "3" * 64),
    ],
)
def test_verified_result_must_bind_this_source_head_check_and_report(path, value):
    raw = snapshot(captured(status="ready", reason=None), assessment="ready_verified").model_dump(
        mode="python"
    )
    target = raw["valuation_transition"]["result"]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValidationError):
        ValuationTransitionSnapshot.model_validate(raw)


@pytest.mark.parametrize(
    "key",
    [
        "outcome",
        "source_checked_at",
        "checked_revision",
        "reference_change",
        "report",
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
        "report",
        "head_fingerprint",
        "prefix_fingerprint",
    ):
        raw[name] = kept if name == key else None
    with pytest.raises(ValidationError):
        ValuationResultProof.model_validate(raw)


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
            current, assessment="ready_verified", previous_fault=ValuationFaultReference(**prior)
        )


@pytest.mark.parametrize("origin", ["source", "sample"])
def test_fault_assessment_needs_the_current_fault_not_an_inherited_reference(origin):
    private = captured(index=2)
    raw = snapshot(private).model_dump(mode="python")
    item = raw["valuation_transition"]["fault"]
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
        ValuationTransitionSnapshot.model_validate(raw)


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
        previous_fault=old.valuation_transition.fault,
        historical=True,
    )
    raw = new.model_dump(mode="python")
    evidence = raw["valuation_transition"]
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
        validate_transition(old, EVENT, ValuationTransitionSnapshot.model_validate(raw))


def test_initial_healthy_ready_is_not_a_first_recovery_and_reused_report_preserves_time():
    initial = captured(status="ready", reason=None)
    value = snapshot(initial, assessment="ready_verified")
    with pytest.raises(ValueError):
        validate_transition(None, None, value)
    later = captured(index=2, status="ready", reason=None, before=initial, seconds=1)
    projection = project_source(later)
    assert reference_change(projection) == "unchanged"
    result = proof(projection)
    assert result.report.recorded_at < result.source_checked_at
    assert result.report.account_revision < result.checked_revision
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
        previous_fault=old.valuation_transition.fault,
    ).model_dump(mode="python")
    evidence = raw["valuation_transition"]
    projection = evidence["source_projection"]
    if change == "before":
        # A valid closed reason still cannot replace the actual previous NEW.
        projection["before"]["reason_code"] = "VALUATION_INPUT_INVALID"
    else:
        # Keep the standalone projection/result valid: only the continuous
        # history link establishes that this cannot be another first INSERT.
        projection.update(operation="insert", before=None)
        evidence["result"]["reference_change"] = "first"
    current = ValuationTransitionSnapshot.model_validate(raw)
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
        previous_fault=old.valuation_transition.fault,
    )
    validate_transition(old, acknowledged_event_id, current)
    assert (
        current.valuation_transition.source_projection.before
        == old.valuation_transition.source_projection.after
    )
    assert current.valuation_transition.fault == old.valuation_transition.fault


@pytest.mark.parametrize(
    "name", ["run_id", "context", "account_id", "binding_hash", "head_fact_id"]
)
def test_closed_public_projection_rejects_reintroduced_private_keys(name):
    raw = project_source(captured(role="benchmark")).model_dump(mode="python")
    raw[name] = ACCOUNT
    with pytest.raises(ValidationError):
        ValuationSourceProjection.model_validate(raw)


def test_roundtrip_and_models_are_frozen_without_implicit_null_private_fields():
    value = snapshot(captured())
    raw = value.model_dump(mode="json")
    assert ValuationTransitionSnapshot.model_validate(raw) == value
    assert set(raw) == {"contract", "valuation_transition"}
    with pytest.raises(ValidationError):
        value.valuation_transition.source_projection.identity.account_id = OWNER
    assert copy.deepcopy(raw) == raw
