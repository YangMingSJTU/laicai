"""Registered opportunities are not mutable execution or incident histories."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from attention_fixtures import attention_page
from pydantic import ValidationError

from laicai.platform import alert_pages
from laicai.platform.alert_schemas import AlertItem

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)


def window_record(number=1, *, source="blocked", waiting=False, overdue=False, gap=False):
    owner = f"10000000-0000-4000-8000-{number:012x}"
    end = NOW - timedelta(minutes=30) if source == "missed" or overdue else NOW + timedelta(hours=1)
    checked = None if source == "waiting" else NOW - timedelta(minutes=45)
    if source == "missed":
        checked = NOW - timedelta(minutes=20)
    reason = (
        "DECISION_WINDOW_OVERDUE"
        if overdue
        else "DECISION_WINDOW_MISSED"
        if source == "missed"
        else "DECISION_NEXT_COVERAGE_MISSING"
        if source in {"submitted", "no_trade"}
        else "DECISION_WAITING_INPUT"
        if waiting
        else "DECISION_CHECK_BLOCKED"
    )
    severity = (
        "warning"
        if overdue or source in {"submitted", "no_trade"}
        else "info"
        if waiting
        else "error"
    )
    return {
        "id": f"{number:064x}",
        "kind": "decision_window",
        "object_id": owner,
        "instrument_id": "TEST:DECISION_ALERT",
        "occurred_at": end if overdue else checked,
        "severity": severity,
        "state": "waiting" if waiting else "active",
        "reason_code": reason,
        "message": "原窗口登记需要核对。",
        "suggested_action": "核对原始窗口；不延长截止或补造订单。",
        "attempt": None,
        "source_status": source,
        "recovery": None,
        "confirmation": None,
        "account_job": None,
        "comparison_job": None,
        "prediction": None,
        "decision_window": {
            "account_id": owner,
            "window_id": f"{number + 100:064x}",
            "resume_fact_id": f"{number + 200:064x}",
            "release_id": f"20000000-0000-4000-8000-{number:012x}",
            "decision_close": NOW - timedelta(hours=2),
            "window_start": NOW - timedelta(hours=1),
            "window_end": end,
            "opens_at": NOW + timedelta(hours=5),
            "execution_closes_at": NOW + timedelta(hours=8),
            "last_checked_at": checked,
            "next_check_at": NOW - timedelta(hours=1)
            if source == "waiting"
            else min(NOW - timedelta(minutes=40), end)
            if source in {"waiting_input", "blocked"}
            else None,
            "successor_missing": gap or source in {"submitted", "no_trade"},
        },
    }


def page(rows, *, cursor=None):
    return attention_page(rows, scope="fixture", status="all", limit=1, now=NOW, cursor=cursor)


@pytest.mark.parametrize(
    "source,waiting,overdue,gap",
    [
        ("waiting_input", True, False, False),
        ("blocked", True, False, False),
        ("blocked", False, False, False),
        ("waiting_input", False, False, False),
        ("waiting", False, True, False),
        ("blocked", False, True, False),
        ("waiting_input", False, True, False),
        ("missed", False, False, False),
        ("missed", False, False, True),
        ("submitted", False, False, True),
        ("no_trade", False, False, True),
    ],
)
def test_exact_current_diagnostic_does_not_claim_attempt_recovery_or_financial_result(
    source, waiting, overdue, gap
):
    item = page([window_record(source=source, waiting=waiting, overdue=overdue, gap=gap)])["items"][
        0
    ]
    assert item["attempt"] is None and item["recovery"] is None
    assert item["object_id"] == item["decision_window"]["account_id"]
    assert item["source_status"] == source
    assert "order_id" not in item["decision_window"]


def test_registered_validity_may_expire_before_original_window_end():
    row = window_record(source="missed")
    row["decision_window"]["window_end"] = NOW + timedelta(hours=1)
    assert page([row])["counts"]["active"] == 1


def test_future_original_execution_and_retry_plans_are_not_observed_future_facts():
    row = window_record()
    row["decision_window"]["next_check_at"] = NOW + timedelta(minutes=15)
    assert page([row])["items"][0]["decision_window"]["next_check_at"].endswith("Z")


@pytest.mark.parametrize(
    "field,value",
    [
        ("account_id", "30000000-0000-4000-8000-000000000001"),
        ("window_id", "f" * 64),
        ("resume_fact_id", "e" * 64),
        ("release_id", "30000000-0000-4000-8000-000000000002"),
        ("decision_close", NOW - timedelta(hours=3)),
        ("window_start", NOW - timedelta(hours=1, minutes=1)),
        ("window_end", NOW + timedelta(hours=2)),
        ("opens_at", NOW + timedelta(hours=6)),
        ("execution_closes_at", NOW + timedelta(hours=9)),
        ("last_checked_at", NOW - timedelta(minutes=46)),
        ("next_check_at", NOW + timedelta(minutes=15)),
        ("successor_missing", True),
    ],
)
def test_every_window_subject_field_is_bound_to_fixed_pagination(field, value):
    # A terminal missed result permits successor_missing; its original observed
    # clock stays before the altered future deadline/execution plans.
    row = window_record(source="missed") if field == "successor_missing" else window_record()
    rows = [row, window_record(2)]
    first = page(rows)
    row["decision_window"][field] = value
    if field == "account_id":
        row["object_id"] = value
    if field == "last_checked_at":
        row["occurred_at"] = value
    with pytest.raises(alert_pages.AlertPageError) as caught:
        page(rows, cursor=first["next_cursor"])
    assert caught.value.code == "ALERTS_CONTEXT_CHANGED"


@pytest.mark.parametrize(
    "change",
    [
        {"decision_window": None},
        {"prediction": {}},
        {"account_job": {}},
        {"comparison_job": {}},
        {"confirmation": {}},
        {"attempt": 1},
        {"state": "recovered"},
        {"state": "closed"},
        {"object_id": "30000000-0000-4000-8000-000000000001"},
        {"source_status": "succeeded"},
        {"source_status": "coverage_missing"},
        {"reason_code": "WINDOW_EXPIRED"},
        {"reason_code": "DECISION_WAITING_INPUT"},
        {"severity": "warning"},
        {"instrument_id": None},
        {"recovery": {"attempt": 2, "occurred_at": NOW, "message": "not verified recovery"}},
    ],
)
def test_window_cannot_be_misrepresented_as_a_task_or_financial_outcome(change):
    row = window_record()
    row.update(change)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


@pytest.mark.parametrize(
    "change",
    [
        {"window_id": "A" * 64},
        {"resume_fact_id": None},
        {"release_id": "bad"},
        {"last_checked_at": None},
        {"next_check_at": None},
        {"next_check_at": NOW - timedelta(minutes=45)},
        {"next_check_at": NOW + timedelta(hours=2)},
        {"successor_missing": 1},
        {"successor_missing": True},
        {"window_start": NOW + timedelta(hours=2)},
        {"opens_at": NOW},
        {"execution_closes_at": NOW + timedelta(hours=4)},
        {"raw_reason": "PRIVATE_REASON"},
        {"order_id": "f" * 64},
    ],
)
def test_subject_identity_chronology_nullable_checks_and_extra_fields_are_strict(change):
    row = window_record()
    row["decision_window"].update(change)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


@pytest.mark.parametrize("source", ["waiting", "blocked", "waiting_input"])
def test_derived_overdue_is_exclusive_end_and_not_a_written_missed_event(source):
    row = window_record(source=source, overdue=True)
    assert AlertItem.model_validate(row).occurred_at == row["decision_window"]["window_end"]
    row["occurred_at"] -= timedelta(microseconds=1)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


@pytest.mark.parametrize("source", ["blocked", "waiting_input"])
def test_checked_at_end_cannot_stay_active_even_for_a_derived_notice(source):
    row = window_record(source=source, overdue=True)
    row["decision_window"]["last_checked_at"] = row["decision_window"]["window_end"]
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


@pytest.mark.parametrize("source", ["submitted", "no_trade"])
def test_successor_gap_does_not_have_an_invented_independent_detection_time(source):
    row = window_record(source=source)
    assert page([row])["items"][0]["occurred_at"] == row["decision_window"][
        "last_checked_at"
    ].isoformat().replace("+00:00", "Z")
    row["decision_window"]["successor_missing"] = False
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


@pytest.mark.parametrize(
    "field",
    [
        "decision_close",
        "window_start",
        "window_end",
        "opens_at",
        "execution_closes_at",
        "last_checked_at",
        "next_check_at",
    ],
)
def test_every_public_window_clock_requires_utc_not_just_awareness(field):
    row = window_record()
    row["decision_window"][field] = row["decision_window"][field].astimezone(
        timezone(timedelta(hours=8))
    )
    with pytest.raises(ValueError, match="Invalid alert clock"):
        page([row])


def test_new_subject_and_source_vocabulary_cannot_be_attached_to_an_old_kind():
    row = window_record()
    row.update(kind="market_research", reason_code="PROCESSING_FAILED", source_status="failed")
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


def test_cursor_cutoff_rejects_later_reference_checks_without_rejecting_future_plans():
    rows = [window_record(), window_record(2)]
    first = page(rows)
    cursor = alert_pages.decode_cursor(
        first["next_cursor"], scope="fixture", status="all", limit=1, now=NOW
    )
    cursor = cursor.model_copy(update={"checked_at": NOW - timedelta(minutes=50)})
    with pytest.raises(alert_pages.AlertPageError) as caught:
        page(rows, cursor=alert_pages.encode_cursor(cursor))
    assert caught.value.code == "ALERTS_CURSOR_INVALID"
