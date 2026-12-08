"""The history endpoint owns a read-only repeatable snapshot, not a command lock."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from laicai.execution import account_routes, accounts


@pytest.fixture
def api(monkeypatch):
    calls = []

    class Connection:
        def __enter__(self):
            calls.append("connect")
            return self

        def __exit__(self, *_args):
            calls.append("close")

        def execution_options(self, **options):
            calls.append(options)
            return self

        def begin(self):
            calls.append("begin")
            return nullcontext()

        def execute(self, statement):
            calls.append(str(statement))

    connection = Connection()
    engine = SimpleNamespace(connect=lambda: connection)
    session = object()
    monkeypatch.setattr(account_routes, "Session", lambda value: nullcontext(session))
    monkeypatch.setattr(
        account_routes, "database_health", lambda _: SimpleNamespace(status="ready")
    )

    def load(value, account_id, **kwargs):
        assert value is session
        assert calls[-1] == "SET TRANSACTION READ ONLY"
        calls.append((account_id, kwargs))
        return {"account_id": account_id, "items": [], "next_cursor": None}

    monkeypatch.setattr(account_routes.decision_history, "load_page", load)
    app = FastAPI()
    app.state.engine = engine
    app.include_router(account_routes.router, prefix="/api/v1")
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, calls=calls)


def test_history_uses_repeatable_read_read_only_and_no_store(api):
    response = api.client.get(
        "/api/v1/simulations/accounts/test-account/decisions?scope=fixture&limit=10"
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert api.calls == [
        {"isolation_level": "REPEATABLE READ"},
        "connect",
        "begin",
        "SET TRANSACTION READ ONLY",
        ("test-account", {"scope": "fixture", "limit": 10, "cursor": None}),
        "close",
    ]


@pytest.mark.parametrize(
    "query",
    [
        "scope=fixture&limit=0",
        "scope=fixture&limit=21",
        "scope=fixture&limit=2&limit=2",
        "scope=fixture&now=2026-10-11",
        "scope=fixture&revision=2",
        "scope=fixture&cursor=",
        "scope=fixture&context=client-proof",
        "scope=fixture&scope=fixture",
        "scope=other",
    ],
)
def test_client_cannot_supply_clock_revision_authority_or_duplicate_query(api, query):
    assert api.client.get("/api/v1/simulations/accounts/a/decisions?" + query).status_code == 422
    assert api.calls == []


def test_unhealthy_storage_is_not_an_empty_success(api, monkeypatch):
    monkeypatch.setattr(
        account_routes,
        "database_health",
        lambda _: SimpleNamespace(status="schema_pending", reason_code="MIGRATIONS_REQUIRED"),
    )
    response = api.client.get("/api/v1/simulations/accounts/a/decisions?scope=fixture")
    assert (
        response.status_code == 503 and response.json()["detail"]["code"] == "MIGRATIONS_REQUIRED"
    )
    assert api.calls == []


@pytest.mark.parametrize(
    "code,status",
    [
        ("ACCOUNT_NOT_FOUND", 404),
        ("FROZEN_BINDING_MISMATCH", 409),
        ("DECISION_RECEIPT_INVALID", 409),
        ("INVALID_DECISION_CURSOR", 422),
    ],
)
def test_history_failures_keep_explicit_codes_and_never_return_fake_items(
    api, monkeypatch, code, status
):
    def reject(*_args, **_kwargs):
        raise accounts.AccountConflict(code, status)

    monkeypatch.setattr(account_routes.decision_history, "load_page", reject)
    response = api.client.get("/api/v1/simulations/accounts/a/decisions?scope=fixture")
    assert response.status_code == status and response.json()["detail"]["code"] == code
    assert "items" not in response.json() and api.calls[-1] == "close"


def test_storage_failure_does_not_expose_database_details(api, monkeypatch):
    def reject(*_args, **_kwargs):
        raise OperationalError("SELECT secret", {}, RuntimeError("private-password"))

    monkeypatch.setattr(account_routes.decision_history, "load_page", reject)
    response = api.client.get("/api/v1/simulations/accounts/a/decisions?scope=fixture")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DECISION_HISTORY_STORAGE_UNAVAILABLE"
    assert "secret" not in response.text and "private-password" not in response.text
