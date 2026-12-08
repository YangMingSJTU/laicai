"""Normal-app HTTP wiring only: owned TEST files, no live DB/source/model or public grant."""

import hashlib
import os
import urllib.request
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from laicai.market import intraday_collector, intraday_time, intraday_transport
from laicai.market import opportunities_service as service
from laicai.market import opportunities_store as store
from laicai.market.opportunities_contract import canonical
from laicai.platform.config import Settings


@pytest.fixture(autouse=True)
def isolated_optional_settings(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("LAICAI_", "PG", "PROCRASTINATE_")):
            monkeypatch.delenv(key)


def forbidden(*_args, **_kwargs):
    pytest.fail("HTTP read must not open a network/PG/model, run a collector, or write a store")


def app_for(monkeypatch, **changes):
    # Import after inherited optional journal/DB/auth settings have been cleared.
    from laicai import main

    monkeypatch.setattr(main, "create_database_engine", forbidden)
    monkeypatch.setattr(intraday_collector, "run_collector", forbidden)
    monkeypatch.setattr(intraday_transport, "fetch", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)
    # TestClient uses its own in-process transport, never either network transport.
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)
    config = Settings(database_url=None, **changes)
    return main.create_app(config), config


def forbid_store_writes(monkeypatch):
    for name in ("initialize", "insert"):
        monkeypatch.setattr(store, name, forbidden)
    for name in ("register_review", "import_snapshot", "record_monitor"):
        monkeypatch.setattr(service, name, forbidden)


def assert_safe(response, status):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-type"].startswith("application/json")
    assert len(response.headers["x-request-id"]) == 32
    assert "set-cookie" not in response.headers


def files(root):
    if not root.exists():
        return None
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def test_normal_app_unconfigured_is_truthful_and_keeps_original_collection_config(monkeypatch):
    app, config = app_for(
        monkeypatch,
        intraday_monitor_enabled=True,
        intraday_source_url=SecretStr("http://127.0.0.1:19063/quotes"),
    )
    original = config.model_dump()
    forbid_store_writes(monkeypatch)
    with TestClient(app) as client:
        assert app.state.engine is None
        assert app.state.opportunities_root is None
        assert app.state.opportunities_public is True
        response = client.get("/api/v1/opportunities")
        assert_safe(response, 200)
        result = response.json()
        assert set(result) == {
            "contract",
            "checked_at",
            "status",
            "reason_code",
            "analysis",
            "candidates",
        }
        assert result["contract"] == "opportunities/v1"
        assert result["status"] == "not_ready" and result["reason_code"] == "UNCONFIGURED"
        assert result["analysis"] is None and result["candidates"] == []
        history = client.get("/api/v1/opportunities/history")
        assert_safe(history, 200)
        assert history.json()["contract"] == "opportunities-history/v1"
        assert history.json()["items"] == [] and history.json()["has_more"] is False
        assert config.model_dump() == original
        assert intraday_time.COLLECTION_INTERVAL_SECONDS == 300
        assert intraday_time.POLL_INTERVAL_SECONDS == 60
    assert app.state.local_shutdown_state == {
        "monitor_drained": True,
        "engine_cleanup_confirmed": True,
    }


def test_root_is_startup_bound_and_missing_store_get_never_provisions_files(tmp_path, monkeypatch):
    approved = tmp_path / "TEST-approved-not-provisioned"
    other = tmp_path / "PRIVATE-QUERY-NOT-A-CONFIG"
    app, config = app_for(monkeypatch, opportunities_root=approved)
    forbid_store_writes(monkeypatch)
    # Neither subsequent environment drift nor mutation of the caller's root
    # redirects this already constructed app to a different directory.
    monkeypatch.setenv("LAICAI_OPPORTUNITIES_ROOT", str(other))
    config.opportunities_root = other
    with TestClient(app) as client:
        assert app.state.engine is None
        assert app.state.opportunities_root == approved
        for endpoint in (
            "/api/v1/opportunities",
            "/api/v1/opportunities/history",
            "/api/v1/opportunities/history/" + "a" * 64,
        ):
            response = client.get(endpoint)
            assert_safe(response, 503)
            assert response.json()["detail"]["code"] == "OPPORTUNITIES_UNAVAILABLE"
            assert str(approved) not in response.text and str(other) not in response.text
    assert files(approved) is None and files(other) is None


def test_nonempty_test_store_stays_restricted_in_real_app_and_every_read_is_ro(
    tmp_path, monkeypatch
):
    from test_opportunities import DOCUMENT, NOW, review, source

    root = tmp_path / "owned-TEST-opportunities"
    store.initialize(root, test=True)
    permission = review()
    service.register_review(
        root, permission, {"test.txt": DOCUMENT}, operator_approved=True, now=NOW
    )
    receipt = service.import_snapshot(
        root, canonical(source()).encode(), request_id=str(uuid4()), now=NOW
    )
    before = files(root)
    original_connect = store.connect
    reads = []

    def read_only(actual_root, *, write=False):
        assert actual_root == root and write is False
        connection = original_connect(actual_root, write=write)
        assert connection.execute("PRAGMA query_only").fetchone()[0] == 1
        assert connection.execute("SELECT test FROM meta WHERE id=1").fetchone()[0] == 1
        reads.append(actual_root)
        return connection

    app, _ = app_for(monkeypatch, opportunities_root=root)
    monkeypatch.setattr(store, "connect", read_only)
    forbid_store_writes(monkeypatch)
    with TestClient(app) as client:
        assert app.state.opportunities_public is True and app.state.engine is None
        for endpoint in (
            "/api/v1/opportunities",
            "/api/v1/opportunities/history/" + receipt["analysis_id"],
        ):
            response = client.get(endpoint)
            assert_safe(response, 200)
            assert response.json()["status"] == "restricted"
            assert response.json()["reason_code"] == "TEST_DATA_NOT_PUBLIC"
            assert response.json()["analysis"] is None and response.json()["candidates"] == []
            assert "TEST Stock" not in response.text
        history = client.get("/api/v1/opportunities/history")
        assert_safe(history, 200)
        assert history.json()["items"] == []
        assert app.state.opportunities_public is True
    assert len(reads) == 3
    assert files(root) == before


@pytest.mark.parametrize(
    "method,endpoint,status",
    [
        ("GET", "/api/v1/opportunities?root=PRIVATE_QUERY_SENTINEL", 422),
        ("GET", "/api/v1/opportunities/history?public=false", 422),
        ("GET", "/api/v1/opportunities/history/not-a-hash", 422),
        ("POST", "/api/v1/opportunities", 405),
        ("PUT", "/api/v1/opportunities/history", 405),
        ("DELETE", "/api/v1/opportunities/history/" + "a" * 64, 405),
        ("GET", "/api/v1/opportunities/import", 404),
        ("POST", "/api/v1/opportunities/observe", 404),
    ],
)
def test_query_write_and_private_routes_never_reach_data_or_producers(
    tmp_path, monkeypatch, method, endpoint, status
):
    app, _ = app_for(monkeypatch, opportunities_root=tmp_path / "TEST-never-created")
    monkeypatch.setattr(service, "read_snapshot", forbidden)
    monkeypatch.setattr(service, "read_history", forbidden)
    forbid_store_writes(monkeypatch)
    with TestClient(app) as client:
        response = client.request(method, endpoint)
        assert response.status_code == status
        assert "PRIVATE_QUERY_SENTINEL" not in response.text
        if status == 422:
            assert_safe(response, 422)
            assert response.json()["detail"]["code"] in {
                "OPPORTUNITIES_QUERY_INVALID",
                "OPPORTUNITIES_ID_INVALID",
            }
        assert app.state.opportunities_public is True and app.state.engine is None
    assert files(tmp_path) == {}


def test_main_safety_keeps_reader_failure_closed_and_redacted(monkeypatch):
    app, _ = app_for(monkeypatch)

    def broken_reader(*_args, **_kwargs):
        raise RuntimeError("PRIVATE_READER_LOCATION_AND_TOKEN")

    monkeypatch.setattr(service, "read_snapshot", broken_reader)
    with TestClient(app) as client:
        response = client.get("/api/v1/opportunities")
        assert_safe(response, 503)
        assert response.json()["detail"] == {"code": "OPPORTUNITIES_UNAVAILABLE"}
        assert "PRIVATE_READER_LOCATION_AND_TOKEN" not in response.text
        assert app.state.engine is None
