"""Explicit read-only audit history, separate from incident/ACK semantics."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.platform.security_audit_pages import Page, decode_cursor, read_page
from laicai.platform.security_audit_store import AuditError, database_identity, preserving_exit

NO_STORE = {"Cache-Control": "no-store"}


def _fail(error):
    return HTTPException(
        error.status,
        detail={
            "code": error.code,
            "message": "安全记录暂不可用或读取范围已失效，请重新读取；未推断为没有安全事件。",
        },
        headers=NO_STORE,
    )


class SecurityAuditReadRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def checked(request):
            try:
                return await original(request)
            except RequestValidationError:
                # Framework validation runs before the endpoint body. Do not
                # echo arbitrary query input or lose no-store on those errors.
                raise _fail(AuditError("SECURITY_AUDIT_QUERY_INVALID", 422)) from None

        return checked


router = APIRouter(prefix="/system", tags=["platform"], route_class=SecurityAuditReadRoute)


@router.get("/security-audit", response_model=Page)
def get_security_audit(
    request: Request,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
    cursor: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
):
    response.headers.update(NO_STORE)
    try:
        pairs = list(request.query_params.multi_items())
        if any(key not in {"limit", "cursor"} for key, _ in pairs) or len(
            {key for key, _ in pairs}
        ) != len(pairs):
            raise AuditError("SECURITY_AUDIT_CURSOR_INVALID", 400)
        now = datetime.now(UTC)
        decode_cursor(cursor, limit=limit, now=now)
        engine = request.app.state.engine
        if engine is None:
            raise AuditError()
        with preserving_exit(engine.connect()) as connection:
            connection.execution_options(isolation_level="REPEATABLE READ")
            with (
                preserving_exit(connection.begin()),
                preserving_exit(Session(connection, autoflush=False)) as session,
            ):
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SET LOCAL statement_timeout = '1500ms'"))
                database = database_identity(session)
                result = read_page(
                    session,
                    limit=limit,
                    cursor=cursor,
                    now=now,
                    database=database,
                )
                result["checked_at"] = datetime.now(UTC)
                page = Page.model_validate(result)
        return page
    except AuditError as error:
        raise _fail(error) from None
    except Exception:
        raise _fail(AuditError()) from None
