"""Closed HTTP/cleanup boundaries with inert contexts and a closed real QueuePool."""

import asyncio
import logging
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient
from starlette.requests import Request
from test_resume_command_pool_read import closed_engine

from laicai.platform import sensitive_access_routes as routes
from laicai.platform.pool_read_guard import PoolReadUnconfirmed
from laicai.platform.sensitive_access_pages import TTL, SensitiveAccessReadError

PRIVATE = "private://cookie-or-command-key"
PATH = "/api/v1/system/access-audit"


@pytest.fixture
def client():
    app = FastAPI()
    app.state.engine = None
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as owned:
        yield owned


def closed(response, status, code):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert set(response.json()) == {"detail"}
    assert set(response.json()["detail"]) == {"code", "message"}
    assert response.json()["detail"]["code"] == code
    assert PRIVATE not in response.text


def test_unconfigured_is_unknown_and_never_empty_success(client):
    closed(client.get(PATH), 503, "SENSITIVE_ACCESS_UNAVAILABLE")


@pytest.mark.parametrize(
    "query",
    [
        "action=access.login",
        "action=other",
        "limit=20.0",
        "limit=01",
        "limit=0",
        "limit=21",
        "limit=bad",
        "cursor=",
        "cursor=" + "x" * 2049,
    ],
)
def test_framework_validation_is_static_and_has_both_headers(client, query):
    closed(client.get(PATH + "?" + query), 422, "SENSITIVE_ACCESS_QUERY_INVALID")


@pytest.mark.parametrize(
    "query",
    [
        "action=login&action=logout",
        "scope=fixture",
        "action=all&action=all",
        "limit=20&limit=20",
        "cursor=x&cursor=x",
        "unknown=" + PRIVATE,
        "cursor=" + PRIVATE,
    ],
)
def test_invalid_context_is_rejected_before_connect(client, query):
    def forbidden():
        pytest.fail("invalid query must not allocate a connection")

    client.app.state.engine = SimpleNamespace(connect=forbidden)
    closed(client.get(PATH + "?" + query), 400, "SENSITIVE_ACCESS_CURSOR_INVALID")


class Context:
    def __init__(self, trace, label):
        self.trace, self.label, self.error = trace, label, None

    def __enter__(self):
        self.trace.append(self.label + "_enter")
        return self

    def __exit__(self, *_):
        self.trace.append(self.label + "_exit")
        if self.error is not None:
            raise self.error


def setup_fake(client, monkeypatch, *, failure=None):
    trace = []
    session = Context(trace, "session")
    transaction = Context(trace, "transaction")

    class Connection(Context):
        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            trace.append("repeatable_read")
            return self

        def begin(self):
            return transaction

        def execute(self, statement):
            trace.append(str(statement))

    connection = Connection(trace, "connection")
    guard = Context(trace, "pool_witness")
    engine = SimpleNamespace(connect=lambda: connection)
    client.app.state.engine = engine
    monkeypatch.setattr(routes, "pool_read_guard", lambda owned: guard)

    def owned_session(*, bind, autoflush):
        assert bind is connection and autoflush is False
        return session

    monkeypatch.setattr(routes, "Session", owned_session)
    monkeypatch.setattr(routes.pages, "database_identity", lambda owned, **_: "a" * 64)

    def read(owned, **options):
        assert owned is session and options["database"] == "a" * 64
        assert trace[-1] == "session_enter"
        trace.append("read_page")
        if failure is not None:
            raise failure
        return {
            "contract": "sensitive-access/v1",
            "scope": "application",
            "action": options["action"],
            "snapshot_at": options["now"],
            "expires_at": options["now"] + TTL,
            "watermark": {"ordinal": 0, "head_id": None},
            "member_count": 0,
            "member_hash": "a" * 64,
            "items": [],
            "has_more": False,
            "next_cursor": None,
            "coverage": "server_login_logout_decisions",
            "verification": "full_watermark_prefix",
        }

    monkeypatch.setattr(routes.pages, "read_page", read)
    return trace, session, transaction, connection, guard


def test_success_released_after_every_owned_context_and_witness_exit(client, monkeypatch):
    trace, *_ = setup_fake(client, monkeypatch)
    result = client.get(PATH + "?action=logout")
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.headers["x-content-type-options"] == "nosniff"
    assert result.json()["scope"] == "application" and result.json()["action"] == "logout"
    assert trace == [
        "pool_witness_enter",
        "connection_enter",
        "repeatable_read",
        "transaction_enter",
        "SET TRANSACTION READ ONLY",
        "SET LOCAL statement_timeout = '1500ms'",
        "session_enter",
        "read_page",
        "session_exit",
        "transaction_exit",
        "connection_exit",
        "pool_witness_exit",
    ]


@pytest.mark.parametrize("phase", ["body", "session", "transaction", "connection", "guard"])
def test_no_success_after_any_cleanup_failure(client, monkeypatch, phase):
    trace, session, transaction, connection, guard = setup_fake(
        client, monkeypatch, failure=RuntimeError(PRIVATE) if phase == "body" else None
    )
    if phase != "body":
        {"session": session, "transaction": transaction, "connection": connection, "guard": guard}[
            phase
        ].error = RuntimeError(PRIVATE)
    closed(client.get(PATH), 503, "SENSITIVE_ACCESS_UNAVAILABLE")
    assert trace[-4:] == [
        "session_exit",
        "transaction_exit",
        "connection_exit",
        "pool_witness_exit",
    ]


@pytest.mark.parametrize("primary", [KeyboardInterrupt(), asyncio.CancelledError()])
def test_primary_interruption_survives_all_secondary_cleanup(client, monkeypatch, primary):
    trace, session, transaction, connection, _ = setup_fake(client, monkeypatch, failure=primary)
    session.error = transaction.error = connection.error = RuntimeError(PRIVATE)
    request = Request({"type": "http", "query_string": b"", "app": client.app})
    with pytest.raises(type(primary)) as caught:
        routes.get_access_audit(request, Response())
    assert caught.value is primary and trace[-1] == "pool_witness_exit"


def test_primary_prefix_failure_survives_secondary_cleanup(client, monkeypatch):
    primary = SensitiveAccessReadError("SENSITIVE_ACCESS_PREFIX_CHANGED")
    _, session, transaction, connection, _ = setup_fake(client, monkeypatch, failure=primary)
    session.error = transaction.error = connection.error = RuntimeError(PRIVATE)
    closed(client.get(PATH), 409, primary.code)


def test_unknown_error_code_never_becomes_public_detail(client, monkeypatch):
    setup_fake(client, monkeypatch, failure=SensitiveAccessReadError(PRIVATE))
    closed(client.get(PATH), 503, "SENSITIVE_ACCESS_UNAVAILABLE")


@pytest.mark.parametrize("primary", [RuntimeError(PRIVATE), KeyboardInterrupt()])
def test_allocated_connection_closed_if_isolation_setup_fails(client, monkeypatch, primary):
    trace, _, _, connection, _ = setup_fake(client, monkeypatch)

    def fail(**_):
        raise primary

    connection.execution_options = fail
    connection.error = RuntimeError("secondary cleanup")
    if isinstance(primary, Exception):
        closed(client.get(PATH), 503, "SENSITIVE_ACCESS_UNAVAILABLE")
    else:
        request = Request({"type": "http", "query_string": b"", "app": client.app})
        with pytest.raises(type(primary)) as caught:
            routes.get_access_audit(request, Response())
        assert caught.value is primary
    assert trace == [
        "pool_witness_enter",
        "connection_enter",
        "connection_exit",
        "pool_witness_exit",
    ]


@pytest.mark.parametrize("muted", [None, "logger", "global"])
@pytest.mark.parametrize("fail", [False, True])
def test_real_queue_pool_idle_reset_is_logging_independent(monkeypatch, muted, fail):
    case = closed_engine(failing_phase="main" if fail else None)
    case.phase["value"] = "main"
    logger = getattr(case.engine.pool.logger, "logger", case.engine.pool.logger)
    previous = logging.root.manager.disable
    if muted == "logger":
        monkeypatch.setattr(logger, "disabled", True)
    if muted == "global":
        logging.disable(logging.CRITICAL)
    try:

        def action(_session):
            return {"controlled": "read-result"}

        if fail:
            with pytest.raises(PoolReadUnconfirmed):
                routes._read_call(case.engine, action)
            assert ("swallowed-reset-error", "main") in case.observations
        else:
            assert routes._read_call(case.engine, action) == {"controlled": "read-result"}
        assert ("commit", "main") in case.observations
        assert case.engine.pool.checkedout() == 0
    finally:
        logging.disable(previous)
        case.engine.dispose()


def test_real_pool_failure_preserves_original_prefix_error():
    case = closed_engine(failing_phase="main")
    case.phase["value"] = "main"
    primary = SensitiveAccessReadError("SENSITIVE_ACCESS_PREFIX_CHANGED")

    def fail(_session):
        raise primary

    try:
        with pytest.raises(SensitiveAccessReadError) as caught:
            routes._read_call(case.engine, fail)
        assert caught.value is primary
        assert ("swallowed-reset-error", "main") in case.observations
    finally:
        case.engine.dispose()
