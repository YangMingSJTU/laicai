"""Mixed current diagnostics share the existing HTTP snapshot, never a database."""

from copy import deepcopy
from datetime import timedelta

import pytest
from sqlalchemy.exc import OperationalError
from test_account_job_alert_contract import account_job_record
from test_alert_routes import NOW, PATH, PRIVATE, alert, confirmation, fail
from test_alert_routes import api as api_fixture

from laicai.platform import account_job_alerts, alerts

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


def diagnostic(
    number=7, *, kind="corporate_action", state="waiting", role="strategy", scope="real"
):
    row = account_job_record(number, kind=kind, state=state, role=role)
    row["occurred_at"] = NOW - timedelta(minutes=10, seconds=number)
    row["account_job"]["next_check_at"] = NOW + timedelta(minutes=15)
    row["instrument_id"] = "TEST:ACCOUNT_JOB_ALERT" if scope == "fixture" else "XSHG:510300"
    return row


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


@pytest.mark.parametrize("scope", ["real", "fixture"])
@pytest.mark.parametrize("status", ["active", "all"])
def test_six_kinds_share_one_readonly_snapshot_clock_and_separate_wait_counts(api, scope, status):
    mixed(api, scope=scope)
    response = api.client.get(PATH, params={"scope": scope, "status": status})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["coverage"] == COVERAGE
    assert body["counts"] == {"active": 3, "waiting": 2, "recovered": 2, "closed": 1}
    assert body["filtered_count"] == (8 if status == "all" else 5)
    assert len(body["items"]) == body["filtered_count"] and body["next_cursor"] is None
    for item in body["items"]:
        is_job = item["kind"] in {"corporate_action", "account_valuation"}
        assert (item["account_job"] is not None) == is_job
        assert (item["confirmation"] is not None) == (item["kind"] == "order_confirmation")
        if is_job:
            assert item["attempt"] is None and item["recovery"] is None
            assert item["object_id"] == item["account_job"]["account_id"]
            assert item["account_job"]["last_seen_revision"] == 10
            assert item["account_job"]["current_revision"] == 12
    for reader in (api.reader, api.confirmation_reader, api.account_job_reader):
        reader.assert_called_once_with(api.session, scope=scope, checked_at=NOW)
    assert api.events.index("SET TRANSACTION READ ONLY") < api.events.index("SELECT 1")
    assert api.events.index("SELECT 1") < api.events.index(("load_alerts", scope, NOW))
    assert (
        api.events.index(("load_alerts", scope, NOW))
        < api.events.index(("load_confirmations", scope, NOW))
        < api.events.index(("load_account_jobs", scope, NOW))
    )
    assert api.events.count({"isolation_level": "REPEATABLE READ"}) == 1
    assert api.events.count("begin") == 1 and api.events[-1] == "close"
    api.engine.connect.assert_called_once()
    api.session_factory.assert_called_once_with(api.connection, autoflush=False)
    api.session.flush.assert_not_called()
    api.session.commit.assert_not_called()


def test_all_sources_paginate_once_with_fixed_counts_without_duplicates_or_recovery_invention(api):
    mixed(api)
    collected, context = [], None
    for _ in range(3):
        query = {"status": "all", "limit": 3}
        if context is not None:
            query["cursor"] = context
        response = api.client.get(PATH, params=query)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["counts"] == {"active": 3, "waiting": 2, "recovered": 2, "closed": 1}
        collected.extend(body["items"])
        context = body["next_cursor"]
    assert context is None and len(collected) == len({row["id"] for row in collected}) == 8
    expected = sorted(
        api.rows + api.confirmation_rows + api.account_job_rows,
        key=lambda row: (row["occurred_at"], row["id"]),
        reverse=True,
    )
    assert [row["id"] for row in collected] == [row["id"] for row in expected]
    assert all(row["recovery"] is None for row in collected if row["kind"] in COVERAGE[-2:])


@pytest.mark.parametrize(
    "field,value",
    [
        ("account_id", "20000000-0000-4000-8000-000000000001"),
        ("account_role", "benchmark"),
        ("currency", "USD"),
        ("current_revision", 13),
        ("last_seen_revision", 9),
        ("next_check_at", NOW + timedelta(minutes=16)),
    ],
)
def test_current_subject_and_planned_recheck_changes_invalidate_shared_cursor(api, field, value):
    api.account_job_rows[:] = [diagnostic(7), diagnostic(8, kind="account_valuation")]
    first = api.client.get(PATH, params={"limit": 1})
    assert first.status_code == 200 and first.json()["next_cursor"]
    row = api.account_job_rows[0]
    row["account_job"][field] = value
    if field == "account_id":
        row["object_id"] = value
    fail(
        api.client.get(PATH, params={"limit": 1, "cursor": first.json()["next_cursor"]}),
        409,
        "ALERTS_CONTEXT_CHANGED",
    )
    refreshed = api.client.get(PATH)
    assert refreshed.status_code == 200 and refreshed.json()["counts"] == first.json()["counts"]


def test_changed_latest_check_and_wait_classification_are_new_contexts_not_recovery_history(api):
    api.account_job_rows[:] = [diagnostic(7), diagnostic(8, kind="account_valuation")]
    first = api.client.get(PATH, params={"status": "all", "limit": 1})
    assert first.status_code == 200
    row = api.account_job_rows[0]
    row.update(
        occurred_at=NOW - timedelta(minutes=9),
        state="active",
        severity="error",
        reason_code="ACCOUNT_JOB_BLOCKED",
    )
    fail(
        api.client.get(
            PATH, params={"status": "all", "limit": 1, "cursor": first.json()["next_cursor"]}
        ),
        409,
        "ALERTS_CONTEXT_CHANGED",
    )
    refreshed = api.client.get(PATH, params={"status": "all"}).json()
    assert refreshed["counts"] == {"active": 2, "waiting": 1, "recovered": 0, "closed": 0}
    assert all(
        row["recovery"] is None for row in refreshed["items"] if row["kind"] in COVERAGE[-2:]
    )


def test_financial_fixture_gate_never_returns_partial_prior_sources(api):
    mixed(api, scope="fixture")
    api.account_job_reader.side_effect = account_job_alerts.AccountJobsScopeRejected()
    response = api.client.get(PATH, params={"scope": "fixture"})
    fail(response, 403, "ALERTS_FIXTURE_ISOLATION_REQUIRED")
    assert "counts" not in response.json()
    assert all(row["id"] not in response.text for row in api.rows + api.confirmation_rows)
    api.reader.assert_called_once()
    api.confirmation_reader.assert_called_once()
    api.account_job_reader.assert_called_once()
    assert api.events[-1] == "close"


@pytest.mark.parametrize(
    "failure",
    [
        OperationalError(
            "SELECT private_account_job_column", {"secret": PRIVATE}, RuntimeError(PRIVATE)
        ),
        alerts.AlertsInvalid(),
        ValueError(PRIVATE),
        KeyError(PRIVATE),
        TypeError(PRIVATE),
    ],
)
def test_third_loader_failure_is_static_unavailable_not_partial_or_zero_success(api, failure):
    mixed(api)
    api.account_job_reader.side_effect = failure
    response = api.client.get(PATH)
    fail(response, 503, "ALERTS_STORAGE_UNAVAILABLE")
    assert "private_account_job_column" not in response.text and "counts" not in response.json()
    assert all(row["id"] not in response.text for row in api.rows + api.confirmation_rows)
    assert api.events[-1] == "close"


@pytest.mark.parametrize(
    "changes",
    [
        {"account_job": None},
        {"attempt": 1},
        {"confirmation": {}},
        {"state": "recovered"},
        {"source_status": "ready"},
        {"source_status": "cancelled"},
        {"account_job": {"token": PRIVATE}},
        {"raw_diagnostic": PRIVATE},
    ],
)
def test_bad_current_job_contract_rejects_entire_mixed_response(api, changes):
    mixed(api)
    api.account_job_rows[0].update(deepcopy(changes))
    fail(api.client.get(PATH), 503, "ALERTS_STORAGE_UNAVAILABLE")


@pytest.mark.parametrize(
    "query,status",
    [
        ("approved=true", 400),
        ("scope=real&scope=fixture", 400),
        ("account_id=private-password", 400),
        ("scope=private-password", 422),
        ("status=ready", 422),
        ("limit=0", 422),
    ],
)
def test_unknown_query_is_rejected_before_health_connection_or_any_of_three_sources(
    api, query, status
):
    fail(api.client.get(PATH + "?" + query), status, "ALERTS_QUERY_INVALID")
    api.health.assert_not_called()
    api.engine.connect.assert_not_called()
    for reader in (api.reader, api.confirmation_reader, api.account_job_reader):
        reader.assert_not_called()
    assert api.events == []


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_no_mutating_method_or_get_side_effect_is_added_for_current_diagnostics(api, method):
    assert (
        api.client.request(method, PATH, json={"retry": True, "acknowledged": True}).status_code
        == 405
    )
    assert api.events == []
    for reader in (api.reader, api.confirmation_reader, api.account_job_reader):
        reader.assert_not_called()
    api.session.flush.assert_not_called()
    api.session.commit.assert_not_called()
