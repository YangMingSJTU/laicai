"""Strict public recovery projection; synthetic records, no DB/OS/source work."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from test_fund_cash_recovery_store import AT, NOW, Session, append_permit, pending, rearm, started

from laicai.market import fund_cash_recovery_contract as recovery
from laicai.market import fund_cash_recovery_store as store
from laicai.market import fund_cash_refresh as refresh
from laicai.market import fund_cash_refresh_contract as contract


def test_empty_v2_keeps_the_original_schedule_and_adds_two_explicit_null_fields():
    value = contract.project_status_v2(
        None, checked_at=NOW, enabled=True, current_started=None, last_request=None
    )
    assert len(value) == 17 and value["contract"] == "fund-cash-refresh/v2"
    assert value["current_attempt_id"] is value["recovery"] is None
    assert value["expires_at"] == NOW + timedelta(seconds=60)


def test_public_store_projection_reads_one_chain_and_returns_original_started():
    session = Session()
    first, permit, state = append_permit(session)
    before = sum(kind == "scalars" for kind, _ in session.reads)
    projection = store.load_read_projection(session, now=NOW)
    assert sum(kind == "scalars" for kind, _ in session.reads) == before + 1
    assert projection.current == state
    assert projection.last_request.rearm == permit
    assert projection.last_request.original_started == first


def scenario(*, consumed=False):
    original = started()
    permit = rearm(original)
    if not consumed:
        return pending(), original, store.RecoveryRequestState(permit, original_started=original)
    due = datetime.fromisoformat(permit.next_attempt_at)
    current = started(due, attempt_id="c" * 32)
    event = recovery.build_consumed(original, permit, current, now=due)
    return pending(due), current, store.RecoveryRequestState(permit, event, current, original)


def project(record, current, request, *, checked=NOW, enabled=True):
    return contract.project_status_v2(
        record,
        checked_at=checked,
        enabled=enabled,
        current_started=current,
        last_request=request,
    )


def test_registered_future_intent_never_changes_the_original_pending_keys_or_clocks():
    record, current, request = scenario()
    encoded = contract.encode_record(record)
    expected = contract.project_record(record, checked_at=NOW, enabled=True)
    value = project(record, current, request)
    assert {key: value[key] for key in expected if key != "contract"} == {
        key: item for key, item in expected.items() if key != "contract"
    }
    assert len(value["recovery"]) == 9
    assert value["state"] == "unconfirmed" and value["outcome"] == "in_progress"
    assert value["last_finished_at"] is value["next_attempt_at"] is None
    assert value["current_attempt_id"] == current.attempt_id
    assert value["recovery"]["original_attempt_at"] == AT
    assert value["recovery"]["state"] == "scheduled"
    assert value["recovery"]["consumed_at"] is value["recovery"]["new_attempt_id"] is None
    assert contract.encode_record(record) == encoded
    assert (
        contract.RefreshStatusV2.model_validate_json(
            contract.RefreshStatusV2.model_validate(value).model_dump_json()
        ).model_dump()
        == value
    )


@pytest.mark.parametrize("enabled", [True, False])
def test_future_intent_ttl_caps_at_next_check_even_when_configuration_is_off(enabled):
    record, current, request = scenario()
    due = datetime.fromisoformat(request.rearm.next_attempt_at)
    before = due - timedelta(microseconds=1)
    value = project(record, current, request, checked=before, enabled=enabled)
    assert value["expires_at"] == due
    assert value["recovery"]["state"] == "scheduled"
    assert value["state"] == ("unconfirmed" if enabled else "disabled")
    value = project(record, current, request, checked=due, enabled=enabled)
    assert value["recovery"]["state"] == "due"
    assert value["expires_at"] == due + timedelta(seconds=60)
    assert value["next_attempt_at"] is None


@pytest.mark.parametrize("enabled", [True, False])
def test_no_recovery_preserves_the_original_schedule_expiry(enabled):
    for checked in (AT, AT + timedelta(seconds=89, microseconds=999999), NOW):
        record = pending()
        value = project(record, started(), None, checked=checked, enabled=enabled)
        assert value["recovery"] is None
        assert (
            value["expires_at"]
            == contract.project_record(record, checked_at=checked, enabled=enabled)["expires_at"]
        )


def test_consumed_identifies_a_distinct_new_attempt_and_keeps_original_unknown_separate():
    record, current, request = scenario(consumed=True)
    checked = record.attempt + timedelta(seconds=3)
    value = project(record, current, request, checked=checked)
    intent = value["recovery"]
    assert value["state"] == "in_progress" and value["last_attempt_at"] == record.attempt
    assert value["last_finished_at"] is value["last_success_at"] is value["next_attempt_at"] is None
    assert intent["state"] == "consumed" and intent["original_attempt_at"] == AT
    assert (
        intent["consumed_at"] == record.attempt and intent["new_attempt_id"] == current.attempt_id
    )
    assert value["current_attempt_id"] != intent["original_attempt_id"]
    assert value["expires_at"] == checked + timedelta(seconds=60)


def test_consumption_history_survives_success_and_then_a_later_ordinary_attempt():
    record, current, request = scenario(consumed=True)
    finished = record.attempt + timedelta(seconds=2)
    succeeded = replace(
        record,
        finished=finished,
        success=finished,
        next_attempt=contract.next_check_at(finished),
        outcome="published",
        reason="FUND_CASH_REFRESH_PUBLISHED",
        snapshot_id="a" * 64,
        receipt_id="b" * 64,
    )
    value = project(succeeded, current, request, checked=finished)
    assert value["outcome"] == "published" and value["last_finished_at"] == finished
    assert value["recovery"]["original_attempt_at"] == AT
    at = succeeded.next_attempt
    later = started(at, attempt_id="d" * 32)
    value = project(pending(at), later, request, checked=at)
    assert value["current_attempt_id"] == later.attempt_id
    assert value["current_attempt_id"] not in {
        value["recovery"]["original_attempt_id"],
        value["recovery"]["new_attempt_id"],
    }
    assert value["recovery"]["state"] == "consumed"


def test_legacy_record_without_started_remains_explicitly_unidentified():
    value = project(pending(), None, None)
    assert value["current_attempt_id"] is value["recovery"] is None
    assert value["state"] == "unconfirmed" and value["next_attempt_at"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"contract": "fund-cash-refresh/v1"},
        {"current_attempt_id": "A" * 32},
        {"current_attempt_id": "a" * 31},
        {"current_attempt_id": None},
        {"current_attempt_id": "c" * 32},
        {"next_attempt_at": "2026-10-23T16:05:00Z"},
        {"last_finished_at": "2026-10-23T10:00:00Z"},
        {"last_attempt_at": "2026-10-23T09:00:00.000001Z"},
        {"checked_at": 1792749600},
        {"checked_at": "2026-10-23T10:00:00.0000001Z"},
        {"checked_at": NOW.astimezone(timezone(timedelta(hours=8)))},
        {"collection_enabled": 1},
        {"consecutive_failures": True},
        {"unknown": "PRIVATE"},
    ],
)
def test_v2_rejects_wrong_original_fields_types_contract_and_identity(changes):
    value = project(*scenario())
    with pytest.raises((ValueError, ValidationError)):
        contract.RefreshStatusV2.model_validate({**value, **changes})


@pytest.mark.parametrize(
    "changes",
    [
        {"contract": "fund-cash-recovery-rearm/v1"},
        {"state": "due"},
        {"request_id": "b" * 32 + "\n"},
        {"original_attempt_id": "0" * 32},
        {"original_attempt_at": AT - timedelta(microseconds=1)},
        {"approved_at": AT - timedelta(microseconds=1)},
        {"approved_at": NOW + timedelta(microseconds=1)},
        {"next_attempt_at": "2026-10-24T16:05:00Z"},
        {"consumed_at": "2026-10-23T16:05:00Z"},
        {"new_attempt_id": "c" * 32},
        {"guard": "PRIVATE"},
    ],
)
def test_v2_recovery_rejects_wrong_clocks_nullability_and_private_fields(changes):
    value = project(*scenario())
    value["recovery"].update(changes)
    with pytest.raises((ValueError, ValidationError)):
        contract.RefreshStatusV2.model_validate(value)


@pytest.mark.parametrize("missing", ["current_attempt_id", "recovery", "receipt_id"])
def test_v2_requires_every_top_field_even_when_null(missing):
    value = project(*scenario())
    del value[missing]
    with pytest.raises(ValidationError):
        contract.RefreshStatusV2.model_validate(value)


@pytest.mark.parametrize("missing", ["consumed_at", "new_attempt_id", "request_id"])
def test_v2_requires_every_nested_field_even_when_null(missing):
    value = project(*scenario())
    del value["recovery"][missing]
    with pytest.raises(ValidationError):
        contract.RefreshStatusV2.model_validate(value)


def test_closed_models_readmit_copies_constructs_and_nested_instances():
    value = contract.RefreshStatusV2.model_validate(project(*scenario()))
    for forged in (
        value.model_copy(update={"unexpected": True}),
        value.model_copy(update={"current_attempt_id": "0" * 32}),
        value.model_copy(update={"recovery": value.recovery.model_copy(update={"extra": 1})}),
        value.model_copy(update={"recovery": value.recovery.model_copy(update={"state": "due"})}),
        contract.RefreshStatusV2.model_construct(**{**value.__dict__, "collection_enabled": 1}),
    ):
        with pytest.raises((ValueError, ValidationError)):
            contract.RefreshStatusV2.model_validate(forged)


def test_event_copies_and_missing_original_started_cannot_bypass_pure_projection():
    record, current, request = scenario()
    candidates = (
        (
            current.model_copy(update={"guard": current.guard.model_copy(update={"extra": 1})}),
            request,
        ),
        (current.model_copy(update={"original_pending_digest": "0" * 64}), request),
        (current, replace(request, original_started=None)),
        (
            current,
            replace(request, rearm=request.rearm.model_copy(update={"started_digest": "0" * 64})),
        ),
        (current, SimpleNamespace(**vars(request), unexpected=True)),
    )
    for first, original in candidates:
        with pytest.raises(contract.RefreshInvalid):
            project(record, first, original)


def test_same_consumed_instant_with_another_utc_spelling_still_requires_the_exact_started():
    record, current, request = scenario(consumed=True)
    forged = current.model_copy(
        update={
            "attempt_at": current.attempt_at.replace("+00:00", "Z"),
            "guard": current.guard.model_copy(update={"file_id": "f" * 32}),
        }
    )
    with pytest.raises(contract.RefreshInvalid):
        project(record, forged, request, checked=record.attempt)


@pytest.mark.parametrize("enabled", [True, False])
def test_wire_cannot_extend_recovery_expiry_to_the_old_base_ttl(enabled):
    record, current, request = scenario()
    due = datetime.fromisoformat(request.rearm.next_attempt_at)
    checked = due - timedelta(seconds=1)
    value = project(record, current, request, checked=checked, enabled=enabled)
    value["expires_at"] = checked + timedelta(seconds=60)
    with pytest.raises((ValueError, ValidationError)):
        contract.RefreshStatusV2.model_validate(value)


def test_current_started_time_must_match_current_three_keys_even_without_recovery():
    with pytest.raises(contract.RefreshInvalid):
        project(pending(AT + timedelta(microseconds=1)), started(), None)
    with pytest.raises(contract.RefreshInvalid):
        project(None, started(), None)


def test_read_projection_keeps_last_consumption_and_then_selects_the_newest_registered_request():
    session = Session()
    first, permit, state = append_permit(session)
    due = datetime.fromisoformat(permit.next_attempt_at)
    replacement = started(due, attempt_id="c" * 32)
    state = store.append_consumed(
        session, new_started=replacement, expected_head_id=state.head_id, now=due
    )
    projection = store.load_read_projection(session, now=due)
    assert projection.current.started == replacement and projection.current.consumed is None
    assert projection.last_request.original_started == first
    assert projection.last_request.consumed.new_attempt_id == replacement.attempt_id
    later = due + timedelta(days=1)
    ordinary = started(later, attempt_id="d" * 32)
    state = store.append_started(
        session, started=ordinary, expected_head_id=state.head_id, now=later
    )
    assert store.load_read_projection(session, now=later).last_request == projection.last_request
    approved = later + timedelta(seconds=1)
    second = rearm(ordinary, request_id="e" * 32, now=approved)
    store.append_rearm(session, rearm=second, expected_head_id=state.head_id, now=approved)
    latest = store.load_read_projection(session, now=approved)
    assert latest.last_request.rearm.request_id == "e" * 32
    assert latest.last_request.original_started == ordinary
    assert latest.last_request.consumed is latest.last_request.new_started is None


@pytest.mark.parametrize(
    "relation", ["old-id", "wrong-new-id", "before-consumed", "future-consumed"]
)
def test_consumed_wire_enforces_the_current_attempt_relationship(relation):
    record, current, request = scenario(consumed=True)
    value = project(record, current, request, checked=record.attempt)
    if relation == "old-id":
        value["current_attempt_id"] = request.original_started.attempt_id
    elif relation == "wrong-new-id":
        value["current_attempt_id"] = "d" * 32
    elif relation == "before-consumed":
        value["last_attempt_at"] -= timedelta(microseconds=1)
    else:
        value["recovery"]["consumed_at"] += timedelta(microseconds=1)
    with pytest.raises((ValueError, ValidationError)):
        contract.RefreshStatusV2.model_validate(value)


@pytest.mark.parametrize("old_id", ["original_attempt_id", "new_attempt_id"])
def test_later_ordinary_attempt_cannot_reuse_either_consumption_identity(old_id):
    record, current, request = scenario(consumed=True)
    later = record.attempt + timedelta(days=1)
    value = project(pending(later), started(later, attempt_id="d" * 32), request, checked=later)
    value["current_attempt_id"] = value["recovery"][old_id]
    with pytest.raises((ValueError, ValidationError)):
        contract.RefreshStatusV2.model_validate(value)


def test_load_status_uses_one_read_projection_without_any_recovery_operation(monkeypatch):
    session = Session()
    append_permit(session)
    before = deepcopy(session.inserts)
    monkeypatch.setattr(refresh, "_validated_state", lambda *_a, **_kw: pending())

    def forbidden(*_a, **_kw):
        pytest.fail("GET cannot prove OS ownership or write")

    for name in ("preview", "apply", "consume_gate"):
        monkeypatch.setattr(recovery, name, forbidden)
    for name in ("append_started", "append_rearm", "append_consumed"):
        monkeypatch.setattr(store, name, forbidden)
    for name in ("create_guard", "probe_guard"):
        monkeypatch.setattr(refresh.recovery.guards, name, forbidden)
    reads = sum(kind == "scalars" for kind, _ in session.reads)
    result = refresh.load_status(session, checked_at=NOW, enabled=True)
    assert result.contract == "fund-cash-refresh/v2" and result.recovery.state == "scheduled"
    assert sum(kind == "scalars" for kind, _ in session.reads) == reads + 1
    assert session.inserts == before
