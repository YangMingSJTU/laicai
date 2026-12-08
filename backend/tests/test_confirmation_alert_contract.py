"""Confirmation wait/failure DTO and shared pagination, with no database writes."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone

import pytest
from attention_fixtures import attention_page
from pydantic import ValidationError

from laicai.platform import alert_pages
from laicai.platform.alert_schemas import AlertItem

NOW = datetime(2026, 10, 16, 6, tzinfo=UTC)


def confirmation_record(number=1, *, state="waiting", role="strategy"):
    return {
        "id": f"{number:064x}",
        "kind": "order_confirmation",
        "object_id": f"00000000-0000-4000-8000-{number:012x}",
        "instrument_id": "TEST:CONFIRMATION_ALERT",
        "occurred_at": NOW - timedelta(minutes=10),
        "severity": "info" if state == "waiting" else "error",
        "state": state,
        "reason_code": "CONFIRMATION_WAITING_EVIDENCE"
        if state == "waiting"
        else "PROCESSING_FAILED",
        "message": "确认任务等待证据（非失败）。" if state == "waiting" else "确认任务执行失败。",
        "suggested_action": "查看账户核对原订单；任务状态不证明成交或资金释放。",
        "attempt": 1,
        "source_status": "waiting_evidence" if state == "waiting" else "failed",
        "recovery": None,
        "confirmation": {
            "account_id": "10000000-0000-4000-8000-000000000001",
            "account_role": role,
            "order_id": f"{number + 100:064x}",
            "due_at": NOW - timedelta(minutes=30),
            "next_attempt_at": NOW + timedelta(minutes=5) if state == "waiting" else None,
        },
    }


def page(rows, *, status="active", limit=1, cursor=None):
    return attention_page(rows, scope="fixture", status=status, limit=limit, now=NOW, cursor=cursor)


def test_waiting_is_open_but_counted_separately_from_task_failures():
    rows = [confirmation_record(1), confirmation_record(2, state="active")]
    first = page(rows)
    assert first["counts"] == {"active": 1, "waiting": 1, "recovered": 0, "closed": 0}
    assert first["filtered_count"] == 2
    second = page(rows, cursor=first["next_cursor"])
    assert {first["items"][0]["state"], second["items"][0]["state"]} == {"active", "waiting"}
    assert second["next_cursor"] is None and second["checked_at"] == first["checked_at"]


def test_waiting_can_be_the_only_open_record_without_a_fabricated_error():
    result = page([confirmation_record()])
    assert result["counts"]["active"] == 0 and result["counts"]["waiting"] == 1
    assert result["items"][0]["severity"] == "info"
    assert result["items"][0]["recovery"] is None


@pytest.mark.parametrize(
    "field", ["account_id", "account_role", "order_id", "due_at", "next_attempt_at"]
)
def test_confirmation_subject_and_plan_are_bound_into_the_fixed_cursor(field):
    rows = [confirmation_record(1), confirmation_record(2)]
    first = page(rows)
    changes = {
        "account_id": "20000000-0000-4000-8000-000000000002",
        "account_role": "benchmark",
        "order_id": "b" * 64,
        "due_at": NOW - timedelta(minutes=31),
        "next_attempt_at": NOW + timedelta(minutes=6),
    }
    rows[0]["confirmation"][field] = changes[field]
    with pytest.raises(alert_pages.AlertPageError) as caught:
        page(rows, cursor=first["next_cursor"])
    assert caught.value.code == "ALERTS_CONTEXT_CHANGED"


@pytest.mark.parametrize(
    "change",
    [
        {"confirmation": None},
        {"kind": "market_research"},
        {"severity": "error"},
        {"severity": "warning"},
        {"state": "active"},
        {"source_status": "running"},
        {"source_status": "cancelled", "state": "closed"},
        {"source_status": "expired"},
        {"source_status": "unknown"},
        {"instrument_id": None},
        {"attempt": None},
        {"reason_code": "INPUT_NOT_READY"},
        {"private_payload": "never-public"},
    ],
)
def test_waiting_discriminator_never_means_failure_cancellation_or_a_research_wait(change):
    row = confirmation_record()
    row.update(change)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


@pytest.mark.parametrize(
    "change",
    [
        {"account_id": "not-a-uuid"},
        {"account_role": "private-role"},
        {"order_id": "not-a-hash"},
        {"due_at": NOW},
        {"due_at": NOW.replace(tzinfo=None)},
        {"next_attempt_at": None},
        {"next_attempt_at": NOW - timedelta(hours=1)},
        {"token": "never-public"},
    ],
)
def test_subject_identifiers_due_and_retry_plan_are_strict(change):
    row = confirmation_record()
    row["confirmation"].update(change)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


def test_terminal_failure_has_no_retry_plan_and_never_infers_order_cancellation():
    row = confirmation_record(state="active")
    assert AlertItem.model_validate(row).state == "active"
    row["confirmation"]["next_attempt_at"] = NOW + timedelta(minutes=1)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


def test_confirmation_recovery_only_claims_a_later_task_attempt_not_money_or_fill():
    row = confirmation_record(state="active", role="benchmark")
    row.update(
        state="recovered",
        source_status="succeeded",
        recovery={
            "occurred_at": NOW - timedelta(minutes=1),
            "attempt": 2,
            "message": "后续确认尝试已完成；成交及资金以账户账本为准。",
        },
    )
    assert AlertItem.model_validate(row).confirmation.account_role == "benchmark"
    for moment in (row["occurred_at"], row["occurred_at"] - timedelta(seconds=1)):
        changed = deepcopy(row)
        changed["recovery"]["occurred_at"] = moment
        with pytest.raises(ValidationError):
            AlertItem.model_validate(changed)


def test_confirmation_subject_instant_must_be_utc_in_a_public_page():
    row = confirmation_record()
    row["confirmation"]["next_attempt_at"] = NOW.astimezone(timezone(timedelta(hours=8)))
    with pytest.raises(ValueError, match="Invalid alert clock"):
        page([row])
