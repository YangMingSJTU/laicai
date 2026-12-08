"""Current independent scanner status; no history, scheduling or recovery writes."""

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.platform import scans
from laicai.platform.health import database_health
from laicai.platform.scan_schemas import ScanStatus, Scope

NO_STORE = {"Cache-Control": "no-store"}


def _fail(code, message, status):
    return HTTPException(status, detail={"code": code, "message": message}, headers=NO_STORE)


class ScanRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def validated(request):
            if set(request.query_params) - {"scope"} or any(
                len(request.query_params.getlist(name)) != 1 for name in request.query_params
            ):
                raise _fail("SCANS_QUERY_INVALID", "不支持的扫描状态查询参数。", 400)
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse(
                    status_code=422,
                    headers=NO_STORE,
                    content={
                        "detail": {
                            "code": "SCANS_QUERY_INVALID",
                            "message": "扫描状态查询参数无效。",
                        }
                    },
                )

        return validated


router = APIRouter(prefix="/system", tags=["platform"], route_class=ScanRoute)


@router.get("/scans", response_model=ScanStatus)
def get_scans(request: Request, response: Response, scope: Scope = "real") -> ScanStatus:
    response.headers.update(NO_STORE)
    try:
        engine = request.app.state.engine
        if database_health(engine).status != "ready":
            raise _fail("SCANS_STORAGE_UNAVAILABLE", "扫描状态暂不可读取，请检查服务与迁移。", 503)
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                # Capture wall time only after the database snapshot exists.
                connection.execute(text("SELECT 1"))
                checked_at = datetime.now(UTC)
                with Session(connection, autoflush=False) as session:
                    return scans.load_scans(
                        session,
                        scope=scope,
                        checked_at=checked_at,
                        market_enabled=request.app.state.settings.market_collection_enabled,
                        distributions_enabled=request.app.state.settings.fund_distributions_enabled,
                        profiles_enabled=request.app.state.settings.fund_profiles_enabled,
                        fund_cash_sources_enabled=request.app.state.settings.fund_cash_sources_enabled,
                        stock_profiles_enabled=request.app.state.settings.stock_profiles_enabled,
                        stock_daily_enabled=request.app.state.settings.stock_daily_display_enabled,
                    )
    except scans.ScanScopeRejected:
        raise _fail(
            "SCANS_FIXTURE_ISOLATION_REQUIRED",
            "TEST 扫描状态仅允许读取明确隔离测试库中的自身记录。",
            403,
        ) from None
    except HTTPException:
        raise
    except Exception:
        # Stored timestamps, driver errors and external text never reach clients.
        raise _fail(
            "SCANS_STORAGE_UNAVAILABLE", "扫描状态暂不可读取，未推断为后台在线。", 503
        ) from None
