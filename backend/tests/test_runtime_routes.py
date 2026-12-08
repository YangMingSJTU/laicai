"""Local runtime descriptor is frozen in lifespan; GET has no engine/IO work."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from laicai.platform import runtime_identity as identity
from laicai.platform.config import Settings
from laicai.platform.runtime_routes import router


def descriptor():
    return identity.RuntimeIdentity(
        source_fingerprint="a" * 64,
        database_target_fingerprint="b" * 64,
        access_policy_fingerprint="c" * 64,
        api_instance_id=str(uuid4()),
        started_at=datetime.now(UTC),
    )


def test_get_returns_exact_frozen_memory_and_no_store(monkeypatch):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    value = descriptor()
    app.state.local_runtime_identity = value

    def unavailable(*_args, **_kwargs):
        pytest.fail("runtime GET must not recompute sources or read a database")

    app.state.engine = SimpleNamespace(connect=unavailable)
    monkeypatch.setattr(identity, "source_fingerprint", unavailable)
    monkeypatch.setattr(identity, "database_target_fingerprint", unavailable)
    with TestClient(app) as client:
        for _ in range(3):
            response = client.get("/api/v1/runtime")
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            assert response.json() == value.model_dump(mode="json")
            assert set(response.json()) == {
                "contract",
                "scope",
                "schema_revision",
                "source_fingerprint",
                "database_target_fingerprint",
                "access_policy_fingerprint",
                "api_instance_id",
                "started_at",
            }


@pytest.mark.parametrize("value", [None, {"PRIVATE": "must_not_escape"}, "PRIVATE_RUNTIME_ERROR"])
def test_missing_or_untyped_identity_is_static_503(value):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.state.local_runtime_identity = value
    with TestClient(app) as client:
        response = client.get("/api/v1/runtime")
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": {"code": "RUNTIME_IDENTITY_UNAVAILABLE"}}
    assert "PRIVATE" not in response.text


@pytest.mark.parametrize("query", ["?scope=fixture", "?x=PRIVATE_QUERY", "?x=1&x=2"])
def test_query_is_rejected_without_echoing_input(query):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.state.local_runtime_identity = descriptor()
    with TestClient(app) as client:
        response = client.get("/api/v1/runtime" + query)
    assert response.status_code == 400
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": {"code": "RUNTIME_QUERY_INVALID"}}


def test_normal_app_freezes_once_each_lifespan_and_clears_on_stop(monkeypatch):
    from laicai import main

    freezes, disposals = [], []

    def freeze(settings):
        assert settings.incident_monitor_enabled is False
        result = descriptor()
        freezes.append(result)
        return result

    engine = SimpleNamespace(dispose=lambda: disposals.append(True))
    install_actor = Mock()
    monkeypatch.setattr(main, "install_actor_context", install_actor)
    monkeypatch.setattr(identity, "freeze_identity", freeze)
    monkeypatch.setattr(main, "create_database_engine", lambda _: engine)
    settings = Settings(
        database_url="postgresql+psycopg://u:PRIVATE@localhost:15432/laicai_test_runtime",
        incident_monitor_enabled=False,
    )
    app = main.create_app(settings)
    assert app.state.local_runtime_identity is None
    for count in (1, 2):
        install_actor.reset_mock()
        with TestClient(app) as client:
            first = client.get("/api/v1/runtime").json()
            second = client.get("/api/v1/runtime").json()
            assert first == second == freezes[-1].model_dump(mode="json")
            assert len(freezes) == count
            install_actor.assert_called_once_with(engine)
        assert app.state.local_runtime_identity is None
    assert freezes[0].api_instance_id != freezes[1].api_instance_id
    assert disposals == [True, True]


@pytest.mark.parametrize("phase", ["engine_creation", "engine_disposal"])
def test_failed_startup_or_cleanup_always_withdraws_runtime_identity(monkeypatch, phase):
    from laicai import main

    def fail():
        raise RuntimeError("controlled-lifecycle-failure")

    monkeypatch.setattr(identity, "freeze_identity", lambda _: descriptor())
    engine = SimpleNamespace(dispose=fail)
    install_actor = Mock()
    monkeypatch.setattr(main, "install_actor_context", install_actor)
    monkeypatch.setattr(
        main,
        "create_database_engine",
        lambda _: fail() if phase == "engine_creation" else engine,
    )
    app = main.create_app(
        Settings(
            database_url="postgresql+psycopg://u:PRIVATE@localhost:15432/laicai_test_runtime",
            incident_monitor_enabled=False,
        )
    )
    # Existing HTTP safety deliberately replaces private lifespan exceptions.
    with pytest.raises(RuntimeError, match="^LIFESPAN_FAILED$"):
        with TestClient(app) as client:
            assert phase == "engine_disposal"
            assert client.get("/api/v1/runtime").status_code == 200
    if phase == "engine_creation":
        install_actor.assert_not_called()
    else:
        install_actor.assert_called_once_with(engine)
    assert app.state.local_runtime_identity is None
    assert TestClient(app).get("/api/v1/runtime").status_code == 503
