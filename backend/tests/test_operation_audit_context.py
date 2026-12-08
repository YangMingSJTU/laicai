import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import anyio
import pytest
from sqlalchemy import create_engine, event

from laicai.platform import operation_audit_context as context
from laicai.platform.access_control import Session as AccessSession


async def _receive():
    return {"type": "http.request", "body": b""}


async def _send(message):
    pass


def test_direct_program_does_not_set_http_attribution():
    connection = Mock()
    context._begin(connection)
    connection.exec_driver_sql.assert_not_called()


@pytest.mark.parametrize("enabled,authenticated", [(False, False), (True, False), (True, True)])
def test_server_authentication_is_read_after_inner_middleware(enabled, authenticated):
    connection = Mock()
    scope = {"type": "http", "method": "POST", "headers": [(b"x-actor", b"admin")]}

    async def app(current, receive, send):
        current["laicai.access_session"] = (
            "not-persisted",
            AccessSession("not-persisted", 1, 1) if authenticated else None,
            10,
        )
        await anyio.to_thread.run_sync(context._begin, connection)

    middleware = context.OperationAuditContextMiddleware(app, SimpleNamespace(enabled=enabled))
    asyncio.run(middleware(scope, _receive, _send))
    connection.exec_driver_sql.assert_called_once_with(
        context._ACTOR_SQL[enabled and authenticated]
    )
    assert context._REQUEST.get() is None
    assert all("not-persisted" not in str(call) for call in connection.mock_calls)


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_reads_do_not_add_sql_or_request_context(method):
    connection = Mock()

    async def app(scope, receive, send):
        context._begin(connection)

    asyncio.run(
        context.OperationAuditContextMiddleware(app, SimpleNamespace(enabled=True))(
            {"type": "http", "method": method}, _receive, _send
        )
    )
    connection.exec_driver_sql.assert_not_called()


def test_context_is_reset_on_interruption():
    async def app(scope, receive, send):
        assert context._REQUEST.get() is not None
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(
            context.OperationAuditContextMiddleware(app, SimpleNamespace(enabled=False))(
                {"type": "http", "method": "POST"}, _receive, _send
            )
        )
    assert context._REQUEST.get() is None


def test_installation_is_engine_local_and_idempotent():
    first, second = create_engine("sqlite://"), create_engine("sqlite://")
    try:
        context.install_actor_context(first)
        context.install_actor_context(first)
        assert event.contains(first, "begin", context._begin)
        assert not event.contains(second, "begin", context._begin)
        assert list(first.dispatch.begin).count(context._begin) == 1
    finally:
        first.dispose()
        second.dispose()


def test_concurrent_requests_keep_distinct_attribution():
    async def run():
        arrived, release = asyncio.Event(), asyncio.Event()
        connections = [Mock(), Mock()]

        async def authenticated(scope, receive, send):
            scope["laicai.access_session"] = (None, AccessSession("hidden", 1, 1), 10)
            arrived.set()
            await release.wait()
            await anyio.to_thread.run_sync(context._begin, connections[0])

        async def anonymous(scope, receive, send):
            await arrived.wait()
            await anyio.to_thread.run_sync(context._begin, connections[1])
            release.set()

        await asyncio.gather(
            *[
                context.OperationAuditContextMiddleware(app, SimpleNamespace(enabled=True))(
                    {"type": "http", "method": "POST"}, _receive, _send
                )
                for app in (authenticated, anonymous)
            ]
        )
        connections[0].exec_driver_sql.assert_called_once_with(context._ACTOR_SQL[True])
        connections[1].exec_driver_sql.assert_called_once_with(context._ACTOR_SQL[False])

    asyncio.run(run())


def test_normal_access_middleware_provides_actor_only_after_real_session_check(monkeypatch):
    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    from laicai.main import create_app
    from laicai.platform import access_control
    from laicai.platform.config import Settings

    origin = "http://127.0.0.1:8047"
    monkeypatch.setattr(access_control, "verify_password", lambda password, verifier: True)
    app = create_app(
        Settings(
            database_url=None,
            static_dir=None,
            auth_enabled=True,
            auth_origin=origin,
            auth_password_hash=SecretStr("scrypt$v1$" + "ab" * 16 + "$" + "cd" * 64),
        )
    )
    connection = Mock()

    @app.post("/api/v1/test-operation-context")
    def operation():
        context._begin(connection)
        return {"saved": True}

    with TestClient(app, base_url=origin) as client:
        assert client.post("/api/v1/test-operation-context").status_code == 401
        connection.exec_driver_sql.assert_not_called()
        result = client.post(
            "/api/v1/auth/login",
            json={"password": "synthetic-test-password"},
            headers={
                "Origin": origin,
                "X-Laicai-Request": "same-origin",
            },
        )
        assert result.status_code == 200
        csrf = result.json()["csrf_token"]
        assert (
            client.post(
                "/api/v1/test-operation-context",
                headers={
                    "Origin": origin,
                    "X-Laicai-CSRF": csrf,
                },
            ).status_code
            == 200
        )
        connection.exec_driver_sql.assert_called_once_with(context._ACTOR_SQL[True])
    assert context._REQUEST.get() is None
