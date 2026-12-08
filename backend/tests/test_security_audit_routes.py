"""Closed audit route failures and transaction boundaries, without PostgreSQL."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from laicai.platform import security_audit_routes as routes
from laicai.platform.security_audit_pages import TTL

PRIVATE = "private://secret-query-value"
NOW = datetime(2026, 10, 24, tzinfo=UTC)


@pytest.fixture
def client():
    app = FastAPI()
    app.state.engine = None
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as result:
        yield result


def test_unconfigured_is_closed_and_not_cached(client):
    result = client.get("/api/v1/system/security-audit")
    assert result.status_code == 503
    assert result.headers["cache-control"] == "no-store"
    assert result.json()["detail"]["code"] == "SECURITY_AUDIT_STORAGE_UNAVAILABLE"


@pytest.mark.parametrize(
    "query", ["limit=0", "limit=21", "limit=bad", "cursor=", "cursor=" + "x" * 2049]
)
def test_framework_validation_has_closed_no_store_error(client, query):
    result = client.get("/api/v1/system/security-audit?" + query)
    assert result.status_code == 422
    assert result.headers["cache-control"] == "no-store"
    assert result.json()["detail"]["code"] == "SECURITY_AUDIT_QUERY_INVALID"
    assert "input" not in result.text


@pytest.mark.parametrize(
    "query", ["limit=20&limit=20", "cursor=x&cursor=x", "unknown=" + PRIVATE, "cursor=" + PRIVATE]
)
def test_unsupported_or_invalid_context_fails_before_database(client, query):
    engine = Mock()
    client.app.state.engine = engine
    result = client.get("/api/v1/system/security-audit?" + query)
    assert result.status_code == 400
    assert result.headers["cache-control"] == "no-store"
    assert PRIVATE not in result.text
    engine.connect.assert_not_called()


class Context:
    def __init__(self, trace, label, value=None, error=None):
        self.trace, self.label, self.value, self.error = trace, label, value, error

    def __enter__(self):
        self.trace.append(self.label + "_enter")
        return self.value if self.value is not None else self

    def __exit__(self, *args):
        self.trace.append(self.label + "_exit")
        if self.error is not None:
            raise self.error


def setup_fake(client, monkeypatch, *, failure=None):
    trace = []
    session = Context(trace, "session")

    class Connection(Context):
        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            return self

        def begin(self):
            return Context(trace, "transaction")

        def execute(self, sql):
            trace.append(str(sql))

    connection = Connection(trace, "connection")
    client.app.state.engine = SimpleNamespace(connect=lambda: connection)
    monkeypatch.setattr(routes, "Session", lambda bind, **kw: session)
    monkeypatch.setattr(routes, "database_identity", lambda owned: "a" * 64)

    def read(owned, **kwargs):
        assert owned is session
        assert kwargs["database"] == "a" * 64
        assert kwargs["cursor"] is None
        assert trace[-2:] == ["SET TRANSACTION READ ONLY", "SET LOCAL statement_timeout = '1500ms'"]
        trace.append("read_page")
        if failure is not None:
            raise failure
        now = kwargs["now"]
        return {
            "contract": "platform-security-audit-page/v1",
            "snapshot_at": now,
            "expires_at": now + TTL,
            "watermark": {"ordinal": 0, "head_id": None},
            "items": [],
            "has_more": False,
            "next_cursor": None,
            "verification": "page_and_anchor",
        }

    monkeypatch.setattr(routes, "read_page", read)
    return trace, session, connection


def test_read_returns_only_after_owned_readonly_contexts_close(client, monkeypatch):
    trace, _, _ = setup_fake(client, monkeypatch)
    result = client.get("/api/v1/system/security-audit")
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.json()["watermark"] == {"ordinal": 0, "head_id": None}
    assert trace[-4:] == ["read_page", "session_exit", "transaction_exit", "connection_exit"]
    assert result.json()["snapshot_at"].endswith("+00:00")


@pytest.mark.parametrize("phase", ["session", "connection", "body"])
def test_failure_never_returns_old_or_empty_success(client, monkeypatch, phase):
    error = RuntimeError(PRIVATE)
    trace, session, connection = setup_fake(
        client, monkeypatch, failure=error if phase == "body" else None
    )
    if phase == "session":
        session.error = error
    elif phase == "connection":
        connection.error = error
    result = client.get("/api/v1/system/security-audit")
    assert result.status_code == 503
    assert result.headers["cache-control"] == "no-store"
    assert PRIVATE not in result.text
    assert trace[-3:] == ["session_exit", "transaction_exit", "connection_exit"]


@pytest.mark.parametrize("error", [asyncio.CancelledError(), KeyboardInterrupt()])
def test_cleanup_does_not_convert_original_interruption(client, monkeypatch, error):
    trace, session, connection = setup_fake(client, monkeypatch, failure=error)
    session.error = connection.error = RuntimeError(PRIVATE)
    # Call the endpoint directly so TestClient's task-bridge semantics cannot
    # replace the original BaseException under test.
    from starlette.requests import Request
    from starlette.responses import Response

    request = Request({"type": "http", "query_string": b"", "app": client.app})
    with pytest.raises(type(error)) as raised:
        routes.get_security_audit(request, Response())
    assert raised.value is error
    assert trace[-3:] == ["session_exit", "transaction_exit", "connection_exit"]


@pytest.mark.parametrize(
    "error", [RuntimeError(PRIVATE), asyncio.CancelledError(), KeyboardInterrupt()]
)
def test_allocated_connection_is_cleaned_if_isolation_setup_fails(client, monkeypatch, error):
    from starlette.requests import Request
    from starlette.responses import Response

    trace, _, connection = setup_fake(client, monkeypatch)
    connection.execution_options = Mock(side_effect=error)
    connection.error = RuntimeError("secondary_cleanup")
    request = Request({"type": "http", "query_string": b"", "app": client.app})
    if isinstance(error, Exception):
        with pytest.raises(HTTPException) as raised:
            routes.get_security_audit(request, Response())
        assert raised.value.status_code == 503
        assert PRIVATE not in str(raised.value.detail)
    else:
        with pytest.raises(type(error)) as raised:
            routes.get_security_audit(request, Response())
        assert raised.value is error
    assert trace == ["connection_enter", "connection_exit"]
