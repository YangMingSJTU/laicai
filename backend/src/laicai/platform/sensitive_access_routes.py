"""Explicit application access history; never a login, financial scope or security verdict."""

import re
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.platform import sensitive_access_pages as pages
from laicai.platform.pool_read_guard import pool_read_guard

HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_ERRORS = {
    "SENSITIVE_ACCESS_QUERY_INVALID": 422,
    "SENSITIVE_ACCESS_CURSOR_INVALID": 400,
    "SENSITIVE_ACCESS_CURSOR_EXPIRED": 409,
    "SENSITIVE_ACCESS_PREFIX_CHANGED": 409,
    "SENSITIVE_ACCESS_UNAVAILABLE": 503,
}


def _fail(error):
    code = error.code if error.code in _ERRORS else "SENSITIVE_ACCESS_UNAVAILABLE"
    return HTTPException(
        _ERRORS[code],
        detail={
            "code": code,
            "message": "访问记录暂不可用或原读取范围已变化，请重新读取；未推断为没有访问记录。",
        },
        headers=HEADERS,
    )


class SensitiveAccessReadRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def checked(request):
            pairs = list(request.query_params.multi_items())
            if any(key not in {"action", "limit", "cursor"} for key, _ in pairs) or len(
                {key for key, _ in pairs}
            ) != len(pairs):
                raise _fail(pages.SensitiveAccessReadError("SENSITIVE_ACCESS_CURSOR_INVALID"))
            if (
                "limit" in request.query_params
                and re.fullmatch(r"(?:[1-9]|1[0-9]|20)", request.query_params["limit"]) is None
            ):
                raise _fail(pages.SensitiveAccessReadError("SENSITIVE_ACCESS_QUERY_INVALID"))
            try:
                return await original(request)
            except RequestValidationError:
                raise _fail(
                    pages.SensitiveAccessReadError("SENSITIVE_ACCESS_QUERY_INVALID")
                ) from None

        return checked


router = APIRouter(prefix="/system", tags=["platform"], route_class=SensitiveAccessReadRoute)


@contextmanager
def _preserving_exit(context):
    """Cleanup every owned context without replacing a primary failure/interruption."""
    value = context.__enter__()
    try:
        yield value
    except BaseException as primary:
        try:
            context.__exit__(type(primary), primary, primary.__traceback__)
        except BaseException:
            pass
        raise
    else:
        context.__exit__(None, None, None)


def _read_call(engine, action):
    if engine is None:
        raise pages.SensitiveAccessReadError()
    with pool_read_guard(engine):
        with _preserving_exit(engine.connect()) as connection:
            connection.execution_options(isolation_level="REPEATABLE READ")
            with _preserving_exit(connection.begin()):
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SET LOCAL statement_timeout = '1500ms'"))
                with _preserving_exit(Session(bind=connection, autoflush=False)) as session:
                    result = action(session)
    # The event witness also confirms swallowed reset errors after transaction exit.
    return result


@router.get("/access-audit", response_model=pages.Page)
def get_access_audit(
    request: Request,
    response: Response,
    action: Literal["all", "login", "logout"] = "all",
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
    cursor: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
):
    response.headers.update(HEADERS)
    try:
        now = datetime.now(UTC)
        pages.decode_cursor(cursor, action=action, limit=limit, now=now)

        def read(session):
            database = pages.database_identity(session)
            result = pages.read_page(
                session,
                action=action,
                limit=limit,
                cursor=cursor,
                now=now,
                database=database,
            )
            return pages.Page.model_validate({**result, "checked_at": datetime.now(UTC)})

        return _read_call(request.app.state.engine, read)
    except pages.SensitiveAccessReadError as error:
        raise _fail(error) from None
    except HTTPException:
        raise
    except Exception:
        raise _fail(pages.SensitiveAccessReadError()) from None
