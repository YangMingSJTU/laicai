"""Current-attention pagination is separate from frozen source outcomes; pure only."""

import base64
import json
from dataclasses import replace
from datetime import timedelta, timezone

import pytest
from test_alert_pagination import NOW, record

from laicai.platform import alert_attention, alert_pages
from laicai.platform.alert_schemas import AttentionItem

DATABASE = "d" * 64


def batch(rows, *, now=NOW):
    items = alert_pages.validate_batch(rows, scope="real", now=now)
    return alert_attention.build_attention(items, scope="real", checked_at=now, contexts={})


def page(
    rows, *, status="active", limit=2, now=NOW, cursor=None, attention=None, database=DATABASE
):
    context = alert_pages.decode_cursor(
        cursor, scope="real", status=status, limit=limit, now=now, database=database
    )
    return alert_pages.build_page(
        rows,
        scope="real",
        status=status,
        limit=limit,
        now=now,
        cursor=context,
        attention=batch(rows, now=now) if attention is None else attention,
        database=database,
    )


def test_terminal_missed_is_history_not_current_but_original_source_counts_are_retained():
    rows = [record(1), record(2)]
    rows[0]["source_status"] = "missed"
    current = page(rows)
    assert current["counts"] == {"active": 2, "waiting": 0, "recovered": 0, "closed": 0}
    assert current["attention"]["counts"] == {"active": 1, "waiting": 0, "historical_missed": 1}
    assert current["filtered_count"] == 1
    assert [item["id"] for item in current["items"]] == [rows[1]["id"]]
    assert [item["alert_id"] for item in current["attention"]["items"]] == [rows[1]["id"]]
    history = page(rows, status="all")
    assert history["filtered_count"] == 2 and history["items"][1]["source_status"] == "missed"
    assert history["attention"]["items"][1]["reason_code"] == "HISTORICAL_MISSED"
    assert history["attention"]["items"][1]["state"] is None


def test_old_attempt_missed_does_not_make_current_retry_run_historical():
    row = record()
    row.update(source_status="retry_wait", reason_code="WINDOW_EXPIRED", severity="error")
    result = page([row])
    assert result["attention"]["counts"] == {"active": 1, "waiting": 0, "historical_missed": 0}
    assert result["attention"]["items"][0]["reason_code"] == "SOURCE_ACTIVE"


def test_full_global_attention_counts_and_page_projections_are_not_first_page_counts():
    rows = [record(number) for number in range(1, 7)]
    rows[0]["source_status"] = "missed"
    first = page(rows, status="all", limit=2)
    second = page(rows, status="all", limit=2, cursor=first["next_cursor"])
    assert (
        first["attention"]["counts"]
        == second["attention"]["counts"]
        == {"active": 5, "waiting": 0, "historical_missed": 1}
    )
    assert first["counts"] == second["counts"]
    assert second["checked_at"] == first["checked_at"]
    for result in (first, second):
        assert [item["alert_id"] for item in result["attention"]["items"]] == [
            item["id"] for item in result["items"]
        ]


def test_private_control_digest_change_rejects_old_cursor_even_with_identical_public_items():
    rows = [record(number) for number in range(1, 5)]
    first = page(rows)
    changed = replace(batch(rows), context_digest="f" * 64)
    with pytest.raises(alert_pages.AlertPageError, match="ALERTS_CONTEXT_CHANGED"):
        page(rows, cursor=first["next_cursor"], attention=changed)


def test_full_attention_projection_changes_outside_first_page_reject_fixed_cursor():
    rows = [record(number) for number in range(1, 5)]
    first = page(rows)
    original = batch(rows)
    changed = list(original.items)
    changed[-1] = AttentionItem(
        alert_id=changed[-1].alert_id,
        state=None,
        historical_missed=True,
        reason_code="HISTORICAL_MISSED",
        evidence=None,
    )
    with pytest.raises(alert_pages.AlertPageError, match="ALERTS_CONTEXT_CHANGED"):
        page(rows, cursor=first["next_cursor"], attention=replace(original, items=tuple(changed)))


@pytest.mark.parametrize("version", [1, True, 2.0, "2"])
def test_only_current_integer_v2_cursor_is_accepted(version):
    first = page([record(number) for number in range(1, 5)])
    value = first["next_cursor"]
    raw = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    raw["version"] = version
    value = base64.urlsafe_b64encode(alert_pages._json(raw).encode()).decode().rstrip("=")
    with pytest.raises(alert_pages.AlertPageError, match="ALERTS_CURSOR_INVALID"):
        page([record(number) for number in range(1, 5)], cursor=value)


def test_database_identity_is_bound_without_exposing_raw_database_name_or_url():
    rows = [record(number) for number in range(1, 5)]
    first = page(rows)
    value = first["next_cursor"]
    raw = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    assert raw["version"] == 2 and raw["database"] == DATABASE
    with pytest.raises(alert_pages.AlertPageError, match="ALERTS_CURSOR_INVALID"):
        page(rows, cursor=value, database="e" * 64)


@pytest.mark.parametrize("kind", ["missing", "duplicate", "foreign"])
def test_attention_requires_exact_complete_one_to_one_alert_set(kind):
    rows = [record(number) for number in range(1, 5)]
    original = batch(rows)
    values = list(original.items)
    if kind == "missing":
        values.pop()
    if kind == "duplicate":
        values.append(values[0])
    if kind == "foreign":
        values[0] = values[0].model_copy(update={"alert_id": "f" * 64})
    with pytest.raises(ValueError, match="complete validated source batch"):
        page(rows, attention=replace(original, items=tuple(values)))


@pytest.mark.parametrize(
    "observed",
    [
        NOW + timedelta(microseconds=1),
        NOW.replace(tzinfo=None),
        NOW.astimezone(timezone(timedelta(hours=8))),
    ],
)
def test_bad_observed_context_clock_fails_not_zero_attention(observed):
    rows = [record(number) for number in range(1, 5)]
    with pytest.raises(ValueError, match="Invalid attention observation clock"):
        page(rows, attention=replace(batch(rows), observed_at=(observed,)))


def test_cursor_cannot_relabel_a_private_control_observation_as_older_snapshot():
    rows = [record(number) for number in range(1, 5)]
    attention = replace(batch(rows), observed_at=(NOW - timedelta(seconds=1),))
    first = page(rows, attention=attention)
    cursor = alert_pages.decode_cursor(
        first["next_cursor"], scope="real", status="active", limit=2, now=NOW
    )
    value = alert_pages.encode_cursor(
        cursor.model_copy(update={"checked_at": NOW - timedelta(seconds=2)})
    )
    with pytest.raises(alert_pages.AlertPageError, match="ALERTS_CURSOR_INVALID"):
        page(rows, cursor=value, attention=attention)


def test_batch_validation_does_not_slice_or_reclassify_old_source_snapshot():
    rows = [record(number) for number in range(1, 26)]
    rows[0]["source_status"] = "missed"
    validated = alert_pages.validate_batch(rows, scope="real", now=NOW)
    assert len(validated) == 25 and all(item.state == "active" for item in validated)
    assert any(item.source_status == "missed" for item in validated)
    rows[20]["lease_token"] = "PRIVATE_SECRET"
    with pytest.raises(ValueError):
        alert_pages.validate_batch(rows, scope="real", now=NOW)


def test_invalid_twenty_first_source_candidate_is_rejected_before_attention_filter():
    rows = [record(number) for number in range(1, 26)]
    attention = batch(rows)
    rows[20]["occurred_at"] = NOW + timedelta(microseconds=1)
    with pytest.raises(ValueError, match="Invalid alert clock"):
        page(rows, limit=20, attention=attention)
