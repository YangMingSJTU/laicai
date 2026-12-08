"""Actual ASGI route boundaries using no-IO fake SQL/session collaborators."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from laicai.market import stock_cash_evidence_routes as routes

PATH = "/instruments/XSHG:600519/stock-cash-evidence"


@pytest.fixture
def api(monkeypatch):
    calls = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execution_options(self, **kw):
            calls.append(kw)
            return self

        @contextmanager
        def begin(self):
            calls.append("begin")
            yield

        def execute(self, sql):
            calls.append(str(sql))

    class Session:
        def __init__(self, connection, *, autoflush):
            assert isinstance(connection, Connection) and autoflush is False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            calls.append("session_closed")

    app = FastAPI()
    app.state.engine = SimpleNamespace(connect=lambda: Connection())
    app.include_router(routes.router)
    monkeypatch.setattr(routes, "database_health", lambda _: SimpleNamespace(status="ready"))
    monkeypatch.setattr(routes, "Session", Session)
    monkeypatch.setattr(routes.reader, "utc_now", lambda: "original-check")

    def read(session, instrument_id, *, now):
        assert (
            isinstance(session, Session)
            and instrument_id == "XSHG:600519"
            and now == "original-check"
        )
        calls.append("read")
        return {"closed_test_dto": True}

    monkeypatch.setattr(routes.reader, "load_evidence", read)
    return TestClient(app), app, calls


def test_one_rr_read_only_transaction_and_no_store(api):
    client, _, calls = api
    response = client.get(PATH)
    assert response.status_code == 200 and response.json() == {"closed_test_dto": True}
    assert response.headers["cache-control"] == "no-store"
    assert calls == [
        {"isolation_level": "REPEATABLE READ"},
        "begin",
        "SET TRANSACTION READ ONLY",
        "SELECT 1",
        "read",
        "session_closed",
    ]


@pytest.mark.parametrize("suffix", ["?scope=real", "?limit=20", "?cursor=x", "?x=1&x=2"])
def test_any_query_is_rejected_before_io(api, suffix):
    client, _, calls = api
    response = client.get(PATH + suffix)
    assert response.status_code == 422 and response.headers["cache-control"] == "no-store"
    assert calls == []


def test_other_instrument_is_not_an_alias(api):
    client, _, calls = api
    response = client.get(PATH.replace("600519", "510300"))
    assert response.status_code == 404 and calls == []


@pytest.mark.parametrize("status", ["schema_pending", "unreachable", "not_configured"])
def test_bad_health_never_reads_evidence(api, monkeypatch, status):
    client, _, calls = api
    monkeypatch.setattr(routes, "database_health", lambda _: SimpleNamespace(status=status))
    response = client.get(PATH)
    assert response.status_code == 503 and response.headers["cache-control"] == "no-store"
    assert calls == []


def test_missing_engine_is_explicit_unavailable(api):
    client, app, calls = api
    app.state.engine = None
    response = client.get(PATH)
    assert response.status_code == 503 and calls == []


@pytest.mark.parametrize("suffix,status", [("DISABLED", 403), ("RECEIPT_MISMATCH", 503)])
def test_storage_rejection_is_closed_and_no_store(api, monkeypatch, suffix, status):
    client, _, _ = api

    def read(*_a, **_kw):
        raise routes.storage.StockCashEvidenceStorageRejected(suffix)

    monkeypatch.setattr(routes.reader, "load_evidence", read)
    response = client.get(PATH)
    assert response.status_code == status and response.headers["cache-control"] == "no-store"


def test_arbitrary_diagnostics_are_not_public(api, monkeypatch):
    client, _, _ = api

    def read(*_a, **_kw):
        raise RuntimeError("private password canary")

    monkeypatch.setattr(routes.reader, "load_evidence", read)
    response = client.get(PATH)
    assert response.status_code == 503 and "private" not in response.text
    assert response.headers["cache-control"] == "no-store"
