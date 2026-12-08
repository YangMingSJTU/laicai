"""Request-scoped, server-derived attribution for newly committed command receipts."""

from contextvars import ContextVar
from dataclasses import dataclass

from sqlalchemy import event
from starlette.types import ASGIApp, Receive, Scope, Send

from laicai.platform.access_control import AccessRuntime
from laicai.platform.access_control import Session as AccessSession


@dataclass(frozen=True)
class _RequestContext:
    scope: Scope
    runtime: AccessRuntime


_REQUEST: ContextVar[_RequestContext | None] = ContextVar("operation_audit_request", default=None)
# Closed server constants only. SET, unlike SELECT set_config(), does not consume
# the first-query position required by a subsequent SET TRANSACTION statement.
_ACTOR_SQL = {
    False: "SET LOCAL laicai.operation_audit_actor = "
    '\'{"kind":"unauthenticated_request","channel":"http"}\'',
    True: "SET LOCAL laicai.operation_audit_actor = "
    '\'{"kind":"authenticated_single_user","channel":"http"}\'',
}


def _begin(connection):
    context = _REQUEST.get()
    if context is None:
        return
    state = context.scope.get("laicai.access_session")
    authenticated = (
        context.runtime.enabled
        and type(state) is tuple
        and len(state) == 3
        and type(state[1]) is AccessSession
    )
    connection.exec_driver_sql(_ACTOR_SQL[authenticated])


def install_actor_context(engine):
    """Attach only to this application's engine, never global Session hooks."""
    if not event.contains(engine, "begin", _begin):
        event.listen(engine, "begin", _begin)


class OperationAuditContextMiddleware:
    def __init__(self, app: ASGIApp, runtime: AccessRuntime):
        self.app, self.runtime = app, runtime

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http" or scope.get("method") not in {"POST", "PUT", "PATCH", "DELETE"}:
            await self.app(scope, receive, send)
            return
        # The inner access middleware populates this same server-owned scope
        # before a route opens its transaction. Headers never supply attribution.
        token = _REQUEST.set(_RequestContext(scope, self.runtime))
        try:
            await self.app(scope, receive, send)
        finally:
            _REQUEST.reset(token)
