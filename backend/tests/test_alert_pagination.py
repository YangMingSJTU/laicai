"""Pure pagination regression tests; no database, collector or task process."""

import base64
import copy
import json
from datetime import UTC, datetime, timedelta

import pytest
from attention_fixtures import attention_page
from pydantic import ValidationError

from laicai.platform import alert_pages

NOW = datetime(2026, 10, 12, 1, tzinfo=UTC)


def record(number=1, state="active"):
    return {
        "id": f"{number:064x}",
        "kind": "market_research",
        "object_id": f"00000000-0000-0000-0000-{number:012x}",
        "instrument_id": "SSE:510300",
        "occurred_at": NOW - timedelta(minutes=5),
        "severity": "warning",
        "state": state,
        "reason_code": "INPUT_NOT_READY",
        "message": "输入未就绪。",
        "suggested_action": "检查来源状态。",
        "attempt": 1,
        "source_status": {"recovered": "succeeded", "closed": "cancelled"}.get(state, "retry_wait"),
        "recovery": {
            "occurred_at": NOW - timedelta(minutes=1),
            "attempt": 2,
            "message": "后续尝试已成功。",
        }
        if state == "recovered"
        else None,
    }


def page(rows, *, status="active", scope="real", limit=2, now=NOW, cursor=None):
    return attention_page(
        rows,
        scope=scope,
        status=status,
        limit=limit,
        now=now,
        cursor=cursor,
    )


def test_counts_are_complete_and_not_first_page_counts():
    result = page([record(1), record(2, "recovered"), record(3, "closed"), record(4)])
    assert result["counts"] == {"active": 2, "recovered": 1, "closed": 1, "waiting": 0}
    assert result["filtered_count"] == 2
    assert [item["id"] for item in result["items"]] == [f"{n:064x}" for n in (4, 1)]
    assert result["next_cursor"] is None
    assert result["coverage"] == list(alert_pages.COVERAGE)


def test_all_pages_keep_first_clock_and_stable_tie_order_without_duplicates():
    rows = [record(n, ("active", "recovered", "closed")[n % 3]) for n in range(1, 8)]
    first = page(rows, status="all")
    result, ids = first, []
    while True:
        ids.extend(item["id"] for item in result["items"])
        assert result["checked_at"] == first["checked_at"]
        assert result["counts"] == first["counts"]
        if result["next_cursor"] is None:
            break
        result = page(
            list(reversed(rows)),
            status="all",
            now=NOW + timedelta(seconds=10),
            cursor=result["next_cursor"],
        )
    assert ids == [f"{n:064x}" for n in range(7, 0, -1)]


@pytest.mark.parametrize("change", ["append", "remove", "resolve", "message", "instrument"])
def test_changed_any_canonical_fact_rejects_pagination(change):
    rows = [record(n) for n in range(1, 5)]
    first = page(rows)
    changed = copy.deepcopy(rows)
    if change == "append":
        changed.append(record(5))
    elif change == "remove":
        changed.pop()
    elif change == "resolve":
        changed[0] = record(1, "recovered")
    elif change == "message":
        changed[0]["message"] = "受控说明更新。"
    else:
        changed[0]["instrument_id"] = "SSE:510500"
    with pytest.raises(alert_pages.AlertPageError) as error:
        page(changed, now=NOW + timedelta(seconds=10), cursor=first["next_cursor"])
    assert (error.value.code, error.value.status) == ("ALERTS_CONTEXT_CHANGED", 409)


@pytest.mark.parametrize(
    "scope,status,limit",
    [
        ("fixture", "active", 2),
        ("real", "all", 2),
        ("real", "active", 1),
    ],
)
def test_cursor_cannot_change_query_context(scope, status, limit):
    first = page([record(n) for n in range(1, 5)])
    with pytest.raises(alert_pages.AlertPageError, match="ALERTS_CURSOR_INVALID"):
        page(
            [record(n) for n in range(1, 5)],
            scope=scope,
            status=status,
            limit=limit,
            cursor=first["next_cursor"],
        )


@pytest.mark.parametrize(
    "value",
    [
        "",
        "=",
        "not json",
        "a",
        "ab=",
        "-" * 2049,
        base64.urlsafe_b64encode(b"{}").decode().rstrip("="),
    ],
)
def test_malformed_cursor_is_controlled(value):
    with pytest.raises(alert_pages.AlertPageError, match="ALERTS_CURSOR_INVALID"):
        alert_pages.decode_cursor(value, scope="real", status="active", limit=2, now=NOW)


@pytest.mark.parametrize("delta", [timedelta(microseconds=-1), timedelta(minutes=15, seconds=1)])
def test_future_and_expired_cursor_are_rejected(delta):
    first = page([record(n) for n in range(1, 5)])
    with pytest.raises(alert_pages.AlertPageError, match="ALERTS_CURSOR_INVALID"):
        page([record(n) for n in range(1, 5)], now=NOW + delta, cursor=first["next_cursor"])


@pytest.mark.parametrize("mutation", ["padding", "whitespace", "extra", "bool", "offset"])
def test_noncanonical_or_ill_typed_cursor_is_rejected(mutation):
    first = page([record(n) for n in range(1, 5)])
    value = first["next_cursor"]
    raw = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    if mutation == "padding":
        value += "="
    elif mutation == "whitespace":
        value = base64.urlsafe_b64encode(json.dumps(raw).encode()).decode().rstrip("=")
    else:
        if mutation == "extra":
            raw["token"] = "PRIVATE_SECRET"
        elif mutation == "bool":
            raw["version"] = True
        else:
            raw["offset"] = 3
        value = base64.urlsafe_b64encode(alert_pages._json(raw).encode()).decode().rstrip("=")
    with pytest.raises(alert_pages.AlertPageError, match="ALERTS_CURSOR_INVALID"):
        page([record(n) for n in range(1, 5)], cursor=value)


@pytest.mark.parametrize(
    "mutation",
    [
        "duplicate",
        "future",
        "naive",
        "extra",
        "unknown",
        "false_recovery",
        "missing_recovery",
        "early_recovery",
    ],
)
def test_invalid_projection_is_never_published(mutation):
    rows = [record(1)]
    if mutation == "duplicate":
        rows.append(record(1))
    elif mutation == "future":
        rows[0]["occurred_at"] = NOW + timedelta(seconds=1)
    elif mutation == "naive":
        rows[0]["occurred_at"] = NOW.replace(tzinfo=None)
    elif mutation == "extra":
        rows[0]["lease_token"] = "PRIVATE_SECRET"
    elif mutation == "unknown":
        rows[0]["reason_code"] = "RAW_PRIVATE_EXCEPTION"
    elif mutation == "false_recovery":
        rows[0]["recovery"] = record(2, "recovered")["recovery"]
    elif mutation == "missing_recovery":
        rows[0]["state"] = "recovered"
    else:
        rows[0] = record(1, "recovered")
        rows[0]["recovery"]["occurred_at"] = rows[0]["occurred_at"]
    with pytest.raises((ValueError, ValidationError)):
        page(rows)


def test_empty_is_bounded_coverage_not_a_health_verdict():
    result = page([])
    assert result["items"] == []
    assert result["counts"] == {"active": 0, "recovered": 0, "closed": 0, "waiting": 0}
    assert set(result) == {
        "scope",
        "checked_at",
        "coverage",
        "counts",
        "attention",
        "filtered_count",
        "items",
        "next_cursor",
    }


def test_cursor_cannot_relabel_newer_facts_with_an_older_check_time():
    rows = [record(n) for n in range(1, 5)]
    first = page(rows)
    cursor = alert_pages.decode_cursor(
        first["next_cursor"], scope="real", status="active", limit=2, now=NOW
    )
    altered = cursor.model_copy(update={"checked_at": NOW - timedelta(minutes=6)})
    with pytest.raises(alert_pages.AlertPageError, match="ALERTS_CURSOR_INVALID"):
        page(rows, cursor=alert_pages.encode_cursor(altered))


@pytest.mark.parametrize("identity", ["TEST:abcdef123", "SSE:600000", "NASDAQ:BRK.B"])
def test_instrument_contract_keeps_canonical_lowercase_and_dot_identities(identity):
    row = record()
    row["instrument_id"] = identity
    scope = "fixture" if identity.startswith("TEST:") else "real"
    assert page([row], scope=scope)["items"][0]["instrument_id"] == identity
