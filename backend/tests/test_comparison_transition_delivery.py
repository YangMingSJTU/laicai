"""Detached pair adapters and five-family atomic orchestration, no resources."""

from copy import deepcopy
from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest
from test_comparison_source_contract import AT, source
from test_comparison_transition_contract import proof
from test_confirmation_transition_delivery import event as confirmation_event
from test_corporate_transition_delivery import event as corporate_event
from test_corporate_transition_delivery import install as install_corporate
from test_incident_store import Session, append, command, rows
from test_task_source_delivery import event as task_event
from test_task_source_delivery import harness as harness  # noqa: F401
from test_valuation_transition_delivery import event as valuation_event

from laicai.platform import comparison_source_delivery as adapter
from laicai.platform import comparison_source_results as results
from laicai.platform import incident_store as store
from laicai.platform import task_source_delivery as shared
from laicai.platform.comparison_source_contract import (
    COMPARISON_WAIT_CODES,
    validate_comparison_source_event,
)
from laicai.platform.comparison_source_models import PlatformComparisonSourceCapture
from laicai.platform.comparison_transition_contract import project_source
from laicai.platform.incident_contract import IncidentError
from laicai.platform.incident_models import PlatformIncidentEvent

START, CHECKED = AT - timedelta(days=1), AT + timedelta(seconds=20)


def event(index=1, *, prior=None, initial=False, **changes):
    raw = source(initial=initial)
    raw["id"] = index
    raw["captured_at"] = AT + timedelta(seconds=index)
    if prior is not None:
        raw.update(operation="update", before=prior.after.model_dump(mode="python"))
        raw["after"] = deepcopy(raw["before"])
        raw["after"].update(
            last_checked_at=AT + timedelta(seconds=index - 1),
            next_check_at=AT + timedelta(minutes=15, seconds=index),
        )
    raw["after"].update(changes)
    return validate_comparison_source_event(raw, capture_started_at=START)


def observe(item, *, prefix=(), previous=None):
    return adapter.finding(None, item, prefix, previous, started=START, checked=CHECKED)


def previous(value):
    return SimpleNamespace(snapshot=value.snapshot, event_id="1" * 64, history_terminal=False)


def install(harness, monkeypatch):
    install_corporate(harness, monkeypatch)
    original = shared.Session

    class MixedSession(original):
        def get(self, model, identity):
            if model is PlatformComparisonSourceCapture:
                return SimpleNamespace(contract="platform-comparison-source/v1", started_at=START)
            return super().get(model, identity)

    monkeypatch.setattr(shared, "Session", MixedSession)


@pytest.mark.parametrize("initial", (False, True))
def test_healthy_baselines_do_not_invent_a_prior_fault(initial):
    assert observe(event(initial=initial)) is None


@pytest.mark.parametrize("reason", sorted(COMPARISON_WAIT_CODES))
def test_known_input_wait_is_information_not_a_processing_fault(reason):
    value = observe(event(status="blocked", reason_code=reason))
    assert value.state == "waiting"
    assert value.snapshot.comparison_transition.fault is None


@pytest.mark.parametrize("status", ("unknown", "blocked", "waiting"))
def test_unknown_reason_is_never_ignored_or_presented_as_recovery(status):
    value = observe(event(status=status, reason_code="COMPARISON_REASON_UNRECOGNIZED"))
    assert value.state == "unverified"
    assert value.snapshot.comparison_transition.result is None


def test_blocked_incomplete_code_is_unverified_not_a_false_execution_fault():
    value = observe(event(status="blocked", reason_code="COMPARISON_INCOMPLETE"))
    assert value.state == "unverified" and value.snapshot.comparison_transition.fault is None


@pytest.mark.parametrize("complete", (False, True))
@pytest.mark.parametrize("verified", (False, True))
def test_only_later_verified_complete_result_restores_the_original_fault(
    monkeypatch, complete, verified
):
    failed = event(status="blocked", reason_code="COMPARISON_PROVIDER_UNAVAILABLE")
    first = observe(failed)
    item = event(
        2,
        prior=failed,
        status="ready" if complete else "incomplete",
        reason_code=None if complete else "COMPARISON_INCOMPLETE",
    )
    result = (
        proof(project_source(item), complete=complete)
        if verified
        else results._proof("INPUT_UNVERIFIED", item)
    )
    monkeypatch.setattr(results, "prove_comparison_result", lambda *a, **k: result)
    value = observe(item, prefix=[failed], previous=previous(first))
    evidence = value.snapshot.comparison_transition
    assert value.state == ("unverified" if not verified else "recovered" if complete else "waiting")
    assert evidence.fault == first.snapshot.comparison_transition.fault
    if verified:
        # Old immutable reports can precede the fault. The later check is the
        # new recovery/progress evidence, not report creation or a new return.
        assert evidence.result.report.recorded_at < evidence.fault.occurred_at
        assert evidence.result.reference_change == "unchanged"


@pytest.mark.parametrize("verified", (False, True))
def test_first_incomplete_result_preserves_quality_without_inventing_failure(monkeypatch, verified):
    item = event(status="incomplete", reason_code="COMPARISON_INCOMPLETE")
    result = (
        proof(project_source(item), complete=False)
        if verified
        else results._proof("INPUT_UNVERIFIED", item)
    )
    monkeypatch.setattr(results, "prove_comparison_result", lambda *a, **k: result)
    value = observe(item)
    assert value.state == ("waiting" if verified else "unverified")
    assert value.snapshot.comparison_transition.fault is None


@pytest.mark.parametrize("change", ("id", "clock", "identity", "zone", "before", "head", "mark"))
def test_private_source_prefix_rejects_forks_before_proving_a_result(change):
    first = event(status="blocked", reason_code="COMPARISON_EVIDENCE_MISSING")
    item = event(2, prior=first, reason_code="COMPARISON_CALENDAR_COVERAGE")
    raw = item.model_dump(mode="python")
    if change == "id":
        raw["id"] = 1
    elif change == "clock":
        raw["captured_at"] = first.captured_at - timedelta(microseconds=1)
    elif change == "identity":
        raw["context"]["policy_hash"] = "0" * 64
    elif change == "zone":
        raw["context"]["timezone"] = "Asia/Shanghai"
    elif change == "before":
        raw["before"]["reason_code"] = "COMPARISON_CALENDAR_COVERAGE"
    elif change == "head":
        raw["context"]["strategy"]["head_state_hash"] = "0" * 64
    else:
        raw["context"]["benchmark"]["valuation_payload_hash"] = "0" * 64
    with pytest.raises((IncidentError, ValueError)):
        adapter.check_edge([first], validate_comparison_source_event(raw))


def test_all_five_receipt_families_keep_their_exact_atomic_dispatch(harness, monkeypatch):
    install(harness, monkeypatch)
    harness.add(task_event())
    harness.add(
        confirmation_event(2, status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    )
    harness.add(valuation_event(3, status="blocked", reason_code="VALUATION_PROVIDER_UNAVAILABLE"))
    harness.add(corporate_event(4, status="blocked", reason_code="CORPORATE_PROVIDER_UNAVAILABLE"))
    harness.add(event(5, status="blocked", reason_code="COMPARISON_PROVIDER_UNAVAILABLE"))
    result = shared.consume_once(harness.engine, None, clock=lambda: CHECKED)
    assert result == dict(status="recorded", consumed=5, observations=4, ignored=1, has_more=False)
    assert [harness.receipts[index].contract for index in range(1, 6)] == [
        f"platform-task-delivery/v{index}" for index in range(1, 6)
    ]
    assert shared.consume_once(harness.engine, None, clock=lambda: CHECKED)["consumed"] == 0


@pytest.mark.parametrize("boundary", ("_append_finding", "_record_delivery"))
def test_pair_event_and_receipt_roll_back_together_without_private_diagnostics(
    harness, monkeypatch, boundary
):
    install(harness, monkeypatch)
    harness.add(event(status="blocked", reason_code="COMPARISON_PROVIDER_UNAVAILABLE"))
    original = getattr(shared, boundary)

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("PRIVATE_PAIR_DIAGNOSTIC_NEVER_PUBLIC")

    monkeypatch.setattr(shared, boundary, fail)
    with pytest.raises(IncidentError, match="^TASK_SOURCE_DELIVERY_UNAVAILABLE$"):
        shared.consume_once(harness.engine, None, clock=lambda: CHECKED)
    assert harness.receipts == {} and harness.findings == [] and harness.events == {}


def test_ack_and_offset_database_copy_preserve_original_projection_and_state():
    item = event(status="blocked", reason_code="COMPARISON_PROVIDER_UNAVAILABLE")
    session = Session()
    stored = append(session, observe(item), at=CHECKED)
    original = deepcopy(stored.snapshot)
    receipt = SimpleNamespace(
        contract=adapter.DELIVERY_CONTRACT,
        source_event_id=item.id,
        source_fingerprint=adapter.source_fingerprint(item),
        recorded_at=CHECKED,
        outcome="observed",
        incident_id=stored.incident_id,
        event_id=stored.id,
    )
    for key in ("source_occurred_at", "detected_at", "recorded_at"):
        setattr(stored, key, getattr(stored, key).astimezone(timezone(timedelta(hours=8))))
    before = deepcopy(
        {key: value for key, value in vars(stored).items() if key != "_sa_instance_state"}
    )
    getter = SimpleNamespace(
        get=lambda model, identity: stored if model is PlatformIncidentEvent else None
    )
    adapter.validate_receipt(getter, receipt, item, started=START, checked=CHECKED)
    assert {
        key: value for key, value in vars(stored).items() if key != "_sa_instance_state"
    } == before
    store.acknowledge(
        session,
        incident_id=stored.incident_id,
        command=command(stored, scope="fixture"),
        now=CHECKED,
    )
    current = rows(session, scope="fixture", at=CHECKED)[1][0]
    assert current.snapshot.model_dump(mode="json") == original
    assert current.state == "open" and current.acknowledgement is not None


@pytest.mark.parametrize("change", ("contract", "hash", "future", "fault", "incomplete"))
def test_ignored_receipt_needs_an_exact_healthy_baseline(change):
    item = event(
        status="blocked"
        if change == "fault"
        else "incomplete"
        if change == "incomplete"
        else "ready",
        reason_code="COMPARISON_PROVIDER_UNAVAILABLE"
        if change == "fault"
        else "COMPARISON_INCOMPLETE"
        if change == "incomplete"
        else None,
    )
    receipt = SimpleNamespace(
        contract=adapter.DELIVERY_CONTRACT,
        source_event_id=item.id,
        source_fingerprint=adapter.source_fingerprint(item),
        recorded_at=CHECKED,
        outcome="ignored",
        incident_id=None,
        event_id=None,
    )
    if change == "contract":
        receipt.contract = "platform-task-delivery/v4"
    elif change == "hash":
        receipt.source_fingerprint = "0" * 64
    elif change == "future":
        receipt.recorded_at += timedelta(seconds=1)
    with pytest.raises(IncidentError):
        adapter.validate_receipt(None, receipt, item, started=START, checked=CHECKED)
