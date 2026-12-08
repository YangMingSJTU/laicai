"""Public projections, stream handoff and receipt binding without PostgreSQL."""

from copy import deepcopy
from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from test_alert_routes import confirmation
from test_confirmation_source_contract import AT, source
from test_incident_store import Session, append, command, finding, rows
from test_task_source_delivery import event as task_event
from test_task_source_delivery import harness as harness

from laicai.platform import confirmation_source_delivery as delivery
from laicai.platform import incident_store as store
from laicai.platform import task_source_delivery as shared_delivery
from laicai.platform.confirmation_source_contract import (
    source_fingerprint,
    validate_confirmation_source_event,
)
from laicai.platform.confirmation_source_models import PlatformConfirmationSourceCapture
from laicai.platform.confirmation_transition_contract import (
    ConfirmationResultProof,
    ConfirmationTransitionSnapshot,
    project_source,
    validate_transition,
)
from laicai.platform.incident_contract import IncidentError, binding_id
from laicai.platform.incident_models import PlatformIncidentEvent

START = AT - timedelta(days=1)
CHECKED = AT + timedelta(seconds=2)


def event(index=1, *, prior=None, is_attempt=False, role="strategy", **changes):
    if prior is not None:
        is_attempt = prior.source_relation == "confirmation_attempts"
    raw = source(attempt=is_attempt, role=role)
    raw["id"] = index
    if prior is not None:
        raw.update(operation="update", before=prior.after.model_dump(mode="json"))
        raw["after"] = deepcopy(raw["before"])
    raw["after"].update(changes)
    return validate_confirmation_source_event(raw, capture_started_at=START)


def observe(item, *, prefix=(), previous=None, session=None):
    return delivery.finding(session, item, prefix, previous, started=START, checked=CHECKED)


def previous(value, *, identifier="e" * 64):
    return SimpleNamespace(snapshot=value.snapshot, event_id=identifier, history_terminal=False)


def proof(item, *, run=2, attempt=3, verified=True, outcome="new_confirmation"):
    number = getattr(item.after, "number", getattr(item.after, "attempt", None))
    return ConfirmationResultProof(
        status="verified" if verified else "unverified",
        reason="VERIFIED" if verified else "ATTEMPT_UNCONFIRMED",
        outcome=outcome if verified else None,
        run_source_event_id=run,
        attempt_source_event_id=attempt,
        command_key=f"confirm:{item.run_id}:{number}" if verified else None,
        response_revision=2 if verified else None,
        response_state_hash="1" * 64 if verified else None,
        prefix_fingerprint="2" * 64 if verified else None,
        confirmation_reference="3" * 64 if verified and outcome == "new_confirmation" else None,
        verification="immutable_command_and_replayed_prefix",
    )


def successful(monkeypatch, *, fault=False, verified=True, outcome="new_confirmation"):
    first = event(
        status="failed" if fault else "waiting_evidence",
        reason_code="PROCESSING_FAILED" if fault else "OPEN_EVIDENCE_MISSING",
        attempt=1,
        updated_at=AT,
    )
    old = observe(first)
    current = event(2, prior=first, status="succeeded", reason_code=None, attempt=2)
    monkeypatch.setattr(
        delivery,
        "prove_confirmation_result",
        lambda *args, **kwargs: proof(
            current, run=2, attempt=1, verified=verified, outcome=outcome
        ),
    )
    return first, old, current, observe(current, prefix=[first], previous=previous(old))


@pytest.mark.parametrize("status", ["waiting", "queued", "running", "succeeded"])
def test_healthy_baselines_do_not_manufacture_incidents(status):
    assert observe(event(status=status)) is None


@pytest.mark.parametrize("reason", ["OPEN_EVIDENCE_MISSING", "CORPORATE_EVIDENCE_WAIT", None])
def test_waiting_evidence_is_information_without_any_failure(reason):
    value = observe(event(status="waiting_evidence", reason_code=reason))
    assert value.state == "waiting"
    evidence = value.snapshot.confirmation_transition
    assert evidence.assessment == "waiting" and evidence.fault is None


@pytest.mark.parametrize(
    "status,attempt", [("failed", False), ("retry_wait", False), ("expired", True)]
)
def test_actual_failure_and_subsequent_wait_preserve_the_original_fields(status, attempt):
    item = event(is_attempt=attempt, status=status, reason_code="LEASE_EXPIRED")
    old = observe(item)
    assert old.state == "open"
    queued = event(2, prior=item, status="queued", reason_code=None)
    value = observe(queued, prefix=[item], previous=previous(old))
    assert value.state == "waiting"
    assert (
        value.snapshot.confirmation_transition.fault == old.snapshot.confirmation_transition.fault
    )


@pytest.mark.parametrize("status", ["unknown", "failed", "waiting_evidence"])
def test_unknown_source_reason_is_never_a_verified_recovery(status):
    value = observe(event(status=status, reason_code="TASK_REASON_UNRECOGNIZED"))
    assert value.state == "unverified"


@pytest.mark.parametrize(
    "fault,verified,state",
    [(False, True, "closed"), (True, True, "recovered"), (True, False, "unverified")],
)
@pytest.mark.parametrize("outcome", ["new_confirmation", "existing_terminal"])
def test_completion_is_independent_of_whether_a_prior_fault_or_new_fact_exists(
    monkeypatch, fault, verified, state, outcome
):
    _, old, _, value = successful(monkeypatch, fault=fault, verified=verified, outcome=outcome)
    assert value.state == state
    assert (
        value.snapshot.confirmation_transition.fault == old.snapshot.confirmation_transition.fault
    )
    assert value.snapshot.confirmation_transition.result.outcome == (outcome if verified else None)


@pytest.mark.parametrize(
    "mutation",
    [
        "other_attempt",
        "old_pair",
        "success_reason",
        "future_source",
        "financial_extra",
        "hidden_extra",
    ],
)
def test_public_contract_rejects_mismatched_result_or_private_fields(monkeypatch, mutation):
    _, _, _, value = successful(monkeypatch)
    raw = value.snapshot.model_dump(mode="json")
    evidence = raw["confirmation_transition"]
    result = evidence["result"]
    if mutation == "other_attempt":
        result["command_key"] = result["command_key"].removesuffix(":2") + ":3"
    elif mutation == "old_pair":
        result.update(run_source_event_id=1, attempt_source_event_id=1)
    elif mutation == "success_reason":
        evidence["source_projection"]["after"]["reason_code"] = "PROCESSING_FAILED"
    elif mutation == "future_source":
        result["attempt_source_event_id"] = 3
    elif mutation == "financial_extra":
        result["response"] = {"cash": "SECRET"}
    else:
        evidence["source_projection"]["identity"]["pair_id"] = "SECRET"
    with pytest.raises(ValidationError):
        ConfirmationTransitionSnapshot.model_validate(raw)


def test_benchmark_projection_strips_private_identity_before_event_hash_and_ack():
    item = event(role="benchmark", status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    value = observe(item)
    session = Session()
    first = append(session, value, at=CHECKED)
    cmd = command(first, scope="fixture")
    store.acknowledge(session, incident_id=first.incident_id, command=cmd, now=CHECKED)
    public = str(rows(session, scope="fixture", at=CHECKED)) + str(
        [r.snapshot for r in session.events]
    )
    for secret in (item.context.account_id, item.context.pair_id, item.context.submit_fact_id):
        assert secret not in public
    assert item.context.visible_account_id in public
    assert source_fingerprint(item) in public
    assert "evidence_id" not in public and "last_evidence_id" not in public


def test_new_contract_cannot_move_owner_erase_fault_or_skip_actual_head():
    first = event(status="failed", reason_code="PROCESSING_FAILED")
    old = observe(first)
    current = event(2, prior=first, status="queued", reason_code=None)
    value = observe(current, prefix=[first], previous=previous(old))
    validate_transition(old.snapshot, "e" * 64, value.snapshot)
    for mutation in ("head", "owner", "fault", "start", "source"):
        raw = value.snapshot.model_dump(mode="json")
        evidence = raw["confirmation_transition"]
        if mutation == "head":
            evidence["basis_event_id"] = "d" * 64
        elif mutation == "owner":
            evidence["source_projection"]["identity"]["account_id"] = item_uuid()
        elif mutation == "fault":
            evidence.update(fault=None, assessment="waiting")
        elif mutation == "start":
            evidence["capture_started_at"] = (START - timedelta(seconds=1)).isoformat()
        else:
            evidence["source_projection"]["id"] = 1
        with pytest.raises((ValidationError, ValueError)):
            validate_transition(
                old.snapshot, "e" * 64, ConfirmationTransitionSnapshot.model_validate(raw)
            )


def item_uuid():
    return "44444444-4444-4444-8444-444444444444"


@pytest.mark.parametrize("after_ack", [False, True])
def test_confirmation_can_never_be_replaced_by_sample_absence(after_ack):
    session = Session()
    first = append(session, finding(task=confirmation()), at=CHECKED)
    if after_ack:
        store.acknowledge(
            session, incident_id=first.incident_id, command=command(first), now=CHECKED
        )
    with pytest.raises(IncidentError):
        store.append_not_reported(
            session, first.incident_id, detected_at=CHECKED, recorded_at=CHECKED
        )


@pytest.mark.parametrize(
    "change", ["contract", "id", "fingerprint", "outcome", "future", "missing", "projection"]
)
def test_receipt_binds_exact_original_source_public_projection_and_event(change):
    item = event(status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    session = Session()
    stored = append(session, observe(item), at=CHECKED)
    receipt = SimpleNamespace(
        contract=delivery.DELIVERY_CONTRACT,
        source_event_id=item.id,
        source_fingerprint=source_fingerprint(item),
        recorded_at=CHECKED,
        outcome="observed",
        incident_id=binding_id(delivery.binding(item)),
        event_id=stored.id,
    )
    if change == "contract":
        receipt.contract = "platform-task-delivery/v1"
    elif change == "id":
        receipt.source_event_id = 2
    elif change == "fingerprint":
        receipt.source_fingerprint = "f" * 64
    elif change == "outcome":
        receipt.outcome = "ignored"
    elif change == "future":
        receipt.recorded_at = CHECKED + timedelta(seconds=1)
    elif change == "missing":
        receipt.event_id = "f" * 64
    else:
        stored.snapshot["confirmation_transition"]["source_projection"]["after"]["reason_code"] = (
            None
        )
    with pytest.raises((IncidentError, ValueError)):
        delivery.validate_receipt(
            receipt_session(session), receipt, item, started=START, checked=CHECKED
        )


def test_non_utc_database_event_copy_is_not_a_mutation_or_a_hash_change():
    item = event(status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    session = Session()
    stored = append(session, observe(item), at=CHECKED)
    for key in ("source_occurred_at", "detected_at", "recorded_at"):
        setattr(stored, key, getattr(stored, key).astimezone(timezone(timedelta(hours=8))))
    before = deepcopy(vars(stored))
    receipt = SimpleNamespace(
        contract=delivery.DELIVERY_CONTRACT,
        source_event_id=item.id,
        source_fingerprint=source_fingerprint(item),
        recorded_at=CHECKED,
        outcome="observed",
        incident_id=stored.incident_id,
        event_id=stored.id,
    )
    delivery.validate_receipt(
        receipt_session(session), receipt, item, started=START, checked=CHECKED
    )
    assert {k: v for k, v in vars(stored).items() if k != "_sa_instance_state"} == {
        k: v for k, v in before.items() if k != "_sa_instance_state"
    }


@pytest.mark.parametrize("mutation", ["duplicate", "reversed_time", "context", "before"])
def test_source_edge_requires_same_identity_exact_old_and_monotone_clocks(mutation):
    first = event(status="waiting_evidence")
    current = event(2, prior=first, status="queued")
    raw = current.model_dump(mode="json")
    if mutation == "duplicate":
        raw["id"] = 1
    elif mutation == "reversed_time":
        raw["captured_at"] = (AT - timedelta(seconds=1)).isoformat()
    elif mutation == "context":
        raw["context"]["binding_hash"] = "f" * 64
    else:
        raw["before"]["reason_code"] = "OPEN_EVIDENCE_MISSING"
    with pytest.raises((IncidentError, ValueError)):
        delivery.check_edge([first], validate_confirmation_source_event(raw))


def test_public_projection_is_deterministic_but_does_not_reproduce_private_hash():
    item = event(role="benchmark")
    projection = project_source(item)
    assert projection == project_source(item)
    assert projection.identity.account_id == item.context.visible_account_id
    assert set(projection.after.model_dump()) == set(item.after.model_dump()) - {"last_evidence_id"}


def receipt_session(session):
    return SimpleNamespace(
        get=lambda _model, identity: next(
            (row for row in session.events if row.id == identity), None
        )
    )


def legacy(item, *, waiting=False):
    task = confirmation(scope="fixture", state="waiting" if waiting else "active")
    task.update(
        id=delivery.binding(item).source_id,
        object_id=item.run_id,
        instrument_id=item.context.instrument_id,
        occurred_at=AT,
        attempt=1,
        reason_code="CONFIRMATION_WAITING_EVIDENCE" if waiting else "PROCESSING_FAILED",
    )
    task["confirmation"].update(
        account_id=item.context.visible_account_id,
        account_role=item.context.account_role,
        order_id=item.context.order_id,
        due_at=item.context.due_at,
        next_attempt_at=AT + timedelta(minutes=15) if waiting else None,
    )
    return finding(scope="fixture", task=task)


@pytest.mark.parametrize("waiting", [False, True])
def test_sample_handoff_preserves_actual_notice_and_can_be_acknowledged(waiting):
    item = event(status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    session = Session()
    first = append(session, legacy(item, waiting=waiting), at=CHECKED)
    store.acknowledge(
        session, incident_id=first.incident_id, command=command(first, scope="fixture"), now=CHECKED
    )
    old = rows(session, scope="fixture", at=CHECKED)[1][0]
    value = observe(item, previous=old)
    evidence = value.snapshot.confirmation_transition
    if waiting:
        assert evidence.fault is None and evidence.assessment == "waiting"
    else:
        assert evidence.fault.origin == "sample"
        assert evidence.fault.status == "sampled_notice"
        assert evidence.fault.platform_event_id == old.event_id
    append(session, value, at=CHECKED)
    assert rows(session, scope="fixture", at=CHECKED)[1][0].acknowledgement is None


def test_earlier_unknown_fault_cannot_replace_a_later_sampled_failure():
    item = event(status="failed", reason_code="TASK_REASON_UNRECOGNIZED")
    old = previous(legacy(item))
    value = observe(item, previous=old)
    evidence = value.snapshot.confirmation_transition
    assert evidence.assessment == "source_unverified"
    assert evidence.fault.origin == "sample" and evidence.fault.occurred_at == AT
    assert evidence.fault.platform_event_id == old.event_id


def install_confirmation_harness(harness, monkeypatch):
    original = shared_delivery.Session

    class MixedSession(original):
        def get(self, model, identity):
            if model is PlatformConfirmationSourceCapture:
                return SimpleNamespace(contract="platform-confirmation-source/v1", started_at=START)
            if model is PlatformIncidentEvent:
                return harness.events.get(identity)
            return super().get(model, identity)

    monkeypatch.setattr(shared_delivery, "Session", MixedSession)


def test_shared_atomic_consumer_dispatches_old_and_new_contracts_without_relabeling(
    harness, monkeypatch
):
    install_confirmation_harness(harness, monkeypatch)
    harness.add(task_event())
    item = event(2, status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    harness.add(item)
    result = shared_delivery.consume_once(harness.engine, None, clock=lambda: CHECKED)
    assert result == dict(status="recorded", consumed=2, observations=1, ignored=1, has_more=False)
    assert harness.receipts[1].contract == "platform-task-delivery/v1"
    assert harness.receipts[2].contract == "platform-task-delivery/v2"
    assert harness.receipts[2].source_fingerprint == source_fingerprint(item)
    assert (
        shared_delivery.consume_once(harness.engine, None, clock=lambda: CHECKED)["consumed"] == 0
    )


@pytest.mark.parametrize("boundary", ["append", "receipt"])
def test_new_family_append_and_receipt_rollback_together(harness, monkeypatch, boundary):
    install_confirmation_harness(harness, monkeypatch)
    harness.add(event(status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING"))
    name = "_append_finding" if boundary == "append" else "_record_delivery"
    original = getattr(shared_delivery, name)

    def crash(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("PRIVATE_CONFIRMATION_FAILURE")

    monkeypatch.setattr(shared_delivery, name, crash)
    with pytest.raises(IncidentError, match="^TASK_SOURCE_DELIVERY_UNAVAILABLE$") as error:
        shared_delivery.consume_once(harness.engine, None, clock=lambda: CHECKED)
    assert "PRIVATE" not in str(error.value)
    assert harness.receipts == {} and harness.findings == [] and harness.events == {}


@pytest.mark.parametrize("waiting", [False, True])
@pytest.mark.parametrize("mutation", ["reference", "reason", "attempt", "time", "erased"])
def test_sample_handoff_rejects_invented_or_erased_original_fault(waiting, mutation):
    item = event(status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    old = previous(legacy(item, waiting=waiting))
    value = observe(item, previous=old)
    raw = value.snapshot.model_dump(mode="json")
    evidence = raw["confirmation_transition"]
    if waiting:
        evidence["fault"] = dict(
            origin="sample",
            source_event_id=None,
            platform_event_id=old.event_id,
            status="sampled_notice",
            reason_code="PROCESSING_FAILED",
            attempt=1,
            occurred_at=AT.isoformat(),
        )
        evidence["assessment"] = "continuing"
    elif mutation == "erased":
        evidence.update(fault=None, assessment="waiting")
    elif mutation == "reference":
        evidence["fault"]["platform_event_id"] = "a" * 64
    elif mutation == "reason":
        evidence["fault"]["reason_code"] = "LEASE_EXPIRED"
    elif mutation == "attempt":
        evidence["fault"]["attempt"] = 3
    else:
        evidence["fault"]["occurred_at"] = (AT - timedelta(seconds=1)).isoformat()
    with pytest.raises((ValueError, ValidationError)):
        validate_transition(
            old.snapshot, old.event_id, ConfirmationTransitionSnapshot.model_validate(raw)
        )


@pytest.mark.parametrize(
    "location",
    [
        "capture_started_at",
        "captured_at",
        "due_at",
        "created_at",
        "updated_at",
        "next_attempt_at",
        "lease_until",
    ],
)
@pytest.mark.parametrize("invalid", [True, 1792569600, 1792569600.25])
def test_public_timestamp_fields_never_accept_numeric_or_boolean_coercion(location, invalid):
    value = observe(event(status="waiting_evidence"))
    raw = value.snapshot.model_dump(mode="json")
    evidence = raw["confirmation_transition"]
    projection = evidence["source_projection"]
    if location == "capture_started_at":
        evidence[location] = invalid
    elif location == "captured_at":
        projection[location] = invalid
    elif location == "due_at":
        projection["identity"][location] = invalid
    else:
        projection["after"][location] = invalid
    with pytest.raises(ValidationError):
        ConfirmationTransitionSnapshot.model_validate(raw)
