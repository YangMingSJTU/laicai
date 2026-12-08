import base64
from copy import deepcopy
from datetime import timedelta

import pytest
from exchange_schedule_test_support import NOW, synthetic_payload

from laicai.market import exchange_schedule_contract as contract


@pytest.fixture
def payload(monkeypatch):
    return synthetic_payload(monkeypatch)


def test_reviewed_sources_and_regular_dates_are_independent():
    assert [item.kind for item in contract.SOURCES] == [
        "rule_notice",
        "rules",
        "deferred",
        "holidays",
    ]
    assert [item.byte_length for item in contract.SOURCES] == [33615, 65302, 16476, 28062]
    assert all(item.url.startswith("https://www.sse.com.cn/") for item in contract.SOURCES)
    days = contract.scheduled_dates()
    assert len(days) == 242
    assert days[0].isoformat() == "2026-01-05"
    assert days[-1].isoformat() == "2026-12-31"
    assert not {"2026-10-01", "2026-10-07", "2026-10-10", "2026-09-25"} & {
        day.isoformat() for day in days
    }
    assert {"2026-07-06", "2026-10-08", "2026-10-09"} <= {day.isoformat() for day in days}


def test_full_source_bytes_and_original_clocks_are_bound(payload):
    assert contract.validate_payload(payload) == payload
    expected = contract.payload_id(payload)
    assert len(expected) == 64
    assert contract.payload_id(dict(reversed(list(payload.items())))) == expected
    changed = deepcopy(payload)
    changed["documents"][-1]["received_at"] = (NOW + timedelta(microseconds=1)).isoformat()
    assert contract.payload_id(changed) != expected
    public = contract.public_reference(payload, NOW, NOW)
    assert public["received_at"] == NOW.isoformat()
    assert public["recorded_at"] == NOW.isoformat()
    assert public["exception_coverage"] == "unverified"
    assert public["simulation_enabled"] is False
    assert public["effective_from"] == "2026-07-06"
    assert public["scheduled_days"] == 242
    assert public["segments"] == [
        {"kind": kind, "start": start, "end": end} for kind, start, end in contract.SEGMENTS
    ]
    assert all("body_base64" not in item for item in public["sources"])


@pytest.mark.parametrize("field", ["contract", "documents", "unknown"])
def test_top_closed(payload, field):
    payload[field] = None
    with pytest.raises(contract.ScheduleRejected):
        contract.validate_payload(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("kind", "other"),
        ("url", "https://evil.invalid/x"),
        ("sha256", "a" * 64),
        ("byte_length", True),
        ("byte_length", 0),
        ("body_base64", "?" * 16),
        ("received_at", "2026-02-30T01:00:00Z"),
        ("received_at", "2026-10-24T09:00:00+08:00"),
        ("received_at", "2026-10-24T01:00:00"),
        ("received_at", "2020-10-24T01:00:00Z"),
        ("received_at", "2026-10-24T01:00:60Z"),
    ],
)
def test_source_closed(payload, field, value):
    payload["documents"][0][field] = value
    with pytest.raises(contract.ScheduleRejected):
        contract.validate_payload(payload)


def test_different_bytes_even_with_original_metadata_reject(payload):
    body = base64.b64decode(payload["documents"][0]["body_base64"])
    payload["documents"][0]["body_base64"] = base64.b64encode(b"X" + body[1:]).decode()
    with pytest.raises(contract.ScheduleRejected):
        contract.validate_payload(payload)


@pytest.mark.parametrize("mutation", ["extra", "missing", "order", "duplicate", "backwards"])
def test_source_prefix_is_not_complete_bundle(payload, mutation):
    documents = payload["documents"]
    if mutation == "extra":
        documents.append(deepcopy(documents[-1]))
    elif mutation == "missing":
        documents.pop()
    elif mutation == "order":
        documents.reverse()
    elif mutation == "duplicate":
        documents[1] = deepcopy(documents[0])
    else:
        documents[1]["received_at"] = (NOW - timedelta(microseconds=1)).isoformat()
    with pytest.raises(contract.ScheduleRejected):
        contract.validate_payload(payload)


@pytest.mark.parametrize("record_delta,check_delta", [(-1, 0), (0, -1), (1, 0)])
def test_receipt_record_check_order(payload, record_delta, check_delta):
    with pytest.raises(contract.ScheduleRejected):
        contract.public_reference(
            payload,
            NOW + timedelta(microseconds=record_delta),
            NOW + timedelta(microseconds=check_delta),
        )


def test_reference_does_not_claim_freshness_or_roll_year(payload):
    public = contract.public_reference(payload, NOW, NOW + timedelta(days=800))
    assert public["calendar_year"] == 2026
    assert public["exception_coverage"] == "unverified"
    assert public["received_at"] == NOW.isoformat()


def test_payload_copies_do_not_share_mutable_source_fields(payload):
    copy = contract.validate_payload(payload)
    copy["documents"][0]["received_at"] = "bad"
    assert payload["documents"][0]["received_at"] == NOW.isoformat()
