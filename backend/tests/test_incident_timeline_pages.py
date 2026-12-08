"""Pure timeline DTO and canonical cursor boundaries; no persistence."""

from copy import deepcopy
from datetime import timedelta, timezone

import pytest
from pydantic import ValidationError
from test_incident_pages import DATABASE, NOW, row

from laicai.platform import incident_timeline_pages as pages
from laicai.platform.incident_schemas import IncidentRow
from laicai.platform.incident_timeline_schemas import TimelineEntry, TimelinePage


def entries(total=25):
    base = row()
    output = []
    for version in range(1, total + 1):
        body = base.model_dump()
        body.update(
            version=version,
            event_id=f"{400 + version:064x}",
            detected_at=base.first_detected_at + timedelta(microseconds=version - 1),
            recorded_at=base.first_detected_at + timedelta(microseconds=version - 1),
        )
        output.append(
            TimelineEntry(
                sequence=100 + version,
                event_type="observed",
                previous_event_id=f"{399 + version:064x}" if version > 1 else None,
                record=IncidentRow.model_validate(body),
            )
        )
    return list(reversed(output))


def arguments(values, **changes):
    return {
        "scope": "fixture",
        "incident_id": values[0].record.incident_id,
        "head_event_id": values[0].record.event_id,
        "watermark": 200,
        "limit": 20,
        **changes,
    }


def build(values, *, cursor=None, now=NOW, **changes):
    return pages.build_page(
        values,
        **arguments(values, **changes),
        cursor=cursor,
        now=now,
        database=DATABASE,
    )


def decode(value, values, **changes):
    options = {**arguments(values), "now": NOW, "database": DATABASE, **changes}
    return pages.decode_cursor(value, **options)


def test_same_stream_pages_keep_time_watermark_head_and_exact_chain():
    values = entries()
    first = build(values)
    assert first.total_events == 25 and len(first.items) == 20
    assert first.items[0].record.version == 25 and first.items[-1].record.version == 6
    context = decode(first.next_cursor, values, now=NOW + timedelta(minutes=1))
    second = build(values, cursor=context, now=NOW + timedelta(minutes=1))
    assert second.checked_at == first.checked_at == NOW
    assert second.watermark == first.watermark == 200
    assert second.head_event_id == first.head_event_id
    assert [value.record.version for value in second.items] == [5, 4, 3, 2, 1]
    assert first.items[-1].previous_event_id == second.items[0].record.event_id
    assert second.next_cursor is None and second.items[-1].previous_event_id is None


@pytest.mark.parametrize("limit", [1, 2, 7, 20])
def test_every_legal_limit_reaches_exactly_one_immutable_prefix(limit):
    values = entries(23)
    cursor = None
    seen = []
    for _ in range(24):
        page = build(values, cursor=cursor, limit=limit)
        seen.extend(item.record.event_id for item in page.items)
        if page.next_cursor is None:
            break
        cursor = decode(page.next_cursor, values, limit=limit)
    assert seen == [entry.record.event_id for entry in values]


@pytest.mark.parametrize(
    "change",
    [
        {"scope": "real"},
        {"incident_id": "a" * 64},
        {"head_event_id": "b" * 64},
        {"watermark": 201},
        {"limit": 19},
        {"database": "e" * 64},
        {"now": NOW - timedelta(microseconds=1)},
        {"now": NOW + timedelta(minutes=15, microseconds=1)},
        {"now": NOW.astimezone(timezone(timedelta(hours=8)))},
    ],
)
def test_cursor_is_bound_to_exact_stream_head_scope_database_and_expiry(change):
    values = entries()
    first = build(values)
    with pytest.raises(pages.IncidentPageError) as error:
        decode(first.next_cursor, values, **change)
    assert (error.value.code, error.value.status) == ("INCIDENTS_CURSOR_INVALID", 400)


@pytest.mark.parametrize("value", ["", "!", "a", "e30", "PRIVATE_PASSWORD", 1, True, "a" * 2049])
def test_noncanonical_cursor_is_controlled(value):
    with pytest.raises(pages.IncidentPageError):
        decode(value, entries())


@pytest.mark.parametrize(
    "change",
    [
        {"version": True},
        {"offset": True},
        {"offset": 0},
        {"offset": 21},
        {"offset": 40},
        {"total_events": 201},
        {"private": "PRIVATE_PASSWORD"},
    ],
)
def test_tampered_cursor_fields_are_rejected(change):
    import base64
    import json

    values = entries()
    encoded = build(values).next_cursor
    body = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    body.update(change)
    tampered = (
        base64.urlsafe_b64encode(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )
    with pytest.raises(pages.IncidentPageError):
        decode(tampered, values)


@pytest.mark.parametrize(
    "changes",
    [
        {"scope": "real"},
        {"scope": "shared"},
        {"watermark": True},
        {"watermark": 0},
        {"watermark": 124},
        {"limit": True},
        {"limit": 0},
        {"limit": 21},
        {"head_event_id": "c" * 64},
        {"incident_id": "c" * 64},
    ],
)
def test_bad_internal_page_context_fails_closed(changes):
    with pytest.raises(pages.IncidentPageError) as error:
        build(entries(), **changes)
    assert error.value.status == 503


@pytest.mark.parametrize(
    "case", ["reversed", "missing", "duplicate", "wrong_clock", "wrong_binding"]
)
def test_complete_prefix_validated_before_pagination_including_hidden_tail(case):
    values = entries()
    if case == "reversed":
        values.reverse()
    elif case == "missing":
        del values[-2]
    elif case == "duplicate":
        values[-2] = values[-1]
    else:
        value = values[-1].model_dump()
        if case == "wrong_clock":
            value["record"]["recorded_at"] = NOW + timedelta(seconds=1)
        else:
            value["record"]["binding"]["source_id"] = "b" * 64
        values[-1] = TimelineEntry.model_validate(value)
    with pytest.raises(pages.IncidentPageError):
        build(values)


@pytest.mark.parametrize(
    "change",
    [
        {"sequence": True},
        {"sequence": 0},
        {"sequence": 9007199254740992},
        {"event_type": "private"},
        {"event_type": "acknowledged"},
        {"event_type": "not_reported"},
        {"previous_event_id": "a" * 64},
        {"raw_error": "PRIVATE_PASSWORD"},
    ],
)
def test_entry_rejects_wrong_clock_identity_knowledge_or_extra_fields(change):
    body = entries(1)[0].model_dump()
    body.update(change)
    with pytest.raises(ValidationError):
        TimelineEntry.model_validate(body)


def test_ack_event_keeps_original_detection_and_exact_target():
    old = entries(1)[0]
    body = old.record.model_dump()
    body.update(
        version=2,
        event_id="e" * 64,
        recorded_at=NOW,
        acknowledgement={
            "event_id": "e" * 64,
            "request_id": "10000000-0000-4000-8000-000000000001",
            "acknowledged_event_id": old.record.event_id,
            "acknowledged_at": NOW,
        },
    )
    entry = TimelineEntry(
        sequence=102,
        event_type="acknowledged",
        previous_event_id=old.record.event_id,
        record=IncidentRow.model_validate(body),
    )
    page = build([entry, old])
    assert page.items[0].record.detected_at == old.record.detected_at
    assert page.items[0].record.state == "open"
    bad = entry.model_dump()
    bad["record"]["acknowledgement"]["acknowledged_event_id"] = "c" * 64
    with pytest.raises(ValidationError):
        TimelineEntry.model_validate(bad)


@pytest.mark.parametrize("path", ["checked_at", "recorded_at", "detected_at", "source_occurred_at"])
def test_public_page_clocks_remain_strict_utc(path):
    body = build(entries(1)).model_dump(mode="json")
    if path == "checked_at":
        body[path] = "2026-10-16T16:00:00+08:00"
    else:
        body["items"][0]["record"][path] = "2026-10-16T15:59:00+08:00"
    with pytest.raises(ValidationError):
        TimelinePage.model_validate(body)


def test_page_does_not_mutate_any_existing_snapshot_or_hash_reference():
    values = entries()
    saved = deepcopy([value.model_dump() for value in values])
    build(values)
    assert [value.model_dump() for value in values] == saved


@pytest.mark.parametrize(
    "event_type,field",
    [
        ("acknowledged", "state"),
        ("acknowledged", "detected_at"),
        ("acknowledged", "source_occurred_at"),
        ("acknowledged", "snapshot"),
        ("not_reported", "source_occurred_at"),
        ("not_reported", "snapshot"),
    ],
)
def test_copy_only_events_cannot_silently_change_their_original_basis(event_type, field):
    old = entries(1)[0]
    body = old.record.model_dump()
    body.update(version=2, event_id="e" * 64, recorded_at=NOW)
    if event_type == "acknowledged":
        body["acknowledgement"] = {
            "event_id": "e" * 64,
            "request_id": "10000000-0000-4000-8000-000000000001",
            "acknowledged_event_id": old.record.event_id,
            "acknowledged_at": NOW,
        }
    else:
        body["state"] = "unverified"
    if field == "state":
        body[field] = "waiting"
    elif field == "detected_at":
        body[field] += timedelta(microseconds=1)
    elif field == "source_occurred_at":
        body[field] -= timedelta(microseconds=1)
    else:
        body["snapshot"]["task"]["message"] = "Changed original snapshot"
    newer = TimelineEntry(
        sequence=102,
        event_type=event_type,
        previous_event_id=old.record.event_id,
        record=IncidentRow.model_validate(body),
    )
    with pytest.raises(pages.IncidentPageError):
        build([newer, old])


@pytest.mark.parametrize("field", ["event_id", "acknowledged_at"])
def test_acknowledgement_metadata_cannot_disagree_with_its_record(field):
    old = entries(1)[0]
    body = old.record.model_dump()
    body.update(version=2, event_id="e" * 64, recorded_at=NOW)
    body["acknowledgement"] = {
        "event_id": "e" * 64,
        "request_id": "10000000-0000-4000-8000-000000000001",
        "acknowledged_event_id": old.record.event_id,
        "acknowledged_at": NOW,
    }
    body["acknowledgement"][field] = (
        "c" * 64 if field == "event_id" else NOW - timedelta(microseconds=1)
    )
    with pytest.raises(ValidationError):
        TimelineEntry(
            sequence=102,
            event_type="acknowledged",
            previous_event_id=old.record.event_id,
            record=IncidentRow.model_validate(body),
        )
