"""In-process HTTP framing only: no database, source, tasks or listeners."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from market_summaries_test_support import no_external_resources as no_external_resources
from sqlalchemy.exc import SQLAlchemyError

from laicai.market import analysis_markers as views

PATH = "/api/v1/market-analysis-markers"


@pytest.fixture
def client():
    app = FastAPI()
    app.state.engine = None
    app.include_router(views.router, prefix="/api/v1")
    with TestClient(app) as value:
        yield value


def install(monkeypatch, client):
    events = []

    class Connection:
        active = readonly = False

        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            events.append("RR")
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            assert not self.active

        @contextmanager
        def begin(self):
            self.active = True
            events.append("begin")
            try:
                yield
            finally:
                self.active = False
                events.append("end")

        def execute(self, query):
            assert self.active and not self.readonly and str(query) == "SET TRANSACTION READ ONLY"
            self.readonly = True
            events.append("RO")

    connection = Connection()

    class Session:
        def __init__(self, bind, *, autoflush):
            assert (
                bind is connection
                and autoflush is False
                and connection.active
                and connection.readonly
            )
            events.append("session")

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    def read(session):
        assert type(session) is Session and connection.active and connection.readonly
        events.append("read")
        return {"offline": "route sentinel"}

    engine = SimpleNamespace(connect=Mock(return_value=connection))
    client.app.state.engine = engine
    monkeypatch.setattr(views, "Session", Session)
    reader = Mock(side_effect=read)
    monkeypatch.setattr(views, "load_markers", reader)
    return events, engine, reader


def test_one_connection_rr_ro_no_autoflush_or_health_transaction(monkeypatch, client):
    events, engine, reader = install(monkeypatch, client)
    response = client.get(PATH)
    assert response.status_code == 200 and response.json() == {"offline": "route sentinel"}
    assert response.headers["cache-control"] == "no-store"
    assert events == ["RR", "begin", "RO", "session", "read", "end"]
    engine.connect.assert_called_once_with()
    reader.assert_called_once()


@pytest.mark.parametrize(
    "query", ["?scope=fixture", "?symbol=510300", "?include_archived=true", "?x=1&x=2"]
)
def test_no_public_arbitrary_scope_symbol_or_archive_entry(monkeypatch, client, query):
    _, engine, reader = install(monkeypatch, client)
    response = client.get(PATH + query)
    assert response.status_code == 422 and response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == "INVALID_MARKET_ANALYSIS_MARKERS_QUERY"
    engine.connect.assert_not_called()
    reader.assert_not_called()


@pytest.mark.parametrize(
    "error,status,code",
    [
        (
            views.AnalysisMarkersRejected(capacity=True),
            422,
            "MARKET_ANALYSIS_MARKERS_CAPACITY_EXCEEDED",
        ),
        (views.AnalysisMarkersRejected(), 503, "MARKET_ANALYSIS_MARKERS_UNAVAILABLE"),
        (SQLAlchemyError("PRIVATE_SYNTHETIC_SQL"), 503, "MARKET_ANALYSIS_MARKERS_UNAVAILABLE"),
        (KeyError("PRIVATE_SYNTHETIC_ROW"), 503, "MARKET_ANALYSIS_MARKERS_UNAVAILABLE"),
    ],
)
def test_errors_are_closed_and_never_fallback_zero(monkeypatch, client, error, status, code):
    events, _, reader = install(monkeypatch, client)
    reader.side_effect = error
    response = client.get(PATH)
    assert response.status_code == status and response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == "no-store" and "PRIVATE" not in response.text
    assert events[-1] == "end"


def test_no_database_has_no_configured_registration_fallback(client):
    response = client.get(PATH)
    assert (
        response.status_code == 503
        and response.json()["detail"]["code"] == "MARKET_ANALYSIS_MARKERS_UNAVAILABLE"
    )


def test_normal_app_registers_current_endpoint_without_opening_lifespan():
    from laicai.main import create_app
    from laicai.platform.config import Settings

    app = create_app(Settings(database_url=None, static_dir=None, incident_monitor_enabled=False))
    assert set(app.openapi()["paths"][PATH]) == {"get"} and app.state.engine is None
