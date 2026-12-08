"""Offline HTTP framing and RR/read-only ownership; no API listener or PG."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from laicai.platform.health import DependencyHealth
from laicai.research.strategies import release_result_routes as routes
from laicai.research.strategies.release_result_views import ResultsRejected

RELEASE = "11111111-1111-4111-8111-111111111111"
PATH = f"/api/v1/strategies/releases/{RELEASE}"


@pytest.fixture
def client():
    app = FastAPI()
    app.state.engine = None
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as value:
        yield value


def install(monkeypatch, client):
    events = []

    class Connection:
        active = False
        readonly = False

        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            events.append("RR")
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            events.append("connection-exit")

        @contextmanager
        def begin(self):
            self.active = True
            events.append("begin")
            try:
                yield
            finally:
                self.active = False
                events.append("transaction-exit")

        def execute(self, query):
            assert self.active and str(query) == "SET TRANSACTION READ ONLY"
            self.readonly = True
            events.append("RO")

    connection = Connection()

    class Session:
        def __init__(self, bind, *, autoflush):
            assert bind is connection and autoflush is False

        def __enter__(self):
            assert connection.active and connection.readonly
            events.append("session")
            return self

        def __exit__(self, *_):
            events.append("session-exit")

    client.app.state.engine = SimpleNamespace(connect=Mock(return_value=connection))
    monkeypatch.setattr(routes, "Session", Session)
    monkeypatch.setattr(routes, "database_health", lambda _: DependencyHealth(status="ready"))
    readers = {}
    for kind in ("account_directory", "backtest_directory"):

        def read(_session, release_id, **query):
            assert connection.active and connection.readonly
            events.append("read")
            return {"release_id": release_id, "query": query}

        readers[kind] = Mock(side_effect=read)
        monkeypatch.setattr(routes.views, kind, readers[kind])
    return events, readers


@pytest.mark.parametrize("kind", ["accounts", "backtests"])
def test_closed_get_uses_one_rr_readonly_transaction_and_exits_normally(monkeypatch, client, kind):
    events, _ = install(monkeypatch, client)
    result = client.get(PATH + "/" + kind, params={"scope": "fixture", "instrument_id": "TEST:X"})
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert result.json()["release_id"] == RELEASE
    assert events == [
        "RR",
        "begin",
        "RO",
        "session",
        "read",
        "session-exit",
        "transaction-exit",
        "connection-exit",
    ]


@pytest.mark.parametrize("kind", ["accounts", "backtests"])
@pytest.mark.parametrize(
    "query",
    [
        "",
        "scope=fixture",
        "instrument_id=TEST:X",
        "scope=fixture&scope=fixture&instrument_id=TEST:X",
        "scope=fixture&instrument_id=TEST:X&limit=21",
        "scope=fixture&instrument_id=TEST:X&limit=01",
        "scope=fixture&instrument_id=TEST:X&cursor=",
        "scope=fixture&instrument_id=TEST:X&context=%3D",
        "scope=fixture&instrument_id=TEST:X&anything=secret",
    ],
)
def test_query_rejection_is_closed_and_does_not_touch_database(client, kind, query):
    result = client.get(PATH + "/" + kind + "?" + query)
    assert result.status_code == 422 and result.headers["cache-control"] == "no-store"
    assert result.json()["detail"]["code"] == "RELEASE_RESULTS_INVALID_QUERY"


@pytest.mark.parametrize("kind", ["accounts", "backtests"])
@pytest.mark.parametrize(
    "status,code",
    [
        (409, "RELEASE_RESULTS_CONTEXT_CHANGED"),
        (503, "RELEASE_RESULTS_CAPACITY_EXCEEDED"),
        (403, "RELEASE_RESULTS_SCOPE_MISMATCH"),
    ],
)
def test_every_admission_error_is_no_store_and_preserves_normal_cleanup(
    monkeypatch, client, kind, status, code
):
    events, readers = install(monkeypatch, client)
    readers[
        "account_directory" if kind == "accounts" else "backtest_directory"
    ].side_effect = ResultsRejected(code, status)
    result = client.get(PATH + "/" + kind, params={"scope": "fixture", "instrument_id": "TEST:X"})
    assert result.status_code == status and result.headers["cache-control"] == "no-store"
    assert result.json()["detail"]["code"] == code
    assert events[-3:] == ["session-exit", "transaction-exit", "connection-exit"]


def test_unknown_failure_is_redacted_and_no_store(monkeypatch, client):
    _, readers = install(monkeypatch, client)
    readers["backtest_directory"].side_effect = RuntimeError(
        "postgresql://secret:password@private/db"
    )
    result = client.get(PATH + "/backtests", params={"scope": "fixture", "instrument_id": "TEST:X"})
    assert result.status_code == 503 and result.headers["cache-control"] == "no-store"
    assert "password" not in result.text and "private" not in result.text


def test_backtests_do_not_accept_account_filters_and_scope_mismatch_is_not_empty(client):
    params = {"scope": "fixture", "instrument_id": "TEST:X", "include_archived": "true"}
    result = client.get(PATH + "/backtests", params=params)
    assert result.status_code == 422
    result = client.get(PATH + "/accounts", params={"scope": "real", "instrument_id": "TEST:X"})
    assert result.status_code == 403 and result.headers["cache-control"] == "no-store"


def test_normal_app_registers_both_gets_without_initializing_database():
    from laicai.main import create_app
    from laicai.platform.config import Settings

    app = create_app(Settings(database_url=None, static_dir=None))
    paths = app.openapi()["paths"]
    assert "/api/v1/strategies/releases/{release_id}/accounts" in paths
    assert "/api/v1/strategies/releases/{release_id}/backtests" in paths
