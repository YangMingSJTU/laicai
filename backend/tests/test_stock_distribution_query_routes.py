"""Mock HTTP boundaries; no sockets, source reads, DB or main lifespan."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from stock_distribution_query_read_support import loaded_query
from test_stock_distribution_query_read import CHECKED

from laicai.market import stock_distribution_query_read as reader
from laicai.market import stock_distribution_query_routes as routes
from laicai.market.stock_distribution_query_read_contract import (
    StockDistributionQueryReadRejected,
    empty_query,
    project_query,
)
from laicai.platform.http_safety import HttpSafetyMiddleware, validation_error_response

ID = "XSHG:600519"
PATH = f"/api/v1/instruments/{ID}/stock-distributions"


@pytest.fixture
def client():
    app = FastAPI()
    app.state.engine = None
    app.add_middleware(HttpSafetyMiddleware)
    app.add_exception_handler(RequestValidationError, validation_error_response)
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as result:
        yield result


@pytest.fixture
def boundary(client, monkeypatch):
    trace = []

    class Connection:
        def execution_options(self, **options):
            trace.append(("isolation", options))
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            trace.append("closed")

        @contextmanager
        def begin(self):
            trace.append("begin")
            yield
            trace.append("end")

        def execute(self, statement):
            trace.append(str(statement))

    session = MagicMock(spec=Session)
    session.__enter__.return_value = session
    client.app.state.engine = SimpleNamespace(connect=lambda: Connection())
    monkeypatch.setattr(routes, "database_health", lambda _: SimpleNamespace(status="ready"))
    monkeypatch.setattr(reader, "utc_now", lambda: CHECKED)

    def create_session(_connection, **options):
        assert options == {"autoflush": False}
        trace.append("session")
        return session

    monkeypatch.setattr(routes, "Session", create_session)
    monkeypatch.setattr(reader.storage, "load_query", lambda *_a, **_k: loaded_query())
    return trace


def test_no_database_is_not_a_certified_empty_history(client):
    response = client.get(PATH)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_NOT_CONFIGURED"
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("identity", ["XSHG:510300", "XSHE:600519", "TEST:600519", "600519"])
def test_only_supported_stock_before_any_database_access(client, monkeypatch, identity):
    monkeypatch.setattr(routes, "database_health", lambda _: pytest.fail("DB preflight"))
    response = client.get(PATH.replace(ID, identity))
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "INSTRUMENT_NOT_FOUND"
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "query",
    [
        "?limit=0",
        "?limit=21",
        "?limit=01",
        "?limit=true",
        "?limit=1.0",
        "?limit=",
        "?limit=5&limit=5",
        "?cursor=",
        "?cursor=PRIVATE_SENTINEL",
        "?refresh=1",
        "?source=PRIVATE_SENTINEL",
        "?snapshot_id=" + "a" * 64,
    ],
)
def test_exact_parameters_cannot_select_new_sources_or_bypass_cursor(client, monkeypatch, query):
    monkeypatch.setattr(routes, "database_health", lambda _: pytest.fail("DB preflight"))
    response = client.get(PATH + query)
    assert response.status_code == 422
    assert "PRIVATE_SENTINEL" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_limit_mismatch_rejects_before_engine_and_never_implicitly_restarts(client):
    initial = project_query(loaded_query(), checked_at=CHECKED, limit=5, offset=0)
    response = client.get(PATH, params={"limit": 6, "cursor": initial["next_cursor"]})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "STOCK_DISTRIBUTION_QUERY_CONTEXT_MISMATCH"


def test_one_rr_ro_transaction_returns_default_five_and_pinned_next_page(client, boundary):
    response = client.get(PATH)
    assert response.status_code == 200
    first = response.json()
    assert len(first["items"]) == 5 and first["context"]["limit"] == 5
    assert response.headers["cache-control"] == "no-store"
    assert boundary == [
        ("isolation", {"isolation_level": "REPEATABLE READ"}),
        "begin",
        "SET TRANSACTION READ ONLY",
        "SELECT 1",
        "session",
        "end",
        "closed",
    ]
    response = client.get(PATH, params={"cursor": first["next_cursor"]})
    assert response.status_code == 200
    assert [row["position"] for row in response.json()["items"]] == [6, 7, 8, 9]
    assert response.json()["context"]["receipt_id"] == first["context"]["receipt_id"]


def test_snapshot_is_pinned_before_public_check_clock(client, boundary, monkeypatch):
    def checked_clock():
        assert boundary[-1] == "SELECT 1"
        return CHECKED

    monkeypatch.setattr(reader, "utc_now", checked_clock)
    assert client.get(PATH).status_code == 200


def test_configured_storage_empty_is_not_collected_with_no_complete_empty_claim(
    client, boundary, monkeypatch
):
    monkeypatch.setattr(reader.storage, "load_query", lambda *_a, **_k: None)
    response = client.get(PATH)
    assert response.status_code == 200
    assert response.json() == empty_query(checked_at=CHECKED)


@pytest.mark.parametrize(
    "status,code",
    [
        (403, "STOCK_DISTRIBUTION_QUERY_DISABLED"),
        (409, "STOCK_DISTRIBUTION_QUERY_ANCHOR_NOT_FOUND"),
        (409, "STOCK_DISTRIBUTION_QUERY_ANCHOR_INVALID"),
        (503, "STOCK_DISTRIBUTION_QUERY_RECEIPT_MISMATCH"),
        (503, "STOCK_DISTRIBUTION_QUERY_SNAPSHOT_MISMATCH"),
        (503, "STOCK_DISTRIBUTION_QUERY_DATABASE_IDENTITY_MISMATCH"),
        (503, "PRIVATE_SENTINEL"),
    ],
)
def test_known_storage_failures_are_closed_without_returning_old_data(
    client, boundary, monkeypatch, status, code
):
    def fail(*_a, **_k):
        raise reader.storage.StockDistributionQueryStorageRejected(code)

    monkeypatch.setattr(reader.storage, "load_query", fail)
    response = client.get(PATH)
    assert response.status_code == status
    assert "PRIVATE_SENTINEL" not in response.text
    assert "items" not in response.json()
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("where", ["preflight", "storage", "clock"])
def test_unexpected_failure_never_exposes_raw_details(client, boundary, monkeypatch, where):
    def fail(*_a, **_k):
        raise RuntimeError("postgresql://PRIVATE_SENTINEL")

    if where == "preflight":
        monkeypatch.setattr(routes, "database_health", fail)
    elif where == "clock":
        monkeypatch.setattr(reader, "utc_now", fail)
    else:
        monkeypatch.setattr(reader.storage, "load_query", fail)
    response = client.get(PATH)
    assert response.status_code == 503
    assert "PRIVATE_SENTINEL" not in response.text
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "state,code",
    [("schema_pending", "MIGRATIONS_REQUIRED"), ("unreachable", "DATABASE_UNAVAILABLE")],
)
def test_current_schema_health_is_required_before_reading(
    client, boundary, monkeypatch, state, code
):
    monkeypatch.setattr(routes, "database_health", lambda _: SimpleNamespace(status=state))
    response = client.get(PATH)
    assert response.status_code == 503 and response.json()["detail"]["code"] == code
    assert boundary == []


def test_known_read_error_cannot_override_its_fixed_http_status(client, boundary, monkeypatch):
    def fail(*_a, **_k):
        raise StockDistributionQueryReadRejected("STOCK_DISTRIBUTION_QUERY_READ_INVALID", 200)

    monkeypatch.setattr(reader.storage, "load_query", fail)
    assert client.get(PATH).status_code == 503


def test_route_is_registered_by_the_current_app_without_starting_its_lifespan():
    from laicai.main import create_app
    from laicai.platform.config import Settings

    app = create_app(Settings(database_url=None, static_dir=None))
    assert "/api/v1/instruments/{instrument_id}/stock-distributions" in app.openapi()["paths"]
