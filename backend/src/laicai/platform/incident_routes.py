"""Readonly immutable incident history and explicit, local-only acknowledgements."""

import json
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.platform import incident_pages
from laicai.platform.health import database_health
from laicai.platform.incident_schemas import (
    AcknowledgeCommand,
    AcknowledgeReceipt,
    HistoryFilter,
    IncidentPage,
    Scope,
)

NO_STORE = {"Cache-Control": "no-store"}


def _fail(code, status):
    messages = {
        400: "异常记录查询无效，请重新读取。",
        403: "此请求不允许读取或确认当前范围的异常记录。",
        404: "异常记录不存在或不属于当前可见范围。",
        409: "异常记录或确认请求已经变化，请刷新核对；未确认新的版本。",
        422: "异常记录请求内容无效。",
        503: "异常记录暂不可用，未推断为已恢复或已知悉。",
    }
    return HTTPException(
        status, detail={"code": code, "message": messages[status]}, headers=NO_STORE
    )


class IncidentRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def validated(request):
            allowed = {"scope", "status", "limit", "cursor"} if request.method == "GET" else set()
            if set(request.query_params) - allowed or any(
                len(request.query_params.getlist(key)) != 1 for key in request.query_params
            ):
                raise _fail("INCIDENTS_QUERY_INVALID", 400)
            if request.method == "POST":
                require_local_acknowledgement(request)
                length = request.headers.get("content-length", "")
                if (
                    not 1 <= len(length) <= 4
                    or not length.isascii()
                    or not length.isdigit()
                    or not 1 <= int(length) <= 2048
                ):
                    raise _fail("INCIDENTS_REQUEST_INVALID", 422)
                raw = await request.body()
                if len(raw) != int(length) or len(raw) > 2048:
                    raise _fail("INCIDENTS_REQUEST_INVALID", 422)

                def unique_fields(pairs):
                    value = {}
                    for key, item in pairs:
                        if key in value:
                            raise ValueError
                        value[key] = item
                    return value

                try:
                    json.loads(raw, object_pairs_hook=unique_fields)
                except (ValueError, UnicodeError, RecursionError):
                    raise _fail("INCIDENTS_REQUEST_INVALID", 422) from None
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse(
                    status_code=422,
                    headers=NO_STORE,
                    content={
                        "detail": {
                            "code": "INCIDENTS_REQUEST_INVALID",
                            "message": "异常记录请求内容无效。",
                        },
                    },
                )

        return validated


router = APIRouter(prefix="/system", tags=["platform"], route_class=IncidentRoute)


@router.get("/incidents", response_model=IncidentPage)
def get_incidents(
    request: Request,
    response: Response,
    scope: Scope = "real",
    status: HistoryFilter = "unacknowledged",
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
    cursor: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
):
    from laicai.platform.incident_store import IncidentError, read_rows

    response.headers.update(NO_STORE)
    try:
        now = datetime.now(UTC)
        incident_pages.decode_cursor(cursor, scope=scope, status=status, limit=limit, now=now)
        engine = request.app.state.engine
        if database_health(engine).status != "ready":
            raise _fail("INCIDENTS_STORAGE_UNAVAILABLE", 503)
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin(), Session(connection, autoflush=False) as session:
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SELECT 1"))
                now = datetime.now(UTC)
                database = incident_pages.database_identity(session, scope=scope)
                context = incident_pages.decode_cursor(
                    cursor,
                    scope=scope,
                    status=status,
                    limit=limit,
                    now=now,
                    database=database,
                )
                watermark, rows = read_rows(
                    session,
                    scope=scope,
                    watermark=context.watermark if context else None,
                    checked_at=context.checked_at if context else now,
                )
                return incident_pages.build_page(
                    rows,
                    scope=scope,
                    status=status,
                    limit=limit,
                    now=now,
                    watermark=watermark,
                    database=database,
                    cursor=context,
                )
    except (IncidentError, incident_pages.IncidentPageError) as error:
        raise _fail(error.code, error.status) from None
    except HTTPException:
        raise
    except Exception:
        raise _fail("INCIDENTS_STORAGE_UNAVAILABLE", 503) from None


def require_local_acknowledgement(request):
    # JSON alone is not a DNS-rebinding/CSRF boundary. No forwarded header grants
    # authority, and an Origin is mandatory even for otherwise local requests.
    loopback = {"127.0.0.1", "::1", "localhost"}
    origin = request.headers.get("origin")
    same_origin = str(request.base_url).rstrip("/")
    if (
        request.client is None
        or request.client.host not in {"127.0.0.1", "::1"}
        or request.url.hostname not in loopback
        or origin not in {same_origin, "http://127.0.0.1:5173", "http://localhost:5173"}
        or request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
    ):
        raise _fail("INCIDENT_ACK_LOCAL_AUTHORITY_REQUIRED", 403)


@router.post("/incidents/{incident_id}/acknowledgements", response_model=AcknowledgeReceipt)
def acknowledge_incident(
    request: Request,
    response: Response,
    incident_id: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")],
    command: AcknowledgeCommand,
):
    from laicai.platform.incident_store import IncidentError, acknowledge

    response.headers.update(NO_STORE)
    require_local_acknowledgement(request)
    try:
        engine = request.app.state.engine
        if database_health(engine).status != "ready":
            raise _fail("INCIDENTS_STORAGE_UNAVAILABLE", 503)
        with Session(engine, autoflush=False) as session, session.begin():
            session.execute(text("SET LOCAL statement_timeout = '10s'"))
            return acknowledge(
                session,
                incident_id=incident_id,
                command=command,
                now=datetime.now(UTC),
            )
    except IncidentError as error:
        raise _fail(error.code, error.status) from None
    except HTTPException:
        raise
    except Exception:
        raise _fail("INCIDENTS_STORAGE_UNAVAILABLE", 503) from None
