"""One RR/RO boundary used by the existing unique profile route."""

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market import profiles
from laicai.market.profile_contract import INSTRUMENT_ID
from laicai.market.schemas import EmptySection, Quality


def _error(status, code):
    return HTTPException(
        status,
        detail={"code": code, "message": "基金报告资料暂不可读取。"},
        headers={"Cache-Control": "no-store"},
    )


def profile_response(request, response, instrument_id, *, engine_factory):
    response.headers["Cache-Control"] = "no-store"
    if instrument_id != INSTRUMENT_ID:
        raise _error(404, "INSTRUMENT_NOT_FOUND")
    if request.query_params:
        raise _error(422, "INVALID_PROFILE_QUERY")
    try:
        engine = engine_factory(request)
        if engine is not None:
            with engine.connect().execution_options(
                isolation_level="REPEATABLE READ"
            ) as connection:
                with connection.begin():
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                    with Session(connection, autoflush=False) as session:
                        result = profiles.load_profile(session, instrument_id)
                        if result is not None:
                            return result
    except profiles.ProfileRejected as error:
        raise _error(403 if error.code == "PROFILE_DISABLED" else 503, error.code) from None
    except HTTPException as error:
        error.headers = {**(error.headers or {}), "Cache-Control": "no-store"}
        raise
    except Exception:
        raise _error(503, "PROFILE_STORAGE_UNAVAILABLE") from None
    return EmptySection(
        instrument_id=instrument_id,
        quality=Quality(
            reason_code="PROFILE_NOT_COLLECTED",
            reason="尚未收取已核验的官方基金报告资料；不根据行情推算规模或费率。",
        ),
    )
