"""Versioned delivered evidence; old snapshots and ACK bytes stay unchanged."""

from copy import deepcopy
from datetime import timedelta
from hashlib import sha256

import pytest
from pydantic import ValidationError
from test_alert_routes import alert
from test_incident_store import Session, command, finding
from test_task_source_contract import NOW, RUN, source_event

from laicai.platform import incident_store as store
from laicai.platform.incident_contract import IncidentError, semantic_signature, validate_finding
from laicai.platform.incident_schemas import Finding, IncidentBinding, parse_snapshot
from laicai.platform.task_source_contract import validate_source_event
from laicai.platform.task_transition_contract import (
    TaskTransitionEvidence,
    TaskTransitionSnapshot,
    assessment_state,
    source_fingerprint,
    source_occurred_at,
    task_identity,
)


def transition(*, number=1, basis=None, status="failed", assessment="fault", historical=False):
    raw = source_event()
    raw["id"] = number
    raw["after"].update(status=status, reason_code="PROCESSING_FAILED", attempt=1)
    source = validate_source_event(raw)
    evidence = {
        "source": source,
        "capture_started_at": NOW - timedelta(seconds=1),
        "source_fingerprint": source_fingerprint(source),
        "basis_event_id": basis,
        "assessment": assessment,
        "fault": {
            "origin": "source",
            "source_event_id": number if assessment == "fault" else 1,
            "platform_event_id": None,
            "status": "failed",
            "reason_code": "PROCESSING_FAILED",
            "attempt": 1,
            "occurred_at": source_occurred_at(source),
        },
        "historical": historical,
        "result": None,
    }
    kind, scope, instrument = task_identity(source)
    return Finding(
        binding=IncidentBinding(
            source_scope=scope,
            source_type="task",
            source_key=kind,
            source_id=sha256(f"alerts/v1:{kind}:{RUN}".encode()).hexdigest(),
            instrument_id=instrument,
        ),
        state=assessment_state(assessment),
        source_occurred_at=source_occurred_at(source),
        snapshot=TaskTransitionSnapshot(
            contract="platform-task-transition/v1", task_transition=evidence
        ),
    )


def append(session, value):
    return store.append_finding(session, value, detected_at=NOW, recorded_at=NOW)


def test_new_variant_has_its_own_bytes_signature_and_exact_source_identity():
    value = transition()
    assert validate_finding(value, detected_at=NOW) == value
    raw = value.snapshot.model_dump(mode="json")
    assert set(raw) == {"contract", "task_transition"}
    assert parse_snapshot(raw) == value.snapshot
    assert semantic_signature(value) != semantic_signature(transition(number=2))
    assert value.snapshot.task is value.snapshot.scan is value.snapshot.monitor is None


@pytest.mark.parametrize(
    "mutate",
    [
        lambda v: v.update(source_fingerprint="a" * 64),
        lambda v: v.update(capture_started_at=NOW + timedelta(seconds=1)),
        lambda v: v["fault"].update(origin="sample"),
        lambda v: v["fault"].update(platform_event_id="a" * 64),
        lambda v: v["fault"].update(source_event_id=2),
        lambda v: v["fault"].update(status="missed"),
        lambda v: v.update(assessment="success_verified"),
        lambda v: v.update(assessment="cancelled"),
        lambda v: v.update(assessment="continuing"),
        lambda v: v.update(historical=1),
        lambda v: v.update(raw_error="PRIVATE_TRANSITION_CANARY"),
    ],
)
def test_bad_evidence_fails_closed_without_private_text(mutate):
    raw = transition().snapshot.task_transition.model_dump(mode="python")
    mutate(raw)
    with pytest.raises(ValidationError) as caught:
        TaskTransitionEvidence.model_validate(raw)
    assert "PRIVATE_TRANSITION_CANARY" not in str(caught.value)


@pytest.mark.parametrize("change", ["scope", "instrument", "kind", "source", "state", "clock"])
def test_finding_cannot_rebind_or_invent_success(change):
    raw = transition().model_dump(mode="python")
    if change in {"scope", "instrument", "kind", "source"}:
        field, value = {
            "scope": ("source_scope", "real"),
            "instrument": ("instrument_id", "TEST:OTHER"),
            "kind": ("source_key", "backtest"),
            "source": ("source_id", "a" * 64),
        }[change]
        raw["binding"][field] = value
    elif change == "state":
        raw["state"] = "recovered"
    else:
        raw["source_occurred_at"] = NOW
    with pytest.raises(IncidentError):
        validate_finding(raw, detected_at=NOW)


def test_ack_copies_source_id_and_next_observed_uses_ack_as_exact_basis():
    session = Session()
    first = append(session, transition())
    receipt = store.acknowledge(
        session,
        incident_id=first.incident_id,
        command=command(first).model_copy(update={"scope": "fixture"}),
        now=NOW,
    )
    ack = session.events[-1]
    assert ack.snapshot == first.snapshot
    assert ack.snapshot["task_transition"]["source"]["id"] == 1
    next_value = transition(
        number=2, basis=receipt.event_id, status="running", assessment="continuing"
    )
    later = append(session, next_value)
    assert later.ordinal == 3 and later.state == "waiting"
    assert store.read_rows(session, scope="fixture", checked_at=NOW)[1][0].acknowledgement is None
    with pytest.raises(IncidentError):
        append(session, transition(number=3, basis=first.id))


def test_new_history_cannot_fall_back_to_sample_or_absence():
    session = Session()
    first = append(session, transition())
    legacy = alert(scope="fixture")
    legacy.update(
        object_id=RUN,
        id=first.snapshot["task_transition"]["source_fingerprint"],
        instrument_id="TEST:SOURCE_CAPTURE",
    )
    legacy["id"] = transition().binding.source_id
    with pytest.raises(IncidentError):
        append(session, finding(scope="fixture", task=legacy))
    with pytest.raises(IncidentError):
        store.append_not_reported(session, first.incident_id, detected_at=NOW, recorded_at=NOW)
    assert len(session.events) == 1


def test_legacy_bytes_are_preserved_and_historical_missed_never_disappears():
    session = Session()
    legacy = alert(scope="fixture")
    legacy.update(
        object_id=RUN,
        id=transition().binding.source_id,
        instrument_id="TEST:SOURCE_CAPTURE",
        source_status="missed",
    )
    first = append(session, finding(scope="fixture", task=legacy))
    frozen = deepcopy(first.snapshot)
    with pytest.raises(IncidentError):
        append(session, transition(basis=first.id))
    later = append(session, transition(basis=first.id, historical=True))
    row = store.read_rows(session, scope="fixture", checked_at=NOW)[1][0]
    assert row.history_terminal is True and first.snapshot == frozen
    with pytest.raises(IncidentError):
        append(session, transition(number=2, basis=later.id))


@pytest.mark.parametrize("number", [1, 2])
def test_repeated_or_backward_observed_source_is_not_a_new_platform_version(number):
    session = Session()
    first = append(session, transition(number=2))
    with pytest.raises(IncidentError):
        append(session, transition(number=number, basis=first.id))
