"""Comparison heads and immutable evaluation revisions share one readonly snapshot."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone

import pytest
from attention_fixtures import attention_page
from pydantic import ValidationError

from laicai.platform import alert_pages
from laicai.platform.alert_schemas import AlertItem

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)


def comparison_record(number=1, *, state="active"):
    owner = f"10000000-0000-4000-8000-{number:012x}"
    side = {
        "current_revision": 12,
        "last_seen_revision": 10,
        "current_valuation_sequence": 90,
        "last_seen_valuation_sequence": 70,
        "valuation_checked_at": NOW - timedelta(minutes=30),
    }
    return {
        "id": f"{number:064x}",
        "kind": "account_comparison",
        "object_id": owner,
        "instrument_id": "TEST:EXTENDED_ALERT",
        "occurred_at": NOW - timedelta(hours=1),
        "severity": "info" if state == "waiting" else "error",
        "state": state,
        "reason_code": "COMPARISON_WAITING_INPUT"
        if state == "waiting"
        else "COMPARISON_CHECK_BLOCKED",
        "message": "当前对比检查等待依据。",
        "suggested_action": "查看双方版本和估值水位，不推断报告已更新。",
        "attempt": None,
        "source_status": "blocked",
        "recovery": None,
        "confirmation": None,
        "account_job": None,
        "prediction": None,
        "comparison_job": {
            "account_id": owner,
            "currency": "CNY",
            "next_check_at": NOW + timedelta(minutes=15),
            "strategy": deepcopy(side),
            "benchmark": {
                **side,
                "current_valuation_sequence": 101,
                "last_seen_valuation_sequence": 81,
            },
        },
    }


def prediction_record(number=100, *, state="active", issue_status="anomalous", pending=False):
    release = f"20000000-0000-4000-8000-{number:012x}"
    occurred = NOW - timedelta(hours=1)
    evaluation = {
        "evaluation_id": f"{number + 1000:064x}",
        "version": 2,
        "status": issue_status,
        "evaluated_at": occurred,
        "recorded_at": occurred,
    }
    issue = {key: value for key, value in evaluation.items() if key != "evaluated_at"}
    recovery = None
    if state == "recovered":
        # Equal real timestamps are legitimate; immutable version order is proof.
        evaluation = {
            **evaluation,
            "evaluation_id": f"{number + 2000:064x}",
            "version": 3,
            "status": "evaluated",
        }
        recovery = {key: evaluation[key] for key in ("evaluation_id", "version", "recorded_at")}
    if pending:
        state, evaluation, issue = "waiting", None, None
    elif issue_status == "missing" and state != "recovered":
        state = "waiting"
    return {
        "id": f"{number:064x}",
        "kind": "prediction_maturity",
        "object_id": release,
        "instrument_id": "TEST:EXTENDED_ALERT",
        "occurred_at": occurred,
        "severity": "info" if pending or issue_status == "missing" else "error",
        "state": state,
        "reason_code": "PREDICTION_EVALUATION_PENDING"
        if pending
        else "PREDICTION_EVIDENCE_MISSING"
        if issue_status == "missing"
        else "PREDICTION_EVALUATION_ANOMALOUS",
        "message": "评估状态需要核对。",
        "suggested_action": "只核对已存评估版本，不将修订解释为预测命中。",
        "attempt": None,
        "source_status": "awaiting_evaluation" if pending else evaluation["status"],
        "recovery": None,
        "confirmation": None,
        "account_job": None,
        "comparison_job": None,
        "prediction": {
            "prediction_id": f"{number + 3000:064x}",
            "release_id": release,
            "prediction_kind": "formal",
            "matures_at": NOW - timedelta(hours=2),
            "evaluation": evaluation,
            "issue": issue,
            "revision_recovery": recovery,
        },
    }


def page(rows, *, status="all", limit=1, cursor=None):
    return attention_page(rows, scope="fixture", status=status, limit=limit, now=NOW, cursor=cursor)


@pytest.mark.parametrize("state", ["active", "waiting"])
def test_comparison_newer_source_checks_do_not_make_a_new_comparison_report(state):
    item = page([comparison_record(state=state)])["items"][0]
    assert item["attempt"] is None and item["recovery"] is None
    assert item["comparison_job"]["strategy"]["valuation_checked_at"] > item["occurred_at"]
    assert item["comparison_job"]["strategy"]["current_valuation_sequence"] == 90
    assert item["comparison_job"]["benchmark"]["current_valuation_sequence"] == 101


@pytest.mark.parametrize("status", ["missing", "anomalous"])
def test_equal_clock_higher_version_is_valid_prediction_revision_recovery(status):
    item = page([prediction_record(state="recovered", issue_status=status)])["items"][0]
    subject = item["prediction"]
    assert subject["revision_recovery"]["recorded_at"] == subject["issue"]["recorded_at"]
    assert subject["revision_recovery"]["version"] > subject["issue"]["version"]
    assert item["recovery"] is None and item["attempt"] is None


def test_due_prediction_without_persisted_evaluation_is_a_derived_wait():
    item = page([prediction_record(pending=True)])["items"][0]
    assert item["source_status"] == "awaiting_evaluation"
    assert item["prediction"]["evaluation"] is None
    assert item["prediction"]["issue"] is None


def test_old_pending_revision_can_be_waiting_after_original_due_time():
    row = prediction_record(pending=True)
    row["prediction"]["evaluation"] = {
        "evaluation_id": "a" * 64,
        "version": 1,
        "status": "pending",
        "evaluated_at": NOW - timedelta(hours=3),
        "recorded_at": NOW - timedelta(hours=3),
    }
    assert page([row])["counts"]["waiting"] == 1


@pytest.mark.parametrize("side", ["strategy", "benchmark"])
@pytest.mark.parametrize(
    "field,value",
    [
        ("current_revision", 13),
        ("last_seen_revision", 9),
        ("current_valuation_sequence", 110),
        ("last_seen_valuation_sequence", 60),
        ("valuation_checked_at", NOW - timedelta(minutes=20)),
    ],
)
def test_every_comparison_side_fact_invalidates_old_cursor(side, field, value):
    rows = [comparison_record(), prediction_record()]
    first = page(rows)
    rows[0]["comparison_job"][side][field] = value
    with pytest.raises(alert_pages.AlertPageError) as caught:
        page(rows, cursor=first["next_cursor"])
    assert caught.value.code == "ALERTS_CONTEXT_CHANGED"


@pytest.mark.parametrize(
    "field,value",
    [
        ("prediction_id", "f" * 64),
        ("prediction_kind", "backfill"),
        ("matures_at", NOW - timedelta(hours=3)),
    ],
)
def test_prediction_identity_and_maturity_are_cursor_bound(field, value):
    rows = [comparison_record(), prediction_record(state="recovered")]
    first = page(rows)
    rows[1]["prediction"][field] = value
    with pytest.raises(alert_pages.AlertPageError) as caught:
        page(rows, cursor=first["next_cursor"])
    assert caught.value.status == 409


@pytest.mark.parametrize("subject", ["issue", "evaluation", "revision_recovery"])
def test_each_prediction_version_reference_is_cursor_bound(subject):
    rows = [comparison_record(), prediction_record(state="recovered")]
    first = page(rows)
    value = rows[1]["prediction"]
    if subject == "issue":
        value[subject]["evaluation_id"] = "f" * 64
    else:
        value["evaluation"]["evaluation_id"] = "e" * 64
        value["revision_recovery"]["evaluation_id"] = "e" * 64
    with pytest.raises(alert_pages.AlertPageError) as caught:
        page(rows, cursor=first["next_cursor"])
    assert caught.value.status == 409


@pytest.mark.parametrize("kind", ["comparison", "prediction"])
def test_backdated_cursor_cannot_claim_later_observed_nested_clocks(kind):
    row = comparison_record() if kind == "comparison" else prediction_record(state="recovered")
    rows = [row, comparison_record(2)]
    if kind == "prediction":
        subject = row["prediction"]
        for name in ("evaluation", "revision_recovery"):
            subject[name]["recorded_at"] = NOW - timedelta(minutes=20)
        subject["evaluation"]["evaluated_at"] = NOW - timedelta(minutes=20)
    first = page(rows)
    cursor = alert_pages.decode_cursor(
        first["next_cursor"], scope="fixture", status="all", limit=1, now=NOW
    )
    # Keep digest valid while backdating only the advertised cut-off.
    cursor = cursor.model_copy(update={"checked_at": NOW - timedelta(minutes=40)})
    with pytest.raises(alert_pages.AlertPageError) as caught:
        page(rows, cursor=alert_pages.encode_cursor(cursor))
    assert caught.value.code == "ALERTS_CURSOR_INVALID"


@pytest.mark.parametrize(
    "change",
    [
        {"attempt": 1},
        {"recovery": {"attempt": 2, "occurred_at": NOW, "message": "not a revision"}},
        {"state": "closed"},
        {"source_status": "succeeded"},
        {"prediction": None},
        {"comparison_job": {}},
        {"account_job": {}},
        {"confirmation": {}},
        {"object_id": "30000000-0000-4000-8000-000000000001"},
        {"reason_code": "COMPARISON_CHECK_BLOCKED"},
        {"severity": "info"},
    ],
)
def test_prediction_cannot_be_misrepresented_as_task_execution(change):
    row = prediction_record()
    row.update(change)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


@pytest.mark.parametrize(
    "change",
    [
        {"evaluation_id": "bad"},
        {"evaluation_id": f"{1100:064x}"},
        {"version": 2},
        {"version": True},
        {"version": 0},
        {"version": 9007199254740992},
        {"recorded_at": NOW - timedelta(hours=2)},
    ],
)
def test_revision_recovery_requires_exact_current_later_ordinal_reference(change):
    row = prediction_record(state="recovered")
    row["prediction"]["revision_recovery"].update(change)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


@pytest.mark.parametrize(
    "change",
    [
        {"state": "recovered"},
        {"attempt": 1},
        {"comparison_job": None},
        {"prediction": {}},
        {"source_status": "ready"},
        {"reason_code": "INPUT_NOT_READY"},
        {"object_id": "30000000-0000-4000-8000-000000000001"},
    ],
)
def test_comparison_does_not_invent_history_or_hide_a_wrong_owner(change):
    row = comparison_record()
    row.update(change)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


def test_incomplete_comparison_is_not_ordinary_evidence_waiting():
    row = comparison_record(state="waiting")
    row["source_status"] = "incomplete"
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


@pytest.mark.parametrize("side", ["strategy", "benchmark"])
@pytest.mark.parametrize(
    "change",
    [
        {"last_seen_revision": 13},
        {"last_seen_valuation_sequence": 999},
        {"current_revision": True},
        {"current_valuation_sequence": -1},
        {"last_seen_revision": None},
        {"raw_price": "never public"},
    ],
)
def test_comparison_side_heads_and_extra_fields_are_strict(side, change):
    row = comparison_record()
    row["comparison_job"][side].update(change)
    with pytest.raises(ValidationError):
        AlertItem.model_validate(row)


@pytest.mark.parametrize("kind", ["comparison", "prediction"])
@pytest.mark.parametrize(
    "clock", [NOW + timedelta(seconds=1), NOW.astimezone(timezone(timedelta(hours=8)))]
)
def test_observed_nested_clocks_cannot_be_future_or_non_utc(kind, clock):
    row = comparison_record() if kind == "comparison" else prediction_record(state="recovered")
    if kind == "comparison":
        row["comparison_job"]["benchmark"]["valuation_checked_at"] = clock
    else:
        row["prediction"]["evaluation"].update(evaluated_at=clock, recorded_at=clock)
        row["prediction"]["revision_recovery"]["recorded_at"] = clock
    with pytest.raises(ValueError, match="Invalid alert clock"):
        page([row])


def test_open_filter_keeps_complete_counts_and_uses_one_snapshot():
    rows = [
        comparison_record(),
        comparison_record(2, state="waiting"),
        prediction_record(state="recovered"),
    ]
    first = page(rows, status="active")
    second = page(rows, status="active", cursor=first["next_cursor"])
    assert first["counts"] == {"active": 1, "waiting": 1, "recovered": 1, "closed": 0}
    assert second["counts"] == first["counts"]
    assert first["filtered_count"] == 2 and second["next_cursor"] is None
    assert second["checked_at"] == first["checked_at"]
