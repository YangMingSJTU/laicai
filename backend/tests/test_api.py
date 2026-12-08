from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from laicai.main import create_app
from laicai.platform.config import Settings
from laicai.platform.health import DependencyHealth


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("LAICAI_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAICAI_STATIC_DIR", raising=False)
    with TestClient(create_app(Settings())) as result:
        yield result


def test_liveness_distinguishes_database_and_not_enabled_capabilities(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "alive",
        "stage": "M0",
        "database": {"status": "not_configured", "reason_code": "DATABASE_NOT_CONFIGURED"},
        "collection_enabled": False,
        "simulation_enabled": False,
    }
    assert client.get("/api/v1/ready").status_code == 503


def test_health_does_not_expose_driver_or_connection_details(client):
    class BrokenEngine:
        def connect(self):
            raise OperationalError("SELECT 1", {}, Exception("postgres://user:TOP_SECRET@host"))

        def dispose(self):
            pass

    client.app.state.engine = BrokenEngine()
    response = client.get("/api/v1/health")
    assert response.json()["database"]["status"] == "unreachable"
    assert "TOP_SECRET" not in response.text
    assert "postgres" not in response.text


@pytest.mark.parametrize("configured", [True, False])
def test_health_collection_enabled_reflects_this_app_registered_state_not_worker_presence(
    client, configured
):
    client.app.state.settings = Settings(market_collection_enabled=True)
    engine = object()
    client.app.state.engine = engine
    state = {
        "status": "configured" if configured else "blocked",
        "reason_code": None if configured else "CALENDAR_NOT_READY",
        "metadata_as_of": datetime(2026, 10, 11, tzinfo=UTC) if configured else None,
        "worker_last_scan": None,
        "worker_reason": None,
    }
    try:
        with (
            patch(
                "laicai.platform.health.database_health",
                return_value=DependencyHealth(status="ready"),
            ),
            patch("laicai.market.collection.collection_state", return_value=state) as read,
        ):
            response = client.get("/api/v1/health")
            readiness = client.get("/api/v1/ready")
        assert response.status_code == readiness.status_code == 200
        assert response.json()["collection_enabled"] is configured
        assert readiness.json()["collection_enabled"] is configured
        assert response.json()["simulation_enabled"] is False
        assert read.call_count == 2
        for call in read.call_args_list:
            assert call.args == (engine,)
            assert call.kwargs["enabled"] is True
            assert call.kwargs["now"].tzinfo is not None
    finally:
        client.app.state.engine = None


def test_health_with_no_database_does_not_try_to_read_collection_state(client):
    with patch("laicai.market.collection.collection_state") as read:
        response = client.get("/api/v1/health")
    assert response.json()["collection_enabled"] is False
    read.assert_not_called()


def test_health_sanitizes_a_collection_database_failure(client):
    client.app.state.settings = Settings(market_collection_enabled=True)
    with (
        patch(
            "laicai.platform.health.database_health",
            return_value=DependencyHealth(status="ready"),
        ),
        patch(
            "laicai.market.collection.collection_state",
            side_effect=OperationalError("query", {}, Exception("postgres://TOP_SECRET@host")),
        ),
    ):
        response = client.get("/api/v1/ready")
    assert response.status_code == 503
    assert response.json()["collection_enabled"] is False
    assert response.json()["database"]["reason_code"] == "DATABASE_UNAVAILABLE"
    assert "TOP_SECRET" not in response.text
    assert "postgres" not in response.text


def test_catalog_is_explicitly_an_unverified_candidate(client):
    payload = client.get("/api/v1/instruments").json()
    assert payload["catalog_source"] == "configured_candidate"
    candidate = payload["items"][0]
    assert candidate["id"] == "XSHG:510300"
    assert candidate["verification_status"] == "unverified"
    assert candidate["capabilities"]["daily_bars"]["status"] == "not_connected"
    assert candidate["capabilities"]["simulation"]["status"] == "disabled"


def test_unavailable_overview_never_returns_demo_prices_or_zero_metrics(client):
    payload = client.get("/api/v1/instruments/XSHG:510300/overview").json()
    assert payload["quote"] is None
    assert payload["strategy"] is None
    assert payload["metrics"] == []
    assert payload["data_mode"] == "unavailable"
    assert payload["view_context"]["quote_cutoff"] is None


@pytest.mark.parametrize("section", ["bars", "profile", "distributions", "observations"])
def test_sections_distinguish_not_connected_from_zero_events(client, section):
    response = client.get(f"/api/v1/instruments/XSHG:510300/{section}")
    assert response.status_code == 200
    payload = response.json()
    assert payload["items"] == []
    assert payload["summary"] is None
    assert payload["quality"]["status"] == "not_connected"


def test_context_mismatch_is_rejected_and_unknown_instrument_is_not_fallback(client):
    assert client.get("/api/v1/instruments/UNKNOWN/overview").status_code == 404
    assert client.get("/api/v1/instruments/XSHG:510300/bars?view_context=other").status_code == 409
    assert client.get("/api/v1/instruments/XSHG:510300/bars?interval=1d").status_code == 422
    assert client.get("/api/v1/instruments/XSHG:510300/distributions?limit=1000").status_code == 422


def test_simulation_is_rejected_on_server_not_only_disabled_button(client):
    origin = "http://127.0.0.1:8000"
    inputs = {
        "scope": "real",
        "release_id": "11111111-1111-4111-8111-111111111111",
        "name": "Unconfigured source cannot create",
        "initial_cash": "100000.00",
        "execution_profile_id": "daily-next-open-eod/v1",
    }
    # Exercise the normal closed command, rather than the removed instrument-only stub.
    with patch("laicai.execution.creation_routes.creation_service.create") as create:
        response = client.post(
            origin + "/api/v1/simulations",
            headers={"Origin": origin},
            json={
                **inputs,
                "check_id": "a" * 64,
                "idempotency_key": "create:no-database",
                "confirmed": True,
            },
        )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "SIMULATION_CREATION_UNAVAILABLE"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    create.assert_not_called()
    invalid = client.post(
        origin + "/api/v1/simulations",
        headers={"Origin": origin},
        json={"instrument_id": "XSHG:510300"},
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "REQUEST_VALIDATION_FAILED"


def test_strategy_does_not_claim_a_published_observation(client):
    payload = client.get("/api/v1/strategies/ma-5-20").json()
    assert payload["contract"] == "fixed-market-strategy/v1"
    assert payload["state"] == "rules_only"
    assert payload["view_context"] is None and payload["observation"] is None
    assert "latest_observation" not in payload
    assert "win_rate" not in payload


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/simulations/accounts/old-account/runtime",
        "/api/v1/simulations/product-accounts",
        "/api/v1/simulations/product-accounts/old-account",
        "/api/v1/simulations/product-accounts/old-account/valuation-reports",
    ],
)
def test_removed_experiment_routes_are_not_available(client, path):
    assert client.get(path).status_code == 404


def test_openapi_exposes_no_multi_version_or_product_test_routes(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert not any("product-accounts" in path for path in paths)
    # Both diagnostics are normal current-version business, not a retired
    # multi-version account runtime or a test-only product route.
    assert {path for path in paths if path.endswith("/runtime")} == {
        "/api/v1/strategies/releases/{release_id}/runtime",
        "/api/v1/runtime",
    }
    assert "/api/v1/simulations/accounts" in paths


def test_static_serving_leaves_unknown_api_and_files_as_404(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("LAICAI_DATABASE_URL", raising=False)
    (tmp_path / "index.html").write_text("<html>fixture shell</html>", encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("// fixture", encoding="utf-8")
    with TestClient(create_app(Settings(static_dir=tmp_path))) as client:
        assert client.get("/").status_code == 200
        assert client.get("/market").status_code == 200
        assert client.get("/assets/app.js").status_code == 200
        assert client.get("/api/v1/nonexistent").status_code == 404
        assert client.get("/.env").status_code == 404
        assert client.get("/unknown").status_code == 404
