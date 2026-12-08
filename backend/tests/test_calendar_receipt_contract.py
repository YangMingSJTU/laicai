"""Synthetic bytes only; these tests do not establish an actual source capture."""

import base64
import copy
import hashlib
import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from laicai.market import calendar_receipt_contract as contract
from laicai.research.pipeline import digest


def metadata(year=2026):
    start, end = date(year, 1, 1), date(year, 12, 31)
    return {
        "basic": [
            {
                "code": "sh.510300",
                "code_name": "纯合同数据",
                "ipoDate": "2012-05-28",
                "outDate": "",
                "type": "5",
                "status": "1",
            }
        ],
        "calendar": [
            {"calendar_date": (start + timedelta(days=i)).isoformat(), "is_trading_day": "0"}
            for i in range((end - start).days + 1)
        ],
    }


def capture(*, raw=None, year=2026):
    if raw is None:
        raw = json.dumps(metadata(year), ensure_ascii=False, indent=1).encode("utf-8")
    return contract.MetadataCapture(
        date(year, 1, 1),
        date(year, 12, 31),
        datetime(year, 10, 10, 8, 0, 0, 123456, tzinfo=UTC),
        datetime(year, 10, 10, 8, 0, 1, 456789, tzinfo=UTC),
        raw,
    )


def test_original_stdout_clocks_hash_and_fresh_metadata_roundtrip():
    value = capture()
    assert contract.admit_capture(value) is value
    payload = contract.capture_payload(value)
    assert payload["evidence_level"] == "sdk_decoded_stdout_json"
    assert payload["stdout_bytes"] == len(value.stdout)
    assert base64.b64decode(payload["stdout_base64"], validate=True) == value.stdout
    assert payload["stdout_sha256"] == hashlib.sha256(value.stdout).hexdigest()
    assert payload["metadata_sha256"] == digest(metadata())
    assert contract.capture_from_payload(payload) == value
    assert (
        contract.capture_id(value) == hashlib.sha256(contract.canonical_bytes(payload)).hexdigest()
    )
    assert payload["request_started_at"] == "2026-10-10T08:00:00.123456+00:00"
    assert payload["received_at"] == "2026-10-10T08:00:01.456789+00:00"
    assert (
        not {"wire_received_at", "source_published_at", "registered_at", "approved"}
        & payload.keys()
    )
    first = contract.capture_metadata(value)
    first["calendar"][0]["is_trading_day"] = "invented"
    assert contract.capture_metadata(value) == metadata()


def test_same_parsed_rows_do_not_substitute_for_original_stdout_or_clocks():
    one = capture()
    compact = replace(one, stdout=json.dumps(metadata(), separators=(",", ":")).encode())
    assert contract.capture_metadata(one) == contract.capture_metadata(compact)
    assert contract.capture_id(one) != contract.capture_id(compact)
    later = replace(one, received_at=one.received_at + timedelta(seconds=1))
    assert contract.capture_id(one) != contract.capture_id(later)
    assert contract.capture_from_payload(contract.capture_payload(one)) == one


@pytest.mark.parametrize("year", [2024, 2026])
def test_complete_civil_calendar_including_leap_year(year):
    value = capture(year=year)
    assert len(contract.capture_metadata(value)["calendar"]) == (366 if year == 2024 else 365)


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_start", datetime(2026, 1, 1, tzinfo=UTC)),
        ("request_end", date(2027, 12, 31)),
        ("request_start", date(2026, 1, 2)),
        ("request_started_at", datetime(2026, 1, 1)),
        ("received_at", datetime(2026, 1, 1, tzinfo=UTC)),
        (
            "received_at",
            datetime(2026, 10, 10, 10, tzinfo=UTC).astimezone(timezone(timedelta(hours=8))),
        ),
        ("stdout", "not-bytes"),
        ("stdout", b""),
    ],
)
def test_capture_identity_request_clock_and_byte_types_reject(field, value):
    with pytest.raises(contract.CaptureRejected):
        contract.admit_capture(replace(capture(), **{field: value}))


@pytest.mark.parametrize(
    "change",
    [
        "root_duplicate",
        "nested_duplicate",
        "nan",
        "float",
        "truncated",
        "extra_root",
        "extra_row",
        "missing_day",
        "duplicate_day",
        "wrong_flag",
        "numeric_value",
        "oversized_value",
        "empty_basic",
        "extra_basic",
        "surrogate",
    ],
)
def test_strict_original_json_and_metadata_membership(change):
    value = metadata()
    raw = None
    if change == "root_duplicate":
        raw = b'{"basic":[],"basic":[],"calendar":[]}'
    elif change == "nested_duplicate":
        raw = b'{"basic":[{"code":"a","code":"b"}],"calendar":[]}'
    elif change == "nan":
        raw = b'{"basic":NaN,"calendar":[]}'
    elif change == "float":
        raw = b'{"basic":1.5,"calendar":[]}'
    elif change == "truncated":
        raw = b'{"basic":'
    elif change == "extra_root":
        value["invented"] = True
    elif change == "extra_row":
        value["calendar"][0]["published_at"] = "invented"
    elif change == "missing_day":
        value["calendar"].pop()
    elif change == "duplicate_day":
        value["calendar"][1] = dict(value["calendar"][0])
    elif change == "wrong_flag":
        value["calendar"][0]["is_trading_day"] = "yes"
    elif change == "numeric_value":
        value["calendar"][0]["is_trading_day"] = 0
    elif change == "oversized_value":
        value["basic"][0]["code_name"] = "a" * 129
    elif change == "empty_basic":
        value["basic"] = []
    elif change == "extra_basic":
        value["basic"] *= 2
    else:
        value["basic"][0]["code_name"] = "\ud800"
    if raw is None:
        raw = json.dumps(value).encode("ascii")
    with pytest.raises(contract.CaptureRejected):
        contract.admit_capture(capture(raw=raw))


@pytest.mark.parametrize(
    "field,value",
    [
        ("contract", "unreviewed"),
        ("evidence_level", "upstream_wire_response"),
        ("operation", "bars"),
        ("request_start", "2026-1-1"),
        ("received_at", "2026-10-10T08:00:01.456789Z"),
        ("stdout_bytes", True),
        ("stdout_bytes", 0),
        ("stdout_sha256", "a" * 64),
        ("metadata_sha256", "a" * 64),
        ("stdout_base64", "PRIVATE"),
    ],
)
def test_persisted_payload_recomputes_every_claim_and_rejects_extra_fields(field, value):
    payload = contract.capture_payload(capture())
    payload[field] = value
    with pytest.raises(contract.CaptureRejected):
        contract.capture_from_payload(payload)


def test_no_shallow_frozen_admission_or_unknown_fields():
    value = capture()
    object.__setattr__(value, "stdout", b"invalid")
    with pytest.raises(contract.CaptureRejected):
        contract.admit_capture(value)
    payload = contract.capture_payload(capture())
    payload["source_published_at"] = None
    with pytest.raises(contract.CaptureRejected):
        contract.capture_from_payload(payload)


def test_both_byte_limits_are_closed_without_changing_control_protocol(monkeypatch):
    value = capture()
    monkeypatch.setattr(contract, "MAX_STDOUT_BYTES", len(value.stdout))
    assert contract.admit_capture(value) is value
    with pytest.raises(contract.CaptureRejected):
        contract.admit_capture(replace(value, stdout=value.stdout + b" "))
    payload = contract.capture_payload(value)
    monkeypatch.setattr(contract, "MAX_PAYLOAD_BYTES", len(contract.canonical_bytes(payload)) - 1)
    with pytest.raises(contract.CaptureRejected):
        contract.capture_payload(value)
    with pytest.raises(contract.CaptureRejected):
        contract.capture_from_payload(payload)


def test_canonical_json_supports_calendar_arrays_without_implicit_types():
    assert contract.canonical_bytes([{"a": True, "b": None}, 2]) == b'[{"a":true,"b":null},2]'
    for value in (float("nan"), 1.5, datetime(2026, 1, 1, tzinfo=UTC), (1, 2), {1: "x"}):
        with pytest.raises(contract.CaptureRejected):
            contract.canonical_bytes(value)
    value = metadata()
    before = copy.deepcopy(value)
    contract.canonical_bytes(value)
    assert value == before
