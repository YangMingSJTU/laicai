"""Synthetic recovery intents only; no OS, files, DB, CLI or source IO."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from laicai.market import fund_cash_recovery_contract as recovery
from laicai.market.fund_cash_refresh_contract import RefreshRecord

ATTEMPT = "a" * 32
REQUEST = "b" * 32
NOW = datetime(2026, 10, 23, 10, 0, tzinfo=UTC)
HEAD = {"snapshot_id": "c" * 64, "receipt_id": "d" * 64, "ordinal": 7}
GUARD = {
    "version": "fund-cash-process-guard/v1",
    "attempt_id": ATTEMPT,
    "host_fingerprint": "e" * 64,
    "device": "0" * 15 + "1",
    "file_id": "0" * 31 + "2",
    "content_sha256": "f" * 64,
}


def record():
    return RefreshRecord(
        NOW - timedelta(hours=1),
        None,
        NOW - timedelta(hours=2),
        None,
        2,
        "in_progress",
        "FUND_CASH_REFRESH_IN_PROGRESS",
        HEAD["snapshot_id"],
        HEAD["receipt_id"],
    )


def state(**changes):
    return {
        "database_name": "laicai_test_recovery",
        "database_oid": 4123,
        "source_head": deepcopy(HEAD),
        "guard": deepcopy(GUARD),
        "guard_confirmed_exclusive": True,
        "now": NOW,
        **changes,
    }


def started(value=None):
    value = value or record()
    args = state()
    args.pop("now")
    args.pop("guard_confirmed_exclusive")
    return recovery.build_started(value, attempt_id=ATTEMPT, **args)


def permit(value=None, **changes):
    value = value or record()
    first = started(value)
    view = recovery.preview(value, first, **state(**changes))
    event = recovery.apply(view.token, value, first, request_id=REQUEST, **state(**changes))
    return value, first, view, event


def test_preview_apply_preserve_original_unknown_and_form_json_safe_immutable_facts():
    value = record()
    before = deepcopy(value)
    first = started(value)
    view = recovery.preview(value, first, **state())
    assert view.token.startswith("v1:") and view.next_attempt_at == "2026-10-23T16:05:00+00:00"
    assert view.expires_at == "2026-10-23T10:01:00+00:00"
    event = recovery.apply(
        view.token, value, first, request_id=REQUEST, **state(now=NOW + timedelta(seconds=1))
    )
    assert event.approved_at == "2026-10-23T10:00:01+00:00"
    assert event.next_attempt_at == view.next_attempt_at
    assert event.original_pending_digest == recovery.pending_digest(value)
    assert event.started_digest == recovery.event_digest(first)
    assert value == before and value.finished is value.next_attempt is None
    assert event.model_dump(mode="json")["request_id"] == REQUEST
    assert len(recovery.event_digest(event)) == 64
    json.dumps(event.model_dump(mode="json"), allow_nan=False)
    with pytest.raises(ValidationError):
        first.attempt_id = "0" * 32


def test_no_source_is_explicit_none_not_a_zero_or_partial_head():
    value = replace(record(), success=None, snapshot_id=None, receipt_id=None)
    args = state(source_head=None)
    args.pop("now")
    args.pop("guard_confirmed_exclusive")
    first = recovery.build_started(value, attempt_id=ATTEMPT, **args)
    assert first.source_head is None
    assert recovery.preview(value, first, **state(source_head=None)).token
    with pytest.raises(recovery.RecoveryRejected):
        recovery.preview(value, first, **state())


def test_initial_schedule_can_bind_an_independently_published_actual_source_head():
    value = replace(record(), success=None, snapshot_id=None, receipt_id=None)
    first = started(value)
    assert first.source_head == recovery.SourceHead.model_validate(HEAD)
    assert recovery.preview(value, first, **state()).token


def test_actual_source_head_can_be_newer_than_the_prior_success_schedule_anchor():
    value = replace(record(), snapshot_id="1" * 64, receipt_id="2" * 64)
    first = started(value)
    assert first.source_head == recovery.SourceHead.model_validate(HEAD)
    assert recovery.preview(value, first, **state()).token


def test_prior_success_still_requires_an_actual_source_head():
    with pytest.raises(recovery.RecoveryRejected):
        recovery.build_started(
            record(),
            attempt_id=ATTEMPT,
            database_name="laicai_test_recovery",
            database_oid=4123,
            source_head=None,
            guard=GUARD,
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("database_name", "other"),
        ("database_oid", 4124),
        ("source_head", {**HEAD, "snapshot_id": "0" * 64}),
        ("source_head", {**HEAD, "receipt_id": "0" * 64}),
        ("source_head", {**HEAD, "ordinal": 8}),
        ("source_head", None),
        ("guard", {**GUARD, "file_id": "0" * 32}),
        ("guard", {**GUARD, "host_fingerprint": "0" * 64}),
        ("guard_confirmed_exclusive", False),
        ("guard_confirmed_exclusive", 1),
        ("has_rearm", True),
        ("has_consumed", True),
    ],
)
def test_preview_requires_fresh_full_binding_not_token_or_boolean_alone(field, value):
    with pytest.raises(recovery.RecoveryRejected):
        recovery.preview(record(), started(), **state(**{field: value}))


@pytest.mark.parametrize(
    "field,value",
    [
        ("attempt_id", "A" * 32),
        ("database_oid", True),
        ("database_oid", 1.0),
        ("database_oid", 0),
        ("database_oid", 2**32),
        ("source_head", {**HEAD, "ordinal": True}),
        ("source_head", {**HEAD, "ordinal": 0}),
        ("source_head", {**HEAD, "ordinal": 2**63}),
        ("guard", {**GUARD, "device": 1}),
        ("guard", {**GUARD, "path": "PRIVATE"}),
        ("guard", {**GUARD, "attempt_id": "b" * 32}),
        ("guard", {**GUARD, "device": "0" * 15}),
        ("guard", {**GUARD, "file_id": "0" * 33}),
    ],
)
def test_started_rejects_bad_types_anchors_ids_and_extra_fields(field, value):
    args = state()
    args.pop("now")
    args.pop("guard_confirmed_exclusive")
    args = {"attempt_id": ATTEMPT, **args, field: value}
    with pytest.raises(recovery.RecoveryRejected):
        recovery.build_started(record(), **args)


@pytest.mark.parametrize("change", [dict(failures=3), dict(attempt=NOW - timedelta(minutes=59))])
def test_modified_original_pending_is_not_the_started_attempt(change):
    with pytest.raises(recovery.RecoveryRejected):
        recovery.preview(replace(record(), **change), started(), **state())


@pytest.mark.parametrize(
    "created,next_at,expiry",
    [
        (
            "2026-10-23T16:04:59.999999+00:00",
            "2026-10-23T16:05:00+00:00",
            "2026-10-23T16:05:00+00:00",
        ),
        ("2026-10-23T16:05:00+00:00", "2026-10-24T16:05:00+00:00", "2026-10-23T16:06:00+00:00"),
        ("2026-10-24T16:05:00+00:00", "2026-10-25T16:05:00+00:00", "2026-10-24T16:06:00+00:00"),
    ],
)
def test_exact_next_daily_boundary_weekend_and_expiry_cap(created, next_at, expiry):
    view = recovery.preview(record(), started(), **state(now=datetime.fromisoformat(created)))
    assert view.next_attempt_at == next_at and view.expires_at == expiry


@pytest.mark.parametrize("offset", [-1, 60, 61])
def test_apply_rejects_before_preview_or_at_and_after_expiry(offset):
    value, first, view, _ = permit()
    with pytest.raises(recovery.RecoveryRejected):
        recovery.apply(
            view.token,
            value,
            first,
            request_id=REQUEST,
            **state(now=NOW + timedelta(seconds=offset)),
        )


@pytest.mark.parametrize("token", ["", "v1:0:" + "0" * 64, "v2:0:" + "0" * 64, "v1:01:" + "0" * 64])
def test_malformed_or_forged_token_never_supplies_authority(token):
    with pytest.raises(recovery.RecoveryRejected):
        recovery.apply(token, record(), started(), request_id=REQUEST, **state())


def test_apply_rechecks_guard_and_database_instead_of_only_matching_the_token():
    value, first, view, _ = permit()
    for changed in (
        dict(guard_confirmed_exclusive=False),
        dict(database_oid=4124),
        dict(source_head={**HEAD, "ordinal": 8}),
    ):
        with pytest.raises(recovery.RecoveryRejected):
            recovery.apply(view.token, value, first, request_id=REQUEST, **state(**changed))


def test_consume_is_not_due_then_due_but_old_parent_quarantine_always_rejects_first():
    value, first, _, event = permit()
    args = state(now=datetime.fromisoformat(event.next_attempt_at) - timedelta(microseconds=1))
    assert recovery.consume_gate(value, first, event, parent_quarantined=False, **args) is False
    args["now"] += timedelta(microseconds=1)
    assert recovery.consume_gate(value, first, event, parent_quarantined=False, **args) is True
    for now in (NOW, args["now"]):
        with pytest.raises(recovery.RecoveryRejected):
            recovery.consume_gate(None, None, None, parent_quarantined=True, **state(now=now))


@pytest.mark.parametrize(
    "changed",
    [
        dict(database_oid=4124),
        dict(source_head={**HEAD, "ordinal": 8}),
        dict(guard_confirmed_exclusive=False),
    ],
)
def test_consume_revalidates_original_database_source_and_guard(changed):
    value, first, _, event = permit()
    with pytest.raises(recovery.RecoveryRejected):
        recovery.consume_gate(
            value,
            first,
            event,
            parent_quarantined=False,
            **state(now=datetime.fromisoformat(event.next_attempt_at), **changed),
        )


def test_consume_requires_an_actual_existing_unconsumed_rearm():
    value, first, _, event = permit()
    args = state(
        now=datetime.fromisoformat(event.next_attempt_at), has_rearm=True, has_consumed=False
    )
    assert recovery.consume_gate(value, first, event, parent_quarantined=False, **args) is True
    for changed in (dict(has_rearm=False), dict(has_rearm=1), dict(has_consumed=True)):
        with pytest.raises(recovery.RecoveryRejected):
            recovery.consume_gate(
                value, first, event, parent_quarantined=False, **{**args, **changed}
            )


def test_consume_before_approval_is_a_clock_error_not_a_not_due_result():
    value, first, _, event = permit()
    with pytest.raises(recovery.RecoveryRejected):
        recovery.consume_gate(
            value,
            first,
            event,
            parent_quarantined=False,
            **state(now=NOW - timedelta(microseconds=1)),
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("started_digest", "0" * 64),
        ("original_pending_digest", "0" * 64),
        ("guard_proof_digest", "0" * 64),
        ("attempt_id", "b" * 32),
        ("next_attempt_at", "2026-10-24T16:05:00+00:00"),
    ],
)
def test_forged_rearm_instance_cannot_bypass_consume_validation(field, value):
    current, first, _, event = permit()
    bad = event.model_copy(update={field: value})
    with pytest.raises(recovery.RecoveryRejected):
        recovery.consume_gate(
            current, first, bad, parent_quarantined=False, **state(now=NOW + timedelta(days=1))
        )


def test_closed_models_revalidate_copy_construct_and_nested_unknown_fields():
    first = started()
    for bad in (
        first.model_copy(update={"unexpected": 1}),
        first.model_copy(update={"guard": first.guard.model_copy(update={"unexpected": 1})}),
        first.model_copy(update={"database_oid": True}),
    ):
        with pytest.raises(recovery.RecoveryRejected):
            recovery.event_digest(bad)
    assert recovery.event_digest(first) == recovery.event_digest(first.model_dump(mode="json"))
    assert recovery.event_digest(first) == recovery.event_digest(first.model_dump_json())


@pytest.mark.parametrize(
    "now",
    [
        datetime(2026, 10, 23, 10),
        NOW.astimezone(timezone(timedelta(hours=8))),
        "2026-10-23T10:00:00Z",
    ],
)
def test_public_creation_clock_requires_real_aware_utc_datetime(now):
    with pytest.raises(recovery.RecoveryRejected):
        recovery.preview(record(), started(), **state(now=now))


def test_quarantine_is_checked_before_any_state_validation(monkeypatch):
    monkeypatch.setattr(
        recovery, "_bound", lambda *args, **kwargs: pytest.fail("state read before quarantine")
    )
    with pytest.raises(recovery.RecoveryRejected):
        recovery.consume_gate(None, None, None, parent_quarantined=True)


def test_constructed_nested_and_outer_forgery_are_revalidated():
    first = started()
    raw = first.model_dump()
    raw["database_oid"] = 1.5
    bad = recovery.Started.model_construct(**raw)
    with pytest.raises(recovery.RecoveryRejected):
        recovery.event_digest(bad)
    raw = first.guard.model_dump()
    raw["content_sha256"] += "\n"
    bad_guard = recovery.GuardAnchor.model_construct(**raw)
    with pytest.raises(recovery.RecoveryRejected):
        recovery.event_digest(first.model_copy(update={"guard": bad_guard}))


def test_event_json_duplicate_keys_and_extra_values_are_not_silently_canonicalized():
    first = started()
    duplicate = first.model_dump_json().replace(
        '"database_oid":4123', '"database_oid":1,"database_oid":4123'
    )
    for bad in (duplicate, first.model_dump_json()[:-1] + ',"private":NaN}'):
        with pytest.raises(recovery.RecoveryRejected):
            recovery.event_digest(bad)


def test_apply_rejects_bad_request_uuid_even_with_an_admitted_preview():
    value, first, view, _ = permit()
    with pytest.raises(recovery.RecoveryRejected):
        recovery.apply(view.token, value, first, request_id=REQUEST + "\n", **state())


def replacement(first, event):
    at = datetime.fromisoformat(event.next_attempt_at)
    value = replace(record(), attempt=at)
    guard = {**GUARD, "attempt_id": "c" * 32, "file_id": "c" * 32}
    return recovery.build_started(
        value,
        attempt_id="c" * 32,
        database_name=first.database_name,
        database_oid=first.database_oid,
        source_head=first.source_head,
        guard=guard,
    )


def test_consumed_binds_original_permit_and_exact_new_attempt_without_changing_unknown():
    value, first, _, event = permit()
    before = deepcopy(value)
    next_started = replacement(first, event)
    due = datetime.fromisoformat(event.next_attempt_at)
    consumed = recovery.build_consumed(first, event, next_started, now=due)
    assert consumed.request_id == event.request_id and consumed.attempt_id == first.attempt_id
    assert consumed.rearm_digest == recovery.event_digest(event)
    assert consumed.new_attempt_id == next_started.attempt_id
    assert consumed.new_started_digest == recovery.event_digest(next_started)
    assert recovery.validate_consumed(first, event, consumed, next_started) == consumed
    assert recovery.admit_event(consumed.model_dump_json()) == consumed
    assert len(recovery.event_digest(consumed)) == 64
    assert value == before


@pytest.mark.parametrize(
    "changes",
    [
        dict(database_oid=4124),
        dict(database_name="other"),
        dict(source_head={**HEAD, "ordinal": 8}),
        dict(original_pending_digest="0" * 64),
        dict(attempt_id=ATTEMPT, guard=GUARD),
        dict(guard={**GUARD, "attempt_id": "c" * 32}),
        dict(
            guard={
                **GUARD,
                "attempt_id": "c" * 32,
                "file_id": "c" * 32,
                "host_fingerprint": "0" * 64,
            }
        ),
    ],
)
def test_consumption_rejects_changed_replacement_bindings(changes):
    _, first, _, event = permit()
    next_started = replacement(first, event).model_copy(update=changes)
    # A distinct pending hash cannot by itself prove the pending record's content;
    # its equality with the actual three keys is the runtime's separate check.
    if "original_pending_digest" in changes:
        next_started = next_started.model_copy(
            update={"original_pending_digest": first.original_pending_digest}
        )
    with pytest.raises(recovery.RecoveryRejected):
        recovery.build_consumed(
            first, event, next_started, now=datetime.fromisoformat(event.next_attempt_at)
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_id", "0" * 32),
        ("attempt_id", "0" * 32),
        ("rearm_digest", "0" * 64),
        ("new_attempt_id", "0" * 32),
        ("new_started_digest", "0" * 64),
        ("consumed_at", "2026-10-23T16:05:01+00:00"),
        ("private", True),
    ],
)
def test_consumed_cannot_be_forged_with_model_copy_or_a_recomputed_payload_hash(field, value):
    _, first, _, event = permit()
    next_started = replacement(first, event)
    consumed = recovery.build_consumed(
        first, event, next_started, now=datetime.fromisoformat(event.next_attempt_at)
    )
    with pytest.raises(recovery.RecoveryRejected):
        recovery.validate_consumed(
            first, event, consumed.model_copy(update={field: value}), next_started
        )
