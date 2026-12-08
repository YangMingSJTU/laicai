"""Read-only fund cash source telemetry; never dispatch collection or repair."""

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market import fund_cash_sources as storage
from laicai.market.fund_cash_refresh_contract import RefreshStatusV2
from laicai.platform.health import database_health

router = APIRouter(prefix="/instruments", tags=["fund-cash"])


def _error(status, code):
    return HTTPException(
        status,
        detail={"code": code, "message": "基金现金分配来源核查状态暂不可读取。"},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/{instrument_id}/fund-cash-refresh", response_model=None)
def fund_cash_refresh(instrument_id: str, request: Request, response: Response):
    """Read saved operational state only; never dispatch collection or repair."""
    response.headers["Cache-Control"] = "no-store"
    if instrument_id != storage.INSTRUMENT_ID:
        raise _error(404, "INSTRUMENT_NOT_FOUND")
    if request.query_params:
        raise _error(422, "INVALID_FUND_CASH_REFRESH_QUERY")
    try:
        engine = request.app.state.engine
        if engine is None:
            raise _error(503, "DATABASE_NOT_CONFIGURED")
        health = database_health(engine)
        if health.status != "ready":
            raise _error(
                503,
                "MIGRATIONS_REQUIRED"
                if health.status == "schema_pending"
                else "DATABASE_UNAVAILABLE",
            )
        from laicai.market.fund_cash_refresh import load_status

        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SELECT 1"))
                now = storage.utc_now()
                with Session(connection, autoflush=False) as session:
                    return RefreshStatusV2.model_validate(
                        load_status(
                            session,
                            checked_at=now,
                            enabled=request.app.state.settings.fund_cash_sources_enabled,
                        )
                    )
    except storage.FundCashSourceStorageRejected as error:
        if error.code == "FUND_CASH_SOURCE_DISABLED":
            raise _error(403, "FUND_CASH_SOURCE_DISABLED") from None
        raise _error(503, "FUND_CASH_REFRESH_STORAGE_UNAVAILABLE") from None
    except HTTPException:
        raise
    except Exception:
        raise _error(503, "FUND_CASH_REFRESH_STORAGE_UNAVAILABLE") from None
