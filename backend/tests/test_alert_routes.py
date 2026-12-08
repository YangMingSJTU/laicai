"""Alerts HTTP boundaries use memory-only dependencies, never a server or database."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from attention_fixtures import decision_contexts
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from laicai.platform import (
    account_job_alerts,
    alert_attention,
    alert_attention_sources,
    alerts,
    comparison_alerts,
    confirmation_alerts,
    decision_window_alerts,
    prediction_alerts,
)
from laicai.platform import alert_routes as routes
from laicai.platform.health import DependencyHealth

PATH = "/api/v1/system/alerts"
NOW = datetime(2026, 10, 12, 12, tzinfo=UTC)
PRIVATE = "postgresql://private-user:private-password@private-host/private-database"


def alert(number=1, *, scope="real", kind="market_research", state="active"):
    object_id = str(UUID(int=number))
    return {
        "id": sha256(f"alerts/v1:{kind}:{object_id}".encode()).hexdigest(),
        "kind": kind,
        "object_id": object_id,
        "instrument_id": "TEST:ALERTS" if scope == "fixture" else "XSHG:510300",
        "occurred_at": NOW - timedelta(minutes=10, seconds=number),
        "severity": "error",
        "state": state,
        "reason_code": "WINDOW_EXPIRED",
        "message": "任务已错过允许的运行窗口。",
        "suggested_action": "检查数据与后台任务；不要补造过去的正式输出或成交。",
        "attempt": 1,
        "source_status": {"active": "failed", "recovered": "succeeded", "closed": "cancelled"}[
            state
        ],
        "recovery": (
            {
                "occurred_at": NOW - timedelta(minutes=5),
                "attempt": 2,
                "message": "该任务在上述故障之后已有后续尝试成功；原故障记录仍保留。",
            }
            if state == "recovered"
            else None
        ),
    }


def confirmation(number=10, *, scope="real", state="active", role="strategy"):
    item = alert(
        number,
        scope=scope,
        kind="order_confirmation",
        state="active" if state == "waiting" else state,
    )
    item["confirmation"] = {
        "account_id": "20000000-0000-4000-8000-000000000001",
        "account_role": role,
        "order_id": f"{number:064x}",
        "due_at": NOW - timedelta(minutes=20),
        "next_attempt_at": NOW + timedelta(minutes=15) if state == "waiting" else None,
    }
    item["message"] = "订单确认任务已有执行异常。"
    if state == "waiting":
        item.update(
            state="waiting",
            severity="info",
            reason_code="CONFIRMATION_WAITING_EVIDENCE",
            source_status="waiting_evidence",
            message="订单确认正在等待必要证据。",
        )
    return item


@pytest.fixture
def api(monkeypatch):
    events = []
    database = "laicai_test_alert_routes"
    identity = [database, "laicai", "127.0.0.1", 15432]

    class Result:
        def scalar(self):
            return identity[0]

        def scalar_one(self):
            return identity[0]

        def one(self):
            return tuple(identity)

    class Connection:
        def __enter__(self):
            events.append("connect")
            return self

        def __exit__(self, *_args):
            events.append("close")

        def execution_options(self, **options):
            events.append(options)
            return self

        def begin(self):
            events.append("begin")
            return nullcontext()

        def execute(self, statement, *_args, **_kwargs):
            events.append(str(statement))
            return Result()

    connection = Connection()
    engine = SimpleNamespace(
        connect=Mock(return_value=connection),
        url=make_url(f"postgresql+psycopg://laicai@127.0.0.1:15432/{database}"),
    )
    connection.engine = engine
    session = SimpleNamespace(
        get_bind=lambda: connection,
        scalar=lambda statement: connection.execute(statement).scalar(),
        execute=connection.execute,
        flush=Mock(side_effect=AssertionError("Alerts must never flush")),
        commit=Mock(side_effect=AssertionError("Alerts must never commit")),
    )
    session_factory = Mock(return_value=nullcontext(session))
    health = Mock(return_value=DependencyHealth(status="ready"))
    rows = [alert()]

    def read(value, *, scope, checked_at):
        assert value is session
        assert "SET TRANSACTION READ ONLY" in events
        assert {"isolation_level": "REPEATABLE READ"} in events
        assert isinstance(checked_at, datetime) and checked_at.utcoffset() == timedelta(0)
        events.append(("load_alerts", scope, checked_at))
        return deepcopy(rows)

    reader = Mock(side_effect=read)
    confirmation_rows = []

    def read_confirmations(value, *, scope, checked_at):
        assert value is session
        assert "SET TRANSACTION READ ONLY" in events
        assert {"isolation_level": "REPEATABLE READ"} in events
        events.append(("load_confirmations", scope, checked_at))
        return deepcopy(confirmation_rows)

    confirmation_reader = Mock(side_effect=read_confirmations)
    account_job_rows = []

    def read_account_jobs(value, *, scope, checked_at):
        assert value is session
        assert "SET TRANSACTION READ ONLY" in events
        assert {"isolation_level": "REPEATABLE READ"} in events
        events.append(("load_account_jobs", scope, checked_at))
        return deepcopy(account_job_rows)

    account_job_reader = Mock(side_effect=read_account_jobs)
    comparison_rows, prediction_rows = [], []

    def read_comparisons(value, *, scope, checked_at):
        assert value is session
        assert "SET TRANSACTION READ ONLY" in events
        events.append(("load_comparisons", scope, checked_at))
        return deepcopy(comparison_rows)

    def read_predictions(value, *, scope, checked_at):
        assert value is session
        assert "SET TRANSACTION READ ONLY" in events
        events.append(("load_predictions", scope, checked_at))
        return deepcopy(prediction_rows)

    comparison_reader = Mock(side_effect=read_comparisons)
    prediction_reader = Mock(side_effect=read_predictions)
    decision_rows = []

    def read_decisions(value, *, scope, checked_at):
        assert value is session
        assert "SET TRANSACTION READ ONLY" in events
        assert {"isolation_level": "REPEATABLE READ"} in events
        events.append(("load_decisions", scope, checked_at))
        return deepcopy(decision_rows)

    decision_reader = Mock(side_effect=read_decisions)

    def read_attention(value, *, scope, checked_at, items):
        assert value is session
        assert "SET TRANSACTION READ ONLY" in events
        events.append(("load_attention", scope, checked_at))
        if scope == "real" and any(item.kind == "decision_window" for item in items):
            raise decision_window_alerts.DecisionWindowScopeRejected()
        return alert_attention.build_attention(
            items, scope=scope, checked_at=checked_at, contexts=decision_contexts(items)
        )

    attention_reader = Mock(side_effect=read_attention)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return NOW

    monkeypatch.setattr(routes, "database_health", health)
    monkeypatch.setattr(routes, "Session", session_factory)
    monkeypatch.setattr(alerts, "load_alerts", reader)
    monkeypatch.setattr(confirmation_alerts, "load_confirmation_alerts", confirmation_reader)
    monkeypatch.setattr(account_job_alerts, "load_account_job_alerts", account_job_reader)
    monkeypatch.setattr(comparison_alerts, "load_comparison_alerts", comparison_reader)
    monkeypatch.setattr(prediction_alerts, "load_prediction_alerts", prediction_reader)
    monkeypatch.setattr(decision_window_alerts, "load_decision_window_alerts", decision_reader)
    monkeypatch.setattr(alert_attention_sources, "load_attention", attention_reader)
    monkeypatch.setattr(routes, "datetime", Clock)
    app = FastAPI()
    app.state.engine = engine
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            app=app,
            engine=engine,
            connection=connection,
            session=session,
            session_factory=session_factory,
            events=events,
            health=health,
            reader=reader,
            rows=rows,
            confirmation_reader=confirmation_reader,
            confirmation_rows=confirmation_rows,
            account_job_reader=account_job_reader,
            account_job_rows=account_job_rows,
            comparison_reader=comparison_reader,
            prediction_reader=prediction_reader,
            comparison_rows=comparison_rows,
            prediction_rows=prediction_rows,
            decision_reader=decision_reader,
            decision_rows=decision_rows,
            attention_reader=attention_reader,
            identity=identity,
        )


def fail(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == "no-store"
    assert "items" not in response.json()
    assert PRIVATE not in response.text and "private-password" not in response.text


def test_defaults_are_real_active_twenty_and_snapshot_is_read_only(api):
    response = api.client.get(PATH)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {
        "scope",
        "checked_at",
        "coverage",
        "counts",
        "attention",
        "filtered_count",
        "items",
        "next_cursor",
    }
    assert body["scope"] == "real"
    assert datetime.fromisoformat(body["checked_at"]) == NOW
    assert body["coverage"] == [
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
    assert body["counts"] == {"active": 1, "recovered": 0, "closed": 0, "waiting": 0}
    assert body["filtered_count"] == 1 and body["next_cursor"] is None
    assert [item["id"] for item in body["items"]] == [api.rows[0]["id"]]
    api.reader.assert_called_once_with(api.session, scope="real", checked_at=NOW)
    assert api.events.index("begin") < api.events.index("SET TRANSACTION READ ONLY")
    assert api.events.index("SET TRANSACTION READ ONLY") < next(
        index for index, event in enumerate(api.events) if isinstance(event, tuple)
    )
    assert api.events[-1] == "close"
    api.session_factory.assert_called_once_with(api.connection, autoflush=False)
    assert [
        event
        for event in api.events
        if isinstance(event, str) and event not in ("connect", "begin", "close")
    ] == [
        "SET TRANSACTION READ ONLY",
        "SELECT 1",
        "SELECT current_database()",
        "SELECT current_database(), current_user, host(inet_server_addr()), inet_server_port()",
    ]
    assert all(
        event == "SET TRANSACTION READ ONLY" or event.upper().startswith("SELECT ")
        for event in api.events
        if isinstance(event, str) and event not in ("connect", "begin", "close")
    )
    api.session.flush.assert_not_called()
    api.session.commit.assert_not_called()


def test_default_page_is_twenty_active_items_not_twenty_all_state_items(api):
    api.rows[:] = [alert(number) for number in range(1, 26)] + [
        alert(26, state="recovered"),
        alert(27, state="closed"),
    ]
    response = api.client.get(PATH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["items"]) == 20 and body["filtered_count"] == 25
    assert body["counts"] == {"active": 25, "recovered": 1, "closed": 1, "waiting": 0}
    assert all(item["state"] == "active" for item in body["items"])
    assert body["next_cursor"]


def test_verified_empty_reader_is_a_bounded_empty_projection_not_missing_storage(api):
    api.rows.clear()
    response = api.client.get(PATH)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["counts"] == {"active": 0, "recovered": 0, "closed": 0, "waiting": 0}
    assert response.json()["filtered_count"] == 0
    assert response.json()["items"] == [] and response.json()["next_cursor"] is None
    api.reader.assert_called_once()


@pytest.mark.parametrize("scope", ["real", "fixture"])
@pytest.mark.parametrize("status", ["active", "all"])
@pytest.mark.parametrize("limit", [1, 20])
def test_explicit_allowed_filters_reach_reader_without_financial_calls(api, scope, status, limit):
    api.rows[:] = [alert(scope=scope)]
    response = api.client.get(PATH, params={"scope": scope, "status": status, "limit": limit})
    assert response.status_code == 200, response.text
    assert response.json()["scope"] == scope
    assert response.json()["filtered_count"] == 1
    api.reader.assert_called_once_with(api.session, scope=scope, checked_at=NOW)
    api.session.flush.assert_not_called()
    api.session.commit.assert_not_called()


@pytest.mark.parametrize(
    "query",
    [
        "scope=real&scope=real",
        "status=active&status=all",
        "limit=1&limit=1",
        "cursor=e30&cursor=e30",
        "now=2026-10-12T12:00:00Z",
        "checked_at=2026-10-12T12:00:00Z",
        "approved=true",
        "context=client-context",
        "refresh=true",
        "Scope=real",
    ],
)
def test_duplicate_and_unknown_parameters_are_rejected_before_storage(api, query):
    fail(api.client.get(PATH + "?" + query), 400, "ALERTS_QUERY_INVALID")
    api.health.assert_not_called()
    api.engine.connect.assert_not_called()
    api.reader.assert_not_called()


@pytest.mark.parametrize(
    "query",
    [
        "scope=demo",
        "scope=",
        "status=recovered",
        "status=",
        "limit=0",
        "limit=21",
        "limit=-1",
        "limit=true",
        "limit=1.1",
        "limit=",
        "cursor=" + "a" * 2049,
    ],
)
def test_invalid_filter_values_and_oversize_cursor_are_422_before_storage(api, query):
    response = api.client.get(PATH + "?" + query)
    assert response.status_code == 422, response.text
    assert response.headers["cache-control"] == "no-store"
    assert PRIVATE not in response.text
    api.health.assert_not_called()
    api.engine.connect.assert_not_called()
    api.reader.assert_not_called()


@pytest.mark.parametrize("cursor", ["", "=", "e30", "e30=", "a", "+/8", " e30", "e30\n", "é"])
def test_invalid_or_noncanonical_cursor_is_not_a_fresh_success(api, cursor):
    fail(api.client.get(PATH, params={"cursor": cursor}), 400, "ALERTS_CURSOR_INVALID")
    api.reader.assert_not_called()


def test_two_pages_share_frozen_check_time_and_never_duplicate_items(api):
    api.rows[:] = [alert(number) for number in range(1, 4)]
    first = api.client.get(PATH, params={"limit": 2})
    assert first.status_code == 200, first.text
    cursor = first.json()["next_cursor"]
    assert isinstance(cursor, str) and cursor and "=" not in cursor and len(cursor) <= 2048
    second = api.client.get(PATH, params={"limit": 2, "cursor": cursor})
    assert second.status_code == 200, second.text
    assert second.json()["checked_at"] == first.json()["checked_at"]
    assert second.json()["next_cursor"] is None
    assert [item["id"] for item in first.json()["items"] + second.json()["items"]] == [
        item["id"] for item in api.rows
    ]


@pytest.mark.parametrize("changed", [{"scope": "fixture"}, {"status": "all"}, {"limit": 1}])
def test_cursor_cannot_be_reused_with_other_filters(api, changed):
    api.rows[:] = [alert(number) for number in range(1, 4)]
    first = api.client.get(PATH, params={"limit": 2})
    assert first.status_code == 200, first.text
    params = {"limit": 2, "cursor": first.json()["next_cursor"], **changed}
    fail(api.client.get(PATH, params=params), 400, "ALERTS_CURSOR_INVALID")
    assert api.reader.call_count == 1


def test_changed_reader_facts_reject_cursor_instead_of_mixing_batches(api):
    api.rows[:] = [alert(number) for number in range(1, 4)]
    first = api.client.get(PATH, params={"limit": 2})
    assert first.status_code == 200, first.text
    api.rows.append(alert(4))
    fail(
        api.client.get(PATH, params={"limit": 2, "cursor": first.json()["next_cursor"]}),
        409,
        "ALERTS_CONTEXT_CHANGED",
    )


def test_cursor_expiring_while_storage_opens_is_rejected_at_snapshot_clock(api, monkeypatch):
    api.rows[:] = [alert(number) for number in range(1, 4)]
    first = api.client.get(PATH, params={"limit": 2})
    assert first.status_code == 200, first.text
    clock = Mock(side_effect=[NOW, NOW + timedelta(minutes=16)])
    monkeypatch.setattr(routes, "datetime", SimpleNamespace(now=clock))
    fail(
        api.client.get(PATH, params={"limit": 2, "cursor": first.json()["next_cursor"]}),
        400,
        "ALERTS_CURSOR_INVALID",
    )


@pytest.mark.parametrize("status", ["not_configured", "unreachable", "schema_pending"])
def test_unready_database_is_not_an_empty_all_clear(api, status):
    api.health.return_value = DependencyHealth(status=status, reason_code="DATABASE_UNAVAILABLE")
    fail(api.client.get(PATH), 503, "ALERTS_STORAGE_UNAVAILABLE")
    api.engine.connect.assert_not_called()
    api.reader.assert_not_called()


@pytest.mark.parametrize("stage", ["health", "connect", "read"])
def test_database_failures_are_static_and_never_expose_connection_details(api, stage):
    failure = OperationalError("SELECT private_column", {}, RuntimeError(PRIVATE))
    if stage == "health":
        api.health.side_effect = failure
    elif stage == "connect":
        api.engine.connect.side_effect = failure
    else:
        api.reader.side_effect = failure
    response = api.client.get(PATH)
    fail(response, 503, "ALERTS_STORAGE_UNAVAILABLE")
    assert "private_column" not in response.text
    if stage == "read":
        assert api.events[-1] == "close"


def test_invalid_reader_source_does_not_become_empty_success(api):
    api.reader.side_effect = alerts.AlertsInvalid()
    fail(api.client.get(PATH), 503, "ALERTS_STORAGE_UNAVAILABLE")
    assert api.events[-1] == "close"


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "not-a-digest"),
        ("object_id", "not-a-run-id"),
        ("kind", "financial_account"),
        ("state", "acknowledged"),
        ("reason_code", PRIVATE),
        ("attempt", True),
        ("attempt", 0),
        ("occurred_at", NOW.replace(tzinfo=None)),
        ("occurred_at", NOW + timedelta(microseconds=1)),
        ("recovery", {"occurred_at": NOW, "attempt": 2, "message": "unexpected"}),
        ("raw_request", {"secret": PRIVATE}),
    ],
)
def test_malformed_reader_facts_fail_closed_without_echoing_payload(api, field, value):
    api.rows[0][field] = value
    fail(api.client.get(PATH), 503, "ALERTS_STORAGE_UNAVAILABLE")
    assert api.events[-1] == "close"


def test_duplicate_reader_identity_does_not_inflate_counts(api):
    api.rows.append(deepcopy(api.rows[0]))
    fail(api.client.get(PATH), 503, "ALERTS_STORAGE_UNAVAILABLE")


@pytest.mark.parametrize("status", ["active", "all"])
def test_counts_keep_recovery_and_closure_distinct_from_active_filter(api, status):
    api.rows[:] = [alert(), alert(2, state="recovered"), alert(3, state="closed")]
    response = api.client.get(PATH, params={"status": status})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["counts"] == {"active": 1, "recovered": 1, "closed": 1, "waiting": 0}
    assert body["filtered_count"] == (3 if status == "all" else 1)
    assert [item["state"] for item in body["items"]] == (
        ["active", "recovered", "closed"] if status == "all" else ["active"]
    )


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_alerts_has_no_acknowledge_refresh_or_mutation_endpoint(api, method):
    response = api.client.request(method, PATH, json={"acknowledged": True, "refresh": True})
    assert response.status_code == 405
    api.health.assert_not_called()
    api.engine.connect.assert_not_called()
    api.reader.assert_not_called()


def test_current_application_registers_the_read_only_alert_route_without_starting_it():
    from laicai.main import create_app
    from laicai.platform.config import Settings

    application = create_app(Settings(database_url=None, static_dir=None))
    assert set(application.openapi()["paths"][PATH]) == {"get"}
    assert application.state.engine is None


@pytest.mark.parametrize("status", ["active", "all"])
def test_mixed_tasks_confirmation_fault_and_normal_wait_share_one_read_snapshot(api, status):
    api.rows[:] = [
        alert(),
        alert(2, kind="registered_observation", state="recovered"),
        alert(3, kind="backtest", state="closed"),
    ]
    api.confirmation_rows[:] = [
        confirmation(4, state="waiting"),
        confirmation(5),
        confirmation(6, state="recovered", role="benchmark"),
    ]
    response = api.client.get(PATH, params={"status": status})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["coverage"] == [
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
    assert body["counts"] == {"active": 2, "waiting": 1, "recovered": 2, "closed": 1}
    assert body["filtered_count"] == (6 if status == "all" else 3)
    assert [item["state"] for item in body["items"]] == (
        ["active", "recovered", "closed", "waiting", "active", "recovered"]
        if status == "all"
        else ["active", "waiting", "active"]
    )
    for item in body["items"]:
        assert (item["confirmation"] is not None) == (item["kind"] == "order_confirmation")
    api.reader.assert_called_once_with(api.session, scope="real", checked_at=NOW)
    api.confirmation_reader.assert_called_once_with(api.session, scope="real", checked_at=NOW)
    api.engine.connect.assert_called_once()
    api.session_factory.assert_called_once_with(api.connection, autoflush=False)
    task_index = api.events.index(("load_alerts", "real", NOW))
    confirmation_index = api.events.index(("load_confirmations", "real", NOW))
    assert (
        api.events.index("SET TRANSACTION READ ONLY")
        < api.events.index("SELECT 1")
        < task_index
        < confirmation_index
    )
    assert api.events.count("begin") == 1 and api.events[-1] == "close"
    api.session.flush.assert_not_called()
    api.session.commit.assert_not_called()


def test_waiting_counts_do_not_raise_fault_count_and_still_appear_in_active_filter(api):
    api.rows.clear()
    api.confirmation_rows[:] = [confirmation(state="waiting")]
    response = api.client.get(PATH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["counts"] == {"active": 0, "waiting": 1, "recovered": 0, "closed": 0}
    assert body["filtered_count"] == 1
    assert body["items"][0]["severity"] == "info" and body["items"][0]["recovery"] is None


def test_mixed_task_and_confirmation_pagination_is_shared_fixed_and_unique(api):
    api.rows[:] = [alert(1), alert(3, kind="backtest")]
    api.confirmation_rows[:] = [confirmation(2, state="waiting"), confirmation(4)]
    first = api.client.get(PATH, params={"limit": 2})
    assert first.status_code == 200, first.text
    second = api.client.get(PATH, params={"limit": 2, "cursor": first.json()["next_cursor"]})
    assert second.status_code == 200, second.text
    assert first.json()["checked_at"] == second.json()["checked_at"]
    assert (
        first.json()["counts"]
        == second.json()["counts"]
        == {
            "active": 3,
            "waiting": 1,
            "recovered": 0,
            "closed": 0,
        }
    )
    items = first.json()["items"] + second.json()["items"]
    assert [item["object_id"] for item in items] == [str(UUID(int=n)) for n in range(1, 5)]
    assert len({item["id"] for item in items}) == 4
    assert second.json()["next_cursor"] is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("account_id", "20000000-0000-4000-8000-000000000002"),
        ("account_role", "benchmark"),
        ("order_id", "d" * 64),
        ("due_at", NOW - timedelta(minutes=30)),
        ("next_attempt_at", NOW + timedelta(minutes=16)),
    ],
)
def test_confirmation_subject_or_future_plan_change_rejects_existing_cursor(api, field, value):
    api.rows[:] = [alert()]
    api.confirmation_rows[:] = [confirmation(state="waiting")]
    first = api.client.get(PATH, params={"limit": 1})
    assert first.status_code == 200, first.text
    before = first.json()["counts"]
    api.confirmation_rows[0]["confirmation"][field] = value
    response = api.client.get(PATH, params={"limit": 1, "cursor": first.json()["next_cursor"]})
    fail(response, 409, "ALERTS_CONTEXT_CHANGED")
    assert "counts" not in response.json()
    refreshed = api.client.get(PATH, params={"limit": 20})
    assert refreshed.status_code == 200 and refreshed.json()["counts"] == before


def test_confirmation_fault_or_wait_change_invalidates_all_state_cursor(api):
    api.confirmation_rows[:] = [confirmation(10, state="waiting")]
    first = api.client.get(PATH, params={"status": "all", "limit": 1})
    assert first.status_code == 200
    api.confirmation_rows[0] = confirmation(10)
    fail(
        api.client.get(
            PATH, params={"status": "all", "limit": 1, "cursor": first.json()["next_cursor"]}
        ),
        409,
        "ALERTS_CONTEXT_CHANGED",
    )


def test_fixture_financial_gate_returns_403_and_never_partial_task_success(api):
    api.rows[:] = [alert(scope="fixture")]
    api.confirmation_reader.side_effect = confirmation_alerts.ConfirmationScopeRejected()
    response = api.client.get(PATH, params={"scope": "fixture"})
    fail(response, 403, "ALERTS_FIXTURE_ISOLATION_REQUIRED")
    api.reader.assert_called_once_with(api.session, scope="fixture", checked_at=NOW)
    api.confirmation_reader.assert_called_once_with(api.session, scope="fixture", checked_at=NOW)
    assert api.rows[0]["id"] not in response.text and "counts" not in response.json()
    assert api.events[-1] == "close"


@pytest.mark.parametrize(
    "failure",
    [
        OperationalError(
            "SELECT private_confirmation_column", {"secret": PRIVATE}, RuntimeError(PRIVATE)
        ),
        alerts.AlertsInvalid(),
        ValueError(PRIVATE),
        KeyError(PRIVATE),
    ],
)
def test_confirmation_query_failure_returns_static_503_without_partial_research_results(
    api, failure
):
    api.confirmation_reader.side_effect = failure
    response = api.client.get(PATH)
    fail(response, 503, "ALERTS_STORAGE_UNAVAILABLE")
    assert "private_confirmation_column" not in response.text
    assert api.rows[0]["id"] not in response.text and "counts" not in response.json()
    assert api.events[-1] == "close"


@pytest.mark.parametrize(
    "changes",
    [
        {"confirmation": None},
        {"state": "closed", "source_status": "cancelled"},
        {"state": "waiting", "severity": "error"},
        {"source_status": "unknown"},
        {"severity": "info"},
        {"confirmation": {"account_id": PRIVATE}},
    ],
)
def test_invalid_confirmation_contract_is_unavailable_not_partial_success(api, changes):
    item = confirmation()
    item.update(changes)
    api.confirmation_rows[:] = [item]
    fail(api.client.get(PATH), 503, "ALERTS_STORAGE_UNAVAILABLE")


def test_public_benchmark_subject_is_only_visible_strategy_owner(api):
    item = confirmation(role="benchmark")
    api.confirmation_rows[:] = [item]
    response = api.client.get(PATH)
    assert response.status_code == 200
    subject = next(
        row["confirmation"]
        for row in response.json()["items"]
        if row["kind"] == "order_confirmation"
    )
    assert subject["account_id"] == item["confirmation"]["account_id"]
    assert subject["account_role"] == "benchmark"
    assert set(subject) == {"account_id", "account_role", "order_id", "due_at", "next_attempt_at"}
    assert "benchmark_account_id" not in response.text and "pair_id" not in response.text


@pytest.mark.parametrize(
    "query", ["scope=real&scope=real", "scope=private-password", "approved=true"]
)
def test_bad_queries_do_not_read_either_task_source(api, query):
    response = api.client.get(PATH + "?" + query)
    assert response.status_code in {400, 422}
    api.reader.assert_not_called()
    api.confirmation_reader.assert_not_called()
