"""No-listener HTTP/ASGI safety tests, including Uvicorn's real h11 cycle."""

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from typing import Annotated
from unittest.mock import Mock

import h11
import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.background import BackgroundTask
from starlette.responses import JSONResponse
from uvicorn.protocols.http.flow_control import FlowControl
from uvicorn.protocols.http.h11_impl import RequestResponseCycle

from laicai.platform import http_safety as safety

PRIVATE = "PRIVATE_EXCEPTION_SENTINEL postgresql://PRIVATE_USER:PRIVATE_PASSWORD@PRIVATE_HOST/db"


class PrivateError(RuntimeError):
    def __str__(self):
        raise AssertionError("The safety boundary must not stringify an exception")

    def __repr__(self):
        raise AssertionError("The safety boundary must not repr an exception")


def scope(method="GET"):
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": "/PRIVATE_PATH_SENTINEL",
        "raw_path": b"/PRIVATE_RAW_PATH_SENTINEL",
        "query_string": b"token=PRIVATE_QUERY_SENTINEL",
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"authorization", b"PRIVATE_HEADER_SENTINEL"),
            (b"x-request-id", b"CLIENT_SELECTED_REQUEST_ID"),
        ],
        "client": ("127.0.0.1", 1234),
        "server": ("127.0.0.1", 8000),
        "laicai.request_id": "CLIENT_SELECTED_SCOPE_ID",
    }


async def receive():
    return {"type": "http.request", "body": b"PRIVATE_BODY_SENTINEL", "more_body": False}


def run(app, request_scope=None):
    messages = []

    async def send(message):
        messages.append(message)

    asyncio.run(app(request_scope or scope(), receive, send))
    return messages


@pytest.fixture
def events(monkeypatch):
    recorder = Mock()
    monkeypatch.setattr(safety, "emit_event", recorder)
    return recorder


def assert_event(events, name, status=None, method="GET"):
    events.assert_called_once()
    call = events.call_args
    assert call.args == (name,)
    if method is None:
        assert call.kwargs == {}
    else:
        assert set(call.kwargs) == {"request_id", "method", "status"}
        assert re.fullmatch("[a-f0-9]{32}", call.kwargs["request_id"])
        assert call.kwargs["method"] == method and call.kwargs["status"] == status
    assert "PRIVATE_" not in repr(call)


@pytest.mark.parametrize("fault", ["runtime", "exotic", "chain"])
def test_unexpected_exception_becomes_one_static_uncached_500_without_original_escape(
    events, fault
):
    async def app(_scope, _receive, _send):
        if fault == "chain":
            try:
                raise ValueError(PRIVATE)
            except ValueError as error:
                raise RuntimeError(PRIVATE) from error
        raise PrivateError(PRIVATE) if fault == "exotic" else RuntimeError(PRIVATE)

    request_scope = scope()
    messages = run(safety.HttpSafetyMiddleware(app), request_scope)
    assert [item["type"] for item in messages] == ["http.response.start", "http.response.body"]
    assert messages[0]["status"] == 500
    headers = dict(messages[0]["headers"])
    payload = json.loads(messages[1]["body"])
    identifier = headers[b"x-request-id"].decode()
    assert headers[b"cache-control"] == b"no-store"
    assert payload == {
        "detail": {
            "code": "INTERNAL_SERVER_ERROR",
            "message": "服务暂时无法完成请求。",
            "request_id": identifier,
        }
    }
    assert identifier != "CLIENT_SELECTED_REQUEST_ID"
    assert request_scope["laicai.request_id"] == identifier
    assert "PRIVATE_" not in repr(messages)
    assert_event(events, "http_failed", 500)


def test_success_preserves_response_and_generates_new_server_id_for_each_request(events):
    async def app(_scope, _receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 204,
                "headers": [
                    (b"cache-control", b"max-age=10"),
                    (b"x-custom", b"kept"),
                    (b"X-Request-Id", b"route-selected-id"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": b""})

    middleware = safety.HttpSafetyMiddleware(app)
    first, second = run(middleware), run(middleware)
    assert dict(first[0]["headers"])[b"cache-control"] == b"max-age=10"
    assert dict(first[0]["headers"])[b"x-custom"] == b"kept"
    assert first[1]["body"] == b""
    assert dict(first[0]["headers"])[b"x-request-id"] != dict(second[0]["headers"])[b"x-request-id"]
    assert events.call_count == 2
    assert all(call.args == ("http_completed",) for call in events.call_args_list)


@pytest.mark.parametrize("phase", ["headers", "partial_body", "complete_body"])
def test_started_response_is_aborted_without_second_response_or_original_cause(events, phase):
    sent = []

    async def app(_scope, _receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        if phase != "headers":
            await send(
                {
                    "type": "http.response.body",
                    "body": b"approved-partial",
                    "more_body": phase != "complete_body",
                }
            )
        raise RuntimeError(PRIVATE)

    async def send(message):
        sent.append(message)

    with pytest.raises(safety.HttpResponseAbortedError) as caught:
        asyncio.run(safety.HttpSafetyMiddleware(app)(scope(), receive, send))
    assert str(caught.value) == "HTTP_RESPONSE_ABORTED"
    assert caught.value.__suppress_context__ is True and caught.value.__cause__ is None
    assert len(sent) == (1 if phase == "headers" else 2)
    assert "PRIVATE_" not in repr(sent)
    assert_event(events, "http_aborted", 200)


@pytest.mark.parametrize("started", [True, False])
def test_cancellation_is_original_cancellation_not_success_or_500(events, started):
    cancellation = asyncio.CancelledError("PRIVATE_CANCEL_SENTINEL")
    sent = []

    async def app(_scope, _receive, send):
        if started:
            await send({"type": "http.response.start", "status": 202, "headers": []})
        raise cancellation

    async def send(message):
        sent.append(message)

    with pytest.raises(asyncio.CancelledError) as caught:
        asyncio.run(safety.HttpSafetyMiddleware(app)(scope(), receive, send))
    assert caught.value is cancellation and len(sent) == int(started)
    assert_event(events, "http_aborted", 202 if started else None)


def test_fallback_transport_error_is_sanitized_instead_of_exported(events):
    async def app(_scope, _receive, _send):
        raise RuntimeError(PRIVATE)

    async def send(_message):
        raise ConnectionError(PRIVATE)

    with pytest.raises(safety.HttpResponseAbortedError) as caught:
        asyncio.run(safety.HttpSafetyMiddleware(app)(scope(), receive, send))
    assert caught.value.__suppress_context__ and caught.value.__cause__ is None
    assert_event(events, "http_failed", 500)


@pytest.mark.parametrize("method", ["PRIVATE_METHOD_SENTINEL", "CONNECT", "TRACE"])
def test_non_allowlisted_method_is_other_not_untrusted_text_in_log(events, method):
    async def app(_scope, _receive, send):
        await JSONResponse({"ok": True})(_scope, _receive, send)

    run(safety.HttpSafetyMiddleware(app), scope(method))
    assert_event(events, "http_completed", 200, "OTHER")


@pytest.mark.parametrize("phase", ["headers", "partial_body"])
def test_incomplete_asgi_return_is_not_logged_as_completed(events, phase):
    async def app(_scope, _receive, send):
        if phase != "none":
            await send({"type": "http.response.start", "status": 200, "headers": []})
        if phase == "partial_body":
            await send({"type": "http.response.body", "body": b"part", "more_body": True})

    with pytest.raises(safety.HttpResponseAbortedError):
        run(safety.HttpSafetyMiddleware(app))
    assert_event(events, "http_aborted", 200)


@pytest.mark.parametrize("fault", ["no_response", "malformed_headers"])
def test_failure_before_any_response_start_uses_our_static_500_not_starlette_plaintext(
    events, fault
):
    async def app(_scope, _receive, send):
        if fault == "malformed_headers":
            await send(
                {"type": "http.response.start", "status": 200, "headers": [(object(), PRIVATE)]}
            )

    messages = run(safety.HttpSafetyMiddleware(app))
    assert len(messages) == 2 and messages[0]["status"] == 500
    assert dict(messages[0]["headers"])[b"cache-control"] == b"no-store"
    assert json.loads(messages[1]["body"])["detail"]["code"] == "INTERNAL_SERVER_ERROR"
    assert "PRIVATE_" not in repr(messages)
    assert_event(events, "http_failed", 500)


def protected_app(*, lifespan=None):
    app = FastAPI(lifespan=lifespan)
    app.add_middleware(safety.HttpSafetyMiddleware)
    app.add_exception_handler(RequestValidationError, safety.validation_error_response)
    return app


@pytest.mark.parametrize("status", [400, 403, 404, 409, 422, 503])
def test_business_http_exception_is_unchanged_and_not_a_security_attack(events, status):
    app = protected_app()

    @app.get("/controlled")
    def endpoint():
        raise HTTPException(
            status,
            detail={"code": "EXISTING_BUSINESS_CODE", "message": "保留业务含义"},
            headers={"Cache-Control": "no-store", "X-Business": "kept"},
        )

    with TestClient(app) as client:
        response = client.get("/controlled")
    assert response.status_code == status
    assert response.json() == {
        "detail": {"code": "EXISTING_BUSINESS_CODE", "message": "保留业务含义"}
    }
    assert (
        response.headers["x-business"] == "kept" and response.headers["cache-control"] == "no-store"
    )
    assert_event(events, "http_completed", status)


class ValidationBody(BaseModel):
    count: int


@pytest.mark.parametrize("source", ["path", "query", "header", "body", "malformed_json"])
def test_framework_422_never_echoes_invalid_inputs_or_validation_context(events, source):
    app = protected_app()

    @app.post("/validated/{path_number}")
    def endpoint(
        path_number: int,
        query_number: int,
        body: ValidationBody,
        x_number: Annotated[int, Header()],
    ):
        return {"ok": True}

    path = "PRIVATE_PATH_INPUT" if source == "path" else "1"
    query = "PRIVATE_QUERY_INPUT" if source == "query" else "1"
    header = "PRIVATE_HEADER_INPUT" if source == "header" else "1"
    body = {"count": "PRIVATE_BODY_INPUT" if source == "body" else 1}
    with TestClient(app) as client:
        response = client.post(
            f"/validated/{path}?query_number={query}",
            headers={"x-number": header},
            **(
                {"content": b'{"count":PRIVATE_MALFORMED_INPUT}'}
                if source == "malformed_json"
                else {"json": body}
            ),
        )
    assert response.status_code == 422 and response.headers["cache-control"] == "no-store"
    assert response.json()["detail"] == {
        "code": "REQUEST_VALIDATION_FAILED",
        "message": "请求内容无效，请检查参数后重试。",
        "request_id": response.headers["x-request-id"],
    }
    assert (
        "PRIVATE_" not in response.text
        and "input" not in response.text
        and "ctx" not in response.text
    )
    assert_event(events, "http_completed", 422, "POST")


def test_async_route_dependency_and_response_validation_have_same_static_boundary(events):
    from fastapi import Depends

    app = protected_app()

    async def broken_dependency():
        raise RuntimeError(PRIVATE)

    @app.get("/dependency")
    async def dependency(_value: Annotated[object, Depends(broken_dependency)]):
        return {}

    @app.get("/async")
    async def asynchronous():
        raise RuntimeError(PRIVATE)

    @app.get("/response", response_model=ValidationBody)
    async def response_model():
        return {"count": PRIVATE}

    with TestClient(app) as client:
        for path in ("/dependency", "/async", "/response"):
            response = client.get(path)
            assert response.status_code == 500 and "PRIVATE_" not in response.text
            assert response.json()["detail"]["code"] == "INTERNAL_SERVER_ERROR"
    assert events.call_count == 3
    assert all(call.args == ("http_failed",) for call in events.call_args_list)


@pytest.mark.parametrize("phase", ["startup", "shutdown"])
def test_actual_starlette_lifespan_failure_message_and_exception_are_sanitized(events, phase):
    @asynccontextmanager
    async def lifespan(_app):
        if phase == "startup":
            raise RuntimeError(PRIVATE)
        yield
        raise RuntimeError(PRIVATE)

    app = protected_app(lifespan=lifespan)
    messages = []

    async def scenario():
        receives = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])

        async def lifespan_receive():
            return next(receives)

        async def send(message):
            messages.append(message)

        await app(
            {"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}, lifespan_receive, send
        )

    with pytest.raises(safety.LifespanFailedError) as caught:
        asyncio.run(scenario())
    assert caught.value.__suppress_context__ and caught.value.__cause__ is None
    assert messages[-1] == {"type": f"lifespan.{phase}.failed", "message": "LIFESPAN_FAILED"}
    assert "PRIVATE_" not in repr(messages)
    assert_event(events, "lifespan_failed", method=None)


def test_explicit_lifespan_failed_without_raise_still_exports_only_static_failure(events):
    async def app(_scope, _receive, send):
        await send({"type": "lifespan.startup.failed", "message": PRIVATE, "extra": PRIVATE})

    messages = run(safety.HttpSafetyMiddleware(app), {"type": "lifespan"})
    assert messages == [{"type": "lifespan.startup.failed", "message": "LIFESPAN_FAILED"}]
    assert_event(events, "lifespan_failed", method=None)


class Transport:
    def __init__(self):
        self.data, self.closed = bytearray(), False

    def write(self, data):
        self.data.extend(data)

    def close(self):
        self.closed = True

    def is_closing(self):
        return self.closed

    def pause_reading(self):
        pass

    def resume_reading(self):
        pass


def protocol_cycle(app):
    async def scenario():
        request_scope = scope()
        connection = h11.Connection(h11.SERVER)
        connection.receive_data(
            b"GET /PRIVATE_PATH_SENTINEL?token=PRIVATE_QUERY_SENTINEL HTTP/1.1\r\n"
            b"Host: testserver\r\n\r\n"
        )
        assert isinstance(connection.next_event(), h11.Request)
        assert isinstance(connection.next_event(), h11.EndOfMessage)
        transport = Transport()
        logger = Mock(spec=logging.Logger)
        cycle = RequestResponseCycle(
            scope=request_scope,
            conn=connection,
            transport=transport,
            flow=FlowControl(transport),
            logger=logger,
            access_logger=Mock(spec=logging.Logger),
            access_log=False,
            default_headers=[],
            message_event=asyncio.Event(),
            on_response=lambda: None,
        )
        cycle.more_body = False
        cycle.message_event.set()
        await cycle.run_asgi(app)
        return cycle, transport, logger

    return asyncio.run(scenario())


def test_real_uvicorn_h11_cycle_receives_static_500_without_original_server_exception_log(events):
    async def app(_scope, _receive, _send):
        raise RuntimeError(PRIVATE)

    cycle, transport, logger = protocol_cycle(safety.HttpSafetyMiddleware(app))
    assert cycle.response_complete and b"HTTP/1.1 500" in transport.data
    assert b"INTERNAL_SERVER_ERROR" in transport.data and b"PRIVATE_" not in transport.data
    logger.error.assert_not_called()
    assert_event(events, "http_failed", 500)


def test_real_uvicorn_h11_cycle_closes_partial_response_with_only_static_exception(events):
    async def app(_scope, _receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"partial", "more_body": True})
        raise RuntimeError(PRIVATE)

    cycle, transport, logger = protocol_cycle(safety.HttpSafetyMiddleware(app))
    assert transport.closed and cycle.response_started and not cycle.response_complete
    assert (
        bytes(transport.data).count(b"HTTP/1.1") == 1
        and b"INTERNAL_SERVER_ERROR" not in transport.data
    )
    logger.error.assert_called_once()
    exception = logger.error.call_args.kwargs["exc_info"]
    assert isinstance(exception, safety.HttpResponseAbortedError)
    assert exception.__suppress_context__ and exception.__cause__ is None
    assert_event(events, "http_aborted", 200)


def test_background_failure_after_body_is_not_reported_as_normal_http_completion(events):
    def fail():
        raise RuntimeError(PRIVATE)

    response = JSONResponse({"already_delivered": True}, background=BackgroundTask(fail))
    with pytest.raises(safety.HttpResponseAbortedError):
        run(safety.HttpSafetyMiddleware(response))
    assert_event(events, "http_aborted", 200)


def test_main_installs_global_boundary_and_preserves_platform_controlled_422(monkeypatch, events):
    from laicai.main import create_app
    from laicai.platform.config import Settings

    monkeypatch.delenv("LAICAI_DATABASE_URL", raising=False)
    monkeypatch.delenv("LAICAI_STATIC_DIR", raising=False)
    app = create_app(Settings())
    with TestClient(app) as client:
        default = client.get(
            "/api/v1/simulations/accounts", params={"scope": "PRIVATE_DEFAULT_SCOPE"}
        )
        controlled = client.get("/api/v1/system/alerts", params={"scope": "PRIVATE_PLATFORM_SCOPE"})
    assert default.status_code == controlled.status_code == 422
    assert default.json()["detail"]["code"] == "REQUEST_VALIDATION_FAILED"
    assert controlled.json()["detail"]["code"] == "ALERTS_QUERY_INVALID"
    assert "PRIVATE_" not in default.text + controlled.text
    assert all(call.args == ("http_completed",) for call in events.call_args_list)


@pytest.mark.parametrize("phase", ["startup", "shutdown"])
def test_actual_uvicorn_lifespan_on_preserves_failed_state_without_raw_traceback(
    events, caplog, phase
):
    from uvicorn import Config
    from uvicorn.lifespan.on import LifespanOn

    @asynccontextmanager
    async def lifespan(_app):
        if phase == "startup":
            raise RuntimeError(PRIVATE)
        yield
        raise RuntimeError(PRIVATE)

    async def scenario():
        lifecycle = LifespanOn(
            Config(protected_app(lifespan=lifespan), log_config=None, lifespan="on", ws="none")
        )
        await lifecycle.startup()
        if phase == "shutdown":
            await lifecycle.shutdown()
        await asyncio.sleep(0)
        return lifecycle

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        lifecycle = asyncio.run(scenario())
    assert lifecycle.should_exit
    assert lifecycle.startup_failed is (phase == "startup")
    assert lifecycle.shutdown_failed is (phase == "shutdown")
    assert all(record.exc_info is None for record in caplog.records)
    assert PRIVATE not in caplog.text and "Traceback" not in caplog.text
    assert "LIFESPAN_FAILED" in caplog.text
    assert_event(events, "lifespan_failed", method=None)


def test_lifespan_cancel_propagates_original_cancellation_without_http_fallback(events):
    cancellation = asyncio.CancelledError("PRIVATE_CANCEL_SENTINEL")

    async def app(_scope, _receive, _send):
        raise cancellation

    with pytest.raises(asyncio.CancelledError) as caught:
        run(safety.HttpSafetyMiddleware(app), {"type": "lifespan"})
    assert caught.value is cancellation
    events.assert_not_called()


def test_other_asgi_protocol_is_passed_through_not_claimed_as_http_protected(events):
    received = []

    async def app(request_scope, _receive, send):
        received.append(request_scope["type"])
        await send({"type": "websocket.close", "code": 1000})

    messages = run(safety.HttpSafetyMiddleware(app), {"type": "websocket"})
    assert messages == [{"type": "websocket.close", "code": 1000}] and received == ["websocket"]
    events.assert_not_called()
