"""Real PostgreSQL acceptance; each test owns only its unique synthetic identity rows."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from laicai.main import create_app
from laicai.market import catalog
from laicai.market.models import Instrument, WatchlistItem
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.migrate import main as migrate

pytestmark = pytest.mark.integration


@pytest.fixture
def workspace(monkeypatch):
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to a migrated dedicated PostgreSQL test database")
    monkeypatch.delenv("LAICAI_STATIC_DIR", raising=False)
    settings = Settings(database_url=SecretStr(url))
    engine = create_database_engine(settings)
    assert database_health(engine).status == "ready", "Migrate the dedicated test database first"
    token = uuid4().hex.upper()
    originals = catalog.configured_instruments()
    # Same symbol on two synthetic venues demonstrates that identity is not just a ticker.
    items = [
        catalog.candidate_instrument().model_copy(
            update={"id": f"{venue}:{token}", "symbol": token, "venue": venue, "name": "测试身份"}
        )
        for venue in ("XTA", "XTB")
    ]
    ids = [item.id for item in items]
    with engine.begin() as connection:
        connection.execute(insert(Instrument), [item.model_dump(mode="json") for item in items])
    monkeypatch.setattr(catalog, "configured_instruments", lambda: [*originals, *items])
    try:
        yield settings, engine, items
    finally:
        # Never clear tables or remove a real candidate/user watchlist entry.
        with engine.begin() as connection:
            connection.execute(delete(WatchlistItem).where(WatchlistItem.instrument_id.in_(ids)))
            connection.execute(delete(Instrument).where(Instrument.id.in_(ids)))
        engine.dispose()


def new_client(settings):
    return TestClient(create_app(settings), base_url="http://127.0.0.1:8000")


def test_watchlist_persists_between_independent_applications_and_delete_preserves_catalog(
    workspace,
):
    settings, engine, items = workspace
    instrument_id = items[0].id
    path = f"/api/v1/watchlist/{instrument_id}"
    with Session(engine) as session:
        identities_before = set(session.scalars(select(Instrument.id)))
        watchlist_before = set(session.scalars(select(WatchlistItem.instrument_id)))
    with new_client(settings) as first:
        response = first.put(path)
        assert response.status_code == 200
        entry = response.json()
        assert entry["instrument"]["id"] == instrument_id
        assert entry["instrument"]["verification_status"] == "unverified"
        assert datetime.fromisoformat(entry["added_at"]).utcoffset() is not None
        assert first.put(path.lower()).json() == entry
        assert first.put(path).json() == entry
    with new_client(settings) as second:
        response = second.get("/api/v1/watchlist")
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        payload = response.json()
        assert entry in payload["items"]
        assert payload["total"] == len(payload["items"])
        assert second.delete(path).status_code == 204
        assert second.delete(path).status_code == 204
        assert not any(
            item["instrument"]["id"] == instrument_id
            for item in second.get("/api/v1/watchlist").json()["items"]
        )
    with Session(engine) as session:
        assert set(session.scalars(select(Instrument.id))) == identities_before
        assert set(session.scalars(select(WatchlistItem.instrument_id))) == watchlist_before


def test_concurrent_put_is_one_row_with_one_timestamp_and_repeated_delete_is_safe(workspace):
    settings, engine, items = workspace
    path = f"/api/v1/watchlist/{items[0].id}"

    def send(method):
        with new_client(settings) as client:
            return getattr(client, method)(path)

    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(send, ["put"] * 6))
    assert all(response.status_code == 200 for response in responses)
    assert len({response.json()["added_at"] for response in responses}) == 1
    with Session(engine) as session:
        assert (
            len(
                session.scalars(
                    select(WatchlistItem).where(WatchlistItem.instrument_id == items[0].id)
                ).all()
            )
            == 1
        )
    with ThreadPoolExecutor(max_workers=3) as pool:
        deleted = list(pool.map(send, ["delete"] * 3))
    assert all(response.status_code == 204 and not response.content for response in deleted)
    with Session(engine) as session:
        assert session.get(WatchlistItem, items[0].id) is None
        assert session.get(Instrument, items[0].id) is not None


def test_same_symbol_on_two_venues_keeps_separate_watchlist_identities(workspace):
    settings, _, items = workspace
    with new_client(settings) as client:
        for item in items:
            assert client.put(f"/api/v1/watchlist/{item.id}").status_code == 200
        payload = client.get("/api/v1/watchlist").json()
        selected = [
            entry for entry in payload["items"] if entry["instrument"]["symbol"] == items[0].symbol
        ]
        assert {entry["instrument"]["id"] for entry in selected} == {item.id for item in items}
        assert client.delete(f"/api/v1/watchlist/{items[0].id}").status_code == 204
        remaining = client.get("/api/v1/watchlist").json()["items"]
        assert any(entry["instrument"]["id"] == items[1].id for entry in remaining)


def test_repeated_migration_preserves_catalog_and_watchlist_timestamps(workspace, monkeypatch):
    settings, engine, items = workspace
    with new_client(settings) as client:
        entry = client.put(f"/api/v1/watchlist/{items[0].id}").json()
    monkeypatch.setenv("LAICAI_DATABASE_URL", settings.require_database_url())
    migrate()
    migrate()
    assert database_health(engine).status == "ready"
    with new_client(settings) as client:
        assert entry in client.get("/api/v1/watchlist").json()["items"]
        assert client.get("/api/v1/instruments").json()["items"][0]["id"] == "XSHG:510300"


def test_missing_registered_identity_rejects_write_without_recreating_market_data(workspace):
    settings, engine, items = workspace
    with engine.begin() as connection:
        connection.execute(delete(Instrument).where(Instrument.id == items[0].id))
    with new_client(settings) as client:
        response = client.put(f"/api/v1/watchlist/{items[0].id}")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "CATALOG_UNAVAILABLE"
    with Session(engine) as session:
        assert session.get(Instrument, items[0].id) is None
        assert session.get(WatchlistItem, items[0].id) is None


def test_retired_catalog_identity_can_be_removed_but_cannot_be_added_again(workspace, monkeypatch):
    settings, engine, items = workspace
    instrument_id = items[0].id
    path = f"/api/v1/watchlist/{instrument_id}"
    with new_client(settings) as client:
        entry = client.put(path).json()
        monkeypatch.setattr(
            catalog, "configured_instruments", lambda: [catalog.candidate_instrument()]
        )
        assert entry in client.get("/api/v1/watchlist").json()["items"]
        assert client.put(path).status_code == 404
        assert client.delete(path.lower()).status_code == 204
        assert client.delete(path).status_code == 204
        assert client.delete(f"/api/v1/watchlist/UNKNOWN:{uuid4().hex}").status_code == 404
    with Session(engine) as session:
        assert session.get(Instrument, instrument_id) is not None
        assert session.get(WatchlistItem, instrument_id) is None
