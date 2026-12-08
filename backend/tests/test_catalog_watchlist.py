from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from laicai.main import create_app
from laicai.market.catalog import candidate_instrument, search_instruments
from laicai.platform.config import Settings
from laicai.platform.health import DependencyHealth


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("LAICAI_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAICAI_STATIC_DIR", raising=False)
    with TestClient(create_app(Settings()), base_url="http://127.0.0.1:8000") as client:
        yield client


@pytest.mark.parametrize("query", ["510300", "沪深300", " xsHG:510300 ", "ETF"])
def test_catalog_search_matches_name_symbol_venue_and_canonical_id(client, query):
    response = client.get("/api/v1/instruments", params={"q": query})
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == ["XSHG:510300"]


@pytest.mark.parametrize(
    "params",
    [{"q": "不存在"}, {"venue": "XSHE"}, {"asset_type": "bond"}, {"q": "demo-stock"}],
)
def test_catalog_has_no_fallback_for_no_match(client, params):
    assert client.get("/api/v1/instruments", params=params).json()["items"] == []


def test_catalog_filters_combine_without_enabling_unverified_capabilities(client):
    response = client.get(
        "/api/v1/instruments", params={"q": "300", "venue": "xshg", "asset_type": "ETF"}
    )
    assert response.json()["items"][0]["capabilities"]["daily_bars"]["status"] == "not_connected"
    assert len(response.json()["items"]) == 1


@pytest.mark.parametrize("key,limit", [("q", 80), ("venue", 16), ("asset_type", 16)])
def test_catalog_rejects_oversized_search_inputs(client, key, limit):
    assert client.get("/api/v1/instruments", params={key: "a" * (limit + 1)}).status_code == 422


def test_search_does_not_collapse_same_symbol_on_distinct_venues():
    first = candidate_instrument()
    second = first.model_copy(update={"id": "XSHE:510300", "venue": "XSHE"})
    items = [first, second]
    assert len(search_instruments(items, "510300")) == 2
    assert search_instruments(items, "xshe:510300") == [second]
    assert search_instruments(items, "510300", venue="xshg") == [first]


@pytest.mark.parametrize("method", ["get", "put", "delete"])
def test_watchlist_without_database_is_explicitly_unavailable(client, method):
    path = "/api/v1/watchlist" + ("" if method == "get" else "/XSHG:510300")
    response = getattr(client, method)(path)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_NOT_CONFIGURED"
    assert response.json()["detail"]["message"]
    assert "items" not in response.json()


@pytest.mark.parametrize("method", ["put", "delete"])
@pytest.mark.parametrize("instrument_id", ["UNKNOWN", "demo-stock", "510300"])
def test_unknown_and_demo_ids_are_rejected_before_database_access(client, method, instrument_id):
    response = getattr(client, method)(f"/api/v1/watchlist/{instrument_id}")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "INSTRUMENT_NOT_FOUND"


def test_put_rejects_unknown_qualified_id_but_delete_checks_persisted_identity(client):
    assert client.put("/api/v1/watchlist/XSHE:510300").status_code == 404
    response = client.delete("/api/v1/watchlist/XSHE:510300")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_NOT_CONFIGURED"


@pytest.mark.parametrize("method", ["put", "delete"])
def test_watchlist_path_has_a_length_limit(client, method):
    assert getattr(client, method)(f"/api/v1/watchlist/{'a' * 65}").status_code == 422


@pytest.mark.parametrize("method", ["put", "delete"])
@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": "http://localhost:12345"},
        {"Origin": "http://localhost:5173/path"},
        {"Origin": "http://localhost:bad"},
        {"Origin": "http://user@localhost:5173"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Host": "evil.example", "Origin": "http://evil.example"},
        {"Host": "evil.example"},
    ],
)
def test_browser_cross_site_writes_and_dns_rebinding_are_rejected(client, method, headers):
    response = getattr(client, method)("/api/v1/watchlist/XSHG:510300", headers=headers)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "ORIGIN_NOT_ALLOWED"
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize(
    "origin",
    [
        None,
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ],
)
def test_local_writes_reach_database_gate_and_canonicalize_ids(client, origin):
    headers = {"Origin": origin} if origin else {}
    response = client.put("/api/v1/watchlist/%20xshg:510300%20", headers=headers)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_NOT_CONFIGURED"


def test_same_origin_local_application_can_use_a_dynamic_port(client):
    response = client.put(
        "/api/v1/watchlist/XSHG:510300",
        headers={"Host": "localhost:48151", "Origin": "http://localhost:48151"},
    )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_NOT_CONFIGURED"


@pytest.mark.parametrize("method", ["get", "put", "delete"])
@pytest.mark.parametrize(
    "status,code",
    [("schema_pending", "MIGRATIONS_REQUIRED"), ("unreachable", "DATABASE_UNAVAILABLE")],
)
def test_database_failures_are_structured_not_empty_success(client, method, status, code):
    path = "/api/v1/watchlist" + ("" if method == "get" else "/XSHG:510300")
    with patch(
        "laicai.market.watchlist_routes.database_health",
        return_value=DependencyHealth(status=status, reason_code=code),
    ):
        response = getattr(client, method)(path)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == code


@pytest.mark.parametrize(
    "method,operation", [("get", "list"), ("put", "add"), ("delete", "remove")]
)
def test_database_failure_after_health_check_does_not_leak_credentials(client, method, operation):
    path = "/api/v1/watchlist" + ("" if method == "get" else "/XSHG:510300")
    with (
        patch(
            "laicai.market.watchlist_routes.database_health",
            return_value=DependencyHealth(status="ready"),
        ),
        patch(
            f"laicai.market.watchlist_routes.{operation}_watchlist",
            side_effect=OperationalError(
                "statement", {}, Exception("postgresql://TOP_SECRET@host")
            ),
        ),
    ):
        response = getattr(client, method)(path)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_UNAVAILABLE"
    assert "TOP_SECRET" not in response.text
    assert "postgresql" not in response.text


def test_watchlist_preflight_does_not_enable_cross_origin_requests(client):
    response = client.options(
        "/api/v1/watchlist/XSHG:510300",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "PUT"},
    )
    assert "access-control-allow-origin" not in response.headers
