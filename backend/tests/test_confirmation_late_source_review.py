"""Independent adapter regressions using detached real-replay proof fixtures only."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_confirmation_source_results import Session
from test_confirmation_source_results_fixtures import fixture_case

from laicai.platform import confirmation_source_delivery as delivery
from laicai.platform.confirmation_source_contract import validate_confirmation_source_event
from laicai.platform.confirmation_source_results import prove_confirmation_result
from laicai.platform.confirmation_transition_contract import validate_transition


def prepared():
    fixture = fixture_case()
    raw = deepcopy(fixture.events[0])
    raw["id"] = 1
    raw["after"].update(
        status="failed",
        attempt=1,
        reason_code="PROCESSING_FAILED",
        updated_at=fixture.source_times.queued_at - timedelta(seconds=1),
        last_evidence_id=None,
    )
    failed = validate_confirmation_source_event(raw)
    first = delivery.finding(
        None,
        failed,
        [],
        None,
        started=fixture.source_times.submitted_at,
        checked=fixture.checked_at,
    )
    previous_fault = SimpleNamespace(
        snapshot=first.snapshot,
        event_id="b" * 64,
        history_terminal=False,
    )
    run, attempt = [validate_confirmation_source_event(value) for value in fixture.events]
    prefix = [failed, run, attempt]
    verified = prove_confirmation_result(
        Session(fixture),
        prefix,
        fault=first.snapshot.confirmation_transition.fault,
        checked_at=fixture.checked_at,
    )
    assert verified.status == "verified" and verified.command_key.endswith(":2")
    recovered = delivery.finding(
        Session(fixture),
        attempt,
        [failed, run],
        previous_fault,
        started=fixture.source_times.submitted_at,
        checked=fixture.checked_at,
    )
    assert recovered.state == "recovered"
    previous_recovered = SimpleNamespace(
        snapshot=recovered.snapshot,
        event_id="c" * 64,
        history_terminal=False,
    )
    return fixture, prefix, previous_fault, previous_recovered, verified


def late_source(fixture, *, status="succeeded"):
    raw = deepcopy(fixture.events[1])
    raw["id"] = 5
    raw["after"].update(number=1, status=status)
    if status in {"queued", "running"}:
        raw["after"]["queued_at"] = fixture.source_times.queued_at - timedelta(microseconds=1)
        raw["after"]["finished_at"] = None
        if status == "queued":
            raw["after"]["started_at"] = None
    return validate_confirmation_source_event(raw)


@pytest.mark.parametrize("already_recovered", [False, True])
def test_late_old_success_never_adopts_the_newer_success_pair_or_breaks_consumer(already_recovered):
    fixture, prefix, prior_fault, prior_recovered, _ = prepared()
    previous = prior_recovered if already_recovered else prior_fault
    current = late_source(fixture)
    # The lower-level prover correctly sees the newest actual pair, not this
    # late old generation. The adapter must not graft those anchors onto it.
    proof = prove_confirmation_result(
        Session(fixture),
        [*prefix, current],
        fault=previous.snapshot.confirmation_transition.fault,
        checked_at=fixture.checked_at,
    )
    assert proof.status == "verified"
    assert current.id not in {proof.run_source_event_id, proof.attempt_source_event_id}
    result = delivery.finding(
        Session(fixture),
        current,
        prefix,
        previous,
        started=fixture.source_times.submitted_at,
        checked=fixture.checked_at,
    )
    evidence = result.snapshot.confirmation_transition
    assert result.state == "unverified" and evidence.assessment == "source_unverified"
    assert evidence.result is None
    assert evidence.fault == previous.snapshot.confirmation_transition.fault
    assert evidence.basis_event_id == previous.event_id
    assert evidence.source_projection.after.number == 1
    validate_transition(previous.snapshot, previous.event_id, result.snapshot)


@pytest.mark.parametrize("status", ["queued", "running"])
@pytest.mark.parametrize("already_recovered", [False, True])
def test_late_old_nonterminal_source_does_not_move_a_new_generation_back_to_waiting(
    status,
    already_recovered,
):
    fixture, prefix, prior_fault, prior_recovered, _ = prepared()
    previous = prior_recovered if already_recovered else prior_fault
    current = late_source(fixture, status=status)
    result = delivery.finding(
        Session(fixture),
        current,
        prefix,
        previous,
        started=fixture.source_times.submitted_at,
        checked=fixture.checked_at,
    )
    evidence = result.snapshot.confirmation_transition
    assert result.state == "unverified" and evidence.assessment == "source_unverified"
    assert evidence.result is None
    assert evidence.fault == previous.snapshot.confirmation_transition.fault
    assert evidence.source_projection.after.status == status
    assert evidence.source_projection.after.number == 1
    validate_transition(previous.snapshot, previous.event_id, result.snapshot)


@pytest.mark.parametrize("number", [2, 3])
def test_stale_verified_adapter_result_cannot_be_published_under_a_different_source(
    monkeypatch,
    number,
):
    fixture, prefix, previous, _, old_proof = prepared()
    raw = deepcopy(fixture.events[1])
    raw.update(id=5, operation="update", before=deepcopy(raw["after"]))
    raw["before"]["number"] = number
    raw["after"].update(
        number=number,
        finished_at=fixture.source_times.finished_at + timedelta(microseconds=1),
    )
    current = validate_confirmation_source_event(raw)
    monkeypatch.setattr(delivery, "prove_confirmation_result", lambda *_args, **_kwargs: old_proof)
    result = delivery.finding(
        Session(fixture),
        current,
        prefix,
        previous,
        started=fixture.source_times.submitted_at,
        checked=fixture.checked_at,
    )
    evidence = result.snapshot.confirmation_transition
    assert result.state == "unverified" and evidence.assessment == "success_unverified"
    assert evidence.fault == previous.snapshot.confirmation_transition.fault
    assert evidence.result.status == "unverified"
    assert evidence.result.command_key is None
    assert evidence.result.prefix_fingerprint is None
    assert evidence.result.confirmation_reference is None
    assert evidence.result.response_revision is None
    assert evidence.result.response_state_hash is None
    validate_transition(previous.snapshot, previous.event_id, result.snapshot)
