"""Detached action transitions, atomic delivery and no financial/source IO."""

from copy import deepcopy
from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest
from test_confirmation_transition_delivery import (
    event as confirmation_event,
)
from test_corporate_source_contract import AT, source
from test_corporate_transition_contract import proof
from test_incident_store import Session, append, command, rows
from test_task_source_delivery import event as task_event
from test_task_source_delivery import harness as harness  # noqa: F401
from test_valuation_transition_delivery import event as valuation_event
from test_valuation_transition_delivery import install as install_valuation

from laicai.platform import corporate_source_delivery as adapter
from laicai.platform import corporate_source_results as results
from laicai.platform import incident_store as store
from laicai.platform import task_source_delivery as shared
from laicai.platform.corporate_source_contract import (
    CORPORATE_WAIT_CODES,
    validate_corporate_source_event,
)
from laicai.platform.corporate_source_models import PlatformCorporateSourceCapture
from laicai.platform.corporate_transition_contract import project_source, validate_transition
from laicai.platform.incident_contract import IncidentError
from laicai.platform.incident_models import PlatformIncidentEvent

START, CHECKED = AT - timedelta(days=1), AT + timedelta(seconds=10)


def event(index=1, *, prior=None, initial=False, **changes):
    raw = source(initial=initial)
    raw["id"] = index
    if prior is not None:
        raw.update(operation="update", before=prior.after.model_dump(mode="python"))
        raw["after"] = deepcopy(raw["before"])
        raw["after"]["next_check_at"] += timedelta(seconds=index)
    raw["after"].update(changes)
    return validate_corporate_source_event(raw, capture_started_at=START)


def observe(item, *, prefix=(), previous=None):
    return adapter.finding(None, item, prefix, previous, started=START, checked=CHECKED)


def old(value):
    return SimpleNamespace(snapshot=value.snapshot, event_id="1" * 64, history_terminal=False)


@pytest.mark.parametrize("initial", [False, True])
def test_healthy_initial_schedule_or_ready_does_not_invent_an_incident(initial):
    assert observe(event(initial=initial)) is None


@pytest.mark.parametrize("reason", sorted(CORPORATE_WAIT_CODES))
def test_normal_checked_dependencies_are_information_not_faults(reason):
    value = observe(event(status="blocked", reason_code=reason))
    assert value.state == "waiting"
    assert value.snapshot.corporate_transition.fault is None


@pytest.mark.parametrize("status", ["unknown", "blocked", "waiting"])
def test_unknown_reason_is_never_ignored_or_presented_as_verified(status):
    value = observe(event(status=status, reason_code="CORPORATE_REASON_UNRECOGNIZED"))
    assert value.state == "unverified" and value.snapshot.corporate_transition.result is None


@pytest.mark.parametrize(
    "progress,verified", [(True, True), (False, True), (True, False), (False, False)]
)
def test_progress_preserves_fault_but_only_later_verified_ready_recovers(
    monkeypatch, progress, verified
):
    first = event(status="blocked", reason_code="CORPORATE_PROVIDER_UNAVAILABLE")
    failure = observe(first)
    item = event(
        2,
        prior=first,
        status="waiting" if progress else "ready",
        reason_code=None,
        last_checked_at=AT + timedelta(seconds=1),
    )
    result = (
        proof(project_source(item), progress=progress)
        if verified
        else results._proof("INPUT_UNVERIFIED", item)
    )
    monkeypatch.setattr(results, "prove_corporate_result", lambda *a, **k: result)
    value = observe(item, prefix=[first], previous=old(failure))
    evidence = value.snapshot.corporate_transition
    assert value.state == ("unverified" if not verified else "waiting" if progress else "recovered")
    assert evidence.fault == failure.snapshot.corporate_transition.fault
    assert evidence.result == result
    if verified:
        assert evidence.result.reference_change == "unchanged"
        assert evidence.result.receipt.recorded_at < evidence.fault.occurred_at
    validate_transition(failure.snapshot, "1" * 64, value.snapshot)


def test_checked_progress_without_fault_is_not_a_fake_recovery(monkeypatch):
    item = event(status="waiting")
    result = proof(project_source(item), progress=True)
    monkeypatch.setattr(results, "prove_corporate_result", lambda *a, **k: result)
    value = observe(item)
    assert value.state == "waiting" and value.snapshot.corporate_transition.fault is None
    validate_transition(None, None, value.snapshot)


@pytest.mark.parametrize("change", ["id", "clock", "identity", "zone", "before", "head"])
def test_source_chain_rejects_forks_and_changed_original_identity(change):
    first = event(status="blocked", reason_code="CORPORATE_EVIDENCE_MISSING")
    item = event(2, prior=first, reason_code="EVIDENCE_STALE")
    raw = item.model_dump(mode="python")
    if change == "id":
        raw["id"] = 1
    elif change == "clock":
        raw["captured_at"] -= timedelta(microseconds=1)
    elif change == "identity":
        raw["context"]["binding_hash"] = "0" * 64
    elif change == "zone":
        raw["context"]["timezone"] = "Asia/Shanghai"
    elif change == "before":
        raw["before"]["reason_code"] = "EVIDENCE_STALE"
    else:
        raw["context"]["head_state_hash"] = "0" * 64
    with pytest.raises((IncidentError, ValueError)):
        adapter.check_edge([first], validate_corporate_source_event(raw))


def install(harness, monkeypatch):
    install_valuation(harness, monkeypatch)
    original = shared.Session

    class MixedSession(original):
        def get(self, model, identity):
            if model is PlatformCorporateSourceCapture:
                return SimpleNamespace(contract="platform-corporate-source/v1", started_at=START)
            return super().get(model, identity)

    monkeypatch.setattr(shared, "Session", MixedSession)


def test_atomic_consumer_keeps_four_strict_receipt_families(harness, monkeypatch):
    install(harness, monkeypatch)
    harness.add(task_event())
    harness.add(
        confirmation_event(2, status="waiting_evidence", reason_code="OPEN_EVIDENCE_MISSING")
    )
    harness.add(valuation_event(3, status="blocked", reason_code="VALUATION_PROVIDER_UNAVAILABLE"))
    harness.add(event(4, status="blocked", reason_code="CORPORATE_PROVIDER_UNAVAILABLE"))
    result = shared.consume_once(harness.engine, None, clock=lambda: CHECKED)
    assert result == dict(status="recorded", consumed=4, observations=3, ignored=1, has_more=False)
    assert [harness.receipts[n].contract for n in (1, 2, 3, 4)] == [
        f"platform-task-delivery/v{number}" for number in (1, 2, 3, 4)
    ]
    assert shared.consume_once(harness.engine, None, clock=lambda: CHECKED)["consumed"] == 0


@pytest.mark.parametrize("boundary", ["_append_finding", "_record_delivery"])
def test_event_and_receipt_rollback_atomically_with_closed_error(harness, monkeypatch, boundary):
    install(harness, monkeypatch)
    harness.add(event(status="blocked", reason_code="CORPORATE_PROVIDER_UNAVAILABLE"))
    original = getattr(shared, boundary)

    def crash(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("PRIVATE_ACTION_DIAGNOSTIC")

    monkeypatch.setattr(shared, boundary, crash)
    with pytest.raises(IncidentError, match="^TASK_SOURCE_DELIVERY_UNAVAILABLE$"):
        shared.consume_once(harness.engine, None, clock=lambda: CHECKED)
    assert harness.receipts == {} and harness.findings == [] and harness.events == {}


def test_ack_and_non_utc_db_copy_preserve_original_public_bytes():
    item = event(status="blocked", reason_code="CORPORATE_PROVIDER_UNAVAILABLE")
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


@pytest.mark.parametrize("change", ["contract", "hash", "future", "fault", "progress"])
def test_existing_ignored_receipt_must_reference_a_healthy_initial_baseline(change):
    item = event(
        status="blocked" if change == "fault" else "waiting" if change == "progress" else "ready",
        reason_code="CORPORATE_PROVIDER_UNAVAILABLE" if change == "fault" else None,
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
        receipt.contract = "platform-task-delivery/v3"
    elif change == "hash":
        receipt.source_fingerprint = "0" * 64
    elif change == "future":
        receipt.recorded_at = CHECKED + timedelta(seconds=1)
    with pytest.raises(IncidentError):
        adapter.validate_receipt(None, receipt, item, started=START, checked=CHECKED)
