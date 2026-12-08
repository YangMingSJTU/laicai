"""Stock refresh HTTP projection is isolated, no-store, and never a collector."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from laicai.market import routes
from laicai.market import stock_profile_refresh_read as reader
from laicai.market.stock_profiles import StockProfileStorageRejected

PATH = "/api/v1/instruments/XSHG:600519/stock-profile-refresh"


@pytest.fixture
def client():
    app = FastAPI()
    app.state.engine = None
    app.state.settings = SimpleNamespace(stock_profiles_enabled=False)
    app.include_router(routes.router, prefix="/api/v1")
    return TestClient(app)


@pytest.mark.parametrize(
    "identity", ["XSHG:510300", "XSHE:600519", "600519", "TEST:600519", "unknown"]
)
def test_exact_stock_identity_is_checked_before_database_or_source(client, monkeypatch, identity):
    monkeypatch.setattr(routes, "history_engine", lambda _: pytest.fail("UNEXPECTED_DATABASE"))
    response = client.get(PATH.replace("XSHG:600519", identity))
    assert response.status_code == 404
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(
    "query", ["?refresh=1", "?x=PRIVATE_STOCK_CANARY", "?limit=20", "?x=1&x=2"]
)
def test_query_cannot_schedule_collect_or_select_inputs(client, monkeypatch, query):
    monkeypatch.setattr(routes, "history_engine", lambda _: pytest.fail("UNEXPECTED_DATABASE"))
    response = client.get(PATH + query)
    assert response.status_code == 422
    assert response.headers["Cache-Control"] == "no-store"
    assert "PRIVATE_STOCK_CANARY" not in response.text


def test_no_database_is_unavailable_not_disabled_or_empty_success(client):
    response = client.get(PATH)
    assert response.status_code == 503
    assert response.headers["Cache-Control"] == "no-store"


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
            trace.append("connection_closed")

        @contextmanager
        def begin(self):
            trace.append("begin")
            yield
            trace.append("end")

        def execute(self, statement):
            trace.append(str(statement))

    engine = SimpleNamespace(connect=lambda: Connection())
    monkeypatch.setattr(routes, "history_engine", lambda _: engine)
    session = MagicMock(spec=Session)
    session.__enter__.return_value = session

    def create_session(_connection, **options):
        assert options == {"autoflush": False}
        trace.append("session")
        return session

    def load(_session, **options):
        assert _session is session and options["enabled"] is False
        assert options["checked_at"].utcoffset().total_seconds() == 0
        trace.append("local_status_projection")
        return {"status": "UNIT_HTTP_BOUNDARY_ONLY"}

    monkeypatch.setattr(reader, "Session", create_session)
    monkeypatch.setattr(reader, "load_status", load)
    return trace


def test_status_reads_follow_one_rr_ro_snapshot_and_api_configuration(client, boundary):
    response = client.get(PATH)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert boundary == [
        ("isolation", {"isolation_level": "REPEATABLE READ"}),
        "begin",
        "SET TRANSACTION READ ONLY",
        "SELECT 1",
        "session",
        "local_status_projection",
        "end",
        "connection_closed",
    ]


@pytest.mark.parametrize(
    "code,status",
    [
        ("STOCK_PROFILE_DISABLED", 403),
        ("STOCK_PROFILE_RECEIPT_MISMATCH", 503),
        ("PRIVATE_STOCK_CANARY", 503),
    ],
)
def test_withdrawal_and_storage_errors_are_closed_and_no_store(
    client, boundary, monkeypatch, code, status
):
    def fail(*_, **__):
        raise StockProfileStorageRejected(code)

    monkeypatch.setattr(reader, "load_status", fail)
    response = client.get(PATH)
    assert response.status_code == status
    assert response.headers["Cache-Control"] == "no-store"
    assert "PRIVATE_STOCK_CANARY" not in response.text


@pytest.mark.parametrize("where", ["preflight", "projection"])
def test_unknown_failures_never_echo_source_or_database_diagnostics(
    client, boundary, monkeypatch, where
):
    def fail(*_, **__):
        raise RuntimeError("PRIVATE_STOCK_CANARY")

    monkeypatch.setattr(
        routes if where == "preflight" else reader,
        "history_engine" if where == "preflight" else "load_status",
        fail,
    )
    response = client.get(PATH)
    assert response.status_code == 503
    assert response.headers["Cache-Control"] == "no-store"
    assert "PRIVATE_STOCK_CANARY" not in response.text


def test_schema_refusal_is_preserved_without_collecting(client, monkeypatch):
    def fail(*_):
        raise HTTPException(503, detail={"code": "MIGRATIONS_REQUIRED"})

    monkeypatch.setattr(routes, "history_engine", fail)
    response = client.get(PATH)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "MIGRATIONS_REQUIRED"
    assert response.headers["Cache-Control"] == "no-store"
