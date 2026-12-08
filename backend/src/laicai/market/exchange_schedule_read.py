"""Stored-reference GET projection; never downloads sources or grants permission."""

from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market.catalog import CANDIDATE_ID, STOCK_CANDIDATE_ID
from laicai.market.exchange_schedule_store import get_schedule_reference
from laicai.market.schemas import InstrumentSummary
from laicai.platform.health import database_health


class ReferenceUnavailable(Exception):
    def __init__(self, code="EXCHANGE_SESSION_REFERENCE_UNAVAILABLE", status=503):
        self.code = code
        self.status = status
        super().__init__(code)


def utc_now():
    return datetime.now(UTC)


def get_reference(instrument: InstrumentSummary, engine) -> dict:
    if (
        instrument.id not in {CANDIDATE_ID, STOCK_CANDIDATE_ID}
        or instrument.venue != "XSHG"
        or instrument.currency != "CNY"
        or instrument.timezone != "Asia/Shanghai"
        or instrument.verification_status == "fixture"
        or (instrument.id, instrument.symbol, instrument.asset_type)
        not in {
            (CANDIDATE_ID, "510300", "etf"),
            (STOCK_CANDIDATE_ID, "600519", "stock"),
        }
    ):
        raise ReferenceUnavailable("EXCHANGE_SESSION_REFERENCE_UNSUPPORTED", 403)
    try:
        if engine is None or database_health(engine).status != "ready":
            raise ReferenceUnavailable()
        with Session(engine) as session, session.begin():
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            checked_at = utc_now()
            reference = get_schedule_reference(session, checked_at)
            return {
                "contract": "exchange-session-reference/v1",
                "instrument_id": instrument.id,
                "venue": "XSHG",
                "timezone": "Asia/Shanghai",
                "checked_at": checked_at.isoformat(),
                "reference": reference,
            }
    except ReferenceUnavailable:
        raise
    except Exception:
        raise ReferenceUnavailable() from None
