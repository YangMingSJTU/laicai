"""Read-only refresh telemetry; a GET never triggers a scan or networking."""

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market.profile_contract import INSTRUMENT_ID
from laicai.market.profile_refresh import load_status
from laicai.market.profiles import ProfileRejected


def _error(status, code):
    return HTTPException(
        status,
        detail={"code": code, "message": "基金资料刷新状态暂不可读取。"},
        headers={"Cache-Control": "no-store"},
    )


def refresh_response(request, response, instrument_id, *, engine_factory):
    response.headers["Cache-Control"] = "no-store"
    if instrument_id != INSTRUMENT_ID:
        raise _error(404, "INSTRUMENT_NOT_FOUND")
    if request.query_params:
        raise _error(422, "INVALID_PROFILE_REFRESH_QUERY")
    try:
        engine = engine_factory(request)
        if engine is None:
            raise _error(503, "PROFILE_REFRESH_STORAGE_UNAVAILABLE")
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SELECT 1"))
                with Session(connection, autoflush=False) as session:
                    return load_status(
                        session,
                        checked_at=datetime.now(UTC),
                        enabled=request.app.state.settings.fund_profiles_enabled,
                    )
    except ProfileRejected as error:
        raise _error(403 if error.code == "PROFILE_DISABLED" else 503, error.code) from None
    except HTTPException as error:
        error.headers = {**(error.headers or {}), "Cache-Control": "no-store"}
        raise
    except Exception:
        raise _error(503, "PROFILE_REFRESH_STORAGE_UNAVAILABLE") from None
