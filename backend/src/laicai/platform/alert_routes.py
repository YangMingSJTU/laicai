"""Site-wide task alerts, projected from existing records in a read-only snapshot."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.platform import (
    account_job_alerts,
    alert_attention_sources,
    alert_pages,
    alerts,
    comparison_alerts,
    confirmation_alerts,
    decision_window_alerts,
    prediction_alerts,
)
from laicai.platform.alert_schemas import AlertPage, Scope, Status
from laicai.platform.health import database_health

NO_STORE = {"Cache-Control": "no-store"}


def _fail(code: str, message: str, status: int) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message}, headers=NO_STORE)


class AlertRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def validated(request: Request):
            if set(request.query_params) - {"scope", "status", "limit", "cursor"} or any(
                len(request.query_params.getlist(name)) != 1 for name in request.query_params
            ):
                raise _fail("ALERTS_QUERY_INVALID", "不支持的运行提醒查询参数。", 400)
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse(
                    status_code=422,
                    headers=NO_STORE,
                    content={
                        "detail": {
                            "code": "ALERTS_QUERY_INVALID",
                            "message": "运行提醒查询参数无效。",
                        }
                    },
                )

        return validated


router = APIRouter(prefix="/system", tags=["platform"], route_class=AlertRoute)


@router.get("/alerts", response_model=AlertPage)
def get_alerts(
    request: Request,
    response: Response,
    scope: Scope = "real",
    status: Status = "active",
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
) -> dict:
    response.headers.update(NO_STORE)
    now = datetime.now(UTC)
    try:
        context = alert_pages.decode_cursor(
            cursor, scope=scope, status=status, limit=limit, now=now
        )
        engine = request.app.state.engine
        if database_health(engine).status != "ready":
            raise _fail("ALERTS_STORAGE_UNAVAILABLE", "运行提醒暂不可读取，请检查服务与迁移。", 503)
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                # Establish the repeatable-read snapshot before capturing its wall clock.
                connection.execute(text("SELECT 1"))
                now = datetime.now(UTC)
                context = alert_pages.decode_cursor(
                    cursor, scope=scope, status=status, limit=limit, now=now
                )
                with Session(connection, autoflush=False) as session:
                    database = alert_pages.database_identity(session, scope=scope)
                    context = alert_pages.decode_cursor(
                        cursor,
                        scope=scope,
                        status=status,
                        limit=limit,
                        now=now,
                        database=database,
                    )
                    rows = alerts.load_alerts(session, scope=scope, checked_at=now)
                    rows.extend(
                        confirmation_alerts.load_confirmation_alerts(
                            session, scope=scope, checked_at=now
                        )
                    )
                    rows.extend(
                        account_job_alerts.load_account_job_alerts(
                            session, scope=scope, checked_at=now
                        )
                    )
                    rows.extend(
                        comparison_alerts.load_comparison_alerts(
                            session, scope=scope, checked_at=now
                        )
                    )
                    rows.extend(
                        prediction_alerts.load_prediction_alerts(
                            session, scope=scope, checked_at=now
                        )
                    )
                    rows.extend(
                        decision_window_alerts.load_decision_window_alerts(
                            session, scope=scope, checked_at=now
                        )
                    )
                    items = alert_pages.validate_batch(rows, scope=scope, now=now)
                    attention = alert_attention_sources.load_attention(
                        session, scope=scope, checked_at=now, items=items
                    )
                    return alert_pages.build_page(
                        items,
                        scope=scope,
                        status=status,
                        limit=limit,
                        now=now,
                        cursor=context,
                        attention=attention,
                        database=database,
                    )
    except (
        confirmation_alerts.ConfirmationScopeRejected,
        account_job_alerts.AccountJobsScopeRejected,
        comparison_alerts.ComparisonScopeRejected,
        prediction_alerts.PredictionScopeRejected,
        decision_window_alerts.DecisionWindowScopeRejected,
    ):
        raise _fail(
            "ALERTS_FIXTURE_ISOLATION_REQUIRED",
            "金融 TEST 提醒仅允许在明确隔离的测试数据库中读取。",
            403,
        ) from None
    except alert_pages.AlertPageError as error:
        if error.status == 403:
            raise _fail(
                "ALERTS_FIXTURE_ISOLATION_REQUIRED",
                "金融 TEST 提醒仅允许在明确隔离的测试数据库中读取。",
                403,
            ) from None
        if error.status == 503:
            raise _fail(
                "ALERTS_STORAGE_UNAVAILABLE",
                "运行提醒暂不可读取，未推断为运行正常。",
                503,
            ) from None
        raise _fail(
            error.code,
            "运行记录已变化，请刷新列表后继续查看。"
            if error.status == 409
            else "分页条件无效或已过期，请刷新运行提醒。",
            error.status,
        ) from None
    except (
        SQLAlchemyError,
        ValidationError,
        alerts.AlertsInvalid,
        ValueError,
        KeyError,
        TypeError,
        OSError,
        OverflowError,
    ):
        raise _fail(
            "ALERTS_STORAGE_UNAVAILABLE",
            "运行提醒暂不可读取，未推断为运行正常。",
            503,
        ) from None
