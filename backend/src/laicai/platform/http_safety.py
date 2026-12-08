"""ASGI safety boundaries: no request content or exception details in diagnostics.

Install as user middleware, inside Starlette's outer ServerErrorMiddleware and
outside its handled-exception middleware. Expected HTTP errors remain untouched.
"""

import asyncio
from uuid import uuid4

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from laicai.platform.safe_logging import emit_event

_REQUEST_ID = "laicai.request_id"
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
_LIFESPAN_FAILURE = "LIFESPAN_FAILED"


class HttpResponseAbortedError(RuntimeError):
    """A started response failed; protocol adapters must close, not append a 500."""

    def __init__(self):
        super().__init__("HTTP_RESPONSE_ABORTED")


class LifespanFailedError(RuntimeError):
    """Keep startup/shutdown failed without exporting the original exception."""

    def __init__(self):
        super().__init__(_LIFESPAN_FAILURE)


def _request_id(scope: Scope) -> str:
    value = scope.get(_REQUEST_ID)
    if (
        not isinstance(value, str)
        or len(value) != 32
        or any(character not in "0123456789abcdef" for character in value)
    ):
        value = uuid4().hex
        scope[_REQUEST_ID] = value
    return value


async def validation_error_response(
    request: Request, _error: RequestValidationError
) -> JSONResponse:
    """Only the framework's default validation handler: never echo errors/input."""
    return JSONResponse(
        status_code=422,
        headers={"Cache-Control": "no-store"},
        content={
            "detail": {
                "code": "REQUEST_VALIDATION_FAILED",
                "message": "请求内容无效，请检查参数后重试。",
                "request_id": _request_id(request.scope),
            }
        },
    )


class HttpSafetyMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(scope, receive, send)
        elif scope["type"] == "http":
            await self._http(scope, receive, send)
        else:
            # There are no application WebSocket routes. Do not claim HTTP
            # protection for other ASGI protocols or consume their messages.
            await self.app(scope, receive, send)

    async def _http(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Always generate here. A client header or pre-populated scope cannot
        # choose a diagnostic identifier or inject text into the safe sink.
        request_id = uuid4().hex
        scope[_REQUEST_ID] = request_id
        method = scope.get("method")
        method = method if isinstance(method, str) and method in _METHODS else "OTHER"
        started, complete, status = False, False, None

        async def tracked_send(message: Message) -> None:
            nonlocal started, complete, status
            if message["type"] == "http.response.start":
                candidate = message.get("status")
                status = candidate if type(candidate) is int and 100 <= candidate <= 599 else None
                # Preserve controlled response status/body/headers, except the
                # correlation header which is owned by this server boundary.
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() != b"x-request-id"
                ]
                message = {**message, "headers": [*headers, (b"x-request-id", request_id.encode())]}
                started = True
            await send(message)
            if message["type"] == "http.response.pathsend" or (
                message["type"] == "http.response.body" and not message.get("more_body", False)
            ):
                complete = True

        async def failed_response() -> None:
            emit_event("http_failed", request_id=request_id, method=method, status=500)
            response = JSONResponse(
                status_code=500,
                headers={"Cache-Control": "no-store"},
                content={
                    "detail": {
                        "code": "INTERNAL_SERVER_ERROR",
                        "message": "服务暂时无法完成请求。",
                        "request_id": request_id,
                    }
                },
            )
            try:
                await response(scope, receive, tracked_send)
            except asyncio.CancelledError:
                raise
            except Exception:
                # A failed fallback send must not expose the send/transport error.
                raise HttpResponseAbortedError() from None

        try:
            await self.app(scope, receive, tracked_send)
        except asyncio.CancelledError:
            emit_event("http_aborted", request_id=request_id, method=method, status=status)
            raise
        except Exception:
            if started:
                emit_event("http_aborted", request_id=request_id, method=method, status=status)
                # Never emit another response start/body, even for a background
                # exception after the final body. The server closes the channel.
                raise HttpResponseAbortedError() from None
            await failed_response()
        else:
            if not started:
                await failed_response()
                return
            if not complete:
                # Returning without a complete response is an ASGI failure, not
                # a successfully completed HTTP request.
                emit_event("http_aborted", request_id=request_id, method=method, status=status)
                raise HttpResponseAbortedError() from None
            emit_event("http_completed", request_id=request_id, method=method, status=status)

    async def _lifespan(self, scope: Scope, receive: Receive, send: Send) -> None:
        started, finished, failed = False, False, False

        async def safe_send(message: Message) -> None:
            nonlocal started, finished, failed
            kind = message["type"]
            if kind in {"lifespan.startup.failed", "lifespan.shutdown.failed"}:
                if not failed:
                    emit_event("lifespan_failed")
                failed = True
                # Starlette places traceback.format_exc() in this field. Do
                # not pass arbitrary extra fields to the server's logger either.
                message = {"type": kind, "message": _LIFESPAN_FAILURE}
            elif kind == "lifespan.startup.complete":
                started = True
            elif kind == "lifespan.shutdown.complete":
                finished = True
            await send(message)

        try:
            await self.app(scope, receive, safe_send)
        except asyncio.CancelledError:
            raise
        except Exception:
            if not failed and not finished:
                try:
                    await safe_send(
                        {
                            "type": "lifespan.shutdown.failed"
                            if started
                            else "lifespan.startup.failed"
                        }
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    raise LifespanFailedError() from None
            elif not failed:
                emit_event("lifespan_failed")
            raise LifespanFailedError() from None
