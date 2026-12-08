"""Saved stock daily display only. GET never imports a collector or writes."""

import re

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market import coverage
from laicai.market import stock_dailies as storage
from laicai.platform.health import database_health

router = APIRouter(prefix="/instruments", tags=["stock-daily"])
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_STORAGE_CODES = frozenset(
    "STOCK_DAILY_" + suffix
    for suffix in (
        "TIME_INVALID",
        "DATABASE_IDENTITY_MISMATCH",
        "IDENTITY_MISMATCH",
        "DISABLED",
        "PAYLOAD_INVALID",
        "SNAPSHOT_MISMATCH",
        "RECEIPT_MISMATCH",
        "RECEIPT_ORDER_INVALID",
        "ANCHOR_INVALID",
        "ANCHOR_NOT_FOUND",
    )
)


def _error(status, code):
    return HTTPException(
        status,
        detail={"code": code, "message": "个股日线暂不可读取。"},
        headers={"Cache-Control": "no-store"},
    )


def _query(request):
    pairs = list(request.query_params.multi_items())
    query = dict(pairs)
    if (
        len(query) != len(pairs)
        or set(query) not in (set(), {"snapshot_id", "receipt_id"})
        or any(not _HASH.fullmatch(value) for value in query.values())
    ):
        raise _error(422, "INVALID_STOCK_DAILY_QUERY")
    return query


@router.get("/{instrument_id}/stock-daily", response_model=None)
def stock_daily(instrument_id: str, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if instrument_id != storage.INSTRUMENT_ID:
        raise _error(404, "INSTRUMENT_NOT_FOUND")
    query = _query(request)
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
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                # Establish the RR snapshot before assigning the current read clock.
                connection.execute(text("SELECT 1"))
                now = coverage.utc_now()
                with Session(connection, autoflush=False) as session:
                    return storage.load_daily(session, instrument_id, now=now, **query)
    except storage.StockDailyStorageRejected as error:
        code = error.code if error.code in _STORAGE_CODES else "STOCK_DAILY_STORAGE_UNAVAILABLE"
        if code == "STOCK_DAILY_DISABLED":
            raise _error(403, code) from None
        if code in {"STOCK_DAILY_ANCHOR_INVALID", "STOCK_DAILY_ANCHOR_NOT_FOUND"}:
            raise _error(409, "STOCK_DAILY_CONTEXT_MISMATCH") from None
        raise _error(503, code) from None
    except HTTPException:
        raise
    except Exception:
        raise _error(503, "STOCK_DAILY_STORAGE_UNAVAILABLE") from None


@router.get("/{instrument_id}/stock-daily-refresh", response_model=None)
def stock_daily_refresh(instrument_id: str, request: Request, response: Response):
    """Read saved operational state only; never dispatch collection or repair."""
    response.headers["Cache-Control"] = "no-store"
    if instrument_id != storage.INSTRUMENT_ID:
        raise _error(404, "INSTRUMENT_NOT_FOUND")
    if request.query_params:
        raise _error(422, "INVALID_STOCK_DAILY_REFRESH_QUERY")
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
        from laicai.market.stock_daily_refresh import load_status

        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SELECT 1"))
                now = storage.utc_now()
                with Session(connection, autoflush=False) as session:
                    return load_status(
                        session,
                        checked_at=now,
                        enabled=request.app.state.settings.stock_daily_display_enabled,
                    )
    except storage.StockDailyStorageRejected as error:
        if error.code == "STOCK_DAILY_DISABLED":
            raise _error(403, "STOCK_DAILY_DISABLED") from None
        raise _error(503, "STOCK_DAILY_REFRESH_STORAGE_UNAVAILABLE") from None
    except HTTPException:
        raise
    except Exception:
        raise _error(503, "STOCK_DAILY_REFRESH_STORAGE_UNAVAILABLE") from None
