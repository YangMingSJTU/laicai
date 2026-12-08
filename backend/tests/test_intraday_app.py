"""Actual application seams without a retained database or external quote service."""

import asyncio
import os
import threading
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from laicai import main
from laicai.market import intraday_collector, intraday_transport
from laicai.platform import local_control, runtime_identity
from laicai.platform.config import Settings


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("LAICAI_", "PG")):
            monkeypatch.delenv(key)
    monkeypatch.setattr(
        runtime_identity,
        "freeze_identity",
        lambda _: runtime_identity.RuntimeIdentity(
            source_fingerprint="a" * 64,
            database_target_fingerprint="b" * 64,
            access_policy_fingerprint="c" * 64,
            api_instance_id="00000000-0000-4000-8000-000000000001",
            started_at=datetime.now(UTC),
        ),
    )


def test_default_home_contract_does_not_fetch_quotes_or_require_a_database(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Disabled monitor attempted source IO")

    monkeypatch.setattr(intraday_transport, "fetch", forbidden)
    app = main.create_app(Settings())
    with TestClient(app) as client:
        response = client.get("/api/v1/monitor")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["quote_status"] == "unconfigured"
        assert response.json()["instruments"] == response.json()["alerts"] == []
    assert app.state.local_shutdown_state == {
        "monitor_drained": True,
        "engine_cleanup_confirmed": True,
    }


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1:8765/quotes",
        "http://example.com:8765/quotes",
        "http://localhost:8765/quotes",
        "http://127.0.0.1/quotes",
        "http://127.0.0.1:8765",
        "http://127.0.0.1:8765//quotes",
        "http://user:secret@127.0.0.1:8765/quotes",
        "http://127.0.0.1:8765/quotes?secret=private",
        "http://127.0.0.1:8765/quotes#private",
        "http://127.0.0.1:8765/quotes\r\nprivate",
    ],
)
def test_source_configuration_is_explicit_and_validation_never_echoes_it(url):
    with pytest.raises(ValidationError) as error:
        Settings(intraday_source_url=SecretStr(url))
    assert url not in str(error.value)


def test_source_is_secret_and_independent_of_existing_collection_permissions():
    settings = Settings(
        intraday_source_url=SecretStr("http://127.0.0.1:8765/quotes"),
        market_collection_enabled=True,
    )
    assert settings.intraday_monitor_enabled is False
    assert "8765" not in repr(settings)


def test_shutdown_waits_for_the_independent_collector_before_disposing_engine(monkeypatch):
    entered, left = threading.Event(), threading.Event()
    engine = object()
    monkeypatch.setattr(main, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(main, "install_actor_context", lambda _: None)

    async def collect(actual_engine, _settings):
        assert actual_engine is engine
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            left.set()

    def dispose(actual_engine):
        assert actual_engine is engine and left.is_set()
        return True

    monkeypatch.setattr(intraday_collector, "run_collector", collect)
    monkeypatch.setattr(local_control, "dispose_checked", dispose)
    app = main.create_app(
        Settings(
            database_url=SecretStr("postgresql+psycopg://test:private@127.0.0.1:15439/laicai_test"),
            intraday_monitor_enabled=True,
            intraday_source_url=SecretStr("http://127.0.0.1:8765/quotes"),
        )
    )
    with TestClient(app):
        assert entered.wait(2)
    assert left.is_set()
    assert app.state.local_shutdown_state == {
        "monitor_drained": True,
        "engine_cleanup_confirmed": True,
    }
