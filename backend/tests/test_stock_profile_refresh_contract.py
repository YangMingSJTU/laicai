"""Pure stock refresh telemetry: three atomic keys and separate fact/receipt IDs."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from laicai.market.stock_profile_refresh_contract import (
    KEYS,
    MAX_FAILURES,
    PENDING_SECONDS,
    SUCCESS_INTERVAL,
    RefreshInvalid,
    RefreshRecord,
    RefreshStatus,
    decode_record,
    encode_record,
    project_record,
    retry_interval,
)

NOW = datetime(2026, 10, 20, 1, 2, 3, 456789, tzinfo=UTC)


def pending():
    return RefreshRecord(
        NOW,
        None,
        None,
        NOW + retry_interval(1),
        0,
        "in_progress",
        "STOCK_PROFILE_REFRESH_IN_PROGRESS",
        None,
        None,
    )


def success(outcome="published"):
    finished = NOW + timedelta(seconds=2)
    return RefreshRecord(
        NOW,
        finished,
        finished,
        finished + SUCCESS_INTERVAL,
        0,
        outcome,
        "STOCK_PROFILE_REFRESH_" + outcome.upper(),
        "a" * 64,
        "b" * 64,
    )


@pytest.mark.parametrize(
    "record",
    [
        pending(),
        success(),
        success("unchanged"),
        replace(
            pending(),
            finished=NOW + timedelta(seconds=1),
            outcome="failed",
            reason="STOCK_PROFILE_REFRESH_SOURCE_REJECTED",
            failures=1,
        ),
    ],
)
def test_three_keys_roundtrip_microseconds_and_fit_existing_columns(record):
    encoded = encode_record(record)
    assert KEYS == (
        "stock_profile_refresh.v3.schedule",
        "stock_profile_refresh.v3.result",
        "stock_profile_refresh.v3.receipt",
    )
    assert tuple(encoded) == KEYS and len(KEYS) == 3
    assert all(type(value) is str and len(value) <= 128 for value in encoded.values())
    assert decode_record(encoded) == record
    assert decode_record({}) is None


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("record", [None, pending(), success(), success("unchanged")])
def test_closed_public_dto_preserves_both_references_and_independent_timelines(record, enabled):
    value = project_record(record, checked_at=NOW + timedelta(seconds=3), enabled=enabled)
    assert RefreshStatus.model_validate(value).model_dump() == value
    assert len(value) == 16 and value["contract"] == "stock-profile-refresh/v2"
    assert value["source_contract"] == "stock-profile/v3"
    assert value["instrument_id"] == "XSHG:600519"
    assert value["collection_enabled"] is enabled
    assert value["expires_at"] <= value["checked_at"] + timedelta(seconds=60)
    if not enabled:
        assert value["state"] == "disabled"
    if record is not None:
        assert value["snapshot_id"] == record.snapshot_id
        assert value["receipt_id"] == record.receipt_id


@pytest.mark.parametrize("source", [None, "stock-profile/v1", "stock-profile/v2"])
def test_current_source_generation_is_required_on_empty_status(source):
    value = project_record(None, checked_at=NOW, enabled=True)
    if source is None:
        value.pop("source_contract")
    else:
        value["source_contract"] = source
    with pytest.raises(ValueError):
        RefreshStatus.model_validate(value)


@pytest.mark.parametrize(
    "seconds,state",
    [
        (0, "in_progress"),
        (89, "in_progress"),
        (90, "unconfirmed"),
        (899, "unconfirmed"),
        (900, "overdue"),
        (1000, "overdue"),
    ],
)
def test_interrupted_attempt_is_pending_then_unconfirmed_then_overdue(seconds, state):
    value = project_record(pending(), checked_at=NOW + timedelta(seconds=seconds), enabled=True)
    assert PENDING_SECONDS == 90 and value["state"] == state
    assert value["last_success_at"] is value["snapshot_id"] is value["receipt_id"] is None
    RefreshStatus.model_validate(value)


@pytest.mark.parametrize("seconds", [0, 30, 89, 90, 899, 900])
def test_expiry_never_crosses_pending_or_due_boundary(seconds):
    checked = NOW + timedelta(seconds=seconds)
    value = project_record(pending(), checked_at=checked, enabled=True)
    assert checked < value["expires_at"] <= checked + timedelta(seconds=60)
    if seconds < 90:
        assert value["expires_at"] <= NOW + timedelta(seconds=90)
    elif seconds < 900:
        assert value["expires_at"] <= NOW + timedelta(minutes=15)


@pytest.mark.parametrize("count,minutes", [(1, 15), (2, 30), (3, 60), (4, 120), (5, 240), (6, 360)])
def test_bounded_retry_schedule_and_success_interval(count, minutes):
    assert MAX_FAILURES == 6 and SUCCESS_INTERVAL == timedelta(hours=12)
    assert retry_interval(count) == timedelta(minutes=minutes)


@pytest.mark.parametrize("count", [True, False, 0, -1, 7, 1.0, "1", None])
def test_retry_does_not_coerce_counts_or_expand_cap(count):
    with pytest.raises(RefreshInvalid):
        retry_interval(count)


@pytest.mark.parametrize(
    "change",
    [
        {"attempt": None},
        {"next_attempt": None},
        {"attempt": NOW.replace(tzinfo=None)},
        {"failures": True},
        {"failures": -1},
        {"failures": 7},
        {"outcome": "PRIVATE"},
        {"reason": "PRIVATE"},
        {"snapshot_id": "a" * 64},
        {"receipt_id": "b" * 64},
        {"success": NOW},
        {"finished": NOW - timedelta(seconds=1)},
        {"next_attempt": NOW},
        {"next_attempt": NOW + timedelta(days=1)},
        {"finished": NOW},
        {"reason": "STOCK_PROFILE_REFRESH_FAILED"},
    ],
)
def test_pending_invalid_storage_is_never_repaired_or_completed_by_defaults(change):
    with pytest.raises(RefreshInvalid):
        encode_record(replace(pending(), **change))


@pytest.mark.parametrize(
    "change",
    [
        {"success": None},
        {"snapshot_id": None},
        {"receipt_id": None},
        {"snapshot_id": "private://snapshot"},
        {"receipt_id": "private://receipt"},
        {"receipt_id": True},
        {"failures": 1},
        {"finished": None},
        {"next_attempt": NOW + timedelta(hours=12)},
        {"reason": "STOCK_PROFILE_REFRESH_UNCHANGED"},
    ],
)
def test_success_requires_both_hashes_completion_and_exact_due_interval(change):
    with pytest.raises(RefreshInvalid):
        encode_record(replace(success(), **change))


@pytest.mark.parametrize("missing", range(3))
def test_partial_three_key_metadata_is_not_an_empty_or_usable_record(missing):
    encoded = encode_record(success())
    encoded.pop(KEYS[missing])
    with pytest.raises(RefreshInvalid):
        decode_record(encoded)


@pytest.mark.parametrize("index", range(3))
@pytest.mark.parametrize("bad", ["[]", "{}", "null", "[true]", "PRIVATE", "x" * 129, 0])
def test_bad_metadata_parts_fail_closed_without_diagnostic_echo(index, bad):
    value = encode_record(success())
    value[KEYS[index]] = bad
    with pytest.raises(RefreshInvalid) as caught:
        decode_record(value)
    assert str(caught.value) == "STOCK_PROFILE_REFRESH_STATE_INVALID"


@pytest.mark.parametrize("index", range(3))
def test_noncanonical_or_wrong_version_json_is_rejected(index):
    encoded = encode_record(success())
    part = json.loads(encoded[KEYS[index]])
    encoded[KEYS[index]] = json.dumps(part, separators=(", ", ": "))
    with pytest.raises(RefreshInvalid):
        decode_record(encoded)
    part[0] = 2
    encoded[KEYS[index]] = json.dumps(part, separators=(",", ":"))
    with pytest.raises(RefreshInvalid):
        decode_record(encoded)


@pytest.mark.parametrize(
    "key,value",
    [
        ("extra", "x"),
        ("collection_enabled", 1),
        ("state", "scheduled"),
        ("consecutive_failures", True),
        ("consecutive_failures", 1),
        ("last_finished_at", NOW),
        ("snapshot_id", "a" * 64),
        ("receipt_id", "b" * 64),
        ("last_success_at", NOW),
        ("outcome", "unchanged"),
        ("reason_code", "STOCK_PROFILE_REFRESH_PUBLISHED"),
        ("next_attempt_at", NOW),
        ("expires_at", NOW + timedelta(seconds=61)),
    ],
)
def test_unobserved_public_dto_cannot_borrow_success_ids_or_clock(key, value):
    payload = project_record(None, checked_at=NOW, enabled=True)
    payload[key] = value
    with pytest.raises(ValueError):
        RefreshStatus.model_validate(payload)


def test_failure_retains_dated_prior_success_and_receipt_but_is_not_new_success():
    prior = success()
    attempt = prior.next_attempt
    failed = RefreshRecord(
        attempt,
        attempt + timedelta(seconds=1),
        prior.success,
        attempt + retry_interval(1),
        1,
        "failed",
        "STOCK_PROFILE_REFRESH_SOURCE_REJECTED",
        prior.snapshot_id,
        prior.receipt_id,
    )
    value = project_record(failed, checked_at=attempt + timedelta(seconds=2), enabled=True)
    assert value["state"] == "retry_wait" and value["last_success_at"] == prior.success
    assert value["snapshot_id"] == prior.snapshot_id and value["receipt_id"] == prior.receipt_id
    RefreshStatus.model_validate(value)


@pytest.mark.parametrize("clock", [NOW - timedelta(microseconds=1), NOW.replace(tzinfo=None), 0])
def test_invalid_or_future_attempt_clock_rejects_even_when_collection_disabled(clock):
    with pytest.raises(RefreshInvalid):
        project_record(pending(), checked_at=clock, enabled=False)
