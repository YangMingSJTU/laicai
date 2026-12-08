"""Current account diagnostics are not immutable incidents or recovery history."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone

import pytest
from attention_fixtures import attention_page
from pydantic import ValidationError

from laicai.platform import alert_pages
from laicai.platform.alert_schemas import AlertItem

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)


def account_job_record(number=1, *, kind="corporate_action", state="waiting", role="strategy"):
    owner = f"10000000-0000-4000-8000-{number:012x}"
    return {
        "id": f"{number:064x}",
        "kind": kind,
        "object_id": owner,
        "instrument_id": "TEST:ACCOUNT_JOB_ALERT",
        "occurred_at": NOW - timedelta(hours=1),
        "severity": "info" if state == "waiting" else "error",
        "state": state,
        "reason_code": "ACCOUNT_JOB_WAITING_INPUT" if state == "waiting" else "ACCOUNT_JOB_BLOCKED",
        "message": "当前检查等待必要依据。" if state == "waiting" else "当前检查被阻断。",
        "suggested_action": "查看账户的已存检查记录；不补造资金、价格或恢复历史。",
        "attempt": None,
        "source_status": "blocked",
        "recovery": None,
        "confirmation": None,
        "account_job": {
            "account_id": owner,
            "account_role": role,
            "currency": "CNY",
            "current_revision": 12,
            "last_seen_revision": 10,
            "next_check_at": NOW - timedelta(minutes=45),
        },
    }


def page(rows, *, status="active", limit=1, cursor=None):
    return attention_page(rows, scope="fixture", status=status, limit=limit, now=NOW, cursor=cursor)


@pytest.mark.parametrize(
    "kind,source",
    [
        ("corporate_action", "blocked"),
        ("account_valuation", "blocked"),
        ("account_valuation", "incomplete"),
    ],
)
@pytest.mark.parametrize("state", ["waiting", "active"])
@pytest.mark.parametrize("role", ["strategy", "benchmark"])
def test_diagnostic_distinguishes_current_quality_and_planned_checks_from_attempts(
    kind, source, state, role
):
    row = account_job_record(kind=kind, state=state, role=role)
    row["source_status"] = source
    result = page([row])
    item = result["items"][0]
    assert item["attempt"] is None and item["recovery"] is None
    assert item["object_id"] == item["account_job"]["account_id"]
    assert result["counts"][state] == 1 and result["counts"]["recovered"] == 0
    assert item["account_job"]["last_seen_revision"] < item["account_job"]["current_revision"]
    # This plan is overdue now, but still a coherent plan after the last check.
    assert datetime.fromisoformat(item["account_job"]["next_check_at"]) < NOW


@pytest.mark.parametrize(
    "field",
    [
        "account_id",
        "account_role",
        "currency",
        "current_revision",
        "last_seen_revision",
        "next_check_at",
    ],
)
def test_every_account_subject_member_is_frozen_in_the_shared_cursor(field):
    rows = [account_job_record(1), account_job_record(2, kind="account_valuation", state="active")]
    first = page(rows)
    change = {
        "account_id": "20000000-0000-4000-8000-000000000001",
        "account_role": "benchmark",
        "currency": "USD",
        "current_revision": 13,
        "last_seen_revision": 9,
        "next_check_at": NOW + timedelta(minutes=15),
    }
    rows[0]["account_job"][field] = change[field]
    if field == "account_id":
        rows[0]["object_id"] = change[field]
    with pytest.raises(alert_pages.AlertPageError) as caught:
        page(rows, cursor=first["next_cursor"])
    assert caught.value.code == "ALERTS_CONTEXT_CHANGED"


@pytest.mark.parametrize(
    "change",
    [
        {"account_job": None},
        {"confirmation": {}},
        {"object_id": "20000000-0000-4000-8000-000000000001"},
        {"state": "recovered"},
        {"state": "closed", "source_status": "cancelled"},
        {"attempt": 1},
        {"source_status": "waiting"},
        {"source_status": "waiting_evidence"},
        {"source_status": "ready"},
        {"source_status": "incomplete"},
        {"source_status": "succeeded"},
        {"reason_code": "INPUT_NOT_READY"},
        {"reason_code": "ACCOUNT_JOB_BLOCKED"},
        {"severity": "error"},
        {"instrument_id": None},
        {"recovery": {"occurred_at": NOW, "attempt": 2, "message": "not real recovery"}},
        {"raw_job": "never-public"},
    ],
)
def test_impossible_run_history_and_mismatched_diagnostic_discriminators_are_rejected(change):
    row = account_job_record()
    row.update(change)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


@pytest.mark.parametrize(
    "change",
    [
        {"account_id": "not-a-uuid"},
        {"account_role": "pair"},
        {"currency": "cny"},
        {"currency": ""},
        {"last_seen_revision": None},
        {"last_seen_revision": True},
        {"last_seen_revision": -1},
        {"last_seen_revision": 13},
        {"current_revision": 1.5},
        {"current_revision": 9007199254740992},
        {"next_check_at": None},
        {"next_check_at": NOW.replace(tzinfo=None)},
        {"next_check_at": NOW - timedelta(hours=1)},
        {"next_check_at": NOW - timedelta(hours=2)},
        {"last_report_id": "private stale pointer"},
    ],
)
def test_subject_revision_currency_and_plans_are_strict(change):
    row = account_job_record()
    row["account_job"].update(change)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


def test_new_subject_cannot_be_assigned_to_an_old_task_kind():
    row = account_job_record(state="active")
    row.update(kind="market_research", reason_code="PROCESSING_FAILED", source_status="failed")
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


def test_wait_and_blocked_are_one_open_list_but_separate_counts():
    rows = [account_job_record(1), account_job_record(2, kind="account_valuation", state="active")]
    first = page(rows)
    second = page(rows, cursor=first["next_cursor"])
    assert first["counts"] == {"active": 1, "waiting": 1, "recovered": 0, "closed": 0}
    assert second["counts"] == first["counts"] and first["filtered_count"] == 2
    assert second["checked_at"] == first["checked_at"] and second["next_cursor"] is None
    assert len({first["items"][0]["id"], second["items"][0]["id"]}) == 2


def test_bad_check_clock_never_becomes_a_fresh_zero_fault_result():
    row = account_job_record()
    offset = deepcopy(row)
    offset["account_job"]["next_check_at"] = NOW.astimezone(timezone(timedelta(hours=8)))
    with pytest.raises(ValueError, match="Invalid alert clock"):
        page([offset])
    row["occurred_at"] = NOW + timedelta(seconds=1)
    row["account_job"]["next_check_at"] = NOW + timedelta(minutes=1)
    with pytest.raises(ValueError, match="Invalid alert clock"):
        page([row])
