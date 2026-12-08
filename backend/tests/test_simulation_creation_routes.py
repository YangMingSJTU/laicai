"""Normal route/exit safety with detached seams, never a live DB/API acceptance."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_simulation_creation_service import RELEASE, inputs

from laicai.execution import accounts
from laicai.execution import creation_routes as routes


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.state.engine = None
    return TestClient(app, base_url="http://127.0.0.1:8058")


def test_creation_status_and_original_key_request_are_exact(client, monkeypatch):
    calls = []
    monkeypatch.setattr(
        routes,
        "_call",
        lambda request, response, action, readonly: (
            calls.append(readonly) or {"synthetic_route_only": True}
        ),
    )
    body = {
        **inputs().model_dump(),
        "check_id": "a" * 64,
        "idempotency_key": "create:route-original",
        "confirmed": True,
    }
    assert (
        client.post("/api/v1/simulations/creation-check", json=inputs().model_dump()).status_code
        == 200
    )
    assert client.post("/api/v1/simulations", json=body).status_code == 201
    assert (
        client.get(
            f"/api/v1/simulations/creation-commands/create:route-original?scope=fixture&release_id={RELEASE}"
        ).status_code
        == 200
    )
    assert calls == [True, False, True]


@pytest.mark.parametrize("query", ["?test_scope=true", "?scope=fixture", "?approved=true"])
def test_extra_post_query_is_rejected_before_storage(client, monkeypatch, query):
    monkeypatch.setattr(routes, "_call", lambda *a, **k: pytest.fail("must not reach storage"))
    response = client.post("/api/v1/simulations/creation-check" + query, json=inputs().model_dump())
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    "tail",
    [
        "&scope=real",
        "&private=anything",
        "",
        "&release_id=" + RELEASE,
    ],
)
def test_command_lookup_requires_closed_single_scope_query(client, monkeypatch, tail):
    monkeypatch.setattr(routes, "_call", lambda *a, **k: pytest.fail("must not reach storage"))
    base = (
        f"/api/v1/simulations/creation-commands/create:original?scope=fixture&release_id={RELEASE}"
    )
    if tail == "":
        base = base.split("&release_id=")[0]
    response = client.get(base + tail)
    assert response.status_code == 422


def test_unavailable_db_never_returns_created_or_private_error(client):
    body = {
        **inputs().model_dump(),
        "check_id": "a" * 64,
        "idempotency_key": "create:original",
        "confirmed": True,
    }
    response = client.post("/api/v1/simulations", json=body)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "SIMULATION_CREATION_UNAVAILABLE"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_unknown_business_code_is_not_reflected():
    error = routes._reject("PRIVATE_SQL_AND_PASSWORD", 409)
    assert error.status_code == 503
    assert "PRIVATE" not in str(error.detail)


@pytest.mark.parametrize("readonly", [False, True])
def test_session_exit_failure_cannot_return_a_success_result(monkeypatch, readonly):
    events = []

    class Context:
        def __enter__(self):
            events.append("enter")
            return self

        def __exit__(self, *args):
            events.append("exit")

        def begin(self):
            return Context()

        def execution_options(self, **kwargs):
            assert kwargs == {"isolation_level": "REPEATABLE READ"}
            return self

        def execute(self, query):
            assert str(query) == "SET TRANSACTION READ ONLY"
            events.append("read-only")

    class BrokenSession(Context):
        def __init__(self, *args, **kwargs):
            pass

        def __exit__(self, *args):
            raise RuntimeError("PRIVATE_CLEANUP_DETAIL")

    engine = SimpleNamespace(connect=lambda: Context())
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=engine)))
    response = SimpleNamespace(headers={})
    monkeypatch.setattr(routes, "Session", BrokenSession)
    monkeypatch.setattr(routes, "database_health", lambda _: SimpleNamespace(status="ready"))
    with pytest.raises(Exception) as failure:
        routes._call(request, response, lambda _: {"state": "created"}, readonly=readonly)
    assert failure.value.status_code == 503
    assert "PRIVATE" not in str(failure.value.detail)
    assert ("read-only" in events) is readonly


def test_known_conflict_has_static_explanation_and_preserves_status():
    error = routes._reject(accounts.AccountConflict("IDEMPOTENCY_CONFLICT").code)
    assert error.status_code == 409
    assert error.headers == routes.HEADERS
