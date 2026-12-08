"""Two configured saved daily quotes in one read-only snapshot, never source IO."""

from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.market import coverage, stock_dailies
from laicai.market.catalog import configured_instruments, public_instrument_summary
from laicai.market.etf_seals import seal_etf
from laicai.market.models import (
    DataSnapshot,
    Instrument,
    Observation,
)
from laicai.market.schemas import InstrumentSummary
from laicai.market.stock_daily_contract import _calendar as stock_calendar
from laicai.market.summary_contract import (
    CONTRACT,
    TTL,
    MarketSummaries,
    Quote,
    SummaryItem,
    compare,
    number,
    utc,
)
from laicai.platform.health import SCHEMA_REVISION
from laicai.research.pipeline import STRATEGY_ID

router = APIRouter(tags=["market-summaries"])
MAX_BARS = 5000


class SummaryRejected(ValueError):
    def __init__(self):
        self.code = "MARKET_SUMMARIES_UNAVAILABLE"
        super().__init__(self.code)


def _reject():
    raise SummaryRejected()


def utc_now():
    return coverage.utc_now()


def _price(value):
    if type(value) is not Decimal or not value.is_finite() or value <= 0:
        _reject()
    raw = format(value, "f")
    result = raw.rstrip("0").rstrip(".") if "." in raw else raw
    return number(result)


def _identity(row, configured):
    if row is None:
        _reject()
    value = InstrumentSummary.model_validate(row, from_attributes=True)
    if (
        any(
            getattr(value, key) != getattr(configured, key)
            for key in (
                "id",
                "symbol",
                "venue",
                "asset_type",
                "currency",
                "timezone",
            )
        )
        or not value.name.strip()
        or set(value.capabilities)
        != {
            "daily_bars",
            "profile",
            "distributions",
            "research",
            "simulation",
        }
    ):
        _reject()
    return public_instrument_summary(value)


def _instrument(identity):
    return {
        key: getattr(identity, key)
        for key in (
            "id",
            "symbol",
            "venue",
            "name",
            "asset_type",
            "currency",
            "timezone",
        )
    }


def _empty(identity, *, permitted=True):
    reason = "NOT_COLLECTED" if permitted else "NOT_PERMITTED"
    return SummaryItem(
        instrument=_instrument(identity),
        availability="not_collected" if permitted else "not_permitted",
        reason_code="MARKET_SUMMARY_" + reason,
        quote=None,
        quality={"status": "unavailable", "reason_code": reason},
    )


def _quality(calendar, last_day, checked_at, *, delay):
    return coverage.quality(calendar, last_day, checked_at, delay=delay)


def _etf_seal(session, identity, latest, checked_at):
    return seal_etf(session, identity, latest, checked_at)


def _etf(session, identity, checked_at):
    if identity.capabilities["daily_bars"].status == "disabled":
        return _empty(identity, permitted=False), checked_at + TTL
    latest = session.scalar(
        select(Observation)
        .where(
            Observation.instrument_id == identity.id, Observation.strategy_version_id == STRATEGY_ID
        )
        .order_by(Observation.decision_date.desc(), Observation.sequence.desc())
        .limit(1)
    )
    if latest is None:
        # A detached snapshot is not a normal never-collected catalog entry.
        if (
            session.scalar(
                select(DataSnapshot.id).where(DataSnapshot.instrument_id == identity.id).limit(1)
            )
            is not None
        ):
            _reject()
        return _empty(identity), checked_at + TTL
    if identity.capabilities["daily_bars"].status != "available":
        _reject()
    snapshot, calendar, bars = _etf_seal(session, identity, latest, checked_at)
    last, previous = bars[-1], bars[-2] if len(bars) > 1 else None
    # The reviewed real normalization publishes at 17:30; TEST calendars retain
    # their own closes and the existing display grace. This is not market status.
    delay = (
        timedelta(hours=2, minutes=30) if snapshot.data_mode == "real" else timedelta(minutes=30)
    )
    quality, expiry = _quality(calendar, last.trading_date, checked_at, delay=delay)
    quote = Quote(
        price=_price(last.close),
        price_basis="unadjusted",
        unit="fund_unit",
        trading_date=last.trading_date,
        completed_at=utc(last.completed_at),
        received_at=utc(last.received_at),
        source_published_at=utc(last.source_published_at)
        if last.source_published_at is not None
        else None,
        recorded_at=None,
        trade_status=None,
        comparison=compare(
            _price(last.close),
            _price(previous.close),
            basis="prior_completed_close",
            reference_date=previous.trading_date,
        )
        if previous
        else None,
        anchors={
            "kind": "etf_snapshot",
            "snapshot_id": snapshot.id,
            "observation_id": latest.id,
            "bar_id": last.id,
            "previous_bar_id": previous.id if previous else None,
        },
    )
    return SummaryItem(
        instrument=_instrument(identity),
        availability="ready",
        reason_code=None,
        quote=quote,
        quality=quality,
    ), expiry


def _stock(session, identity, checked_at):
    capability = identity.capabilities["daily_bars"]
    initial = (
        capability.status == "disabled"
        and capability.reason_code == "STOCK_DAILY_BARS_NOT_APPROVED"
    )
    if capability.status != "available" and not initial:
        return _empty(identity, permitted=False), checked_at + TTL
    try:
        saved = stock_dailies.load_daily(session, identity.id, now=checked_at)
    except stock_dailies.StockDailyStorageRejected as error:
        # The initial disabled marker is also a valid capability withdrawal.
        # Stored receipts must not turn it into "never collected" or hide the
        # independently valid ETF quote. Every other storage failure still fails
        # the complete response; there is no fallback to older stock evidence.
        if error.code == "STOCK_DAILY_DISABLED":
            return _empty(identity, permitted=False), checked_at + TTL
        raise
    if saved["availability"] == "not_collected":
        return _empty(identity), checked_at + TTL
    snapshot, receipt = saved["snapshot"], saved["receipt"]
    row = snapshot["fact"]["rows"][-1]
    # load_daily validated this original raw receipt and its matching fact. Reuse
    # that same identity-mapped row, not a new head or a provider/calendar guess.
    stored = session.get(stock_dailies.Receipt, receipt["id"])
    batch = stock_dailies._receipt(stored, now=checked_at)
    calendar = stock_calendar(batch)
    last_day = date.fromisoformat(row["date"])
    quality, expiry = _quality(calendar, last_day, checked_at, delay=timedelta(hours=2, minutes=30))
    quote = Quote(
        price=row["close"],
        price_basis="unadjusted",
        unit="share",
        trading_date=last_day,
        completed_at=None,
        received_at=receipt["completed_at"],
        source_published_at=None,
        recorded_at=receipt["recorded_at"],
        trade_status=row["trade_status"],
        comparison=compare(
            row["close"], row["preclose"], basis="source_preclose", reference_date=None
        ),
        anchors={
            "kind": "stock_daily_receipt",
            "snapshot_id": snapshot["id"],
            "receipt_id": receipt["id"],
            "receipt_ordinal": receipt["ordinal"],
            "row_hash": row["raw_hash"],
        },
    )
    return SummaryItem(
        instrument=_instrument(identity),
        availability="ready",
        reason_code=None,
        quote=quote,
        quality=quality,
    ), expiry


def load_summaries(session, *, checked_at=None):
    """Bounded saved-fact projection. The caller owns one RR/READ ONLY transaction."""
    with session.no_autoflush:
        configured = configured_instruments()
        if (
            len(configured) != 2
            or [item.asset_type for item in configured] != ["etf", "stock"]
            or len({item.id for item in configured}) != 2
        ):
            _reject()
        database = session.get_bind().engine.url.database
        if (
            type(database) is not str
            or session.scalar(text("SELECT current_database()")) != database
            or list(session.scalars(text("SELECT version_num FROM alembic_version")))
            != [SCHEMA_REVISION]
        ):
            _reject()
        now = utc(checked_at if checked_at is not None else utc_now())
        rows = list(
            session.scalars(
                select(Instrument).where(Instrument.id.in_([item.id for item in configured]))
            )
        )
        if len(rows) != 2 or len({row.id for row in rows}) != 2:
            _reject()
        identities = [
            _identity(next((row for row in rows if row.id == item.id), None), item)
            for item in configured
        ]
        etf, etf_expiry = _etf(session, identities[0], now)
        stock, stock_expiry = _stock(session, identities[1], now)
        return MarketSummaries(
            contract=CONTRACT,
            checked_at=now,
            expires_at=min(now + TTL, etf_expiry, stock_expiry),
            items=(etf, stock),
        ).model_dump(mode="json")


def _error(status, code):
    return HTTPException(
        status,
        detail={"code": code, "message": "行情列表摘要暂不可读取；目录和自选操作不受影响。"},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/market-summaries", response_model=None)
def market_summaries(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if request.query_params:
        raise _error(422, "INVALID_MARKET_SUMMARIES_QUERY")
    try:
        engine = request.app.state.engine
        if engine is None:
            _reject()
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                with Session(connection, autoflush=False) as session:
                    return load_summaries(session)
    except Exception:
        raise _error(503, "MARKET_SUMMARIES_UNAVAILABLE") from None
