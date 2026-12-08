"""Pure daily telemetry: UTC schedule, three canonical keys and a closed DTO."""

import json
import socket
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta, timezone
from typing import get_args

import pytest

from laicai.market import stock_daily_refresh_contract as contract
from laicai.market.stock_daily_refresh_contract import (
    DAILY_CHECK_TIME,
    EPOCH,
    KEYS,
    MAX_FAILURES,
    OUTCOMES,
    PENDING_SECONDS,
    REASONS,
    RefreshInvalid,
    RefreshRecord,
    RefreshStatus,
    decode_record,
    encode_record,
    next_check_at,
    project_record,
    retry_interval,
    utc_time,
    validate_record,
)

NOW = datetime(2026, 10, 21, 1, 2, 3, 456789, tzinfo=UTC)
PRIVATE = "PRIVATE_DAILY_REFRESH_DETAIL_MUST_NOT_BE_RENDERED"
FIELDS = {
    "contract",
    "instrument_id",
    "checked_at",
    "expires_at",
    "collection_enabled",
    "state",
    "last_attempt_at",
    "last_finished_at",
    "last_success_at",
    "next_attempt_at",
    "consecutive_failures",
    "outcome",
    "reason_code",
    "snapshot_id",
    "receipt_id",
}


@pytest.fixture(autouse=True)
def offline_and_no_private_output(monkeypatch, capsys, caplog):
    def forbidden(*_args, **_kwargs):
        pytest.fail("STOCK_DAILY_CONTRACT_TEST_RESOURCE_ATTEMPT", pytrace=False)

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    yield
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err + caplog.text


def pending(*, at=NOW, failures=0, prior=None):
    return RefreshRecord(
        at,
        None,
        prior.success if prior else None,
        at + retry_interval(min(failures + 1, MAX_FAILURES)),
        failures,
        "in_progress",
        "STOCK_DAILY_REFRESH_IN_PROGRESS",
        prior.snapshot_id if prior else None,
        prior.receipt_id if prior else None,
    )


def success(outcome="published", *, finished=NOW + timedelta(seconds=2)):
    return RefreshRecord(
        finished - timedelta(seconds=2),
        finished,
        finished,
        next_check_at(finished),
        0,
        outcome,
        "STOCK_DAILY_REFRESH_" + outcome.upper(),
        "a" * 64,
        "b" * 64,
    )


def failed(reason="STOCK_DAILY_REFRESH_SOURCE_REJECTED", *, failures=1, at=NOW, prior=None):
    return RefreshRecord(
        at,
        at + timedelta(seconds=1),
        prior.success if prior else None,
        at + retry_interval(failures),
        failures,
        "failed",
        reason,
        prior.snapshot_id if prior else None,
        prior.receipt_id if prior else None,
    )


def dump(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


def micros(value):
    delta = value - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def test_daily_domains_are_closed_and_do_not_import_a_profile_success_interval():
    assert DAILY_CHECK_TIME == time(9, 35, tzinfo=UTC)
    assert not hasattr(contract, "SUCCESS_INTERVAL")
    assert OUTCOMES == ("in_progress", "published", "unchanged", "failed")
    assert REASONS == (
        "STOCK_DAILY_REFRESH_IN_PROGRESS",
        "STOCK_DAILY_REFRESH_PUBLISHED",
        "STOCK_DAILY_REFRESH_UNCHANGED",
        "STOCK_DAILY_REFRESH_SOURCE_REJECTED",
        "STOCK_DAILY_REFRESH_ACCESS_WITHDRAWN",
        "STOCK_DAILY_REFRESH_FAILED",
    )
    assert set(get_args(RefreshStatus.model_fields["state"].annotation)) == {
        "disabled",
        "not_recorded",
        "in_progress",
        "unconfirmed",
        "scheduled",
        "retry_wait",
        "overdue",
    }


@pytest.mark.parametrize(
    "finished,expected",
    [
        ("2026-10-23T09:34:59.999999+00:00", "2026-10-23T09:35:00+00:00"),
        ("2026-10-23T09:35:00+00:00", "2026-10-24T09:35:00+00:00"),
        ("2026-10-23T09:35:00.000001+00:00", "2026-10-24T09:35:00+00:00"),
        ("2026-10-24T09:34:59.999999+00:00", "2026-10-24T09:35:00+00:00"),
        ("2026-10-24T09:35:00+00:00", "2026-10-25T09:35:00+00:00"),
        ("2026-10-25T09:35:00+00:00", "2026-10-26T09:35:00+00:00"),
        ("2026-12-31T23:59:59.999999+00:00", "2027-01-01T09:35:00+00:00"),
        ("2028-02-28T09:35:00+00:00", "2028-02-29T09:35:00+00:00"),
        ("2027-02-28T09:35:00+00:00", "2027-03-01T09:35:00+00:00"),
        ("1970-01-01T00:00:00+00:00", "1970-01-01T09:35:00+00:00"),
    ],
)
def test_next_check_is_strictly_next_utc_0935_even_on_weekends(finished, expected):
    at, wanted = datetime.fromisoformat(finished), datetime.fromisoformat(expected)
    assert next_check_at(at) == wanted and next_check_at(at) > at


@pytest.mark.parametrize("delta", [-1, 0, 1])
@pytest.mark.parametrize("outcome", ["published", "unchanged"])
def test_success_storage_binds_the_exact_next_daily_boundary(delta, outcome):
    boundary = datetime(2026, 10, 23, 9, 35, tzinfo=UTC)
    record = success(outcome, finished=boundary + timedelta(microseconds=delta))
    expected = boundary if delta < 0 else boundary + timedelta(days=1)
    assert record.next_attempt == expected
    assert decode_record(encode_record(record)) == record
    with pytest.raises(RefreshInvalid):
        encode_record(replace(record, next_attempt=record.finished + timedelta(hours=12)))


@pytest.mark.parametrize(
    "clock",
    [
        None,
        True,
        0,
        "2026-10-21T09:35:00Z",
        NOW.replace(tzinfo=None),
        NOW.astimezone(timezone(timedelta(hours=8))),
        EPOCH - timedelta(microseconds=1),
        datetime.max.replace(tzinfo=UTC),
    ],
)
def test_next_daily_boundary_rejects_invalid_non_utc_and_overflow_clocks(clock):
    with pytest.raises(RefreshInvalid) as caught:
        next_check_at(clock)
    assert str(caught.value) == "STOCK_DAILY_REFRESH_CLOCK_INVALID"
    assert PRIVATE not in str(caught.value)


@pytest.mark.parametrize(
    "record",
    [pending(), success(), success("unchanged"), *(failed(reason) for reason in REASONS[3:])],
)
def test_three_canonical_keys_roundtrip_all_outcomes_and_reasons(record):
    encoded = encode_record(record)
    assert KEYS == (
        "stock_daily_refresh.v1.schedule",
        "stock_daily_refresh.v1.result",
        "stock_daily_refresh.v1.receipt",
    )
    assert tuple(encoded) == KEYS and len(KEYS) == 3
    assert all(type(value) is str and 0 < len(value) <= 128 for value in encoded.values())
    assert [len(json.loads(encoded[key])) for key in KEYS] == [5, 5, 2]
    assert all(json.loads(encoded[key])[0] == 1 for key in KEYS)
    assert decode_record(encoded) == record and decode_record({}) is None
    assert validate_record(record) is record


def test_canonical_metadata_preserves_exact_integer_microseconds_and_both_hashes():
    record = success()
    encoded = encode_record(record)
    assert json.loads(encoded[KEYS[0]]) == [
        1,
        micros(record.attempt),
        micros(record.finished),
        micros(record.next_attempt),
        0,
    ]
    assert json.loads(encoded[KEYS[1]]) == [1, micros(record.success), 1, 1, "a" * 64]
    assert json.loads(encoded[KEYS[2]]) == [1, "b" * 64]
    assert decode_record(encoded).attempt.microsecond == NOW.microsecond


@pytest.mark.parametrize(
    "finished",
    [
        datetime(1970, 1, 1, 0, 0, 2, tzinfo=UTC),
        datetime(9999, 12, 31, 9, 34, 59, 999999, tzinfo=UTC),
    ],
)
def test_boundary_year_metadata_stays_within_existing_columns(finished):
    record = success(finished=finished)
    encoded = encode_record(record)
    assert max(map(len, encoded.values())) <= 128
    assert decode_record(encoded) == record


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize(
    "record",
    [None, pending(), success(), success("unchanged"), *(failed(reason) for reason in REASONS[3:])],
)
def test_exact_fifteen_field_dto_retains_independent_times_and_two_references(record, enabled):
    value = project_record(record, checked_at=NOW + timedelta(seconds=3), enabled=enabled)
    assert set(value) == FIELDS and len(value) == 15
    assert RefreshStatus.model_validate(value).model_dump() == value
    assert value["contract"] == "stock-daily-refresh/v1"
    assert value["instrument_id"] == "XSHG:600519" and value["collection_enabled"] is enabled
    assert value["checked_at"] < value["expires_at"] <= value["checked_at"] + timedelta(seconds=60)
    if not enabled:
        assert value["state"] == "disabled"
    if record is not None:
        assert value["last_attempt_at"] == record.attempt
        assert value["last_finished_at"] == record.finished
        assert value["last_success_at"] == record.success
        assert value["next_attempt_at"] == record.next_attempt
        assert (
            value["snapshot_id"] == record.snapshot_id and value["receipt_id"] == record.receipt_id
        )


@pytest.mark.parametrize(
    "record,checked,enabled,state",
    [
        (None, NOW, False, "disabled"),
        (None, NOW, True, "not_recorded"),
        (pending(), NOW, True, "in_progress"),
        (pending(), NOW + timedelta(seconds=90), True, "unconfirmed"),
        (success(), NOW + timedelta(seconds=3), True, "scheduled"),
        (failed(), NOW + timedelta(seconds=3), True, "retry_wait"),
        (pending(), NOW + timedelta(minutes=15), True, "overdue"),
    ],
)
def test_all_seven_states_are_derived_not_supplied_by_a_caller(record, checked, enabled, state):
    value = project_record(record, checked_at=checked, enabled=enabled)
    assert value["state"] == state
    RefreshStatus.model_validate(value)


@pytest.mark.parametrize(
    "microseconds,state",
    [
        (0, "in_progress"),
        (89_999_999, "in_progress"),
        (90_000_000, "unconfirmed"),
        (90_000_001, "unconfirmed"),
        (899_999_999, "unconfirmed"),
        (900_000_000, "overdue"),
        (900_000_001, "overdue"),
    ],
)
def test_pending_and_due_states_keep_exact_microsecond_boundaries(microseconds, state):
    checked = NOW + timedelta(microseconds=microseconds)
    value = project_record(pending(), checked_at=checked, enabled=True)
    assert PENDING_SECONDS == 90 and value["state"] == state
    assert value["last_success_at"] is value["snapshot_id"] is value["receipt_id"] is None
    assert checked < value["expires_at"] <= checked + timedelta(seconds=60)
    if microseconds < 90_000_000:
        assert value["expires_at"] <= NOW + timedelta(seconds=90)
    elif microseconds < 900_000_000:
        assert value["expires_at"] <= NOW + timedelta(minutes=15)


@pytest.mark.parametrize("delta,state", [(-1, "scheduled"), (0, "overdue"), (1, "overdue")])
def test_success_due_boundary_expires_at_the_daily_check_not_twelve_hours(delta, state):
    record = success()
    checked = record.next_attempt + timedelta(microseconds=delta)
    value = project_record(record, checked_at=checked, enabled=True)
    assert value["state"] == state
    assert value["expires_at"] == (
        record.next_attempt if delta < 0 else checked + timedelta(seconds=60)
    )


@pytest.mark.parametrize("count,minutes", [(1, 15), (2, 30), (3, 60), (4, 120), (5, 240), (6, 360)])
def test_retry_is_bounded_separately_from_the_success_daily_schedule(count, minutes):
    assert MAX_FAILURES == 6 and retry_interval(count) == timedelta(minutes=minutes)
    assert decode_record(encode_record(failed(failures=count))) == failed(failures=count)
    running = pending(failures=count)
    assert running.next_attempt == NOW + timedelta(minutes=min(minutes * 2, 360))
    assert decode_record(encode_record(running)) == running


@pytest.mark.parametrize("count", [True, False, 0, -1, 7, 2**64, 10**30, 1.0, "1", None])
def test_retry_never_coerces_or_exponentiates_an_unbounded_count(count):
    with pytest.raises(RefreshInvalid):
        retry_interval(count)


@pytest.mark.parametrize(
    "change",
    [
        {"attempt": None},
        {"next_attempt": None},
        {"attempt": NOW.replace(tzinfo=None)},
        {"attempt": EPOCH - timedelta(microseconds=1)},
        {"failures": True},
        {"failures": -1},
        {"failures": 7},
        {"outcome": PRIVATE},
        {"reason": PRIVATE},
        {"snapshot_id": "a" * 64},
        {"receipt_id": "b" * 64},
        {"success": NOW},
        {"finished": NOW - timedelta(microseconds=1)},
        {"next_attempt": NOW},
        {"next_attempt": NOW + timedelta(days=1)},
        {"finished": NOW},
        {"reason": "STOCK_DAILY_REFRESH_FAILED"},
    ],
)
def test_invalid_pending_storage_is_never_repaired_by_defaults(change):
    with pytest.raises(RefreshInvalid) as caught:
        encode_record(replace(pending(), **change))
    assert str(caught.value) == "STOCK_DAILY_REFRESH_STATE_INVALID"


@pytest.mark.parametrize(
    "change",
    [
        {"success": None},
        {"success": NOW},
        {"snapshot_id": None},
        {"receipt_id": None},
        {"snapshot_id": "private://" + PRIVATE},
        {"receipt_id": "private://" + PRIVATE},
        {"snapshot_id": "A" * 64},
        {"receipt_id": "b" * 63},
        {"receipt_id": "b" * 65},
        {"receipt_id": True},
        {"snapshot_id": 1},
        {"failures": 1},
        {"finished": None},
        {"next_attempt": NOW + timedelta(hours=12)},
        {"next_attempt": success().next_attempt + timedelta(microseconds=1)},
        {"reason": "STOCK_DAILY_REFRESH_UNCHANGED"},
    ],
)
def test_success_requires_both_lowercase_hashes_and_exact_completion_schedule(change):
    with pytest.raises(RefreshInvalid) as caught:
        encode_record(replace(success(), **change))
    assert str(caught.value) == "STOCK_DAILY_REFRESH_STATE_INVALID"


@pytest.mark.parametrize(
    "change",
    [
        {"failures": 0},
        {"failures": True},
        {"failures": 7},
        {"finished": None},
        {"finished": NOW - timedelta(microseconds=1)},
        {"reason": "STOCK_DAILY_REFRESH_IN_PROGRESS"},
        {"reason": "STOCK_DAILY_REFRESH_PUBLISHED"},
        {"reason": "STOCK_DAILY_REFRESH_UNCHANGED"},
        {"next_attempt": NOW + timedelta(minutes=15, seconds=1)},
        {
            "success": NOW + timedelta(microseconds=1),
            "snapshot_id": "a" * 64,
            "receipt_id": "b" * 64,
        },
    ],
)
def test_failed_record_requires_finished_retry_from_attempt_and_no_future_prior_success(change):
    with pytest.raises(RefreshInvalid) as caught:
        encode_record(replace(failed(), **change))
    assert str(caught.value) == "STOCK_DAILY_REFRESH_STATE_INVALID"


@pytest.mark.parametrize("field", ["attempt", "finished", "success", "next_attempt"])
@pytest.mark.parametrize("kind", ["naive", "non_utc", "before_epoch", "bool", "text", "none"])
def test_every_stored_time_is_a_valid_utc_datetime_not_a_coerced_value(field, kind):
    record = success()
    original = getattr(record, field)
    bad = {
        "naive": original.replace(tzinfo=None),
        "non_utc": original.astimezone(timezone(timedelta(hours=8))),
        "before_epoch": EPOCH - timedelta(microseconds=1),
        "bool": True,
        "text": original.isoformat(),
        "none": None,
    }[kind]
    with pytest.raises(RefreshInvalid) as caught:
        encode_record(replace(record, **{field: bad}))
    assert str(caught.value) == "STOCK_DAILY_REFRESH_STATE_INVALID"


@pytest.mark.parametrize("record", [None, {}, pending().__dict__, True])
def test_storage_does_not_coerce_a_foreign_record_type(record):
    with pytest.raises(RefreshInvalid):
        encode_record(record)


@pytest.mark.parametrize("missing", range(3))
def test_partial_metadata_is_not_an_empty_or_usable_record(missing):
    encoded = encode_record(success())
    encoded.pop(KEYS[missing])
    with pytest.raises(RefreshInvalid):
        decode_record(encoded)


@pytest.mark.parametrize("prefix", ["profile_refresh.v1", "stock_profile_refresh.v1"])
def test_old_profile_metadata_cannot_be_adopted_as_daily_state(prefix):
    encoded = encode_record(success())
    foreign = {
        key.replace("stock_daily_refresh.v1", prefix): value for key, value in encoded.items()
    }
    with pytest.raises(RefreshInvalid):
        decode_record(foreign)
    with pytest.raises(RefreshInvalid):
        decode_record(encoded | foreign)


@pytest.mark.parametrize("values", [None, [], True, {"other": "[]"}, {"PRIVATE": PRIVATE}])
def test_foreign_metadata_container_and_unknown_keys_fail_closed(values):
    with pytest.raises(RefreshInvalid):
        decode_record(values)


@pytest.mark.parametrize("index", range(3))
@pytest.mark.parametrize(
    "bad",
    ["[]", "{}", "null", "[true]", pytest.param(PRIVATE, id="private-text"), "x" * 129, 0, b"[]"],
)
def test_malformed_metadata_part_is_static_and_does_not_echo_private_text(index, bad):
    encoded = encode_record(success())
    encoded[KEYS[index]] = bad
    with pytest.raises(RefreshInvalid) as caught:
        decode_record(encoded)
    assert str(caught.value) == "STOCK_DAILY_REFRESH_STATE_INVALID"
    assert PRIVATE not in str(caught.value)


@pytest.mark.parametrize("index", range(3))
@pytest.mark.parametrize("version", [True, False, 0, 2, "1", 1.0])
def test_metadata_versions_are_exact_integer_one(index, version):
    encoded = encode_record(success())
    part = json.loads(encoded[KEYS[index]])
    part[0] = version
    encoded[KEYS[index]] = dump(part)
    with pytest.raises(RefreshInvalid):
        decode_record(encoded)


@pytest.mark.parametrize("index", range(3))
def test_noncanonical_whitespace_and_extra_array_elements_are_rejected(index):
    encoded = encode_record(success())
    part = json.loads(encoded[KEYS[index]])
    encoded[KEYS[index]] = json.dumps(part)
    with pytest.raises(RefreshInvalid):
        decode_record(encoded)
    encoded[KEYS[index]] = dump([*part, None])
    with pytest.raises(RefreshInvalid):
        decode_record(encoded)


@pytest.mark.parametrize(
    "part,index,bad",
    [
        (0, 1, True),
        (0, 1, -1),
        (0, 1, 1.0),
        (0, 1, 10**30),
        (0, 2, "finished"),
        (0, 3, None),
        (0, 4, True),
        (0, 4, 7),
        (1, 1, False),
        (1, 2, True),
        (1, 2, -1),
        (1, 2, len(OUTCOMES)),
        (1, 3, False),
        (1, 3, -1),
        (1, 3, len(REASONS)),
        (1, 4, "A" * 64),
        (2, 1, True),
        (2, 1, "b" * 63),
    ],
)
def test_decoded_fields_do_not_coerce_types_bounds_clocks_or_hashes(part, index, bad):
    encoded = encode_record(success())
    value = json.loads(encoded[KEYS[part]])
    value[index] = bad
    encoded[KEYS[part]] = dump(value)
    with pytest.raises(RefreshInvalid) as caught:
        decode_record(encoded)
    assert str(caught.value) == "STOCK_DAILY_REFRESH_STATE_INVALID"


@pytest.mark.parametrize(
    "key,value",
    [
        pytest.param("extra", PRIVATE, id="extra-private-text"),
        ("contract", "stock-profile-refresh/v1"),
        ("instrument_id", "XSHG:510300"),
        ("collection_enabled", 1),
        ("state", "scheduled"),
        ("consecutive_failures", True),
        ("consecutive_failures", 1),
        ("last_finished_at", NOW),
        ("snapshot_id", "a" * 64),
        ("receipt_id", "b" * 64),
        ("last_success_at", NOW),
        ("outcome", "unchanged"),
        ("reason_code", "STOCK_DAILY_REFRESH_PUBLISHED"),
        ("next_attempt_at", NOW),
        ("expires_at", NOW + timedelta(seconds=61)),
    ],
)
def test_unrecorded_dto_cannot_borrow_clocks_success_ids_or_accept_extra_fields(key, value):
    payload = project_record(None, checked_at=NOW, enabled=True)
    payload[key] = value
    with pytest.raises(ValueError) as caught:
        RefreshStatus.model_validate(payload)
    assert PRIVATE not in str(caught.value)


@pytest.mark.parametrize("missing", sorted(FIELDS))
def test_every_public_field_is_required_without_a_default(missing):
    payload = project_record(None, checked_at=NOW, enabled=True)
    payload.pop(missing)
    with pytest.raises(ValueError):
        RefreshStatus.model_validate(payload)


@pytest.mark.parametrize("reason", REASONS[3:])
def test_failure_and_new_attempt_preserve_dated_prior_success_without_retiming(reason):
    prior = success()
    attempt = prior.next_attempt
    record = failed(reason, at=attempt, prior=prior)
    for value, checked, expected in (
        (record, attempt + timedelta(seconds=2), "retry_wait"),
        (
            pending(at=record.next_attempt, failures=1, prior=prior),
            record.next_attempt,
            "in_progress",
        ),
    ):
        assert decode_record(encode_record(value)) == value
        payload = project_record(value, checked_at=checked, enabled=True)
        assert payload["state"] == expected
        assert payload["last_success_at"] == prior.finished
        assert (
            payload["snapshot_id"] == prior.snapshot_id
            and payload["receipt_id"] == prior.receipt_id
        )
        RefreshStatus.model_validate(payload)


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize(
    "record,checked",
    [
        (pending(), NOW - timedelta(microseconds=1)),
        (success(), NOW + timedelta(seconds=1)),
        (failed(), NOW + timedelta(microseconds=1)),
    ],
)
def test_future_attempt_or_completion_is_rejected_even_when_collection_is_disabled(
    record, checked, enabled
):
    with pytest.raises(RefreshInvalid):
        project_record(record, checked_at=checked, enabled=enabled)


@pytest.mark.parametrize("clock", [NOW.replace(tzinfo=None), EPOCH - timedelta(microseconds=1), 0])
@pytest.mark.parametrize("enabled", [True, False])
def test_projection_requires_a_valid_utc_read_clock_even_without_any_record(clock, enabled):
    with pytest.raises(RefreshInvalid):
        project_record(None, checked_at=clock, enabled=enabled)


@pytest.mark.parametrize("enabled", [0, 1, "true", None, []])
def test_projection_collection_gate_is_an_actual_boolean(enabled):
    with pytest.raises(RefreshInvalid):
        project_record(None, checked_at=NOW, enabled=enabled)


def test_explicit_utc_validator_preserves_integer_microsecond_clock():
    assert utc_time(NOW) is NOW
    assert utc_time(EPOCH) is EPOCH
