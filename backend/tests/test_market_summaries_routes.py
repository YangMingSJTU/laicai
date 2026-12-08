"""No-resource ASGI framing for the complete two-instrument saved quote read."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from market_summaries_test_support import no_external_resources as no_external_resources
from sqlalchemy.exc import SQLAlchemyError

from laicai.market import summaries

PATH = "/api/v1/market-summaries"


@pytest.fixture
def client():
    app = FastAPI()
    app.state.engine = None
    app.include_router(summaries.router, prefix="/api/v1")
    with TestClient(app) as result:
        yield result


def install(monkeypatch, client):
    events = []

    class Connection:
        active = readonly = False

        def __enter__(self):
            events.append("connection")
            return self

        def __exit__(self, *_):
            assert not self.active
            events.append("connection-exit")

        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            events.append("RR")
            return self

        @contextmanager
        def begin(self):
            assert not self.active
            self.active = True
            events.append("begin")
            try:
                yield
            finally:
                self.active = False
                events.append("transaction-exit")

        def execute(self, query):
            assert self.active and not self.readonly
            assert str(query) == "SET TRANSACTION READ ONLY"
            self.readonly = True
            events.append("RO")

    connection = Connection()

    class Session:
        def __init__(self, bind, *, autoflush):
            assert bind is connection and autoflush is False
            assert connection.active and connection.readonly
            events.append("session")

        def __enter__(self):
            return self

        def __exit__(self, *_):
            events.append("session-exit")

    def reader(session):
        assert type(session) is Session and connection.active and connection.readonly
        events.append("read")
        return {"contract": "offline-route-sentinel"}

    engine = SimpleNamespace(connect=Mock(return_value=connection))
    client.app.state.engine = engine
    monkeypatch.setattr(summaries, "Session", Session)
    mocked = Mock(side_effect=reader)
    monkeypatch.setattr(summaries, "load_summaries", mocked)
    return events, engine, mocked


def test_one_rr_readonly_transaction_no_autoflush_or_health_connection(monkeypatch, client):
    events, engine, reader = install(monkeypatch, client)
    response = client.get(PATH)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"contract": "offline-route-sentinel"}
    assert events == [
        "RR",
        "connection",
        "begin",
        "RO",
        "session",
        "read",
        "session-exit",
        "transaction-exit",
        "connection-exit",
    ]
    engine.connect.assert_called_once_with()
    reader.assert_called_once()


@pytest.mark.parametrize(
    "query", ["?symbol=600519", "?scope=fixture", "?page=1", "?x=1&x=2", "?x="]
)
def test_no_query_or_arbitrary_symbol_is_accepted(monkeypatch, client, query):
    _, engine, reader = install(monkeypatch, client)
    response = client.get(PATH + query)
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == "INVALID_MARKET_SUMMARIES_QUERY"
    engine.connect.assert_not_called()
    reader.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        summaries.SummaryRejected(),
        SQLAlchemyError("PRIVATE-DATABASE-CANARY"),
        KeyError("PRIVATE-ROW-CANARY"),
        RuntimeError("PRIVATE-SOURCE-CANARY"),
    ],
)
def test_any_bad_latest_or_database_error_is_a_static_whole_batch_503(monkeypatch, client, error):
    events, _, reader = install(monkeypatch, client)
    reader.side_effect = error
    response = client.get(PATH)
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == "MARKET_SUMMARIES_UNAVAILABLE"
    assert "PRIVATE" not in response.text
    assert "transaction-exit" in events and "connection-exit" in events


def test_absent_database_is_not_a_configured_quote_fallback(client):
    response = client.get(PATH)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "MARKET_SUMMARIES_UNAVAILABLE"
    assert response.headers["cache-control"] == "no-store"


def test_normal_application_registers_the_same_public_get_without_starting_lifespan():
    from laicai.main import create_app
    from laicai.platform.config import Settings

    app = create_app(Settings(database_url=None, static_dir=None, incident_monitor_enabled=False))
    assert set(app.openapi()["paths"][PATH]) == {"get"}
    assert app.state.engine is None
