"""Refresh truth is its own bounded timeline, not scan-return or report date."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from laicai.market.profile_refresh_contract import (
    KEYS,
    MAX_FAILURES,
    SUCCESS_INTERVAL,
    RefreshInvalid,
    RefreshRecord,
    RefreshStatus,
    decode_record,
    encode_record,
    project_record,
    retry_interval,
)

NOW = datetime(2026, 10, 19, 1, 2, 3, 456789, tzinfo=UTC)


def pending():
    return RefreshRecord(
        NOW,
        None,
        None,
        NOW + retry_interval(1),
        0,
        "in_progress",
        "PROFILE_REFRESH_IN_PROGRESS",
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
        "PROFILE_REFRESH_" + outcome.upper(),
        "a" * 64,
    )


@pytest.mark.parametrize(
    "record",
    [
        None,
        pending(),
        success(),
        success("unchanged"),
        replace(
            pending(),
            finished=NOW + timedelta(seconds=1),
            outcome="failed",
            reason="PROFILE_SOURCE_REJECTED",
            failures=1,
        ),
    ],
)
def test_storage_roundtrip_preserves_exact_microseconds_and_fits_existing_columns(record):
    encoded = {} if record is None else encode_record(record)
    assert decode_record(encoded) == record
    assert all(len(value) <= 128 for value in encoded.values())


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("record", [None, pending(), success(), success("unchanged")])
def test_public_dto_roundtrip_closed_state_and_configuration(record, enabled):
    payload = project_record(record, checked_at=NOW + timedelta(seconds=3), enabled=enabled)
    assert RefreshStatus.model_validate(payload).model_dump() == payload
    if not enabled:
        assert payload["state"] == "disabled"


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "in_progress"),
        (89, "in_progress"),
        (90, "unconfirmed"),
        (899, "unconfirmed"),
        (900, "overdue"),
        (1000, "overdue"),
    ],
)
def test_interrupted_attempt_is_unconfirmed_then_overdue_never_successful(seconds, expected):
    payload = project_record(pending(), checked_at=NOW + timedelta(seconds=seconds), enabled=True)
    assert payload["state"] == expected and payload["last_success_at"] is None
    RefreshStatus.model_validate(payload)


@pytest.mark.parametrize(
    ("count", "minutes"), [(1, 15), (2, 30), (3, 60), (4, 120), (5, 240), (6, 360)]
)
def test_retry_is_bounded(count, minutes):
    assert retry_interval(count) == timedelta(minutes=minutes)
    assert MAX_FAILURES == 6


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
        {"success": NOW},
        {"finished": NOW - timedelta(seconds=1)},
        {"next_attempt": NOW},
        {"next_attempt": NOW + timedelta(days=1)},
        {"finished": NOW},
        {"reason": "PROFILE_REFRESH_FAILED"},
    ],
)
def test_malformed_storage_is_rejected_without_repair_or_default(change):
    with pytest.raises(RefreshInvalid):
        encode_record(replace(pending(), **change))


@pytest.mark.parametrize(
    "values",
    [
        {KEYS[0]: "[]"},
        {KEYS[1]: "[]"},
        {"other": "x"},
        {KEYS[0]: "[]", KEYS[1]: "[]"},
        {KEYS[0]: "[1,1,2,3,4]", KEYS[1]: "[true,null,0,0,null]"},
    ],
)
def test_partial_or_noncanonical_metadata_is_invalid(values):
    with pytest.raises(RefreshInvalid):
        decode_record(values)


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
        ("last_success_at", NOW),
        ("outcome", "unchanged"),
        ("reason_code", "PROFILE_REFRESH_PUBLISHED"),
        ("next_attempt_at", NOW),
        ("expires_at", NOW + timedelta(seconds=61)),
    ],
)
def test_unobserved_dto_cannot_borrow_success_or_clocks(key, value):
    value_dict = project_record(None, checked_at=NOW, enabled=True)
    value_dict[key] = value
    with pytest.raises(ValueError):
        RefreshStatus.model_validate(value_dict)


def test_failure_preserves_dated_last_success_but_is_not_current_success():
    previous = success()
    attempt = previous.next_attempt
    record = RefreshRecord(
        attempt,
        attempt + timedelta(seconds=1),
        previous.success,
        attempt + retry_interval(1),
        1,
        "failed",
        "PROFILE_SOURCE_REJECTED",
        previous.snapshot_id,
    )
    payload = project_record(record, checked_at=attempt + timedelta(seconds=2), enabled=True)
    assert payload["state"] == "retry_wait" and payload["last_success_at"] == previous.success
    RefreshStatus.model_validate(payload)


def test_future_attempt_or_non_utc_clock_is_rejected():
    for clock in (NOW - timedelta(microseconds=1), NOW.replace(tzinfo=None)):
        with pytest.raises(RefreshInvalid):
            project_record(pending(), checked_at=clock, enabled=True)
