"""Unique stock profile HTTP boundary: RR/RO, with no source IO or task writes."""

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market import stock_profiles
from laicai.market.stock_profile_read_contract import empty_profile
from laicai.market.stock_profile_v3_contract import INSTRUMENT_ID

_STORAGE_CODES = frozenset(
    {
        "STOCK_PROFILE_IDENTITY_MISMATCH",
        "STOCK_PROFILE_DISABLED",
        "DATABASE_IDENTITY_MISMATCH",
        "STOCK_PROFILE_SNAPSHOT_MISMATCH",
        "STOCK_PROFILE_RECEIPT_MISMATCH",
        "STOCK_PROFILE_RECEIPT_ORDER_INVALID",
        "STOCK_PROFILE_PAYLOAD_INVALID",
    }
)


def _error(status, code):
    return HTTPException(
        status,
        detail={"code": code, "message": "股票资料暂不可读取。"},
        headers={"Cache-Control": "no-store"},
    )


def stock_profile_response(request, response, instrument_id, *, engine_factory):
    response.headers["Cache-Control"] = "no-store"
    if instrument_id != INSTRUMENT_ID:
        raise _error(404, "INSTRUMENT_NOT_FOUND")
    if request.query_params:
        raise _error(422, "INVALID_STOCK_PROFILE_QUERY")
    try:
        engine = engine_factory(request)
        if engine is None:
            return empty_profile()
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                with Session(connection, autoflush=False) as session:
                    return stock_profiles.load_profile(session, instrument_id)
    except stock_profiles.StockProfileStorageRejected as error:
        code = error.code if error.code in _STORAGE_CODES else "STOCK_PROFILE_STORAGE_UNAVAILABLE"
        raise _error(403 if code == "STOCK_PROFILE_DISABLED" else 503, code) from None
    except HTTPException as error:
        error.headers = {**(error.headers or {}), "Cache-Control": "no-store"}
        raise
    except Exception:
        raise _error(503, "STOCK_PROFILE_STORAGE_UNAVAILABLE") from None
