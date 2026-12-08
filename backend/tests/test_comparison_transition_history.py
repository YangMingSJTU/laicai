"""Rehashed pair-report history in a detached fake session, never a database."""

from copy import deepcopy
from datetime import timedelta

import pytest
from test_comparison_source_contract import AT, block
from test_comparison_transition_contract import captured, snapshot
from test_incident_store import Session, append, command, rows

from laicai.platform import incident_contract as contract
from laicai.platform import incident_store as store
from laicai.platform.comparison_source_contract import validate_comparison_source_event
from laicai.platform.comparison_transition_contract import (
    ComparisonTransitionSnapshot,
    assessment_state,
    validate_transition,
)
from laicai.platform.incident_schemas import Finding, IncidentBinding

BRIDGES = ("fault", "source_unverified", "ack", "fault_ack", "source_unverified_ack")
MUTATIONS = (
    "report_recorded_at",
    "report_known_at",
    "report_sequence",
    "report_manifest",
    "report_quality",
    "strategy_prefix",
    "benchmark_prefix",
    "strategy_watermark",
    "benchmark_watermark",
)
REPORT_A = "6" * 64
REPORT_B = "c" * 64
INPUT_A = "5" * 64
INPUT_B = "d" * 64
CHECKED = AT + timedelta(minutes=5)


def finding(private, value):
    evidence = value.comparison_transition
    projection = evidence.source_projection
    return Finding(
        binding=IncidentBinding(
            source_scope=private.context.data_mode,
            source_type="task",
            source_key="account_comparison",
            source_id=projection.subject_reference,
            instrument_id=private.context.instrument_id,
        ),
        state=assessment_state(evidence),
        source_occurred_at=projection.after.last_checked_at,
        snapshot=value,
    )


def observe(session, private, value):
    return append(session, finding(private, value), at=private.captured_at + timedelta(seconds=1))


def with_report(private, identifier, input_hash):
    raw = private.model_dump(mode="python")
    raw["after"].update(last_report_id=identifier, last_input_hash=input_hash)
    return validate_comparison_source_event(raw)


def published(private, *, previous, complete, original=None):
    prior = ComparisonTransitionSnapshot.model_validate(previous.snapshot)
    raw = snapshot(
        private,
        assessment="ready_verified" if complete else "incomplete_verified",
        previous_id=previous.id,
        previous_fault=prior.comparison_transition.fault,
    ).model_dump(mode="python")
    result = raw["comparison_transition"]["result"]
    if original is not None:
        # Reuse the immutable original envelope, not a newly stamped old ID.
        result["report"] = original.comparison_transition.result.report.model_dump(mode="python")
        result["quality"] = original.comparison_transition.result.quality.model_dump(mode="python")
    elif complete:
        result["report"].update(
            known_at=AT + timedelta(seconds=1), recorded_at=AT + timedelta(seconds=2)
        )
    else:
        result["report"].update(
            sequence=8, known_at=AT + timedelta(seconds=4), recorded_at=AT + timedelta(seconds=5)
        )
        result["quality"] = dict(
            point_count=3,
            comparable_points=2,
            price_mismatch_points=0,
            strategy=dict(complete=3, missing=0, incomplete=0, invalid=0),
            benchmark=dict(complete=2, missing=0, incomplete=0, invalid=1),
        )
    return ComparisonTransitionSnapshot.model_validate(raw)


def history(bridge):
    session = Session()
    seed = with_report(captured(), None, None)
    observe(session, seed, snapshot(seed))
    a = with_report(
        captured(index=2, status="ready", reason=None, before=seed, seconds=3), REPORT_A, INPUT_A
    )
    original_a = published(a, previous=session.events[-1], complete=True)
    observe(session, a, original_a)
    b = with_report(
        captured(index=3, status="incomplete", reason="COMPARISON_INCOMPLETE", before=a, seconds=6),
        REPORT_B,
        INPUT_B,
    )
    raw = b.model_dump(mode="python")
    raw["context"]["benchmark"]["valuation_block"] = {
        **block(),
        "reason_code": "VALUATION_INPUT_INVALID",
        "last_checked_at": AT + timedelta(seconds=3),
        "last_seen_revision": 3,
    }
    b = validate_comparison_source_event(raw)
    original_b = published(b, previous=session.events[-1], complete=False)
    observe(session, b, original_b)
    last_source = b
    if bridge != "ack":
        failed = bridge.startswith("fault")
        last_source = with_report(
            captured(
                index=4,
                status="blocked",
                reason="COMPARISON_PROVIDER_UNAVAILABLE"
                if failed
                else "COMPARISON_REASON_UNRECOGNIZED",
                before=b,
                seconds=9,
            ),
            REPORT_B,
            INPUT_B,
        )
        prior = ComparisonTransitionSnapshot.model_validate(session.events[-1].snapshot)
        value = snapshot(
            last_source,
            assessment="fault" if failed else "source_unverified",
            previous_id=session.events[-1].id,
            previous_fault=prior.comparison_transition.fault,
        )
        observe(session, last_source, value)
    if bridge.endswith("ack"):
        event = session.events[-1]
        store.acknowledge(
            session,
            incident_id=event.incident_id,
            command=command(event, scope="fixture"),
            now=AT + timedelta(seconds=12),
        )
    assert rows(session, scope="fixture", at=CHECKED)[0] == len(session.events)
    return session, last_source, original_a, original_b


def return_to_a(session, last_source, original_a):
    private = with_report(
        captured(
            index=last_source.id + 1, status="ready", reason=None, before=last_source, seconds=15
        ),
        REPORT_A,
        INPUT_A,
    )
    return private, published(
        private, previous=session.events[-1], complete=True, original=original_a
    )


def mutate(value, change):
    raw = value.model_dump(mode="python")
    evidence = raw["comparison_transition"]
    result = evidence["result"]
    if change == "report_recorded_at":
        result["report"]["recorded_at"] += timedelta(microseconds=1)
    elif change == "report_known_at":
        result["report"]["known_at"] += timedelta(microseconds=1)
    elif change == "report_sequence":
        result["report"]["sequence"] += 2
    elif change == "report_manifest":
        result["report"]["manifest_hash"] = "a" * 64
    elif change == "report_quality":
        result["quality"].update(
            point_count=4,
            comparable_points=4,
            strategy=dict(complete=4, missing=0, incomplete=0, invalid=0),
            benchmark=dict(complete=4, missing=0, incomplete=0, invalid=0),
        )
    elif change.endswith("_prefix"):
        side = change.split("_")[0]
        result[side]["prefix_fingerprint"] = "4" * 64
    else:
        side = change.split("_")[0]
        evidence["source_projection"][side]["valuation_fingerprint"] = "1" * 64
        result[side]["valuation_fingerprint"] = "1" * 64
    # A valid standalone DTO is not sufficient evidence for its historical claim.
    return ComparisonTransitionSnapshot.model_validate(raw)


@pytest.mark.parametrize("bridge", BRIDGES)
def test_a_to_b_to_original_a_retains_original_report_not_just_latest_b(bridge):
    session, last_source, original_a, original_b = history(bridge)
    prefix = deepcopy([(event.id, event.snapshot) for event in session.events])
    private, value = return_to_a(session, last_source, original_a)
    prior = ComparisonTransitionSnapshot.model_validate(session.events[-1].snapshot)
    validate_transition(prior, session.events[-1].id, value)
    event = observe(session, private, value)
    assert [(item.id, item.snapshot) for item in session.events[:-1]] == prefix
    result = rows(session, scope="fixture", at=CHECKED)[1][0]
    evidence = result.snapshot.comparison_transition
    assert result.event_id == event.id and result.state == "recovered"
    assert evidence.result.reference_change == "changed"
    assert evidence.result.report == original_a.comparison_transition.result.report
    assert evidence.result.quality == original_a.comparison_transition.result.quality
    assert evidence.result.report.sequence < original_b.comparison_transition.result.report.sequence
    assert (
        evidence.result.report.recorded_at
        < original_b.comparison_transition.result.report.recorded_at
    )
    assert (
        evidence.result.source_checked_at
        > original_b.comparison_transition.result.source_checked_at
    )
    assert evidence.fault == prior.comparison_transition.fault


@pytest.mark.parametrize("bridge", BRIDGES)
@pytest.mark.parametrize("change", MUTATIONS)
def test_writer_rejects_old_report_rewrite_or_cross_fault_anchor_fork(bridge, change):
    session, last_source, original_a, _ = history(bridge)
    private, valid = return_to_a(session, last_source, original_a)
    forged = mutate(valid, change)
    contract.validate_finding(
        finding(private, forged), detected_at=private.captured_at + timedelta(seconds=1)
    )
    original = deepcopy([(event.id, event.snapshot) for event in session.events])
    counter = session.counter
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        observe(session, private, forged)
    assert session.counter == counter
    assert [(event.id, event.snapshot) for event in session.events] == original


@pytest.mark.parametrize("bridge", BRIDGES)
@pytest.mark.parametrize("change", MUTATIONS)
@pytest.mark.parametrize("reader", ("rows", "timeline"))
def test_reader_rejects_rehashed_old_a_when_recent_verified_report_is_only_b(
    bridge, change, reader
):
    session, last_source, original_a, _ = history(bridge)
    private, value = return_to_a(session, last_source, original_a)
    event = observe(session, private, value)
    original = deepcopy([(item.id, item.snapshot) for item in session.events[:-1]])
    forged = mutate(value, change)
    event.snapshot = forged.model_dump(mode="json")
    event.state = assessment_state(forged.comparison_transition)
    event.signature = contract.semantic_signature(finding(private, forged))
    event.id = contract.event_id(event)
    assert event.id == contract.event_id(event)
    assert [(item.id, item.snapshot) for item in session.events[:-1]] == original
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


def test_fixed_watermark_is_not_replaced_by_a_later_forged_report_head():
    session, last_source, original_a, _ = history("fault_ack")
    watermark = session.events[-1].sequence
    pinned = rows(session, scope="fixture", watermark=watermark, at=CHECKED)
    private, value = return_to_a(session, last_source, original_a)
    event = observe(session, private, value)
    forged = mutate(value, "report_quality")
    event.snapshot = forged.model_dump(mode="json")
    event.signature = contract.semantic_signature(finding(private, forged))
    event.id = contract.event_id(event)
    assert rows(session, scope="fixture", watermark=watermark, at=CHECKED) == pinned
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        rows(session, scope="fixture", at=CHECKED)


def test_same_report_reference_cannot_borrow_latest_b_quality_despite_valid_complete_shape():
    session, last_source, original_a, original_b = history("source_unverified_ack")
    assert (
        original_a.comparison_transition.result.report.report_id
        != original_b.comparison_transition.result.report.report_id
    )
    private, value = return_to_a(session, last_source, original_a)
    raw = value.model_dump(mode="python")
    # Preserve a complete standalone result but silently change A's point count.
    raw["comparison_transition"]["result"]["quality"].update(
        point_count=2,
        comparable_points=2,
        strategy=dict(complete=2, missing=0, incomplete=0, invalid=0),
        benchmark=dict(complete=2, missing=0, incomplete=0, invalid=0),
    )
    forged = ComparisonTransitionSnapshot.model_validate(raw)
    prior = ComparisonTransitionSnapshot.model_validate(session.events[-1].snapshot)
    # Adjacent B/unknown/ACK alone cannot know A's original report envelope.
    validate_transition(prior, session.events[-1].id, forged)
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        observe(session, private, forged)
