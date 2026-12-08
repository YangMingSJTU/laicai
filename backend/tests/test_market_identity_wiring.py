"""Registered catalog identity must reach quotes and watchlists without static fallback."""

import os
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, insert, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from laicai.main import create_app
from laicai.market import catalog
from laicai.market.catalog import (
    CatalogIdentityUnavailable,
    candidate_instrument,
    registered_instrument,
    stock_candidate_instrument,
)
from laicai.market.models import Instrument, WatchlistItem
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import DependencyHealth, database_health


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("LAICAI_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAICAI_STATIC_DIR", raising=False)
    with TestClient(create_app(Settings()), base_url="http://127.0.0.1:8000") as result:
        yield result


def registered(*, verified=True):
    data = candidate_instrument().model_dump(mode="json")
    if verified:
        data.update(name="华泰柏瑞沪深300ETF", verification_status="verified")
        for key in ("daily_bars", "research"):
            data["capabilities"][key] = {
                "status": "available",
                "reason_code": "SOURCE_VERIFIED",
                "reason": "已核验的日线与均线观察。",
            }
    return Instrument(**data)


@contextmanager
def ready_database(client, identity):
    engine = object()
    session = MagicMock(spec=Session)
    session.get.return_value = identity
    session.get.side_effect = lambda _model, identifier: (
        Instrument(**stock_candidate_instrument().model_dump(mode="json"))
        if identity is not None and identifier == catalog.STOCK_CANDIDATE_ID
        else identity
    )
    session.__enter__.return_value = session
    client.app.state.engine = engine
    try:
        with (
            patch(
                "laicai.market.routes.database_health",
                return_value=DependencyHealth(status="ready"),
            ),
            patch("laicai.market.routes.Session", return_value=session),
            patch("laicai.market.routes.history_session", return_value=session),
        ):
            yield session
    finally:
        client.app.state.engine = None


def test_unconfigured_catalog_and_overview_remain_explicit_candidates(client):
    response = client.get("/api/v1/instruments")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["catalog_source"] == "configured_candidate"
    assert response.json()["items"][0]["verification_status"] == "unverified"
    overview = client.get("/api/v1/instruments/XSHG:510300/overview").json()
    assert overview["instrument"] == response.json()["items"][0]
    assert overview["quote"] is None


@pytest.mark.parametrize("verified", [False, True])
def test_registered_catalog_and_empty_overview_use_actual_database_identity(client, verified):
    identity = registered(verified=verified)
    with (
        ready_database(client, identity),
        patch("laicai.market.routes.load_view", return_value=None),
    ):
        response = client.get("/api/v1/instruments")
        overview = client.get("/api/v1/instruments/XSHG:510300/overview")
    assert response.status_code == overview.status_code == 200
    payload = response.json()
    assert payload["catalog_source"] == "registered_catalog"
    expected = "verified" if verified else "unverified"
    assert payload["items"][0]["verification_status"] == expected
    assert payload["items"][0]["name"] == identity.name
    assert overview.json()["instrument"] == payload["items"][0]
    assert overview.json()["quote"] is None
    assert overview.json()["metrics"] == []
    assert payload["items"][0]["capabilities"]["distributions"]["status"] == "not_connected"
    assert payload["items"][0]["capabilities"]["simulation"]["status"] == "disabled"


def test_published_overview_passes_registered_identity_in_the_same_read_session(client):
    identity = registered()
    view = object()
    with (
        ready_database(client, identity) as session,
        patch("laicai.market.routes.load_view", return_value=view) as load,
        patch("laicai.market.routes.overview_data", return_value={"data_mode": "real"}) as render,
    ):
        response = client.get("/api/v1/instruments/XSHG:510300/overview")
    assert response.status_code == 200
    load.assert_called_once_with(session, identity.id)
    assert render.call_args.args[0] is session
    assert render.call_args.args[2] is view
    summary = render.call_args.args[1]
    assert summary["verification_status"] == "verified"
    assert summary["name"] == identity.name


@pytest.mark.parametrize("path", ["", "/XSHG:510300/overview"])
@pytest.mark.parametrize(
    "status,code",
    [("unreachable", "DATABASE_UNAVAILABLE"), ("schema_pending", "MIGRATIONS_REQUIRED")],
)
def test_configured_database_failure_never_falls_back_to_candidate(client, path, status, code):
    client.app.state.engine = object()
    try:
        with patch(
            "laicai.market.routes.database_health",
            return_value=DependencyHealth(status=status, reason_code=code),
        ):
            response = client.get(f"/api/v1/instruments{path}")
    finally:
        client.app.state.engine = None
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == code
    assert "items" not in response.json()


@pytest.mark.parametrize("path", ["", "/XSHG:510300/overview"])
def test_registered_identity_missing_is_explicit_catalog_failure(client, path):
    with ready_database(client, None):
        response = client.get(f"/api/v1/instruments{path}")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "CATALOG_UNAVAILABLE"


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "XSHE:510300"),
        ("symbol", "510301"),
        ("venue", "XSHE"),
        ("asset_type", "stock"),
        ("currency", "USD"),
        ("timezone", "UTC"),
        ("verification_status", "trusted"),
        ("capabilities", {"daily_bars": {"status": "invented"}}),
        ("name", " "),
    ],
)
def test_registered_identity_cannot_change_configured_identity_or_return_invalid_metadata(
    field, value
):
    identity = registered()
    setattr(identity, field, value)
    session = MagicMock(spec=Session)
    session.get.return_value = identity
    with pytest.raises(CatalogIdentityUnavailable):
        registered_instrument(session, candidate_instrument())


def test_database_error_after_health_check_is_sanitized(client):
    with ready_database(client, registered()) as session:
        session.get.side_effect = OperationalError(
            "query", {}, Exception("postgresql://TOP_SECRET@host")
        )
        response = client.get("/api/v1/instruments")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DATABASE_UNAVAILABLE"
    assert "TOP_SECRET" not in response.text
    assert "postgresql" not in response.text


@pytest.mark.parametrize("instrument_id", ["510300", "XSHE:510300", "TEST:UNKNOWN", "UNKNOWN"])
def test_unknown_symbols_are_not_registered_identity_fallbacks(client, instrument_id):
    with patch("laicai.market.routes.database_health") as health:
        response = client.get(f"/api/v1/instruments/{instrument_id}/overview")
    assert response.status_code == 404
    health.assert_not_called()


@pytest.mark.integration
def test_watchlist_put_returns_registered_identity_and_preserves_original_membership(monkeypatch):
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to a migrated dedicated PostgreSQL test database")
    settings = Settings(database_url=SecretStr(url))
    engine = create_database_engine(settings)
    database = engine.url.database or ""
    assert "test" in database.lower().split("_"), "A dedicated test database is required"
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT current_database()")) == database
    assert database_health(engine).status == "ready"
    token = uuid4().hex.upper()
    candidate = candidate_instrument().model_copy(
        update={"id": f"TEST:{token}", "symbol": token, "venue": "TEST", "name": "合成候选"}
    )
    identity = candidate.model_copy(
        update={"name": "合成已登记身份", "verification_status": "fixture"}
    )
    added_at = datetime(2026, 1, 1, tzinfo=UTC)
    with engine.begin() as connection:
        connection.execute(insert(Instrument).values(**identity.model_dump(mode="json")))
        connection.execute(
            insert(WatchlistItem).values(instrument_id=identity.id, added_at=added_at)
        )
    original = catalog.configured_instruments()
    monkeypatch.setattr(catalog, "configured_instruments", lambda: [*original, candidate])
    monkeypatch.delenv("LAICAI_STATIC_DIR", raising=False)
    try:
        with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:
            path = f"/api/v1/watchlist/{identity.id}"
            first = client.put(path)
            second = client.put(path)
            assert first.status_code == second.status_code == 200
            assert first.json() == second.json()
            assert first.json()["instrument"] == identity.model_dump(mode="json")
            assert datetime.fromisoformat(first.json()["added_at"]) == added_at
            assert first.json() in client.get("/api/v1/watchlist").json()["items"]
    finally:
        with engine.begin() as connection:
            connection.execute(
                delete(WatchlistItem).where(WatchlistItem.instrument_id == identity.id)
            )
            connection.execute(delete(Instrument).where(Instrument.id == identity.id))
        engine.dispose()
