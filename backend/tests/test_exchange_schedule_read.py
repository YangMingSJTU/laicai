from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from exchange_schedule_test_support import NOW
from fastapi import FastAPI
from fastapi.testclient import TestClient

from laicai.execution import readiness_routes as routes
from laicai.market import exchange_schedule_read as reader
from laicai.market.catalog import candidate_instrument, stock_candidate_instrument


def test_read_is_one_rr_readonly_transaction_without_source_io(monkeypatch):
    seen = []
    session = SimpleNamespace(
        __enter__=lambda self: self,
        begin=lambda: nullcontext(),
        execute=lambda statement: seen.append(str(statement)),
    )

    class ReadSession:
        def __init__(self, engine):
            assert engine is sentinel

        def __enter__(self):
            return session

        def __exit__(self, *_):
            return False

    sentinel = object()
    monkeypatch.setattr(reader, "Session", ReadSession)
    monkeypatch.setattr(reader, "database_health", lambda _: SimpleNamespace(status="ready"))
    monkeypatch.setattr(reader, "utc_now", lambda: NOW)
    monkeypatch.setattr(
        reader, "get_schedule_reference", lambda got, at: seen.append((got, at)) or None
    )
    result = reader.get_reference(candidate_instrument(), sentinel)
    assert seen == ["SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY", (session, NOW)]
    assert result == {
        "contract": "exchange-session-reference/v1",
        "instrument_id": "XSHG:510300",
        "venue": "XSHG",
        "timezone": "Asia/Shanghai",
        "checked_at": NOW.isoformat(),
        "reference": None,
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "TEST:XSHG:510300"),
        ("id", "XSHG:123456"),
        ("venue", "XSHE"),
        ("currency", "USD"),
        ("timezone", "UTC"),
        ("verification_status", "fixture"),
        ("symbol", "600519"),
        ("asset_type", "stock"),
    ],
)
def test_unsupported_identity_is_rejected_before_storage(monkeypatch, field, value):
    monkeypatch.setattr(
        reader, "database_health", lambda _: pytest.fail("unexpected database read")
    )
    with pytest.raises(reader.ReferenceUnavailable) as caught:
        reader.get_reference(candidate_instrument().model_copy(update={field: value}), object())
    assert caught.value.status == 403


def test_absent_database_or_health_does_not_return_an_empty_success(monkeypatch):
    with pytest.raises(reader.ReferenceUnavailable):
        reader.get_reference(stock_candidate_instrument(), None)
    monkeypatch.setattr(reader, "database_health", lambda _: SimpleNamespace(status="down"))
    with pytest.raises(reader.ReferenceUnavailable):
        reader.get_reference(stock_candidate_instrument(), object())


def test_raw_storage_failure_stays_private(monkeypatch):
    def fail(_):
        raise RuntimeError("PRIVATE_DRIVER_PASSWORD")

    monkeypatch.setattr(reader, "database_health", fail)
    with pytest.raises(reader.ReferenceUnavailable) as caught:
        reader.get_reference(stock_candidate_instrument(), object())
    assert str(caught.value) == "EXCHANGE_SESSION_REFERENCE_UNAVAILABLE"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(routes, "get_reference", lambda instrument, engine: {"id": instrument.id})
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as value:
        yield value


@pytest.mark.parametrize("identifier", ["XSHG:510300", "XSHG:600519"])
def test_route_identity_and_success_no_store(client, identifier):
    result = client.get(
        "/api/v1/simulations/session-reference", params={"instrument_id": identifier}
    )
    assert result.status_code == 200 and result.json() == {"id": identifier}
    assert result.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "query,status",
    [
        ("", 422),
        ("?instrument_id=", 422),
        ("?instrument_id=xshg:510300", 422),
        ("?instrument_id=%20XSHG:510300", 422),
        ("?instrument_id=XSHG:510300&instrument_id=XSHG:510300", 422),
        ("?instrument_id=XSHG:510300&now=2026-10-24", 422),
        ("?instrument_id=TEST:XSHG:510300", 403),
        ("?instrument_id=XSHG:999999", 404),
    ],
)
def test_route_invalid_queries_are_closed_and_no_store(client, query, status):
    result = client.get("/api/v1/simulations/session-reference" + query)
    assert result.status_code == status
    assert result.headers["cache-control"] == "no-store"


def test_route_errors_are_safe_and_no_store(client, monkeypatch):
    def fail(*_):
        raise reader.ReferenceUnavailable()

    monkeypatch.setattr(routes, "get_reference", fail)
    result = client.get("/api/v1/simulations/session-reference?instrument_id=XSHG:510300")
    assert result.status_code == 503 and result.headers["cache-control"] == "no-store"
    assert result.json()["detail"]["code"] == "EXCHANGE_SESSION_REFERENCE_UNAVAILABLE"
