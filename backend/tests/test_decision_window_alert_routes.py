"""Decision diagnostics join one memory-only HTTP snapshot; no database/server."""

from copy import deepcopy
from datetime import timedelta, timezone
from hashlib import sha256
from importlib import import_module

import pytest
from sqlalchemy.exc import OperationalError
from test_alert_routes import NOW, PATH, PRIVATE, alert, fail
from test_alert_routes import api as api_fixture

from laicai.platform import alert_pages, alerts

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


def decision(number=20, *, scope="fixture", outcome="blocked"):
    owner = f"20000000-0000-4000-8000-{number:012x}"
    close = NOW - timedelta(hours=3)
    last = NOW - timedelta(minutes=10, seconds=number)
    window = {
        "account_id": owner,
        "window_id": f"{number:064x}",
        "resume_fact_id": f"{number + 100:064x}",
        "release_id": f"30000000-0000-4000-8000-{number:012x}",
        "decision_close": close,
        "window_start": close + timedelta(minutes=30),
        "window_end": NOW + timedelta(hours=3),
        "opens_at": NOW + timedelta(days=1),
        "execution_closes_at": NOW + timedelta(days=1, hours=6),
        "last_checked_at": last,
        "next_check_at": NOW + timedelta(minutes=5),
        "successor_missing": False,
    }
    row = {
        "id": sha256(f"alerts/v1:decision_window:{window['window_id']}".encode()).hexdigest(),
        "kind": "decision_window",
        "object_id": owner,
        "instrument_id": "TEST:DECISION_ALERT" if scope == "fixture" else "XSHG:510300",
        "occurred_at": last,
        "severity": "error",
        "state": "active",
        "reason_code": "DECISION_CHECK_BLOCKED",
        "message": "原窗口最近检查发现当前阻断。",
        "suggested_action": "核对原账户与原窗口，不据此生成订单。",
        "attempt": None,
        "source_status": "blocked",
        "recovery": None,
        "confirmation": None,
        "account_job": None,
        "comparison_job": None,
        "prediction": None,
        "decision_window": window,
    }
    if outcome == "waiting":
        row.update(
            source_status="waiting_input",
            severity="info",
            state="waiting",
            reason_code="DECISION_WAITING_INPUT",
            message="等待当日有效正式观察，并保留原截止。",
        )
    elif outcome in {"missed", "early_missed"}:
        if outcome == "missed":
            for field in ("decision_close", "window_start", "window_end"):
                window[field] -= timedelta(days=3)
            row["occurred_at"] = window["last_checked_at"] = window["window_end"]
        window["next_check_at"] = None
        row.update(
            source_status="missed",
            reason_code="DECISION_WINDOW_MISSED",
            message="历史窗口已登记错过，不可补做；并非当前可重试任务。",
        )
    elif outcome == "overdue":
        window["window_end"] = NOW - timedelta(minutes=1)
        window["last_checked_at"] = None
        window["next_check_at"] = window["window_start"]
        row.update(
            source_status="waiting",
            severity="warning",
            reason_code="DECISION_WINDOW_OVERDUE",
            occurred_at=window["window_end"],
            message="原截止已过，尚未登记后台终态；未将原状态改写为错过。",
        )
    elif outcome in {"no_trade", "submitted"}:
        window.update(next_check_at=None, successor_missing=True)
        row.update(
            source_status=outcome,
            severity="warning",
            reason_code="DECISION_NEXT_COVERAGE_MISSING",
            message="后续日历覆盖不足；所示时间仅为原窗口最近处理时点。",
        )
    return row


def mixed(api, *, scope="fixture"):
    api.rows[:] = [
        alert(1, scope=scope),
        alert(2, scope=scope, kind="registered_observation", state="recovered"),
        alert(3, scope=scope, kind="backtest", state="closed"),
    ]
    api.decision_rows[:] = [
        decision(20, scope=scope, outcome="waiting"),
        decision(21, scope=scope),
        decision(22, scope=scope, outcome="missed"),
        decision(23, scope=scope, outcome="overdue"),
        decision(24, scope=scope, outcome="no_trade"),
    ]


@pytest.mark.parametrize("scope", ["real", "fixture"])
@pytest.mark.parametrize("status", ["active", "all"])
def test_nine_kinds_six_loaders_share_readonly_snapshot_and_keep_historical_missed(
    api, scope, status
):
    mixed(api, scope=scope)
    response = api.client.get(PATH, params={"scope": scope, "status": status})
    if scope == "real":
        fail(response, 403, "ALERTS_FIXTURE_ISOLATION_REQUIRED")
        return  # Actual decision attention has no formally authorized real source.
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["coverage"] == COVERAGE
    assert body["counts"] == {"active": 5, "waiting": 1, "recovered": 1, "closed": 1}
    assert body["filtered_count"] == (8 if status == "all" else 5)
    assert any(row["source_status"] == "missed" for row in body["items"]) == (status == "all")
    assert body["attention"]["counts"] == {"active": 4, "waiting": 1, "historical_missed": 1}
    for reader in (
        api.reader,
        api.confirmation_reader,
        api.account_job_reader,
        api.comparison_reader,
        api.prediction_reader,
        api.decision_reader,
    ):
        reader.assert_called_once_with(api.session, scope=scope, checked_at=NOW)
    assert api.events.count({"isolation_level": "REPEATABLE READ"}) == 1
    assert api.events.count("begin") == 1
    assert api.events.index("SET TRANSACTION READ ONLY") < api.events.index("SELECT 1")
    loads = [event for event in api.events if isinstance(event, tuple)]
    assert len(loads) == 7 and {event[2] for event in loads} == {NOW}
    api.session_factory.assert_called_once_with(api.connection, autoflush=False)
    api.session.flush.assert_not_called()
    api.session.commit.assert_not_called()


@pytest.mark.parametrize("source", ["no_trade", "submitted"])
def test_original_terminal_result_and_future_execution_plan_survive_successor_gap(api, source):
    api.rows[:] = []
    api.decision_rows[:] = [decision(outcome=source)]
    response = api.client.get(PATH, params={"scope": "fixture"})
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["source_status"] == source and item["state"] == "active"
    assert item["reason_code"] == "DECISION_NEXT_COVERAGE_MISSING"
    assert item["occurred_at"] == item["decision_window"]["last_checked_at"]
    assert item["decision_window"]["next_check_at"] is None
    assert item["decision_window"]["successor_missing"] is True
    assert item["attempt"] is item["recovery"] is item["prediction"] is None
    assert item["decision_window"]["opens_at"] > response.json()["checked_at"]


def test_registered_validity_may_expire_before_original_window_end(api):
    api.rows[:] = []
    api.decision_rows[:] = [decision(outcome="early_missed")]
    response = api.client.get(PATH, params={"scope": "fixture", "status": "all"})
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["occurred_at"] < item["decision_window"]["window_end"]
    assert item["source_status"] == "missed" and item["state"] == "active"


def test_multiple_old_epochs_and_same_account_missed_are_not_hidden_by_later_records(api):
    rows = [decision(30 + offset, outcome="missed") for offset in range(3)]
    owner = rows[0]["object_id"]
    for row in rows:
        row["object_id"] = row["decision_window"]["account_id"] = owner
        row["decision_window"]["release_id"] = rows[0]["decision_window"]["release_id"]
    api.rows[:] = []
    api.decision_rows[:] = rows
    gathered, cursor = [], None
    for _ in rows:
        query = {"scope": "fixture", "status": "all", "limit": 1}
        if cursor:
            query["cursor"] = cursor
        response = api.client.get(PATH, params=query)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["counts"] == {"active": 3, "waiting": 0, "recovered": 0, "closed": 0}
        gathered.extend(body["items"])
        cursor = body["next_cursor"]
    assert cursor is None
    assert {row["decision_window"]["resume_fact_id"] for row in gathered} == {
        row["decision_window"]["resume_fact_id"] for row in rows
    }
    assert all(row["state"] == "active" and row["recovery"] is None for row in gathered)


@pytest.mark.parametrize(
    "field,value",
    [
        ("window_id", "e" * 64),
        ("resume_fact_id", "f" * 64),
        ("release_id", "40000000-0000-4000-8000-000000000001"),
        ("decision_close", NOW - timedelta(hours=4)),
        ("window_start", NOW - timedelta(hours=2)),
        ("window_end", NOW + timedelta(hours=2)),
        ("opens_at", NOW + timedelta(days=1, hours=1)),
        ("execution_closes_at", NOW + timedelta(days=2, hours=6)),
        ("next_check_at", NOW + timedelta(minutes=6)),
    ],
)
def test_every_frozen_window_identity_and_plan_is_bound_into_fixed_cursor(api, field, value):
    api.rows[:] = []
    api.decision_rows[:] = [decision(20), decision(21)]
    first = api.client.get(PATH, params={"scope": "fixture", "limit": 1})
    assert first.status_code == 200 and first.json()["next_cursor"]
    api.decision_rows[0]["decision_window"][field] = value
    fail(
        api.client.get(
            PATH, params={"scope": "fixture", "limit": 1, "cursor": first.json()["next_cursor"]}
        ),
        409,
        "ALERTS_CONTEXT_CHANGED",
    )


def test_forged_old_cursor_cannot_relabel_observed_window_check_as_old_snapshot(api):
    api.rows[:] = []
    api.decision_rows[:] = [decision(20), decision(21)]
    first = api.client.get(PATH, params={"scope": "fixture", "limit": 1})
    context = alert_pages.decode_cursor(
        first.json()["next_cursor"], scope="fixture", status="active", limit=1, now=NOW
    )
    context = context.model_copy(update={"checked_at": NOW - timedelta(minutes=12)})
    fail(
        api.client.get(
            PATH,
            params={"scope": "fixture", "limit": 1, "cursor": alert_pages.encode_cursor(context)},
        ),
        400,
        "ALERTS_CURSOR_INVALID",
    )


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
@pytest.mark.parametrize("offset", [None, timezone(timedelta(hours=8))])
def test_all_window_clocks_require_aware_utc_even_for_future_plans(api, field, offset):
    api.rows.clear()
    row = decision()
    original = row["decision_window"][field]
    row["decision_window"][field] = (
        original.replace(tzinfo=None) if offset is None else original.astimezone(offset)
    )
    api.decision_rows[:] = [row]
    fail(api.client.get(PATH, params={"scope": "fixture"}), 503, "ALERTS_STORAGE_UNAVAILABLE")


@pytest.mark.parametrize(
    "changes",
    [
        {"decision_window": None},
        {"attempt": 1},
        {"recovery": {"occurred_at": NOW, "attempt": 2, "message": PRIVATE}},
        {"state": "recovered"},
        {"source_status": "PRIVATE_DIAGNOSTIC"},
        {"reason_code": "PRIVATE_DIAGNOSTIC"},
        {"object_id": "50000000-0000-4000-8000-000000000001"},
        {"raw_diagnostic": PRIVATE},
        {"prediction": {}},
        {"account_job": {}},
    ],
)
def test_bad_discriminator_or_private_output_fails_entire_response_without_partial_facts(
    api, changes
):
    mixed(api)
    api.decision_rows[0].update(deepcopy(changes))
    response = api.client.get(PATH, params={"scope": "fixture"})
    fail(response, 503, "ALERTS_STORAGE_UNAVAILABLE")
    assert "counts" not in response.json() and "PRIVATE_DIAGNOSTIC" not in response.text
    assert all(row["id"] not in response.text for row in api.rows)


def test_future_observed_check_is_static_failure_not_future_retry_plan(api):
    api.rows.clear()
    row = decision()
    row["occurred_at"] = row["decision_window"]["last_checked_at"] = NOW + timedelta(seconds=1)
    api.decision_rows[:] = [row]
    fail(api.client.get(PATH, params={"scope": "fixture"}), 503, "ALERTS_STORAGE_UNAVAILABLE")


@pytest.mark.parametrize(
    "failure",
    [
        alerts.AlertsInvalid(),
        ValueError(PRIVATE),
        TypeError(PRIVATE),
        KeyError(PRIVATE),
        OperationalError(
            "SELECT private_window_column", {"secret": PRIVATE}, RuntimeError(PRIVATE)
        ),
    ],
)
def test_sixth_reader_failure_is_safe_static_503_not_partial_or_zero_health(api, failure):
    mixed(api)
    api.decision_reader.side_effect = failure
    response = api.client.get(PATH, params={"scope": "fixture"})
    fail(response, 503, "ALERTS_STORAGE_UNAVAILABLE")
    assert "private_window_column" not in response.text and "counts" not in response.json()
    assert api.events[-1] == "close"


def test_decision_fixture_refusal_is_403_and_never_returns_prior_sources(api):
    mixed(api, scope="fixture")
    module = import_module("laicai.platform.decision_window_alerts")
    api.decision_reader.side_effect = module.DecisionWindowScopeRejected()
    response = api.client.get(PATH, params={"scope": "fixture"})
    fail(response, 403, "ALERTS_FIXTURE_ISOLATION_REQUIRED")
    assert "counts" not in response.json()
    api.prediction_reader.assert_called_once()
    api.decision_reader.assert_called_once()
    assert api.events[-1] == "close"
