"""Detached adapter, atomic dispatch and immutable incident stream boundaries."""

from copy import deepcopy
from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest
from test_confirmation_transition_delivery import (
    event as confirmation_event,
)
from test_confirmation_transition_delivery import (
    install_confirmation_harness,
)
from test_incident_store import Session, append, command, rows
from test_task_source_delivery import event as task_event
from test_task_source_delivery import harness as harness  # noqa: F401
from test_valuation_source_contract import AT, source
from test_valuation_transition_contract import proof

from laicai.platform import incident_store as store
from laicai.platform import task_source_delivery as shared
from laicai.platform import valuation_source_delivery as adapter
from laicai.platform import valuation_source_results as results
from laicai.platform.incident_contract import IncidentError
from laicai.platform.incident_models import PlatformIncidentEvent
from laicai.platform.valuation_source_contract import validate_valuation_source_event
from laicai.platform.valuation_source_models import PlatformValuationSourceCapture
from laicai.platform.valuation_transition_contract import project_source, validate_transition

START = AT - timedelta(days=1)
CHECKED = AT + timedelta(seconds=10)


def event(index=1, *, prior=None, revision=2, **changes):
    raw = source(revision=revision)
    raw["id"] = index
    if prior is not None:
        raw.update(operation="update", before=prior.after.model_dump(mode="python"))
        raw["after"] = deepcopy(raw["before"])
        raw["after"]["next_check_at"] += timedelta(seconds=index)
    raw["after"].update(changes)
    return validate_valuation_source_event(raw, capture_started_at=START)


def observe(item, *, prefix=(), previous=None):
    return adapter.finding(None, item, prefix, previous, started=START, checked=CHECKED)


def old(value):
    return SimpleNamespace(snapshot=value.snapshot, event_id="1" * 64, history_terminal=False)


@pytest.mark.parametrize(
    "status,reason",
    [
        ("ready", None),
        ("waiting", None),
        ("blocked", "PRICE_MISSING"),
        ("incomplete", "PRICE_STALE"),
    ],
)
def test_healthy_baselines_do_not_invent_a_fault_or_recovery(status, reason):
    assert observe(event(status=status, reason_code=reason)) is None


def test_real_failure_then_input_wait_preserves_fault_and_independent_clocks():
    first = event(status="blocked", reason_code="VALUATION_PROVIDER_UNAVAILABLE")
    failure = observe(first)
    assert failure.state == "open"
    item = event(2, prior=first, status="blocked", reason_code="PRICE_MISSING")
    value = observe(item, prefix=[first], previous=old(failure))
    assert value.state == "waiting"
    assert value.snapshot.valuation_transition.fault == failure.snapshot.valuation_transition.fault
    validate_transition(failure.snapshot, "1" * 64, value.snapshot)


@pytest.mark.parametrize("verified", [False, True])
def test_later_ready_check_can_reuse_report_older_than_original_fault(monkeypatch, verified):
    first = event(status="blocked", reason_code="VALUATION_PROVIDER_UNAVAILABLE")
    failure = observe(first)
    item = event(
        2, prior=first, status="ready", reason_code=None, last_checked_at=AT + timedelta(seconds=1)
    )
    result = proof(project_source(item))
    if not verified:
        result = results._proof("INPUT_UNVERIFIED", item)
    monkeypatch.setattr(results, "prove_valuation_result", lambda *a, **k: result)
    value = observe(item, prefix=[first], previous=old(failure))
    assert value.state == ("recovered" if verified else "unverified")
    evidence = value.snapshot.valuation_transition
    assert evidence.fault == failure.snapshot.valuation_transition.fault
    if verified:
        assert evidence.result.reference_change == "unchanged"
        assert evidence.result.report.recorded_at < evidence.fault.occurred_at
        assert evidence.result.report.account_revision < evidence.result.checked_revision
    validate_transition(failure.snapshot, "1" * 64, value.snapshot)


@pytest.mark.parametrize("status", ["unknown", "blocked", "incomplete"])
def test_unknown_reason_never_becomes_a_fault_or_recovery(status):
    value = observe(event(status=status, reason_code="VALUATION_REASON_UNRECOGNIZED"))
    assert value.state == "unverified"
    assert value.snapshot.valuation_transition.fault is None


@pytest.mark.parametrize("change", ["id", "clock", "identity", "before", "head"])
def test_delivered_edges_reject_forks_regression_and_changed_same_revision_witness(change):
    first = event(status="blocked", reason_code="PRICE_MISSING")
    item = event(2, prior=first, status="blocked", reason_code="PRICE_STALE")
    raw = item.model_dump(mode="python")
    if change == "id":
        raw["id"] = first.id
    elif change == "clock":
        raw["captured_at"] -= timedelta(microseconds=1)
    elif change == "identity":
        raw["context"]["binding_hash"] = "0" * 64
    elif change == "before":
        raw["before"]["reason_code"] = "PRICE_STALE"
    else:
        raw["context"]["head_state_hash"] = "0" * 64
    with pytest.raises((IncidentError, ValueError)):
        adapter.check_edge([first], validate_valuation_source_event(raw))


def install(harness, monkeypatch):
    install_confirmation_harness(harness, monkeypatch)
    original = shared.Session

    class MixedSession(original):
        def get(self, model, identity):
            if model is PlatformValuationSourceCapture:
                return SimpleNamespace(contract="platform-valuation-source/v1", started_at=START)
            return super().get(model, identity)

    monkeypatch.setattr(shared, "Session", MixedSession)


def test_atomic_shared_consumer_dispatches_all_three_receipt_contracts(harness, monkeypatch):
    install(harness, monkeypatch)
    harness.add(task_event())
    harness.add(
        confirmation_event(2, status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    )
    item = event(3, status="blocked", reason_code="VALUATION_PROVIDER_UNAVAILABLE")
    harness.add(item)
    result = shared.consume_once(harness.engine, None, clock=lambda: CHECKED)
    assert result == dict(status="recorded", consumed=3, observations=2, ignored=1, has_more=False)
    assert [harness.receipts[n].contract for n in (1, 2, 3)] == [
        "platform-task-delivery/v1",
        "platform-task-delivery/v2",
        "platform-task-delivery/v3",
    ]
    assert shared.consume_once(harness.engine, None, clock=lambda: CHECKED)["consumed"] == 0


@pytest.mark.parametrize("boundary", ["_append_finding", "_record_delivery"])
def test_event_and_receipt_rollback_together_without_private_diagnostics(
    harness, monkeypatch, boundary
):
    install(harness, monkeypatch)
    harness.add(event(status="blocked", reason_code="VALUATION_PROVIDER_UNAVAILABLE"))
    original = getattr(shared, boundary)

    def crash(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("PRIVATE_VALUATION_DIAGNOSTIC")

    monkeypatch.setattr(shared, boundary, crash)
    with pytest.raises(IncidentError, match="^TASK_SOURCE_DELIVERY_UNAVAILABLE$"):
        shared.consume_once(harness.engine, None, clock=lambda: CHECKED)
    assert harness.receipts == {} and harness.findings == [] and harness.events == {}


def test_ack_and_non_utc_receipt_validation_preserve_projection_bytes():
    item = event(status="blocked", reason_code="VALUATION_PROVIDER_UNAVAILABLE")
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
    getter = SimpleNamespace(
        get=lambda model, identity: stored if model is PlatformIncidentEvent else None
    )
    adapter.validate_receipt(getter, receipt, item, started=START, checked=CHECKED)
    store.acknowledge(
        session,
        incident_id=stored.incident_id,
        command=command(stored, scope="fixture"),
        now=CHECKED,
    )
    current = rows(session, scope="fixture", at=CHECKED)[1][0]
    assert current.snapshot.model_dump(mode="json") == original
    assert current.state == "open" and current.acknowledgement is not None


@pytest.mark.parametrize("change", ["contract", "hash", "future", "fault"])
def test_ignored_receipt_must_remain_an_exact_healthy_source(change):
    item = event(
        status="blocked" if change == "fault" else "ready",
        reason_code="VALUATION_PROVIDER_UNAVAILABLE" if change == "fault" else None,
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
        receipt.contract = "platform-task-delivery/v2"
    elif change == "hash":
        receipt.source_fingerprint = "0" * 64
    elif change == "future":
        receipt.recorded_at = CHECKED + timedelta(seconds=1)
    with pytest.raises(IncidentError):
        adapter.validate_receipt(None, receipt, item, started=START, checked=CHECKED)
