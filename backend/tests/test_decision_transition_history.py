"""Decision history through real store functions and fake sessions; no resources."""

import hashlib
import json
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_decision_source_contract import AT, source
from test_decision_transition_contract import proof
from test_decision_transition_delivery import event, observe
from test_decision_window_alerts import project, window
from test_incident_store import Session, append, command, rows

from laicai.execution import replay
from laicai.platform import decision_source_delivery as adapter
from laicai.platform import decision_source_results as results
from laicai.platform import incident_contract as contract
from laicai.platform import incident_store as store
from laicai.platform.decision_source_contract import validate_decision_source_event
from laicai.platform.decision_transition_contract import (
    DecisionTransitionSnapshot,
    assessment_state,
)
from laicai.platform.incident_schemas import Finding, IncidentSnapshot

CHECKED = AT + timedelta(days=3)
BRIDGES = ("unknown", "unknown_ack", "waiting_ack")
OUTCOMES = (("submitted", None), ("no_trade", "TARGET_ALREADY_MET"))


def private(index=1, *, prior=None, status="blocked", reason="DECISION_FAILED"):
    raw = event(index, status=status, reason=reason).model_dump(mode="python")
    identifier = replay.digest(
        {
            "account_id": raw["context"]["account_id"],
            "epoch": raw["context"]["resume_fact_id"],
            "decision_close": raw["context"]["decision_close"],
        }
    )
    raw.update(run_id=identifier)
    raw["context"]["window_id"] = identifier
    raw["after"]["id"] = identifier
    raw["before"] = (
        prior.after.model_dump(mode="python")
        if prior is not None
        else {
            **raw["before"],
            "id": identifier,
        }
    )
    return validate_decision_source_event(raw)


def successor(item, *, advance_prefix=False):
    raw = item.model_dump(mode="python")
    raw.update(
        id=item.id + 1,
        captured_at=item.captured_at + timedelta(seconds=2),
        operation="update",
        before=item.after.model_dump(mode="python"),
    )
    raw["after"]["successor_reason_code"] = "NEXT_COVERAGE_MISSING"
    if advance_prefix:
        raw["context"].update(
            prefix_revision=item.context.prefix_revision + 1,
            prefix_state_hash="8" * 64,
            prefix_fact_id="9" * 64,
        )
    return validate_decision_source_event(raw)


def previous(session, item):
    identifier = contract.binding_id(adapter.binding(item))
    matching = [value for value in session.events if value.incident_id == identifier]
    if not matching:
        return None
    head = matching[-1]
    snapshot = contract.parse_snapshot(head.snapshot)
    return SimpleNamespace(
        snapshot=snapshot, event_id=head.id, history_terminal=store._historical(snapshot)
    )


def finding(item, snapshot):
    evidence = snapshot.decision_transition
    return Finding(
        binding=adapter.binding(item),
        state=assessment_state(evidence),
        source_occurred_at=evidence.source_projection.after.last_checked_at,
        snapshot=snapshot,
    )


def write(session, item, monkeypatch, *, prefix=(), result=None):
    def prove(*args, **kwargs):
        assert result is not None, "An active source must not ask for a terminal proof"
        return result

    monkeypatch.setattr(results, "prove_decision_result", prove)
    value = observe(item, prefix=prefix, previous=previous(session, item))
    assert value is not None
    at = max(
        AT + timedelta(minutes=45, seconds=len(session.events) * 2),
        item.captured_at + timedelta(seconds=1),
    )
    return append(session, value, at=at)


def acknowledge(session):
    head = session.events[-1]
    return store.acknowledge(
        session,
        incident_id=head.incident_id,
        command=command(head, scope="fixture"),
        now=head.recorded_at + timedelta(seconds=1),
    )


def terminal_chain(monkeypatch, *, status="submitted", reason=None, ack=False):
    session = Session()
    failed = private()
    first = write(session, failed, monkeypatch)
    item = private(2, prior=failed, status=status, reason=reason)
    result = proof(item)
    terminal = write(session, item, monkeypatch, prefix=[failed], result=result)
    if ack:
        acknowledge(session)
    return session, failed, item, first, terminal


def next_result(item, original):
    raw = proof(item).model_dump(mode="python")
    old = contract.parse_snapshot(original.snapshot).decision_transition.result
    raw["reference"] = (
        old.reference.model_dump(mode="python") if old.reference is not None else None
    )
    raw["prefix"]["prefix_fingerprint"] = (
        old.prefix.prefix_fingerprint
        if item.context.prefix_revision == old.prefix.revision
        else "a" * 64
    )
    return type(old).model_validate(raw)


def candidate(session, item, monkeypatch, result):
    monkeypatch.setattr(results, "prove_decision_result", lambda *a, **k: result)
    return observe(item, previous=previous(session, item)).snapshot


def mutate_valid(snapshot, name):
    raw = snapshot.model_dump(mode="python")
    value = raw["decision_transition"]
    source = value["source_projection"]
    result = value["result"]
    if name == "verified_prefix":
        result["prefix"]["prefix_fingerprint"] = "b" * 64
    elif name == "state_fingerprint":
        source["prefix"]["state_fingerprint"] = "b" * 64
        result["prefix"]["state_fingerprint"] = "b" * 64
    elif name == "prefix_regression":
        source["prefix"]["revision"] -= 1
        result["prefix"]["revision"] -= 1
        result["reference"]["original_revision"] -= 1
        if source["no_trade"] is not None:
            source["no_trade"]["account_revision"] -= 1
    elif name == "original_reference":
        result["reference"]["reference_fingerprint"] = "b" * 64
        if source["no_trade"] is not None:
            source["no_trade"]["reference_fingerprint"] = "b" * 64
    elif name == "original_revision":
        result["reference"]["original_revision"] -= 1
        if source["no_trade"] is not None:
            source["no_trade"]["account_revision"] -= 1
    elif name == "original_time":
        result["reference"]["original_processed_at"] -= timedelta(microseconds=1)
        if source["no_trade"] is not None:
            source["no_trade"]["consumed_at"] -= timedelta(microseconds=1)
    elif name == "receipt_sequence":
        source["no_trade"]["sequence"] += 1
        result["reference"]["receipt_sequence"] += 1
    elif name == "fault_reason":
        value["fault"]["reason_code"] = "RESUME_PROVIDER_UNAVAILABLE"
    elif name == "fault_clock":
        value["fault"]["occurred_at"] -= timedelta(microseconds=1)
    elif name == "fault_source":
        value["fault"]["source_event_id"] = source["id"] - 1
    elif name == "identity":
        source["identity"]["window_fingerprint"] = "b" * 64
    elif name == "identity_account":
        source["identity"]["account_id"] = "44444444-4444-4444-8444-444444444444"
    elif name == "identity_release":
        source["identity"]["release_id"] = "44444444-4444-4444-8444-444444444444"
    elif name == "identity_resume":
        source["identity"]["resume_revision"] -= 1
    else:
        raise AssertionError(name)
    # These are well-formed standalone DTOs; historical semantics must reject.
    return DecisionTransitionSnapshot.model_validate(raw)


def rehash_last(session, item, snapshot):
    head = session.events[-1]
    head.snapshot = snapshot.model_dump(mode="json")
    head.state = assessment_state(snapshot.decision_transition)
    head.source_occurred_at = snapshot.decision_transition.source_projection.after.last_checked_at
    head.signature = contract.semantic_signature(finding(item, snapshot))
    head.id = contract.event_id(head)
    assert head.id == contract.event_id(head)
    return head


def raw_event_id(event):
    """Independent hash oracle also accepts deliberately malformed test wire."""
    fields = (
        "incident_id",
        "ordinal",
        "previous_event_id",
        "event_type",
        "state",
        "snapshot",
        "source_occurred_at",
        "detected_at",
        "recorded_at",
        "signature",
        "request_id",
        "request_scope",
        "acknowledged_event_id",
    )
    value = {key: getattr(event, key) for key in fields}
    for key in ("source_occurred_at", "detected_at", "recorded_at"):
        if value[key] is not None:
            value[key] = value[key].isoformat().replace("+00:00", "Z")
    return contract.digest({"contract": "platform-incident-event/v1", "event": value})


def rejected_read(session, head, reader):
    calls = len(session.calls)
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        if reader == "rows":
            rows(session, scope="fixture", at=CHECKED)
        else:
            store.read_timeline(
                session,
                scope="fixture",
                incident_id=head.incident_id,
                watermark=head.sequence,
                expected_event_id=head.id,
                checked_at=CHECKED,
            )
    assert all(call.startswith("SELECT") for call in session.calls[calls:])


@pytest.mark.parametrize("bridge", BRIDGES)
@pytest.mark.parametrize("status,reason", OUTCOMES)
def test_fault_unknown_waiting_ack_then_proven_original_consumption(
    monkeypatch, bridge, status, reason
):
    session = Session()
    failed = private()
    original = write(session, failed, monkeypatch)
    unknown = private(2, prior=failed, reason="DECISION_REASON_UNRECOGNIZED")
    write(session, unknown, monkeypatch, prefix=[failed])
    assert rows(session, scope="fixture", at=CHECKED)[1][0].state == "unverified"
    last = unknown
    if bridge == "waiting_ack":
        last = private(
            3,
            prior=unknown,
            status="waiting_input",
            reason="REGISTERED_FORMAL_OBSERVATION_REQUIRED",
        )
        write(session, last, monkeypatch, prefix=[failed, unknown])
        assert rows(session, scope="fixture", at=CHECKED)[1][0].state == "waiting"
    if bridge.endswith("ack"):
        acknowledge(session)
    preserved = deepcopy([(value.id, value.snapshot) for value in session.events])
    item = private(last.id + 1, prior=last, status=status, reason=reason)
    head = write(session, item, monkeypatch, prefix=[failed, unknown], result=proof(item))
    record = rows(session, scope="fixture", at=CHECKED)[1][0]
    evidence = record.snapshot.decision_transition
    assert record.event_id == head.id and record.state == "recovered"
    assert evidence.fault == contract.parse_snapshot(original.snapshot).decision_transition.fault
    assert evidence.result.prefix.revision == item.context.prefix_revision
    assert [(value.id, value.snapshot) for value in session.events[:-1]] == preserved
    assert evidence.result.reference.kind == (
        "submit_fact" if status == "submitted" else "no_trade_receipt"
    )
    wire = evidence.source_projection.model_dump_json()
    for hidden in (
        item.run_id,
        item.context.resume_fact_id,
        item.context.binding_hash,
        item.context.calendar_hash,
        item.context.prefix_state_hash,
        item.context.prefix_fact_id,
    ):
        assert hidden not in wire
    for forbidden in ('"run_id"', '"order_id"', '"pair_id"', '"payload"', '"command_key"'):
        assert forbidden not in wire


@pytest.mark.parametrize("status,reason", OUTCOMES)
@pytest.mark.parametrize("advance_prefix", (False, True))
def test_terminal_ack_same_check_successor_retains_old_reference_and_exact_prefix(
    monkeypatch,
    status,
    reason,
    advance_prefix,
):
    session, failed, item, _, terminal = terminal_chain(
        monkeypatch,
        status=status,
        reason=reason,
        ack=True,
    )
    snapshot_before = deepcopy(terminal.snapshot)
    gap = successor(item, advance_prefix=advance_prefix)
    head = write(
        session, gap, monkeypatch, prefix=[failed, item], result=next_result(gap, terminal)
    )
    record = rows(session, scope="fixture", at=CHECKED)[1][0]
    old = contract.parse_snapshot(terminal.snapshot).decision_transition
    current = record.snapshot.decision_transition
    assert head.id == record.event_id and record.state == "open"
    assert current.historical is True
    assert current.source_projection.after.last_checked_at == item.after.last_checked_at
    assert current.result.reference == old.result.reference
    assert current.result.prefix.revision == item.context.prefix_revision + int(advance_prefix)
    assert terminal.snapshot == snapshot_before


@pytest.mark.parametrize("status,reason", OUTCOMES)
def test_unverified_successor_ack_withdraws_current_anchors_but_keeps_old_verified_record(
    monkeypatch,
    status,
    reason,
):
    session, failed, item, _, terminal = terminal_chain(monkeypatch, status=status, reason=reason)
    original = deepcopy(terminal.snapshot)
    gap = successor(item)
    write(session, gap, monkeypatch, prefix=[failed, item], result=proof(gap, verified=False))
    acknowledge(session)
    record = rows(session, scope="fixture", at=CHECKED)[1][0]
    evidence = record.snapshot.decision_transition
    assert record.state == "unverified" and evidence.historical
    assert evidence.result.prefix is evidence.result.reference is None
    assert terminal.snapshot == original
    history = store.read_timeline(
        session,
        scope="fixture",
        incident_id=record.incident_id,
        watermark=session.events[-1].sequence,
        expected_event_id=session.events[-1].id,
        checked_at=CHECKED,
    )
    verified = [
        entry.record.snapshot.decision_transition.result
        for entry in history
        if isinstance(entry.record.snapshot, DecisionTransitionSnapshot)
        and entry.record.snapshot.decision_transition.result is not None
        and entry.record.snapshot.decision_transition.result.status == "verified"
    ]
    assert verified and verified[-1] == contract.parse_snapshot(original).decision_transition.result


CHANGES = (
    "verified_prefix",
    "state_fingerprint",
    "prefix_regression",
    "original_reference",
    "original_revision",
    "original_time",
    "fault_reason",
    "fault_clock",
    "fault_source",
    "identity",
    "identity_account",
    "identity_release",
    "identity_resume",
)


@pytest.mark.parametrize("status,reason", OUTCOMES)
@pytest.mark.parametrize("change", CHANGES)
def test_writer_rejects_cross_ack_prefix_reference_identity_or_original_fault_rewrite(
    monkeypatch,
    status,
    reason,
    change,
):
    session, _, item, _, terminal = terminal_chain(
        monkeypatch, status=status, reason=reason, ack=True
    )
    gap = successor(item)
    valid = candidate(session, gap, monkeypatch, next_result(gap, terminal))
    forged = mutate_valid(valid, change)
    original = deepcopy([(value.id, value.snapshot) for value in session.events])
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        append(
            session, finding(gap, forged), at=session.events[-1].recorded_at + timedelta(seconds=2)
        )
    assert [(value.id, value.snapshot) for value in session.events] == original


@pytest.mark.parametrize("status,reason", OUTCOMES)
@pytest.mark.parametrize("change", CHANGES)
@pytest.mark.parametrize("reader", ("rows", "timeline"))
def test_reader_rejects_rehashed_cross_ack_prefix_reference_or_fault_rewrite(
    monkeypatch,
    status,
    reason,
    change,
    reader,
):
    session, failed, item, _, terminal = terminal_chain(
        monkeypatch,
        status=status,
        reason=reason,
        ack=True,
    )
    gap = successor(item)
    valid = candidate(session, gap, monkeypatch, next_result(gap, terminal))
    write(session, gap, monkeypatch, prefix=[failed, item], result=next_result(gap, terminal))
    forged = mutate_valid(valid, change)
    head = rehash_last(session, gap, forged)
    rejected_read(session, head, reader)


def illegal_history_mark(snapshot, change):
    raw = snapshot.model_dump(mode="python")
    value = raw["decision_transition"]
    value.update(assessment="source_unverified", historical=True)
    if change == "old_missed":
        value["missed"] = dict(
            origin="source",
            source_event_id=1,
            platform_event_id=None,
            reason_code="WINDOW_EXPIRED",
            occurred_at=AT,
        )
    return DecisionTransitionSnapshot.model_validate(raw)


@pytest.mark.parametrize("change", ("old_missed", "unsupported_historical"))
def test_writer_rejects_manufactured_old_missed_or_unsupported_history(monkeypatch, change):
    session = Session()
    failed = private()
    write(session, failed, monkeypatch)
    waiting = private(
        2, prior=failed, status="waiting_input", reason="REGISTERED_FORMAL_OBSERVATION_REQUIRED"
    )
    normal = observe(waiting, previous=previous(session, waiting)).snapshot
    forged = illegal_history_mark(normal, change)
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        append(
            session,
            finding(waiting, forged),
            at=session.events[-1].recorded_at + timedelta(seconds=2),
        )


@pytest.mark.parametrize("change", ("old_missed", "unsupported_historical"))
@pytest.mark.parametrize("reader", ("rows", "timeline"))
def test_reader_rejects_rehashed_forged_old_missed_or_unsupported_history(
    monkeypatch,
    change,
    reader,
):
    session = Session()
    failed = private()
    write(session, failed, monkeypatch)
    waiting = private(
        2, prior=failed, status="waiting_input", reason="REGISTERED_FORMAL_OBSERVATION_REQUIRED"
    )
    write(session, waiting, monkeypatch, prefix=[failed])
    normal = contract.parse_snapshot(session.events[-1].snapshot)
    head = rehash_last(session, waiting, illegal_history_mark(normal, change))
    rejected_read(session, head, reader)


def test_first_source_cannot_invent_historical_flag(monkeypatch):
    session = Session()
    item = private()
    normal = observe(item).snapshot.model_dump(mode="python")
    normal["decision_transition"]["historical"] = True
    forged = DecisionTransitionSnapshot.model_validate(normal)
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        append(session, finding(item, forged), at=AT + timedelta(minutes=45))


def legacy(item, code):
    context = item.context
    raw = window(
        id=item.run_id,
        account_id=context.account_id,
        actual_account_id=context.account_id,
        release_id=context.release_id,
        account_release_id=context.release_id,
        stored_release_id=context.release_id,
        instrument_id=context.instrument_id,
        resume_fact_id=context.resume_fact_id,
        resume_id=context.resume_fact_id,
        resume_account_id=context.account_id,
        resume_processed_at=context.resume_processed_at,
        created_at=context.created_at,
        account_created_at=context.created_at - timedelta(days=1),
        release_published_at=context.created_at - timedelta(days=2),
        **{
            key: getattr(context, key)
            for key in (
                "decision_close",
                "window_start",
                "window_end",
                "opens_at",
                "execution_closes_at",
            )
        },
        last_checked_at=AT - timedelta(seconds=1),
        next_check_at=AT + timedelta(minutes=5),
    )
    checked = AT + timedelta(minutes=1)
    if code == "DECISION_CHECK_BLOCKED":
        raw.update(status="blocked", reason_code="DECISION_FAILED")
    elif code == "DECISION_WINDOW_OVERDUE":
        checked = context.window_end + timedelta(seconds=1)
    elif code == "DECISION_WINDOW_MISSED":
        raw.update(
            status="missed",
            reason_code="REGISTERED_VALIDITY_EXPIRED",
            last_checked_at=AT,
            next_check_at=None,
        )
    elif code == "DECISION_NEXT_COVERAGE_MISSING":
        raw.update(
            status="submitted",
            reason_code=None,
            order_id="a" * 64,
            last_checked_at=AT,
            next_check_at=None,
            successor_reason_code="NEXT_COVERAGE_MISSING",
        )
    alert = project(raw, checked_at=checked)
    assert alert["reason_code"] == code
    return Finding(
        binding=adapter.binding(item),
        state="waiting" if alert["state"] == "waiting" else "open",
        source_occurred_at=alert["occurred_at"],
        snapshot=IncidentSnapshot(task=alert, scan=None, monitor=None),
    )


NOTICES = (
    "DECISION_WAITING_INPUT",
    "DECISION_CHECK_BLOCKED",
    "DECISION_WINDOW_OVERDUE",
    "DECISION_WINDOW_MISSED",
    "DECISION_NEXT_COVERAGE_MISSING",
)


@pytest.mark.parametrize("code", NOTICES)
@pytest.mark.parametrize("ack", (False, True))
def test_exact_five_legacy_notices_handoff_preserves_original_meaning(monkeypatch, code, ack):
    status = (
        "missed"
        if code == "DECISION_WINDOW_MISSED"
        else ("submitted" if code == "DECISION_NEXT_COVERAGE_MISSING" else "waiting_input")
    )
    reason = (
        "REGISTERED_VALIDITY_EXPIRED"
        if status == "missed"
        else (None if status == "submitted" else "REGISTERED_FORMAL_OBSERVATION_REQUIRED")
    )
    item = private(status=status, reason=reason)
    session = Session()
    old = append(session, legacy(item, code), at=AT + timedelta(minutes=40))
    if ack:
        acknowledge(session)
    legacy_head = session.events[-1]
    result = proof(item) if status in {"missed", "submitted"} else None
    head = write(session, item, monkeypatch, result=result)
    record = rows(session, scope="fixture", at=CHECKED)[1][0]
    evidence = record.snapshot.decision_transition
    notice = evidence.legacy_notice
    assert head.id == record.event_id
    assert notice.platform_event_id == legacy_head.id
    assert notice.reason_code == code
    old_task = contract.parse_snapshot(old.snapshot).task
    encoded = json.dumps(
        old_task.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    assert notice.record_fingerprint == hashlib.sha256(encoded.encode()).hexdigest()
    assert evidence.historical == (
        code in {"DECISION_WINDOW_MISSED", "DECISION_NEXT_COVERAGE_MISSING"}
    )
    if code == "DECISION_CHECK_BLOCKED":
        assert evidence.fault.origin == "sample"
        assert evidence.fault.platform_event_id == legacy_head.id
        assert record.state == "waiting"
    else:
        assert evidence.fault is None
    if code == "DECISION_WINDOW_MISSED":
        assert evidence.missed.origin == "sample"
        assert evidence.missed.platform_event_id == legacy_head.id
        assert record.state == "open"
    else:
        assert evidence.missed is None
    if code == "DECISION_WINDOW_OVERDUE":
        assert record.state == "unverified" and evidence.assessment == "source_unverified"
        assert evidence.result is None
    if code == "DECISION_NEXT_COVERAGE_MISSING":
        assert record.state == "open"


def legacy_chain(monkeypatch, code):
    item = private(status="waiting_input", reason="REGISTERED_FORMAL_OBSERVATION_REQUIRED")
    session = Session()
    append(session, legacy(item, code), at=AT + timedelta(minutes=40))
    current = observe(item, previous=previous(session, item)).snapshot
    return session, item, current


def corrupt_notice(value, change):
    raw = value.model_dump(mode="python")
    evidence = raw["decision_transition"]
    notice = evidence["legacy_notice"]
    if change == "platform_event":
        notice["platform_event_id"] = "8" * 64
    elif change == "fingerprint":
        notice["record_fingerprint"] = "8" * 64
    elif change == "occurred_at":
        notice["occurred_at"] -= timedelta(microseconds=1)
    elif change == "checked_at":
        notice["source_checked_at"] -= timedelta(microseconds=1)
    elif change == "source_status":
        notice["source_status"] = "blocked"
    elif change == "reason":
        notice["reason_code"] = "DECISION_CHECK_BLOCKED"
    elif change == "erase_fault":
        evidence.update(fault=None, assessment="waiting")
    elif change == "overdue_fake_fault":
        evidence["fault"] = dict(
            origin="sample",
            source_event_id=None,
            platform_event_id=notice["platform_event_id"],
            reason_code="DECISION_CHECK_BLOCKED",
            occurred_at=AT - timedelta(seconds=1),
        )
    else:
        raise AssertionError(change)
    return DecisionTransitionSnapshot.model_validate(raw)


NOTICE_CHANGES = (
    "platform_event",
    "fingerprint",
    "occurred_at",
    "checked_at",
    "source_status",
    "reason",
)


@pytest.mark.parametrize("change", NOTICE_CHANGES)
def test_writer_rejects_any_relabelled_legacy_notice_identity(monkeypatch, change):
    session, item, current = legacy_chain(monkeypatch, "DECISION_WAITING_INPUT")
    forged = corrupt_notice(current, change)
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        append(session, finding(item, forged), at=AT + timedelta(minutes=45))


@pytest.mark.parametrize("change", NOTICE_CHANGES)
@pytest.mark.parametrize("reader", ("rows", "timeline"))
def test_reader_rejects_rehashed_legacy_notice_not_exact_original(monkeypatch, change, reader):
    session, item, current = legacy_chain(monkeypatch, "DECISION_WAITING_INPUT")
    write(session, item, monkeypatch)
    head = rehash_last(session, item, corrupt_notice(current, change))
    rejected_read(session, head, reader)


@pytest.mark.parametrize(
    "change,code",
    (
        ("erase_fault", "DECISION_CHECK_BLOCKED"),
        ("overdue_fake_fault", "DECISION_WINDOW_OVERDUE"),
    ),
)
def test_writer_cannot_erase_sample_fault_or_turn_overdue_into_fault(monkeypatch, change, code):
    session, item, current = legacy_chain(monkeypatch, code)
    forged = corrupt_notice(current, change)
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        append(session, finding(item, forged), at=AT + timedelta(minutes=45))


@pytest.mark.parametrize(
    "change,code",
    (
        ("erase_fault", "DECISION_CHECK_BLOCKED"),
        ("overdue_fake_fault", "DECISION_WINDOW_OVERDUE"),
    ),
)
@pytest.mark.parametrize("reader", ("rows", "timeline"))
def test_reader_cannot_rehash_sample_fault_away_or_invent_one_from_overdue(
    monkeypatch,
    change,
    code,
    reader,
):
    session, item, current = legacy_chain(monkeypatch, code)
    write(session, item, monkeypatch)
    head = rehash_last(session, item, corrupt_notice(current, change))
    rejected_read(session, head, reader)


def test_old_overdue_floor_is_deadline_not_its_earlier_source_check(monkeypatch):
    session, item, _ = legacy_chain(monkeypatch, "DECISION_WINDOW_OVERDUE")
    notice = session.events[-1].snapshot["task"]
    assert notice["decision_window"]["last_checked_at"] < notice["occurred_at"]
    assert item.after.last_checked_at > AT - timedelta(seconds=1)
    assert item.after.last_checked_at < item.context.window_end
    write(session, item, monkeypatch)
    record = rows(session, scope="fixture", at=CHECKED)[1][0]
    assert record.state == "unverified"
    assert record.snapshot.decision_transition.fault is None
    assert record.snapshot.decision_transition.result is None


def test_later_repair_after_overdue_is_closed_not_fault_recovery(monkeypatch):
    item = private(status="submitted", reason=None)
    raw = item.model_dump(mode="python")
    raw["after"]["last_checked_at"] = item.context.window_end + timedelta(seconds=1)
    raw["captured_at"] = item.context.window_end + timedelta(seconds=2)
    item = validate_decision_source_event(raw)
    session = Session()
    append(session, legacy(item, "DECISION_WINDOW_OVERDUE"), at=AT + timedelta(minutes=40))
    write(session, item, monkeypatch, result=proof(item))
    record = rows(session, scope="fixture", at=CHECKED)[1][0]
    assert record.state == "closed"
    evidence = record.snapshot.decision_transition
    assert evidence.fault is None
    assert evidence.result.reference.original_processed_at < item.context.window_end
    assert evidence.source_projection.after.last_checked_at > item.context.window_end
    assert evidence.legacy_notice.reason_code == "DECISION_WINDOW_OVERDUE"


@pytest.mark.parametrize(
    "field,value",
    (
        ("historical", 1),
        ("private_run", "0" * 64),
        ("private_order", "0" * 64),
        ("private_resume", "0" * 64),
        ("prefix_bool", True),
        ("proof_id", 1),
        ("future_check", None),
        ("current_fault", None),
        ("current_missed", None),
    ),
)
@pytest.mark.parametrize("reader", ("writer", "rows", "timeline"))
def test_strict_public_wire_and_exact_current_reference_are_required_even_after_rehash(
    monkeypatch,
    field,
    value,
    reader,
):
    session, failed, item, _, terminal = terminal_chain(monkeypatch, ack=True)
    gap = successor(item)
    valid = candidate(session, gap, monkeypatch, next_result(gap, terminal))
    raw = valid.model_dump(mode="json")
    evidence = raw["decision_transition"]
    projection = evidence["source_projection"]
    if field == "historical":
        evidence["historical"] = value
    elif field == "private_run":
        projection["run_id"] = value
    elif field == "private_order":
        projection["after"]["order_id"] = value
    elif field == "private_resume":
        projection["identity"]["resume_fact_id"] = value
    elif field == "prefix_bool":
        projection["prefix"]["revision"] = value
    elif field == "proof_id":
        evidence["result"]["source_event_id"] = value
    elif field == "future_check":
        projection["after"]["last_checked_at"] = (
            (gap.captured_at + timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
        )
    elif field == "current_fault":
        evidence["fault"]["source_event_id"] = gap.id
    else:
        evidence.update(assessment="source_unverified", result=None, historical=True)
        evidence["missed"] = dict(
            origin="source",
            source_event_id=gap.id,
            platform_event_id=None,
            reason_code="REGISTERED_VALIDITY_EXPIRED",
            occurred_at=projection["after"]["last_checked_at"],
        )
    wire = finding(gap, valid).model_dump(mode="json")
    wire.update(
        snapshot=raw,
        state="unverified"
        if field == "current_missed"
        else assessment_state(valid.decision_transition),
    )
    if reader == "writer":
        with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
            store.append_finding(
                session,
                wire,
                detected_at=AT + timedelta(minutes=46),
                recorded_at=AT + timedelta(minutes=46),
            )
        return
    write(session, gap, monkeypatch, prefix=[failed, item], result=next_result(gap, terminal))
    head = session.events[-1]
    assert raw_event_id(head) == contract.event_id(head)
    head.snapshot, head.state = raw, wire["state"]
    # Re-sign exact raw wire independently; rejection must survive valid hashes.
    head.signature = contract.digest(
        {
            "contract": "platform-incident-decision-transition-semantic/v1",
            "finding": wire,
        }
    )
    head.id = raw_event_id(head)
    assert head.id == raw_event_id(head)
    rejected_read(session, head, reader)


def test_fixed_watermark_keeps_original_prefix_when_later_current_head_is_corrupt(monkeypatch):
    session, failed, item, _, terminal = terminal_chain(monkeypatch, ack=True)
    pinned = rows(session, scope="fixture", watermark=session.events[-1].sequence, at=CHECKED)
    watermark = session.events[-1].sequence
    gap = successor(item)
    valid = candidate(session, gap, monkeypatch, next_result(gap, terminal))
    write(session, gap, monkeypatch, prefix=[failed, item], result=next_result(gap, terminal))
    head = rehash_last(session, gap, mutate_valid(valid, "verified_prefix"))
    assert rows(session, scope="fixture", watermark=watermark, at=CHECKED) == pinned
    rejected_read(session, head, "rows")


def test_historical_missed_is_not_recovered_by_ack_or_another_future_window(monkeypatch):
    session = Session()
    missed = private(status="missed", reason="REGISTERED_VALIDITY_EXPIRED")
    old = write(session, missed, monkeypatch, result=proof(missed))
    acknowledge(session)
    raw = source(status="submitted", reason=None)
    raw["context"]["created_at"] = AT + timedelta(minutes=11)
    for name in ("decision_close", "window_start", "window_end", "opens_at", "execution_closes_at"):
        raw["context"][name] += timedelta(days=1)
    raw["after"]["last_checked_at"] = AT + timedelta(days=1)
    raw["captured_at"] = AT + timedelta(days=1, seconds=1)
    raw["id"] = 9
    new_id = replay.digest(
        {
            "account_id": raw["context"]["account_id"],
            "epoch": raw["context"]["resume_fact_id"],
            "decision_close": raw["context"]["decision_close"],
        }
    )
    raw["run_id"] = raw["context"]["window_id"] = raw["before"]["id"] = raw["after"]["id"] = new_id
    raw["before"]["next_check_at"] = raw["context"]["window_start"]
    newer = validate_decision_source_event(raw)
    result = proof(newer).model_dump(mode="python")
    result["reference"]["original_processed_at"] = AT + timedelta(days=1)
    write(session, newer, monkeypatch, result=type(proof(newer)).model_validate(result))
    records = rows(session, scope="fixture", at=CHECKED)[1]
    assert len(records) == 2
    original = next(value for value in records if value.incident_id == old.incident_id)
    current = next(value for value in records if value.incident_id != old.incident_id)
    assert original.state == "open" and original.history_terminal
    assert original.snapshot.decision_transition.missed.source_event_id == missed.id
    assert current.state == "closed"
    assert current.snapshot.decision_transition.missed is None
    assert adapter.binding(missed).source_id != adapter.binding(newer).source_id


@pytest.mark.parametrize("reader", ("writer", "rows", "timeline"))
def test_original_no_trade_receipt_sequence_cannot_change_through_ack(monkeypatch, reader):
    session, failed, item, _, terminal = terminal_chain(
        monkeypatch,
        status="no_trade",
        reason="TARGET_ALREADY_MET",
        ack=True,
    )
    gap = successor(item)
    normal = candidate(session, gap, monkeypatch, next_result(gap, terminal))
    forged = mutate_valid(normal, "receipt_sequence")
    if reader == "writer":
        with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
            append(session, finding(gap, forged), at=AT + timedelta(minutes=46))
    else:
        write(session, gap, monkeypatch, prefix=[failed, item], result=next_result(gap, terminal))
        rejected_read(session, rehash_last(session, gap, forged), reader)


@pytest.mark.parametrize("code", NOTICES)
@pytest.mark.parametrize("unchecked", (False, True))
def test_every_legacy_reference_floor_withdraws_older_or_unchecked_source(
    monkeypatch,
    code,
    unchecked,
):
    seed = private()
    session = Session()
    old = append(session, legacy(seed, code), at=AT + timedelta(minutes=40))
    task = contract.parse_snapshot(old.snapshot).task
    floor = max(task.occurred_at, task.decision_window.last_checked_at or task.occurred_at)
    raw = seed.model_dump(mode="python")
    if unchecked:
        raw.update(operation="insert", before=None)
        raw["after"].update(
            status="waiting",
            reason_code=None,
            last_checked_at=None,
            next_check_at=seed.context.window_start,
        )
    else:
        clock = floor - timedelta(microseconds=1)
        raw["after"].update(
            last_checked_at=clock,
            next_check_at=min(seed.context.window_end, clock + timedelta(minutes=5)),
        )
    raw["captured_at"] = max(seed.captured_at, floor + timedelta(seconds=1))
    item = validate_decision_source_event(raw)
    write(session, item, monkeypatch)
    record = rows(session, scope="fixture", at=CHECKED)[1][0]
    evidence = record.snapshot.decision_transition
    assert record.state == "unverified" and evidence.assessment == "source_unverified"
    assert evidence.result is None
    assert evidence.fault is None or evidence.fault.origin == "sample"
    assert evidence.legacy_notice.reason_code == code
    if code == "DECISION_WINDOW_MISSED":
        assert evidence.missed.origin == "sample" and evidence.historical
    if code == "DECISION_NEXT_COVERAGE_MISSING":
        assert evidence.historical


@pytest.mark.parametrize("code", ("DECISION_WINDOW_MISSED", "DECISION_NEXT_COVERAGE_MISSING"))
def test_earlier_active_source_cannot_replace_sampled_terminal_even_with_later_check(
    monkeypatch,
    code,
):
    session, item, _ = legacy_chain(monkeypatch, code)
    assert item.after.last_checked_at >= AT
    write(session, item, monkeypatch)
    record = rows(session, scope="fixture", at=CHECKED)[1][0]
    evidence = record.snapshot.decision_transition
    assert evidence.assessment == "source_unverified"
    assert evidence.result is None and record.state == "unverified"
    assert evidence.historical
    if code == "DECISION_WINDOW_MISSED":
        assert evidence.missed is not None


@pytest.mark.parametrize("reader", ("writer", "rows", "timeline"))
def test_legacy_successor_gap_historical_flag_cannot_be_erased(monkeypatch, reader):
    session, item, current = legacy_chain(monkeypatch, "DECISION_NEXT_COVERAGE_MISSING")
    raw = current.model_dump(mode="python")
    raw["decision_transition"]["historical"] = False
    forged = DecisionTransitionSnapshot.model_validate(raw)
    if reader == "writer":
        with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
            append(session, finding(item, forged), at=AT + timedelta(minutes=46))
    else:
        write(session, item, monkeypatch)
        rejected_read(session, rehash_last(session, item, forged), reader)


@pytest.mark.parametrize("reader", ("writer", "rows", "timeline"))
def test_original_sampled_missed_marker_cannot_disappear_in_unknown_handoff(monkeypatch, reader):
    session, item, current = legacy_chain(monkeypatch, "DECISION_WINDOW_MISSED")
    raw = current.model_dump(mode="python")
    raw["decision_transition"]["missed"] = None
    forged = DecisionTransitionSnapshot.model_validate(raw)
    if reader == "writer":
        with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
            append(session, finding(item, forged), at=AT + timedelta(minutes=46))
    else:
        write(session, item, monkeypatch)
        rejected_read(session, rehash_last(session, item, forged), reader)
