"""Immutable history is pinned to committed events, not current task heads."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from test_alert_routes import alert

from laicai.platform import incident_pages as pages
from laicai.platform.incident_schemas import IncidentRow

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)
DATABASE = "d" * 64


def row(number=1, *, scope="fixture", state="open", acknowledged=False):
    item = alert(number, scope=scope)
    return IncidentRow.model_validate(
        {
            "incident_id": f"{number:064x}",
            "binding": {
                "source_scope": scope,
                "source_type": "task",
                "source_key": item["kind"],
                "source_id": item["id"],
                "instrument_id": item["instrument_id"],
            },
            "first_detected_at": NOW - timedelta(minutes=number),
            "version": 2 if acknowledged else 1,
            "event_id": f"{number + 100:064x}",
            "state": state,
            "snapshot": {"task": item, "scan": None, "monitor": None},
            "source_occurred_at": item["occurred_at"],
            "detected_at": NOW - timedelta(seconds=30),
            "recorded_at": NOW - timedelta(seconds=10),
            "acknowledgement": {
                "event_id": f"{number + 100:064x}",
                "request_id": f"10000000-0000-4000-8000-{number:012d}",
                "acknowledged_event_id": f"{number + 200:064x}",
                "acknowledged_at": NOW - timedelta(seconds=10),
            }
            if acknowledged
            else None,
            "history_terminal": number % 2 == 0,
        }
    )


def build(rows, *, status="all", cursor=None, watermark=100, now=NOW, limit=20):
    return pages.build_page(
        rows,
        scope="fixture",
        status=status,
        limit=limit,
        now=now,
        watermark=watermark,
        database=DATABASE,
        cursor=cursor,
    )


def test_fixed_watermark_pages_keep_counts_and_order_after_time_passes():
    original = [row(number, acknowledged=number % 3 == 0) for number in range(1, 26)]
    first = build(list(reversed(original)))
    assert first.watermark == 100 and first.history_complete is False
    assert [item.incident_id for item in first.items] == [
        item.incident_id for item in original[:20]
    ]
    context = pages.decode_cursor(
        first.next_cursor,
        scope="fixture",
        status="all",
        limit=20,
        now=NOW + timedelta(seconds=60),
        database=DATABASE,
    )
    second = build(original, cursor=context, now=NOW + timedelta(seconds=60))
    assert second.checked_at == first.checked_at and second.counts == first.counts
    assert second.watermark == first.watermark and second.filtered_count == 25
    assert [item.incident_id for item in second.items] == [
        item.incident_id for item in original[20:]
    ]
    assert second.next_cursor is None


def test_review_counts_are_orthogonal_to_problem_status():
    page = build(
        [row(1, acknowledged=True), row(2), row(3, state="recovered")], status="unacknowledged"
    )
    assert page.counts.open == 2 and page.counts.acknowledged == 1
    assert page.counts.recovered == 1 and page.counts.unacknowledged == 2
    assert page.counts.historical == 1 and page.filtered_count == 2
    assert len(page.items) == 2


@pytest.mark.parametrize("value", ["", "e30=", "%%%", "PRIVATE_TOKEN", "a" * 2049])
def test_bad_cursor_is_static(value):
    with pytest.raises(pages.IncidentPageError, match="^INCIDENTS_CURSOR_INVALID$"):
        pages.decode_cursor(
            value, scope="fixture", status="all", limit=20, now=NOW, database=DATABASE
        )


@pytest.mark.parametrize(
    "change",
    [
        {"scope": "real"},
        {"status": "unacknowledged"},
        {"limit": 10},
        {"database": "e" * 64},
        {"now": NOW - timedelta(microseconds=1)},
        {"now": NOW + timedelta(minutes=15, microseconds=1)},
    ],
)
def test_cursor_context_is_bound(change):
    first = build([row(number) for number in range(1, 22)])
    options = {"scope": "fixture", "status": "all", "limit": 20, "now": NOW, "database": DATABASE}
    options.update(change)
    with pytest.raises(pages.IncidentPageError):
        pages.decode_cursor(first.next_cursor, **options)


def test_same_timestamp_order_uses_stable_incident_identity():
    values = [
        row(number).model_copy(update={"first_detected_at": NOW - timedelta(minutes=1)})
        for number in (1, 2)
    ]
    assert [item.incident_id for item in build(values).items] == [
        values[1].incident_id,
        values[0].incident_id,
    ]


def test_empty_history_is_explicitly_incomplete_not_a_health_receipt():
    page = build([], watermark=0)
    assert page.counts.total == 0 and page.history_complete is False and page.next_cursor is None


def test_duplicate_or_cross_scope_rows_fail_closed():
    value = row()
    for values in ([value, deepcopy(value)], [row(scope="real")]):
        with pytest.raises(pages.IncidentPageError):
            build(values)


def test_rows_after_fixed_check_cannot_enter_old_page():
    value = row().model_copy(update={"recorded_at": NOW + timedelta(microseconds=1)})
    with pytest.raises(pages.IncidentPageError):
        build([value])
