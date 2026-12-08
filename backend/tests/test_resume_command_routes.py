"""Closed HTTP and read-cleanup seams; these tests never open PostgreSQL."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from test_resume_commands import ACCOUNT, CHECK, KEY

from laicai.execution import account_routes as routes
from laicai.execution import accounts, resume_commands

BASE = f"/api/v1/simulations/accounts/{ACCOUNT}/resume-commands/{KEY}"
QUERY = f"scope=fixture&expected_revision=0&check_id={CHECK}"


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.state.engine = None
    with TestClient(app, base_url="http://127.0.0.1:8058") as value:
        yield value


def assert_headers(response):
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    "query",
    [
        "",
        "scope=fixture",
        QUERY + "&scope=real",
        QUERY + "&expected_revision=0",
        QUERY + "&check_id=" + CHECK,
        QUERY + "&approved=true",
        QUERY.replace("expected_revision=0", "expected_revision=00"),
        QUERY.replace("expected_revision=0", "expected_revision=+0"),
        QUERY.replace("expected_revision=0", "expected_revision=-1"),
        QUERY.replace("expected_revision=0", "expected_revision=true"),
        QUERY.replace("expected_revision=0", "expected_revision=2147483647"),
        QUERY.replace("expected_revision=0", "expected_revision=PRIVATE_SQL"),
        QUERY.replace(CHECK, "A" * 64),
        QUERY.replace("scope=fixture", "scope=other"),
    ],
)
def test_invalid_closed_query_has_static_error_and_headers_without_storage(
    client, monkeypatch, query
):
    monkeypatch.setattr(routes, "_resume_command_call", lambda *a: pytest.fail("no storage"))
    response = client.get(BASE + "?" + query)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_RESUME_COMMAND_QUERY"
    assert "PRIVATE_SQL" not in response.text
    assert_headers(response)


@pytest.mark.parametrize(
    "account,key",
    [("BAD_ACCOUNT", KEY), (ACCOUNT.upper(), KEY), (ACCOUNT, "short"), (ACCOUNT, "x" * 129)],
)
def test_invalid_path_identity_does_not_echo_arbitrary_values(client, monkeypatch, account, key):
    monkeypatch.setattr(routes, "_resume_command_call", lambda *a: pytest.fail("no storage"))
    response = client.get(f"/api/v1/simulations/accounts/{account}/resume-commands/{key}?{QUERY}")
    assert response.status_code == 422
    assert "BAD_ACCOUNT" not in response.text
    assert_headers(response)


def test_unavailable_storage_preserves_unknown_and_closed_headers(client):
    response = client.get(BASE + "?" + QUERY)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "RESUME_COMMAND_UNAVAILABLE"
    assert_headers(response)


@pytest.fixture
def contexts(monkeypatch):
    state = SimpleNamespace(events=[], failures={}, body_error=None)

    class Context:
        def __init__(self, name):
            self.name = name

        def __enter__(self):
            state.events.append("enter-" + self.name)
            return self

        def __exit__(self, *_args):
            state.events.append("exit-" + self.name)
            if self.name in state.failures:
                raise state.failures[self.name]

        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            if "isolation" in state.failures:
                raise state.failures["isolation"]
            return self

        def begin(self):
            return Context("transaction")

        def execute(self, statement):
            assert str(statement) == "SET TRANSACTION READ ONLY"
            state.events.append("read-only")
            if "read-only" in state.failures:
                raise state.failures["read-only"]

    def session_factory(*args, **kwargs):
        assert args == () and kwargs == {"bind": state.connection, "autoflush": False}
        return Context("session")

    state.connection = Context("connection")
    state.engine = SimpleNamespace(connect=lambda: state.connection)
    state.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=state.engine)))
    monkeypatch.setattr(routes, "Session", session_factory)
    monkeypatch.setattr(routes, "database_health", lambda _: SimpleNamespace(status="ready"))
    monkeypatch.setattr(routes, "pool_read_guard", lambda _: nullcontext())
    return state


def test_valid_route_passes_only_the_original_command_to_the_reader(client, contexts, monkeypatch):
    client.app.state.engine = contexts.engine
    expected = {"contract": "synthetic-route-seam-only"}

    def load(session, account_id, **kwargs):
        assert session.name == "session" and account_id == ACCOUNT
        assert kwargs == {"key": KEY, "scope": "fixture", "expected_revision": 0, "check_id": CHECK}
        contexts.events.append("body")
        return expected

    monkeypatch.setattr(resume_commands, "load", load)
    response = client.get(BASE + "?" + QUERY)
    assert response.status_code == 200 and response.json() == expected
    assert contexts.events == [
        "enter-connection",
        "enter-transaction",
        "read-only",
        "enter-session",
        "body",
        "exit-session",
        "exit-transaction",
        "exit-connection",
    ]
    assert_headers(response)


@pytest.mark.parametrize("stage", ["session", "transaction", "connection"])
def test_cleanup_failure_cannot_release_a_success_result(contexts, stage):
    contexts.failures[stage] = RuntimeError("PRIVATE_CONNECTION_DETAILS")
    with pytest.raises(HTTPException) as failure:
        routes._resume_command_call(contexts.request, Response(), lambda _: {"status": "found"})
    assert failure.value.status_code == 503
    assert failure.value.detail["code"] == "RESUME_COMMAND_UNAVAILABLE"
    assert "PRIVATE" not in str(failure.value.detail)
    assert failure.value.headers == routes._RESUME_COMMAND_HEADERS
    assert contexts.events[-1] == "exit-connection"


def test_isolation_setup_failure_still_closes_the_original_connection(contexts):
    contexts.failures["isolation"] = RuntimeError("PRIVATE_ISOLATION_DETAILS")
    with pytest.raises(HTTPException) as failure:
        routes._resume_command_call(contexts.request, Response(), lambda _: pytest.fail("no body"))
    assert failure.value.status_code == 503
    assert "PRIVATE" not in str(failure.value.detail)
    assert contexts.events == ["enter-connection", "exit-connection"]


@pytest.mark.parametrize("stage", ["isolation", "read-only"])
def test_setup_unknown_is_not_replaced_by_a_later_known_cleanup_error(contexts, stage):
    contexts.failures[stage] = RuntimeError("PRIVATE_SETUP_UNKNOWN")
    contexts.failures["connection"] = accounts.AccountConflict("ACCOUNT_NOT_FOUND", 404)
    if stage == "read-only":
        contexts.failures["transaction"] = accounts.AccountConflict("ACCOUNT_NOT_FOUND", 404)
    with pytest.raises(HTTPException) as failure:
        routes._resume_command_call(contexts.request, Response(), lambda _: pytest.fail("no body"))
    assert failure.value.status_code == 503
    assert failure.value.detail["code"] == "RESUME_COMMAND_UNAVAILABLE"
    assert contexts.events[-1] == "exit-connection"


@pytest.mark.parametrize("known", [False, True])
def test_primary_failure_is_not_replaced_by_secondary_cleanup(contexts, known):
    primary = (
        accounts.AccountConflict("RESUME_COMMAND_BINDING_MISMATCH")
        if known
        else RuntimeError("PRIVATE_PRIMARY_UNKNOWN")
    )
    contexts.failures["session"] = accounts.AccountConflict("ACCOUNT_NOT_FOUND", 404)

    def body(_session):
        raise primary

    with pytest.raises(HTTPException) as failure:
        routes._resume_command_call(contexts.request, Response(), body)
    assert failure.value.status_code == (409 if known else 503)
    assert failure.value.detail["code"] == (
        "RESUME_COMMAND_BINDING_MISMATCH" if known else "RESUME_COMMAND_UNAVAILABLE"
    )
    assert "PRIVATE" not in str(failure.value.detail)
    assert contexts.events[-1] == "exit-connection"


def test_original_interruption_survives_secondary_cleanup(contexts):
    original = KeyboardInterrupt()
    contexts.failures["session"] = RuntimeError("PRIVATE_SECONDARY")

    def body(_session):
        raise original

    with pytest.raises(KeyboardInterrupt) as failure:
        routes._resume_command_call(contexts.request, Response(), body)
    assert failure.value is original


@pytest.mark.parametrize("code", ["PRIVATE_DATABASE_NAME", "PRIVATE_PROVIDER_REPLY"])
def test_unknown_business_codes_are_never_reflected(client, contexts, monkeypatch, code):
    client.app.state.engine = contexts.engine

    def load(*_args, **_kwargs):
        raise accounts.AccountConflict(code)

    monkeypatch.setattr(resume_commands, "load", load)
    response = client.get(BASE + "?" + QUERY)
    assert response.status_code == 503 and "PRIVATE" not in response.text
    assert_headers(response)


def test_known_wrong_binding_is_closed_409_and_does_not_become_not_found(
    client, contexts, monkeypatch
):
    client.app.state.engine = contexts.engine

    def load(*_args, **_kwargs):
        raise accounts.AccountConflict("RESUME_COMMAND_BINDING_MISMATCH")

    monkeypatch.setattr(resume_commands, "load", load)
    response = client.get(BASE + "?" + QUERY)
    assert response.status_code == 409
    assert "not_found" not in response.text
    assert_headers(response)
