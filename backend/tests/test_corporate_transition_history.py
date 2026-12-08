"""Cross-fault phase history with detached models and an in-memory session only."""

from copy import deepcopy
from datetime import timedelta

import pytest
from test_corporate_source_contract import AT
from test_corporate_transition_contract import captured, snapshot
from test_incident_store import Session, append, command, rows

from laicai.platform import incident_contract as contract
from laicai.platform import incident_store as store
from laicai.platform.corporate_source_delivery import binding
from laicai.platform.corporate_transition_contract import (
    CorporateTransitionSnapshot,
    assessment_state,
    validate_transition,
)
from laicai.platform.incident_schemas import Finding

BRIDGES = ("fault", "source_unverified", "ack", "fault_ack", "source_unverified_ack")
MUTATIONS = (
    "phase_regression",
    "same_head_counts",
    "same_head_latest",
    "same_head_fingerprint",
    "same_head_prefix_fingerprint",
    "nonaction_head_fingerprint",
    "increase_old_latest",
)
CHECKED = AT + timedelta(minutes=5)


def finding(private, value):
    evidence = value.corporate_transition
    return Finding(
        binding=binding(private),
        state=assessment_state(evidence),
        source_occurred_at=evidence.source_projection.after.last_checked_at,
        snapshot=value,
    )


def observe(session, private, value):
    return append(session, finding(private, value), at=private.captured_at + timedelta(seconds=1))


def bridge_history(bridge, *, role="strategy"):
    session = Session()
    first = captured(status="waiting", reason=None, revision=3, role=role)
    initial = snapshot(first, assessment="progress_verified")
    observe(session, first, initial)
    last_source = first
    if bridge != "ack":
        failed = bridge.startswith("fault")
        last_source = captured(
            index=2,
            status="blocked",
            reason="CORPORATE_PROVIDER_UNAVAILABLE" if failed else "CORPORATE_REASON_UNRECOGNIZED",
            revision=3,
            role=role,
            before=first,
            seconds=3,
        )
        value = snapshot(
            last_source,
            assessment="fault" if failed else "source_unverified",
            previous_id=session.events[-1].id,
        )
        observe(session, last_source, value)
    if bridge.endswith("ack"):
        previous = session.events[-1]
        store.acknowledge(
            session,
            incident_id=previous.incident_id,
            command=command(previous, scope="fixture"),
            now=AT + timedelta(seconds=8),
        )
    assert rows(session, scope="fixture", at=CHECKED)[0] == len(session.events)
    return session, first, last_source, initial


def next_value(session, last_source, *, revision=5, progress=False):
    source = captured(
        index=last_source.id + 1,
        status="waiting" if progress else "ready",
        reason=None,
        revision=revision,
        role=last_source.context.account_role,
        before=last_source,
        seconds=10,
    )
    prior = CorporateTransitionSnapshot.model_validate(session.events[-1].snapshot)
    raw = snapshot(
        source,
        assessment="progress_verified" if progress else "ready_verified",
        previous_id=session.events[-1].id,
        previous_fault=prior.corporate_transition.fault,
    ).model_dump(mode="python")
    result = raw["corporate_transition"]["result"]
    result["phase_counts"] = dict(
        record=2 if progress else 1, accrue=0 if progress else 1, pay=0 if progress else 1, split=0
    )
    result["latest_phase"].update(
        phase="record" if progress else "pay", revision=revision, fact_reference="a" * 64
    )
    result["phases_fingerprint"] = "b" * 64
    return source, CorporateTransitionSnapshot.model_validate(raw)


def forged_value(session, last_source, initial, change):
    revision = 3 if change.startswith("same_head") else 4
    source, valid = next_value(session, last_source, revision=revision)
    raw = valid.model_dump(mode="python")
    result = raw["corporate_transition"]["result"]
    original = initial.corporate_transition.result
    result.update(
        phase_counts=original.phase_counts.model_dump(mode="python"),
        latest_phase=original.latest_phase.model_dump(mode="python"),
        phases_fingerprint=original.phases_fingerprint,
    )
    if change == "phase_regression":
        result.update(phase_counts=dict(record=0, accrue=0, pay=0, split=0), latest_phase=None)
    elif change == "same_head_counts":
        result["phase_counts"]["accrue"] = 1
        result["latest_phase"].update(phase="accrue", revision=3)
    elif change == "same_head_latest":
        result["latest_phase"]["fact_reference"] = "a" * 64
    elif change == "same_head_prefix_fingerprint":
        result["prefix_fingerprint"] = "a" * 64
    elif change == "increase_old_latest":
        result["phase_counts"]["record"] = 2
        result["latest_phase"]["revision"] = 3
    if change not in {"same_head_latest", "same_head_prefix_fingerprint"}:
        result["phases_fingerprint"] = "b" * 64
    value = CorporateTransitionSnapshot.model_validate(raw)
    contract.validate_finding(
        finding(source, value), detected_at=source.captured_at + timedelta(seconds=1)
    )
    return source, value


@pytest.mark.parametrize("bridge", BRIDGES)
@pytest.mark.parametrize("change", MUTATIONS)
def test_writer_keeps_last_verified_phase_anchor_across_nonverified_history(bridge, change):
    session, _, last_source, initial = bridge_history(bridge)
    source, value = forged_value(session, last_source, initial, change)
    previous = deepcopy([(event.id, event.snapshot) for event in session.events])
    counter = session.counter
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        observe(session, source, value)
    assert session.counter == counter
    assert [(event.id, event.snapshot) for event in session.events] == previous


@pytest.mark.parametrize("bridge", BRIDGES)
@pytest.mark.parametrize("change", MUTATIONS)
@pytest.mark.parametrize("reader", ("rows", "timeline"))
def test_reader_rejects_rehashed_cross_fault_phase_forgery(bridge, change, reader):
    session, _, last_source, initial = bridge_history(bridge)
    source, valid = next_value(session, last_source)
    observe(session, source, valid)
    original_prefix = deepcopy([(event.id, event.snapshot) for event in session.events[:-1]])
    source, forged = forged_value(session, last_source, initial, change)
    event = session.events[-1]
    event.snapshot = forged.model_dump(mode="json")
    event.state = assessment_state(forged.corporate_transition)
    event.signature = contract.semantic_signature(finding(source, forged))
    event.id = contract.event_id(event)
    assert contract.event_id(event) == event.id
    assert [(item.id, item.snapshot) for item in session.events[:-1]] == original_prefix
    calls = len(session.calls)
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        if reader == "rows":
            rows(session, scope="fixture", at=CHECKED)
        else:
            store.read_timeline(
                session,
                scope="fixture",
                incident_id=event.incident_id,
                watermark=event.sequence,
                expected_event_id=event.id,
                checked_at=CHECKED,
            )
    assert all(call.startswith("SELECT") for call in session.calls[calls:])


@pytest.mark.parametrize("bridge", BRIDGES)
@pytest.mark.parametrize("role", ("strategy", "benchmark"))
@pytest.mark.parametrize("progress", (False, True))
def test_real_phase_growth_remains_valid_across_fault_unknown_and_ack(bridge, role, progress):
    session, first_source, last_source, initial = bridge_history(bridge, role=role)
    original_prefix = deepcopy([(event.id, event.snapshot) for event in session.events])
    source, value = next_value(session, last_source, progress=progress)
    previous = CorporateTransitionSnapshot.model_validate(session.events[-1].snapshot)
    validate_transition(previous, session.events[-1].id, value)
    event = observe(session, source, value)
    assert [(item.id, item.snapshot) for item in session.events[:-1]] == original_prefix
    result = rows(session, scope="fixture", at=CHECKED)[1][0]
    assert result.event_id == event.id
    evidence = result.snapshot.corporate_transition
    assert (
        evidence.result.phase_counts.record
        >= initial.corporate_transition.result.phase_counts.record
    )
    assert evidence.result.latest_phase.revision > first_source.context.head_revision
    assert result.state == (
        "waiting" if progress else "recovered" if bridge.startswith("fault") else "closed"
    )
    assert evidence.fault == previous.corporate_transition.fault


@pytest.mark.parametrize("bridge", BRIDGES)
def test_nonaction_head_growth_does_not_require_invented_new_phase(bridge):
    session, _, last_source, initial = bridge_history(bridge)
    source, value = next_value(session, last_source, revision=4, progress=True)
    raw = value.model_dump(mode="python")
    result = raw["corporate_transition"]["result"]
    old = initial.corporate_transition.result
    result.update(
        phase_counts=old.phase_counts.model_dump(mode="python"),
        latest_phase=old.latest_phase.model_dump(mode="python"),
        phases_fingerprint=old.phases_fingerprint,
    )
    value = CorporateTransitionSnapshot.model_validate(raw)
    observe(session, source, value)
    record = rows(session, scope="fixture", at=CHECKED)[1][0]
    assert record.state == "waiting"
    assert record.snapshot.corporate_transition.result.phase_counts == old.phase_counts


@pytest.mark.parametrize("bridge", BRIDGES)
def test_later_check_at_the_same_head_preserves_the_original_verified_prefix(bridge):
    session, _, last_source, initial = bridge_history(bridge)
    source, value = next_value(session, last_source, revision=3, progress=True)
    raw = value.model_dump(mode="python")
    result = raw["corporate_transition"]["result"]
    old = initial.corporate_transition.result
    result.update(
        phase_counts=old.phase_counts.model_dump(mode="python"),
        latest_phase=old.latest_phase.model_dump(mode="python"),
        phases_fingerprint=old.phases_fingerprint,
        prefix_fingerprint=old.prefix_fingerprint,
    )
    value = CorporateTransitionSnapshot.model_validate(raw)
    observe(session, source, value)
    record = rows(session, scope="fixture", at=CHECKED)[1][0]
    proof = record.snapshot.corporate_transition.result
    assert proof.source_checked_at > old.source_checked_at
    assert proof.checked_revision == old.checked_revision
    assert proof.prefix_fingerprint == old.prefix_fingerprint
    assert proof.phase_counts == old.phase_counts and proof.latest_phase == old.latest_phase


def test_cross_fault_anchor_validation_is_scoped_to_the_fixed_read_watermark():
    session, _, last_source, initial = bridge_history("fault_ack")
    watermark = session.events[-1].sequence
    expected = rows(session, scope="fixture", watermark=watermark, at=CHECKED)
    source, value = next_value(session, last_source)
    observe(session, source, value)
    source, forged = forged_value(session, last_source, initial, "same_head_fingerprint")
    event = session.events[-1]
    event.snapshot = forged.model_dump(mode="json")
    event.state = assessment_state(forged.corporate_transition)
    event.signature = contract.semantic_signature(finding(source, forged))
    event.id = contract.event_id(event)
    assert rows(session, scope="fixture", watermark=watermark, at=CHECKED) == expected
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        rows(session, scope="fixture", at=CHECKED)
