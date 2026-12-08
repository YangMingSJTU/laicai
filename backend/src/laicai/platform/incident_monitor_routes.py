"""Serving-API sampling state only; GET never collects sources or publishes events."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.platform import alert_pages
from laicai.platform import incident_monitor_state as monitor_state
from laicai.platform.health import database_health
from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus, Scope

NO_STORE = {"Cache-Control": "no-store"}


def _fail(code, status):
    messages = {
        400: "不支持的采样监测状态查询参数。",
        403: "TEST 采样监测状态仅允许在明确隔离的测试数据库中读取。",
        422: "采样监测状态查询参数无效。",
        503: "当前 API 的采样监测状态暂不可读取，未推断为采样正常或没有异常。",
    }
    return HTTPException(
        status, detail={"code": code, "message": messages[status]}, headers=NO_STORE
    )


class MonitorRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def validated(request):
            if set(request.query_params) - {"scope"} or any(
                len(request.query_params.getlist(name)) != 1 for name in request.query_params
            ):
                raise _fail("INCIDENT_MONITOR_QUERY_INVALID", 400)
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse(
                    status_code=422,
                    headers=NO_STORE,
                    content={
                        "detail": {
                            "code": "INCIDENT_MONITOR_QUERY_INVALID",
                            "message": "采样监测状态查询参数无效。",
                        }
                    },
                )

        return validated


router = APIRouter(prefix="/system", tags=["platform"], route_class=MonitorRoute)


@router.get("/incident-monitor", response_model=IncidentMonitorStatus)
def get_incident_monitor(request: Request, response: Response, scope: Scope = "real"):
    response.headers.update(NO_STORE)
    try:
        engine = request.app.state.engine
        runtime = request.app.state.incident_monitor_runtime
        enabled = request.app.state.settings.incident_monitor_enabled
        if (
            runtime is None
            or runtime.engine is not engine
            or type(enabled) is not bool
            or type(runtime.enabled) is not bool
            or runtime.enabled != enabled
            or database_health(engine).status != "ready"
        ):
            raise _fail("INCIDENT_MONITOR_STORAGE_UNAVAILABLE", 503)
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SELECT 1"))
                lower = datetime.now(UTC)
                with Session(connection, autoflush=False) as session:
                    database = monitor_state.database_context(session, scope=scope)
                    # The controller samples both clocks while holding its own
                    # lock. A completion during identity SQL must not be judged
                    # against a route clock captured before that completion.
                    result = runtime.read(scope=scope, database=database)
                    upper = datetime.now(UTC)
                    result = IncidentMonitorStatus.model_validate(
                        result.model_dump() if isinstance(result, IncidentMonitorStatus) else result
                    )
                    if (
                        result.scope != scope
                        or result.enabled != enabled
                        or lower.utcoffset() != timedelta(0)
                        or upper.utcoffset() != timedelta(0)
                        or not lower <= result.checked_at <= upper
                    ):
                        raise ValueError("Current serving API status context does not match")
                    return result
    except alert_pages.AlertPageError as error:
        raise _fail(
            "INCIDENT_MONITOR_FIXTURE_ISOLATION_REQUIRED"
            if error.status == 403
            else "INCIDENT_MONITOR_STORAGE_UNAVAILABLE",
            403 if error.status == 403 else 503,
        ) from None
    except HTTPException:
        raise
    except Exception:
        raise _fail("INCIDENT_MONITOR_STORAGE_UNAVAILABLE", 503) from None
