"""Stock refresh telemetry is SELECT-only and cannot request source work."""

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market.stock_profile_refresh import load_status
from laicai.market.stock_profile_v3_contract import INSTRUMENT_ID
from laicai.market.stock_profiles import StockProfileStorageRejected


def _error(status, code):
    return HTTPException(
        status,
        detail={"code": code, "message": "股票资料核查状态暂不可读取。"},
        headers={"Cache-Control": "no-store"},
    )


def refresh_response(request, response, instrument_id, *, engine_factory):
    response.headers["Cache-Control"] = "no-store"
    if instrument_id != INSTRUMENT_ID:
        raise _error(404, "INSTRUMENT_NOT_FOUND")
    if request.query_params:
        raise _error(422, "INVALID_STOCK_PROFILE_REFRESH_QUERY")
    try:
        engine = engine_factory(request)
        if engine is None:
            raise _error(503, "STOCK_PROFILE_REFRESH_STORAGE_UNAVAILABLE")
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SELECT 1"))
                with Session(connection, autoflush=False) as session:
                    return load_status(
                        session,
                        checked_at=datetime.now(UTC),
                        enabled=request.app.state.settings.stock_profiles_enabled,
                    )
    except StockProfileStorageRejected as error:
        if error.code == "STOCK_PROFILE_DISABLED":
            raise _error(403, "STOCK_PROFILE_DISABLED") from None
        raise _error(503, "STOCK_PROFILE_REFRESH_STORAGE_UNAVAILABLE") from None
    except HTTPException as error:
        error.headers = {**(error.headers or {}), "Cache-Control": "no-store"}
        raise
    except Exception:
        raise _error(503, "STOCK_PROFILE_REFRESH_STORAGE_UNAVAILABLE") from None
