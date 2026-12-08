"""Per-window adapters and six-family atomic dispatch without external resources."""

from copy import deepcopy
from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest
from test_comparison_transition_delivery import event as comparison_event
from test_comparison_transition_delivery import install as install_comparison
from test_confirmation_transition_delivery import event as confirmation_event
from test_corporate_transition_delivery import event as corporate_event
from test_decision_source_contract import AT, source
from test_decision_transition_contract import proof
from test_incident_store import Session, append, command, rows
from test_task_source_delivery import event as task_event
from test_task_source_delivery import harness as harness  # noqa: F401
from test_valuation_transition_delivery import event as valuation_event

from laicai.platform import decision_source_delivery as adapter
from laicai.platform import decision_source_results as results
from laicai.platform import incident_store as store
from laicai.platform import task_source_delivery as shared
from laicai.platform.decision_source_contract import validate_decision_source_event
from laicai.platform.decision_source_models import PlatformDecisionSourceCapture
from laicai.platform.incident_contract import IncidentError
from laicai.platform.incident_models import PlatformIncidentEvent

START, CHECKED = AT - timedelta(days=30), AT + timedelta(days=1)


def event(index=1, *, prior=None, initial=False, status="blocked", reason="DECISION_FAILED"):
    raw = source(initial=initial, status=status, reason=reason, update=not initial)
    raw["id"] = index
    raw["captured_at"] = AT + timedelta(seconds=index)
    if prior is not None:
        raw["before"] = prior.after.model_dump(mode="python")
    if not initial:
        raw["after"]["last_checked_at"] = AT + timedelta(seconds=index - 1)
        if raw["after"]["next_check_at"] is not None:
            raw["after"]["next_check_at"] += timedelta(seconds=index)
    return validate_decision_source_event(raw)


def observe(item, *, prefix=(), previous=None):
    return adapter.finding(None, item, prefix, previous, started=START, checked=CHECKED)


def prior(value):
    return SimpleNamespace(
        snapshot=value.snapshot,
        event_id="7" * 64,
        history_terminal=value.snapshot.decision_transition.historical,
    )


def install(harness, monkeypatch):
    install_comparison(harness, monkeypatch)
    original = shared.Session

    class MixedSession(original):
        def get(self, model, identity):
            if model is PlatformDecisionSourceCapture:
                return SimpleNamespace(contract="platform-decision-source/v1", started_at=START)
            return super().get(model, identity)

    monkeypatch.setattr(shared, "Session", MixedSession)


def test_initial_waiting_only_records_ignored_receipt_not_a_healthy_incident():
    assert observe(event(initial=True)) is None


@pytest.mark.parametrize(
    "status,reason",
    (
        ("waiting_input", "REGISTERED_FORMAL_OBSERVATION_REQUIRED"),
        ("blocked", "ACTIVE_ORDER_REQUIRES_CONFIRMATION"),
        ("blocked", "RESUME_EVIDENCE_MISSING"),
        ("blocked", "RESUME_EVIDENCE_EXPIRED"),
        ("blocked", "RESUME_HISTORY_INSUFFICIENT"),
        ("blocked", "RESUME_EXECUTION_COVERAGE_INCOMPLETE"),
    ),
)
def test_exact_normal_wait_pairs_do_not_invent_processing_faults(status, reason):
    value = observe(event(status=status, reason=reason))
    assert value.state == "waiting" and value.snapshot.decision_transition.fault is None


@pytest.mark.parametrize("status", ("blocked", "waiting_input", "unknown"))
def test_unknown_reason_remains_unverified_not_a_false_success(status):
    value = observe(event(status=status, reason="DECISION_REASON_UNRECOGNIZED"))
    assert value.state == "unverified" and value.snapshot.decision_transition.result is None


@pytest.mark.parametrize(
    "status,reason,expected",
    (
        ("submitted", None, "recovered"),
        ("no_trade", "TARGET_ALREADY_MET", "recovered"),
        ("missed", "REGISTERED_VALIDITY_EXPIRED", "open"),
        ("superseded", "RESUME_EPOCH_INACTIVE", "closed"),
    ),
)
@pytest.mark.parametrize("verified", (False, True))
def test_only_proven_consumption_restores_same_window_fault(
    monkeypatch, status, reason, expected, verified
):
    failed = event()
    first = observe(failed)
    item = event(2, prior=failed, status=status, reason=reason)
    monkeypatch.setattr(
        results, "prove_decision_result", lambda *a, **k: proof(item, verified=verified)
    )
    value = observe(item, prefix=[failed], previous=prior(first))
    assert value.state == (expected if verified else "unverified")
    assert value.snapshot.decision_transition.fault == first.snapshot.decision_transition.fault
    assert value.snapshot.decision_transition.historical == (status == "missed")


def test_same_check_as_fault_withdraws_all_financial_proof_anchors(monkeypatch):
    failed = event()
    first = observe(failed)
    raw = event(2, prior=failed, status="submitted", reason=None).model_dump(mode="python")
    raw["after"]["last_checked_at"] = failed.after.last_checked_at
    item = validate_decision_source_event(raw)
    monkeypatch.setattr(results, "prove_decision_result", lambda *a, **k: proof(item))
    result = observe(
        item, prefix=[failed], previous=prior(first)
    ).snapshot.decision_transition.result
    assert result.status == "unverified" and result.reason == "CHECK_NOT_AFTER_REFERENCE"
    assert result.prefix is result.reference is result.source_checked_at is None


@pytest.mark.parametrize("mutation", ("id", "clock", "before", "zone", "prefix"))
def test_private_delivery_prefix_cannot_fork_or_reorder(mutation):
    first = event()
    raw = event(2, prior=first, reason="RESUME_PROVIDER_UNAVAILABLE").model_dump(mode="python")
    if mutation == "id":
        raw["id"] = 1
    elif mutation == "clock":
        raw["captured_at"] = first.captured_at - timedelta(microseconds=1)
    elif mutation == "before":
        raw["before"]["reason_code"] = "RESUME_PROVIDER_UNAVAILABLE"
    elif mutation == "zone":
        raw["context"]["timezone"] = "UTC"
    else:
        raw["context"]["prefix_state_hash"] = "8" * 64
    with pytest.raises((IncidentError, ValueError)):
        adapter.check_edge([first], validate_decision_source_event(raw))


def test_all_six_receipt_families_keep_exact_atomic_dispatch(harness, monkeypatch):
    install(harness, monkeypatch)
    harness.add(task_event())
    harness.add(
        confirmation_event(2, status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    )
    harness.add(valuation_event(3, status="blocked", reason_code="VALUATION_PROVIDER_UNAVAILABLE"))
    harness.add(corporate_event(4, status="blocked", reason_code="CORPORATE_PROVIDER_UNAVAILABLE"))
    harness.add(
        comparison_event(5, status="blocked", reason_code="COMPARISON_PROVIDER_UNAVAILABLE")
    )
    harness.add(event(6))
    actual = shared.consume_once(harness.engine, None, clock=lambda: CHECKED)
    assert actual == dict(status="recorded", consumed=6, observations=5, ignored=1, has_more=False)
    assert [harness.receipts[index].contract for index in range(1, 7)] == [
        f"platform-task-delivery/v{index}" for index in range(1, 7)
    ]
    assert shared.consume_once(harness.engine, None, clock=lambda: CHECKED)["consumed"] == 0


@pytest.mark.parametrize("boundary", ("_append_finding", "_record_delivery"))
def test_window_event_and_receipt_roll_back_together(harness, monkeypatch, boundary):
    install(harness, monkeypatch)
    harness.add(event())
    original = getattr(shared, boundary)

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("PRIVATE_DECISION_DIAGNOSTIC_NEVER_PUBLIC")

    monkeypatch.setattr(shared, boundary, fail)
    with pytest.raises(IncidentError, match="^TASK_SOURCE_DELIVERY_UNAVAILABLE$"):
        shared.consume_once(harness.engine, None, clock=lambda: CHECKED)
    assert harness.receipts == {} and harness.findings == [] and harness.events == {}


def test_ack_and_offset_database_copy_preserve_exact_projection_and_state():
    item = event()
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
