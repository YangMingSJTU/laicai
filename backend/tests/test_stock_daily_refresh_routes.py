"""Closed SELECT-only stock daily telemetry boundary; no source or database."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from laicai.market import stock_daily_refresh as refresh
from laicai.market import stock_daily_routes as routes
from laicai.platform.health import DependencyHealth

PATH = "/api/v1/instruments/XSHG:600519/stock-daily-refresh"
NOW = datetime(2026, 10, 21, 8, tzinfo=UTC)
PRIVATE = "PRIVATE_REFRESH_SQL_AND_PASSWORD"


@pytest.fixture
def app():
    value = FastAPI()
    value.state.engine = None
    value.state.settings = SimpleNamespace(stock_daily_display_enabled=False)
    value.include_router(routes.router, prefix="/api/v1")
    return value


@pytest.mark.parametrize("identity", ["XSHG:510300", "XSHE:600519", "TEST:600519", "600519"])
def test_wrong_identity_never_checks_database(app, monkeypatch, identity):
    monkeypatch.setattr(routes, "database_health", lambda _: pytest.fail("database forbidden"))
    with TestClient(app) as client:
        response = client.get(PATH.replace("XSHG:600519", identity))
    assert response.status_code == 404 and response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "query", ["?force=1", "?scope=fixture", "?limit=1", "?x=1&x=2", "?private=" + PRIVATE]
)
def test_query_cannot_force_or_schedule_anything(app, monkeypatch, query):
    monkeypatch.setattr(routes, "database_health", lambda _: pytest.fail("database forbidden"))
    with TestClient(app) as client:
        response = client.get(PATH + query)
    assert response.status_code == 422 and response.headers["cache-control"] == "no-store"
    assert PRIVATE not in response.text


def test_missing_database_is_unavailable_not_empty_success(app):
    with TestClient(app) as client:
        response = client.get(PATH)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_NOT_CONFIGURED"


@pytest.fixture
def boundary(app, monkeypatch):
    trace = []

    class Connection:
        def execution_options(self, **options):
            trace.append(("options", options))
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            trace.append("connection_closed")

        @contextmanager
        def begin(self):
            trace.append("begin")
            yield
            trace.append("end")

        def execute(self, statement):
            trace.append(str(statement))

    connection = Connection()
    app.state.engine = SimpleNamespace(connect=lambda: connection)
    monkeypatch.setattr(routes, "database_health", lambda _: DependencyHealth(status="ready"))

    def now():
        assert trace[-1] == "SELECT 1"
        trace.append("read_clock")
        return NOW

    monkeypatch.setattr(routes.storage, "utc_now", now)
    monkeypatch.setattr(refresh, "sweep", lambda *_a, **_k: pytest.fail("source forbidden"))
    return SimpleNamespace(app=app, trace=trace, connection=connection)


def test_snapshot_pinned_before_clock_and_disabled_flag_is_not_withdrawal(boundary, monkeypatch):
    def load(session, *, checked_at, enabled):
        assert session.bind is boundary.connection and session.autoflush is False
        assert checked_at == NOW and enabled is False
        assert boundary.trace[-1] == "read_clock"
        return {
            "contract": "stock-daily-refresh/v1",
            "instrument_id": "XSHG:600519",
            "checked_at": NOW,
            "expires_at": NOW + timedelta(seconds=60),
            "collection_enabled": False,
            "state": "disabled",
            "last_attempt_at": None,
            "last_finished_at": None,
            "last_success_at": None,
            "next_attempt_at": None,
            "consecutive_failures": 0,
            "outcome": None,
            "reason_code": None,
            "snapshot_id": None,
            "receipt_id": None,
        }

    monkeypatch.setattr(refresh, "load_status", load)
    with TestClient(boundary.app) as client:
        response = client.get(PATH)
    assert response.status_code == 200 and response.json()["state"] == "disabled"
    assert response.headers["cache-control"] == "no-store"
    assert boundary.trace == [
        ("options", {"isolation_level": "REPEATABLE READ"}),
        "begin",
        "SET TRANSACTION READ ONLY",
        "SELECT 1",
        "read_clock",
        "end",
        "connection_closed",
    ]


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (routes.storage.StockDailyStorageRejected("DISABLED"), 403, "STOCK_DAILY_DISABLED"),
        (ValueError(PRIVATE), 503, "STOCK_DAILY_REFRESH_STORAGE_UNAVAILABLE"),
        (
            routes.storage.StockDailyStorageRejected("RECEIPT_MISMATCH"),
            503,
            "STOCK_DAILY_REFRESH_STORAGE_UNAVAILABLE",
        ),
    ],
)
def test_bad_state_or_withdrawal_never_leaks_private_context(
    boundary, monkeypatch, error, status, code
):
    def rejected(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(refresh, "load_status", rejected)
    with TestClient(boundary.app) as client:
        response = client.get(PATH)
    assert response.status_code == status and response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == "no-store" and PRIVATE not in response.text


def test_pending_schema_does_not_open_projection_connection(app, monkeypatch):
    app.state.engine = SimpleNamespace(connect=lambda: pytest.fail("connection forbidden"))
    monkeypatch.setattr(
        routes, "database_health", lambda _: DependencyHealth(status="schema_pending")
    )
    with TestClient(app) as client:
        response = client.get(PATH)
    assert (
        response.status_code == 503 and response.json()["detail"]["code"] == "MIGRATIONS_REQUIRED"
    )
