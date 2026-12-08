"""Closed GET for stored issuer cash evidence; never collects or queues work."""

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market import stock_cash_evidence_read as reader
from laicai.market import stock_cash_evidence_store as storage
from laicai.market.stock_cash_evidence_contract import INSTRUMENT_ID
from laicai.platform.health import database_health

router = APIRouter(prefix="/instruments", tags=["stock-cash-evidence"])


def _error(status, code):
    return HTTPException(
        status,
        detail={"code": code, "message": "分红依据暂不可读取。"},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/{instrument_id}/stock-cash-evidence", response_model=None)
def stock_cash_evidence(instrument_id: str, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if instrument_id != INSTRUMENT_ID:
        raise _error(404, "INSTRUMENT_NOT_FOUND")
    if request.query_params:
        raise _error(422, "INVALID_STOCK_CASH_EVIDENCE_QUERY")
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
                connection.execute(text("SELECT 1"))
                checked = reader.utc_now()
                with Session(connection, autoflush=False) as session:
                    return reader.load_evidence(session, instrument_id, now=checked)
    except storage.StockCashEvidenceStorageRejected as error:
        if error.code == "STOCK_CASH_EVIDENCE_DISABLED":
            raise _error(403, error.code) from None
        raise _error(503, "STOCK_CASH_EVIDENCE_STORAGE_UNAVAILABLE") from None
    except HTTPException as error:
        error.headers = {**(error.headers or {}), "Cache-Control": "no-store"}
        raise
    except Exception:
        raise _error(503, "STOCK_CASH_EVIDENCE_STORAGE_UNAVAILABLE") from None
