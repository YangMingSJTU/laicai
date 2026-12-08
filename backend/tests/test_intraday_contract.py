"""The new monitor admits only explicit, closed local-relay facts."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from laicai.market import intraday_routes, intraday_transport
from laicai.market.intraday_contract import (
    CreateRule,
    IntradayRejected,
    SourceBatch,
    configured_source,
    crossed,
    is_fresh,
    source_url,
)

NOW = datetime(2026, 11, 23, 3, 0, tzinfo=UTC)


def batch(**changes):
    quote = {
        "instrument_id": "TEST:MINUTE",
        "name": "合成监控",
        "price": "10.00000001",
        "previous_close": None,
        "quote_at": NOW.isoformat(),
        "market_status": "trading",
        **changes,
    }
    return {"contract": "intraday-quotes/v1", "source_id": "test-relay", "quotes": [quote]}


@pytest.mark.parametrize(
    "value",
    [
        "https://127.0.0.1:8080/quotes",
        "http://localhost:8080/quotes",
        "http://example.com:8080/quotes",
        "http://127.0.0.1/quotes",
        "http://127.0.0.1:8080",
        "http://user:password@127.0.0.1:8080/quotes",
        "http://127.0.0.1:8080/quotes?key=secret",
        "http://127.0.0.1:8080/quotes#fragment",
        "http://127.0.0.1:8080//foreign",
        "http://127.0.0.1:8080/quotes\r\nX: bad",
        "http://127.0.0.2:8080/quotes",
    ],
)
def test_relay_is_explicit_numeric_loopback_without_credentials(value):
    with pytest.raises(ValueError):
        source_url(value)


def test_disabled_configuration_never_adopts_an_implicit_source():
    settings = SimpleNamespace(intraday_monitor_enabled=False, intraday_source_url="invalid")
    assert configured_source(settings) is None
    assert source_url("http://127.0.0.1:8080/quotes")
    assert source_url("http://[::1]:8080/quotes")


@pytest.mark.parametrize(
    "changes",
    [
        {"price": 10},
        {"price": "0"},
        {"price": "-1"},
        {"price": "1e2"},
        {"price": "NaN"},
        {"price": "01"},
        {"price": "1.000000001"},
        {"price": "1000000000000"},
        {"previous_close": "0"},
        {"quote_at": 1795402800},
        {"quote_at": True},
        {"quote_at": "2026-11-23"},
        {"quote_at": "2026-11-23T11:00:00+08:00"},
        {"quote_at": "2026-11-23T03:00:00.1234567Z"},
        {"name": "bad\nname"},
        {"instrument_id": "510300"},
        {"market_status": "maybe"},
        {"unexpected": "secret"},
    ],
)
def test_quotes_reject_coercion_unknowns_and_ambiguous_times(changes):
    with pytest.raises(ValidationError):
        SourceBatch.model_validate(batch(**changes))


def test_source_batch_rejects_duplicate_members_and_json_keys():
    raw = batch()
    raw["quotes"] *= 2
    with pytest.raises(ValidationError):
        SourceBatch.model_validate(raw)
    with pytest.raises(IntradayRejected, match="INTRADAY_SOURCE_INVALID"):
        intraday_transport.decode(b'{"contract":"one","contract":"two"}')
    parsed = intraday_transport.decode(json.dumps(batch()).encode())
    assert parsed.quotes[0].price == "10.00000001"


def test_crossing_has_equality_boundary_and_no_repeated_state_alert():
    assert crossed("9", "10", "10", "cross_above")
    assert not crossed("10", "11", "10", "cross_above")
    assert not crossed("11", "11", "10", "cross_above")
    assert crossed("11", "10", "10", "cross_below")
    assert not crossed("10", "9", "10", "cross_below")
    assert is_fresh(NOW, NOW + timedelta(seconds=1), NOW + timedelta(seconds=179))
    assert not is_fresh(NOW, NOW, NOW + timedelta(seconds=180))
    assert not is_fresh(NOW, NOW - timedelta(seconds=1), NOW)


def _app():
    app = FastAPI()
    app.state.engine = None
    app.state.settings = SimpleNamespace(intraday_monitor_enabled=False, intraday_source_url=None)
    app.include_router(intraday_routes.router, prefix="/api/v1")
    return app


def test_unconfigured_get_never_collects_or_changes_state(monkeypatch):
    monkeypatch.setattr(
        intraday_transport, "fetch", lambda *_: pytest.fail("GET must not fetch a source")
    )
    with TestClient(_app(), base_url="http://127.0.0.1:8000") as client:
        result = client.get("/api/v1/monitor")
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"
        assert result.json()["quote_status"] == "unconfigured"
        assert result.json()["instruments"] == []
        assert result.json()["alerts"] == []
        assert client.get("/api/v1/monitor?unexpected=1").status_code == 422


@pytest.mark.parametrize(
    "host,headers",
    [
        ("http://foreign.example", {}),
        ("http://127.0.0.1:8000", {"Origin": "https://foreign.example"}),
        ("http://127.0.0.1:8000", {"Sec-Fetch-Site": "cross-site"}),
    ],
)
def test_rule_writes_reject_foreign_hosts_and_cross_origin_before_database(host, headers):
    command = CreateRule(
        request_id=str(uuid4()),
        instrument_id="TEST:MINUTE",
        side="buy",
        direction="cross_above",
        threshold="10",
    ).model_dump()
    with TestClient(_app(), base_url=host) as client:
        response = client.post("/api/v1/monitor/rules", json=command, headers=headers)
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "ORIGIN_NOT_ALLOWED"
        assert response.headers["cache-control"] == "no-store"
        response = client.post(
            f"/api/v1/monitor/rules/{uuid4()}/enabled",
            json={"request_id": str(uuid4()), "expected_version": 1, "enabled": False},
            headers=headers,
        )
        assert response.status_code == 403


def test_local_rule_write_reaches_closed_database_guard():
    with TestClient(_app(), base_url="http://127.0.0.1:8000") as client:
        response = client.post(
            "/api/v1/monitor/rules",
            json={
                "request_id": str(uuid4()),
                "instrument_id": "TEST:MINUTE",
                "side": "buy",
                "direction": "cross_above",
                "threshold": "10",
            },
            headers={"Origin": "http://127.0.0.1:8000"},
        )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "INTRADAY_DATABASE_UNAVAILABLE"
