"""One closed GET for saved query pages; never an on-demand collection path."""

import re

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market import stock_distribution_queries as storage
from laicai.market import stock_distribution_query_read as reader
from laicai.market.stock_distribution_query_contract import INSTRUMENT_ID
from laicai.market.stock_distribution_query_read_contract import (
    StockDistributionQueryReadRejected,
    decode_cursor,
)
from laicai.platform.health import database_health

router = APIRouter(prefix="/instruments", tags=["stock-distributions"])
_STORAGE_CODES = frozenset(
    f"STOCK_DISTRIBUTION_QUERY_{suffix}"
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
_READ_CODES = frozenset(
    {
        "STOCK_DISTRIBUTION_QUERY_READ_INVALID",
        "STOCK_DISTRIBUTION_QUERY_CONTEXT_MISMATCH",
        "STOCK_DISTRIBUTION_QUERY_CURSOR_INVALID",
        "STOCK_DISTRIBUTION_QUERY_LIMIT_INVALID",
    }
)
_READ_STATUS = {
    "STOCK_DISTRIBUTION_QUERY_READ_INVALID": 503,
    "STOCK_DISTRIBUTION_QUERY_CONTEXT_MISMATCH": 409,
    "STOCK_DISTRIBUTION_QUERY_CURSOR_INVALID": 422,
    "STOCK_DISTRIBUTION_QUERY_LIMIT_INVALID": 422,
}


def _error(status, code):
    return HTTPException(
        status,
        detail={"code": code, "message": "独立分红查询暂不可读取。"},
        headers={"Cache-Control": "no-store"},
    )


def _query(request):
    pairs = list(request.query_params.multi_items())
    if any(key not in {"limit", "cursor"} for key, _ in pairs) or len(dict(pairs)) != len(pairs):
        raise _error(422, "INVALID_STOCK_DISTRIBUTION_QUERY")
    query = dict(pairs)
    limit = query.get("limit", "5")
    if not re.fullmatch(r"[1-9][0-9]?", limit) or not 1 <= int(limit) <= 20:
        raise _error(422, "INVALID_STOCK_DISTRIBUTION_QUERY")
    if "cursor" in query:
        decode_cursor(query["cursor"], limit=int(limit))
    return int(limit), query.get("cursor")


@router.get("/{instrument_id}/stock-distributions", response_model=None)
def stock_distributions(instrument_id: str, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if instrument_id != INSTRUMENT_ID:
        raise _error(404, "INSTRUMENT_NOT_FOUND")
    try:
        limit, cursor = _query(request)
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
                # Pin the RR snapshot before assigning its public observation clock.
                connection.execute(text("SELECT 1"))
                checked_at = reader.utc_now()
                with Session(connection, autoflush=False) as session:
                    return reader.load_page(
                        session, instrument_id, limit=limit, cursor=cursor, now=checked_at
                    )
    except StockDistributionQueryReadRejected as error:
        code = error.code if error.code in _READ_CODES else "STOCK_DISTRIBUTION_QUERY_READ_INVALID"
        status = _READ_STATUS[code]
        raise _error(status, code) from None
    except storage.StockDistributionQueryStorageRejected as error:
        code = (
            error.code
            if error.code in _STORAGE_CODES
            else "STOCK_DISTRIBUTION_QUERY_STORAGE_UNAVAILABLE"
        )
        if code == "STOCK_DISTRIBUTION_QUERY_DISABLED":
            raise _error(403, code) from None
        if code in {
            "STOCK_DISTRIBUTION_QUERY_ANCHOR_INVALID",
            "STOCK_DISTRIBUTION_QUERY_ANCHOR_NOT_FOUND",
        }:
            raise _error(409, "STOCK_DISTRIBUTION_QUERY_CONTEXT_MISMATCH") from None
        raise _error(503, code) from None
    except HTTPException as error:
        error.headers = {**(error.headers or {}), "Cache-Control": "no-store"}
        raise
    except Exception:
        raise _error(503, "STOCK_DISTRIBUTION_QUERY_STORAGE_UNAVAILABLE") from None
