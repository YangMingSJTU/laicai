"""Comparison/prediction HTTP boundaries: in-memory dependencies, never storage."""

from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
from uuid import UUID

import pytest
from sqlalchemy.exc import OperationalError
from test_account_job_alert_routes import diagnostic
from test_alert_routes import NOW, PATH, PRIVATE, alert, confirmation, fail
from test_alert_routes import api as api_fixture

from laicai.platform import alerts, comparison_alerts, prediction_alerts

api = api_fixture
COVERAGE = [
    "market_research",
    "registered_observation",
    "backtest",
    "order_confirmation",
    "corporate_action",
    "account_valuation",
    "account_comparison",
    "prediction_maturity",
    "decision_window",
]


def comparison_record(number=100, *, scope="real", state="active", incomplete=False):
    item = alert(number, scope=scope, kind="account_comparison")
    item.update(
        state=state,
        severity="info" if state == "waiting" else "error",
        reason_code="COMPARISON_WAITING_INPUT"
        if state == "waiting"
        else "COMPARISON_CHECK_BLOCKED",
        source_status="incomplete" if incomplete else "blocked",
        attempt=None,
        recovery=None,
        confirmation=None,
        account_job=None,
        prediction=None,
        message="最近检查：收益对比等待日历输入。"
        if state == "waiting"
        else "最近检查：收益对比处理受到阻断。",
        suggested_action="核对双方估值与固定报告，不推断历史恢复或当前报告就绪。",
        comparison_job={
            "account_id": item["object_id"],
            "currency": "CNY",
            "next_check_at": NOW + timedelta(minutes=15),
            "strategy": {
                "current_revision": 12,
                "last_seen_revision": 10,
                "current_valuation_sequence": 30,
                "last_seen_valuation_sequence": 20,
                "valuation_checked_at": NOW - timedelta(minutes=2),
            },
            "benchmark": {
                "current_revision": 8,
                "last_seen_revision": 7,
                "current_valuation_sequence": 40,
                "last_seen_valuation_sequence": 11,
                "valuation_checked_at": NOW - timedelta(minutes=1),
            },
        },
    )
    return item


def prediction_record(
    number=200,
    *,
    scope="real",
    source="awaiting_evaluation",
    issue_status="missing",
    equal_clock=False,
):
    item = alert(number, scope=scope, kind="prediction_maturity")
    occurred = item["occurred_at"]
    recovery = source == "evaluated"
    issue_kind = issue_status if recovery else source
    waiting = source in {"awaiting_evaluation", "missing"}
    state = "recovered" if recovery else "waiting" if waiting else "active"
    reason = (
        "PREDICTION_EVALUATION_PENDING"
        if source == "awaiting_evaluation"
        else "PREDICTION_EVIDENCE_MISSING"
        if issue_kind == "missing"
        else "PREDICTION_EVALUATION_ANOMALOUS"
    )
    evaluation, issue, revision_recovery = None, None, None
    if source != "awaiting_evaluation":
        issue = {
            "evaluation_id": f"{number:064x}",
            "version": 1,
            "recorded_at": occurred,
            "status": issue_kind,
        }
        recorded = occurred if not recovery or equal_clock else NOW - timedelta(seconds=30)
        evaluation = {
            "evaluation_id": f"{number + 10000 if recovery else number:064x}",
            "version": 2 if recovery else 1,
            "recorded_at": recorded,
            "evaluated_at": recorded,
            "status": source,
        }
        if recovery:
            revision_recovery = {
                key: evaluation[key] for key in ("evaluation_id", "version", "recorded_at")
            }
    item.update(
        state=state,
        severity="info" if reason != "PREDICTION_EVALUATION_ANOMALOUS" else "error",
        reason_code=reason,
        source_status=source,
        attempt=None,
        recovery=None,
        confirmation=None,
        account_job=None,
        comparison_job=None,
        message="原预测已到期，查看评估证据与修订。",
        suggested_action="评估依据修订不代表预测命中，不等于账户收益或任务尝试恢复。",
        prediction={
            "prediction_id": sha256(f"prediction:{number}".encode()).hexdigest(),
            "release_id": item["object_id"],
            "prediction_kind": "formal",
            "matures_at": NOW - timedelta(minutes=20),
            "evaluation": evaluation,
            "issue": issue,
            "revision_recovery": revision_recovery,
        },
    )
    return item


def mixed(api, *, scope="real"):
    api.rows[:] = [
        alert(1, scope=scope),
        alert(2, scope=scope, kind="registered_observation", state="recovered"),
        alert(3, scope=scope, kind="backtest", state="closed"),
    ]
    api.confirmation_rows[:] = [
        confirmation(4, scope=scope, state="waiting"),
        confirmation(5, scope=scope),
        confirmation(6, scope=scope, state="recovered", role="benchmark"),
    ]
    api.account_job_rows[:] = [
        diagnostic(7, scope=scope),
        diagnostic(8, scope=scope, kind="account_valuation", state="active", role="benchmark"),
    ]
    api.comparison_rows[:] = [
        comparison_record(100, scope=scope),
        comparison_record(101, scope=scope, state="waiting"),
    ]
    api.prediction_rows[:] = [
        prediction_record(200, scope=scope),
        prediction_record(201, scope=scope, source="missing"),
        prediction_record(202, scope=scope, source="anomalous"),
        prediction_record(203, scope=scope, source="evaluated"),
    ]


@pytest.mark.parametrize("scope", ["real", "fixture"])
@pytest.mark.parametrize("status", ["active", "all"])
def test_prior_eight_nonempty_kinds_share_snapshot_with_new_coverage(api, scope, status):
    mixed(api, scope=scope)
    response = api.client.get(PATH, params={"scope": scope, "status": status})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["coverage"] == COVERAGE and body["checked_at"] == NOW.isoformat().replace(
        "+00:00", "Z"
    )
    assert body["counts"] == {"active": 5, "waiting": 5, "recovered": 3, "closed": 1}
    assert body["filtered_count"] == (14 if status == "all" else 10)
    assert len(body["items"]) == body["filtered_count"] and body["next_cursor"] is None
    assert {item["kind"] for item in body["items"]} == (
        set(COVERAGE) - {"decision_window"}
        if status == "all"
        else set(COVERAGE) - {"registered_observation", "backtest", "decision_window"}
    )
    if status == "active":
        assert not any(item["state"] in {"recovered", "closed"} for item in body["items"])
    for item in body["items"]:
        assert (item["comparison_job"] is not None) == (item["kind"] == "account_comparison")
        assert (item["prediction"] is not None) == (item["kind"] == "prediction_maturity")
    for reader in (
        api.reader,
        api.confirmation_reader,
        api.account_job_reader,
        api.comparison_reader,
        api.prediction_reader,
    ):
        reader.assert_called_once_with(api.session, scope=scope, checked_at=NOW)
    assert api.events.count({"isolation_level": "REPEATABLE READ"}) == 1
    assert api.events.count("begin") == 1 and api.events.count("SET TRANSACTION READ ONLY") == 1
    assert api.events.index("SET TRANSACTION READ ONLY") < api.events.index("SELECT 1")
    positions = [
        api.events.index((name, scope, NOW))
        for name in (
            "load_alerts",
            "load_confirmations",
            "load_account_jobs",
            "load_comparisons",
            "load_predictions",
        )
    ]
    assert positions == sorted(positions) and min(positions) > api.events.index("SELECT 1")
    api.engine.connect.assert_called_once()
    api.session_factory.assert_called_once_with(api.connection, autoflush=False)
    api.session.flush.assert_not_called()
    api.session.commit.assert_not_called()


@pytest.mark.parametrize("status,count,pages", [("all", 14, 5), ("active", 10, 4)])
def test_new_sources_paginate_with_legacy_tasks_without_mixed_context_or_double_counts(
    api, status, count, pages
):
    mixed(api)
    received, cursor, clock = [], None, None
    for _ in range(pages):
        query = {"status": status, "limit": 3}
        if cursor is not None:
            query["cursor"] = cursor
        response = api.client.get(PATH, params=query)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["coverage"] == COVERAGE
        assert body["counts"] == {"active": 5, "waiting": 5, "recovered": 3, "closed": 1}
        assert body["filtered_count"] == count
        clock = body["checked_at"] if clock is None else clock
        assert body["checked_at"] == clock
        received.extend(body["items"])
        cursor = body["next_cursor"]
    assert cursor is None and len(received) == len({item["id"] for item in received}) == count
    all_rows = (
        api.rows
        + api.confirmation_rows
        + api.account_job_rows
        + api.comparison_rows
        + api.prediction_rows
    )
    expected = sorted(
        [item for item in all_rows if status == "all" or item["state"] in {"active", "waiting"}],
        key=lambda item: (item["occurred_at"], item["id"]),
        reverse=True,
    )
    assert [item["id"] for item in received] == [item["id"] for item in expected]


@pytest.mark.parametrize("side", ["strategy", "benchmark"])
@pytest.mark.parametrize(
    "field,value",
    [
        ("current_revision", 13),
        ("last_seen_revision", 6),
        ("current_valuation_sequence", 41),
        ("last_seen_valuation_sequence", 10),
        ("valuation_checked_at", NOW - timedelta(seconds=10)),
        ("valuation_checked_at", None),
    ],
)
def test_each_nested_comparison_side_metadata_change_invalidates_the_page_context(
    api, side, field, value
):
    api.comparison_rows[:] = [comparison_record()]
    first = api.client.get(PATH, params={"status": "all", "limit": 1})
    assert first.status_code == 200, first.text
    cursor = first.json()["next_cursor"]
    api.comparison_rows[0]["comparison_job"][side][field] = value
    fail(
        api.client.get(PATH, params={"status": "all", "limit": 1, "cursor": cursor}),
        409,
        "ALERTS_CONTEXT_CHANGED",
    )


@pytest.mark.parametrize(
    "field,value", [("currency", "USD"), ("next_check_at", NOW + timedelta(minutes=16))]
)
def test_comparison_subject_or_future_plan_change_cannot_mix_existing_cursor(api, field, value):
    api.comparison_rows[:] = [comparison_record()]
    first = api.client.get(PATH, params={"status": "all", "limit": 1})
    assert first.status_code == 200, first.text
    api.comparison_rows[0]["comparison_job"][field] = value
    fail(
        api.client.get(
            PATH, params={"status": "all", "limit": 1, "cursor": first.json()["next_cursor"]}
        ),
        409,
        "ALERTS_CONTEXT_CHANGED",
    )


@pytest.mark.parametrize(
    "change",
    [
        "prediction_id",
        "prediction_kind",
        "matures_at",
        "evaluated_at",
        "revision_version",
        "release_owner",
    ],
)
def test_nested_prediction_references_and_equal_clock_revision_changes_invalidate_cursor(
    api, change
):
    item = prediction_record(source="evaluated", equal_clock=True)
    api.prediction_rows[:] = [item]
    first = api.client.get(PATH, params={"status": "all", "limit": 1})
    assert first.status_code == 200, first.text
    subject = item["prediction"]
    if change == "prediction_id":
        subject["prediction_id"] = "f" * 64
    elif change == "prediction_kind":
        subject["prediction_kind"] = "backfill"
    elif change == "matures_at":
        subject["matures_at"] -= timedelta(seconds=1)
    elif change == "evaluated_at":
        subject["evaluation"]["evaluated_at"] -= timedelta(seconds=1)
    elif change == "revision_version":
        subject["evaluation"]["version"] = subject["revision_recovery"]["version"] = 3
    else:
        subject["release_id"] = item["object_id"] = str(UUID(int=900))
    fail(
        api.client.get(
            PATH, params={"status": "all", "limit": 1, "cursor": first.json()["next_cursor"]}
        ),
        409,
        "ALERTS_CONTEXT_CHANGED",
    )


@pytest.mark.parametrize("issue_status", ["missing", "anomalous"])
@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_equal_real_timestamps_can_recover_by_ordinal_evaluation_revision_not_attempt(
    api, issue_status, scope
):
    api.rows.clear()
    item = prediction_record(
        scope=scope, source="evaluated", issue_status=issue_status, equal_clock=True
    )
    api.prediction_rows[:] = [item]
    response = api.client.get(PATH, params={"scope": scope, "status": "all"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["counts"] == {"active": 0, "waiting": 0, "recovered": 1, "closed": 0}
    actual = body["items"][0]
    assert actual["attempt"] is actual["recovery"] is None
    subject = actual["prediction"]
    assert subject["issue"]["recorded_at"] == subject["revision_recovery"]["recorded_at"]
    assert subject["revision_recovery"]["version"] > subject["issue"]["version"]
    active = api.client.get(PATH, params={"scope": scope, "status": "active"})
    assert active.status_code == 200, active.text
    assert active.json()["counts"] == body["counts"]
    assert active.json()["items"] == [] and active.json()["filtered_count"] == 0


def test_include_recovered_false_is_not_an_invented_query_parameter(api):
    fail(api.client.get(PATH, params={"includeRecovered": "false"}), 400, "ALERTS_QUERY_INVALID")
    for reader in (
        api.reader,
        api.confirmation_reader,
        api.account_job_reader,
        api.comparison_reader,
        api.prediction_reader,
    ):
        reader.assert_not_called()
    api.engine.connect.assert_not_called()


@pytest.mark.parametrize(
    "name,error_type",
    [
        ("comparison_reader", comparison_alerts.ComparisonScopeRejected),
        ("prediction_reader", prediction_alerts.PredictionScopeRejected),
    ],
)
def test_new_fixture_gate_403_is_not_swallowed_or_partial_legacy_success(api, name, error_type):
    api.rows[:] = [alert(scope="fixture")]
    error = error_type()
    error.args = (PRIVATE,)
    getattr(api, name).side_effect = error
    fail(
        api.client.get(PATH, params={"scope": "fixture"}), 403, "ALERTS_FIXTURE_ISOLATION_REQUIRED"
    )
    api.reader.assert_called_once_with(api.session, scope="fixture", checked_at=NOW)
    getattr(api, name).assert_called_once_with(api.session, scope="fixture", checked_at=NOW)
    if name == "comparison_reader":
        api.prediction_reader.assert_not_called()
    assert api.events[-1] == "close"


@pytest.mark.parametrize("name", ["comparison_reader", "prediction_reader"])
@pytest.mark.parametrize("failure", ["sql", "invalid", "value", "os"])
def test_new_query_failures_are_static_503_and_never_return_partial_prior_sources(
    api, name, failure
):
    errors = {
        "sql": OperationalError("SELECT private-query", {}, Exception(PRIVATE)),
        "invalid": alerts.AlertsInvalid(),
        "value": ValueError(PRIVATE),
        "os": OSError(PRIVATE),
    }
    getattr(api, name).side_effect = errors[failure]
    fail(api.client.get(PATH, params={"status": "all"}), 503, "ALERTS_STORAGE_UNAVAILABLE")
    api.reader.assert_called_once()
    assert api.events[-1] == "close"
    api.session.flush.assert_not_called()
    api.session.commit.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        "no_subject",
        "wrong_kind",
        "legacy_reason",
        "private_reason",
        "extra_private",
        "wrong_owner",
        "future_source",
        "non_utc_source",
        "unsafe_head",
        "backward_head",
        "incomplete_wait",
        "unexpected_recovery",
    ],
)
def test_malformed_comparison_does_not_fall_back_to_research_or_echo_bad_source(api, change):
    item = comparison_record()
    subject = item["comparison_job"]
    if change == "no_subject":
        item["comparison_job"] = None
    elif change == "wrong_kind":
        item["kind"] = "market_research"
    elif change == "legacy_reason":
        item["reason_code"] = "PROCESSING_FAILED"
    elif change == "private_reason":
        item["reason_code"] = PRIVATE
    elif change == "extra_private":
        subject["raw_error"] = PRIVATE
    elif change == "wrong_owner":
        subject["account_id"] = str(UUID(int=999))
    elif change == "future_source":
        subject["benchmark"]["valuation_checked_at"] = NOW + timedelta(microseconds=1)
    elif change == "non_utc_source":
        subject["strategy"]["valuation_checked_at"] = "2026-10-12T19:00:00+08:00"
    elif change == "unsafe_head":
        subject["strategy"]["current_valuation_sequence"] = 2**53
    elif change == "backward_head":
        subject["benchmark"]["last_seen_revision"] = 9
    elif change == "incomplete_wait":
        item.update(
            source_status="incomplete",
            state="waiting",
            severity="info",
            reason_code="COMPARISON_WAITING_INPUT",
        )
    else:
        item["recovery"] = {"occurred_at": NOW, "attempt": 2, "message": "不得伪造恢复"}
    api.comparison_rows[:] = [item]
    fail(api.client.get(PATH), 503, "ALERTS_STORAGE_UNAVAILABLE")


@pytest.mark.parametrize(
    "change",
    [
        "no_subject",
        "wrong_kind",
        "legacy_reason",
        "private_reason",
        "extra_private",
        "wrong_release",
        "future_maturity",
        "future_evaluation",
        "non_utc_issue",
        "unsafe_version",
        "backward_revision",
        "different_recovery_id",
        "mismatched_issue",
        "pending_after_maturity",
        "top_attempt",
        "top_recovery",
        "cross_subject",
    ],
)
def test_malformed_prediction_is_unavailable_not_research_fallback_or_partial_success(api, change):
    item = prediction_record(source="evaluated", equal_clock=True)
    subject = item["prediction"]
    if change == "no_subject":
        item["prediction"] = None
    elif change == "wrong_kind":
        item["kind"] = "registered_observation"
    elif change == "legacy_reason":
        item["reason_code"] = "PROCESSING_FAILED"
    elif change == "private_reason":
        item["reason_code"] = PRIVATE
    elif change == "extra_private":
        subject["raw_error"] = PRIVATE
    elif change == "wrong_release":
        subject["release_id"] = str(UUID(int=999))
    elif change == "future_maturity":
        subject["matures_at"] = NOW + timedelta(seconds=1)
    elif change == "future_evaluation":
        subject["evaluation"]["evaluated_at"] = NOW + timedelta(microseconds=1)
    elif change == "non_utc_issue":
        subject["issue"]["recorded_at"] = (
            item["occurred_at"].isoformat().replace("+00:00", "+08:00")
        )
    elif change == "unsafe_version":
        subject["evaluation"]["version"] = subject["revision_recovery"]["version"] = 2**53
    elif change == "backward_revision":
        subject["revision_recovery"]["version"] = subject["evaluation"]["version"] = 1
    elif change == "different_recovery_id":
        subject["revision_recovery"]["evaluation_id"] = "e" * 64
    elif change == "mismatched_issue":
        subject["issue"]["recorded_at"] -= timedelta(seconds=1)
    elif change == "pending_after_maturity":
        subject["evaluation"]["status"] = "pending"
    elif change == "top_attempt":
        item["attempt"] = 1
    elif change == "top_recovery":
        item["recovery"] = {"occurred_at": NOW, "attempt": 2, "message": "不得伪造任务恢复"}
    else:
        item["comparison_job"] = comparison_record()["comparison_job"]
    api.prediction_rows[:] = [item]
    fail(api.client.get(PATH, params={"status": "all"}), 503, "ALERTS_STORAGE_UNAVAILABLE")


@pytest.mark.parametrize("field", ["comparison_job", "prediction"])
def test_legacy_task_cannot_smuggle_new_subject_or_cause_under_old_kind(api, field):
    api.rows[0][field] = deepcopy(
        comparison_record()[field] if field == "comparison_job" else prediction_record()[field]
    )
    fail(api.client.get(PATH), 503, "ALERTS_STORAGE_UNAVAILABLE")


@pytest.mark.parametrize("kind", ["comparison", "prediction"])
def test_new_scope_identity_mismatch_and_duplicate_ids_fail_without_inflated_counts(api, kind):
    target = api.comparison_rows if kind == "comparison" else api.prediction_rows
    item = (
        comparison_record(scope="fixture")
        if kind == "comparison"
        else prediction_record(scope="fixture")
    )
    target[:] = [item]
    fail(api.client.get(PATH, params={"scope": "real"}), 503, "ALERTS_STORAGE_UNAVAILABLE")
    item["instrument_id"] = "XSHG:510300"
    target[:] = [item, deepcopy(item)]
    fail(api.client.get(PATH), 503, "ALERTS_STORAGE_UNAVAILABLE")
