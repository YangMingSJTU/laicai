"""Bounded registration metadata and faithfully reproduced saved MA, never tasks."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from laicai.market import summaries
from laicai.market.analysis_marker_contract import (
    CAPACITY,
    CONTRACT,
    AnalysisMarkers,
    FixedMaMarker,
)
from laicai.market.catalog import configured_instruments
from laicai.market.models import DataSnapshot, Instrument, Observation, StrategyVersion
from laicai.market.summary_contract import TTL, utc
from laicai.platform.health import SCHEMA_REVISION
from laicai.research.moving_average import DailyClose, observe_trend
from laicai.research.pipeline import STRATEGY_ID
from laicai.research.strategies import overview_views
from laicai.research.strategies.models import (
    StrategyInstance,
    StrategyRelease,
    StrategyReleaseVisibility,
)

router = APIRouter(tags=["market-analysis-markers"])


class AnalysisMarkersRejected(ValueError):
    def __init__(self, *, capacity=False):
        self.code = (
            "MARKET_ANALYSIS_MARKERS_CAPACITY_EXCEEDED"
            if capacity
            else "MARKET_ANALYSIS_MARKERS_UNAVAILABLE"
        )
        self.status = 422 if capacity else 503
        super().__init__(self.code)


def _reject(*, capacity=False):
    raise AnalysisMarkersRejected(capacity=capacity)


def utc_now():
    return datetime.now(UTC)


@dataclass(frozen=True)
class RegistrationReadSet:
    scope: str
    visibility: dict
    instances: dict
    versions: dict
    instruments: dict


def _candidates(session, instrument_ids):
    ids = StrategyRelease.config["instrument_ids"]
    first = ids[0].astext
    rows = list(
        session.scalars(
            select(StrategyRelease)
            .where(
                or_(
                    first.in_(instrument_ids),
                    first.is_(None),
                    *(ids.contains([identifier]) for identifier in instrument_ids),
                )
            )
            .order_by(StrategyRelease.published_at.desc(), StrategyRelease.id)
            .limit(CAPACITY + 1)
        )
    )
    if len(rows) > CAPACITY:
        _reject(capacity=True)
    if len({row.id for row in rows}) != len(rows):
        _reject()
    return rows


def _indexed(session, query, allowed, *, key="id"):
    rows = list(session.scalars(query.limit(CAPACITY + 1)))
    result = {getattr(row, key): row for row in rows}
    if len(rows) > CAPACITY or len(result) != len(rows) or not set(result) <= allowed:
        _reject()
    return result


def _registrations(session, instruments, scope, checked_at):
    rows = _candidates(session, tuple(instruments))
    counts = dict.fromkeys(instruments, 0)
    if not rows:
        return counts
    release_ids = {row.id for row in rows}
    version_ids = {row.strategy_version_id for row in rows}
    reads = RegistrationReadSet(
        scope=scope,
        visibility=_indexed(
            session,
            select(StrategyReleaseVisibility).where(
                StrategyReleaseVisibility.release_id.in_(release_ids)
            ),
            release_ids,
            key="release_id",
        ),
        instances=_indexed(
            session,
            select(StrategyInstance).where(StrategyInstance.release_id.in_(release_ids)),
            release_ids,
            key="release_id",
        ),
        versions=_indexed(
            session, select(StrategyVersion).where(StrategyVersion.id.in_(version_ids)), version_ids
        ),
        instruments=instruments,
    )
    for row in rows:
        config, visibility, instrument = overview_views._validate_release(row, reads, checked_at)
        if config.instrument_ids != (instrument.id,) or instrument.id not in counts:
            _reject()
        if not visibility.archived:
            counts[instrument.id] += 1
    return counts


def _empty(state):
    return FixedMaMarker(state=state, observation=None, quality=None)


def _fixed_ma(session, identity, checked_at):
    if identity.asset_type == "stock":
        return _empty("not_applicable"), checked_at + TTL
    if any(identity.capabilities[key].status == "disabled" for key in ("research", "daily_bars")):
        return _empty("not_permitted"), checked_at + TTL
    latest = session.scalar(
        select(Observation)
        .where(
            Observation.instrument_id == identity.id,
            Observation.strategy_version_id == STRATEGY_ID,
        )
        .order_by(Observation.decision_date.desc(), Observation.sequence.desc())
        .limit(1)
    )
    if latest is None:
        if (
            session.scalar(
                select(DataSnapshot.id).where(DataSnapshot.instrument_id == identity.id).limit(1)
            )
            is not None
        ):
            _reject()
        return _empty("not_collected"), checked_at + TTL
    if any(identity.capabilities[key].status != "available" for key in ("research", "daily_bars")):
        _reject()
    snapshot, calendar, bars = summaries._etf_seal(session, identity, latest, checked_at)
    if (
        type(latest.run_id) is not str
        or not 1 <= len(latest.run_id) <= 64
        or type(latest.attempt) is not int
        or not 1 <= latest.attempt <= 2**63 - 1
        or type(latest.sequence) is not int
        or not 1 <= latest.sequence <= 2**63 - 1
        or (latest.kind in {"formal", "initialization"} and latest.status == "unavailable")
    ):
        _reject()
    expected = [
        item.trading_date
        for item in calendar.sessions
        if bars[0].trading_date <= item.trading_date <= snapshot.decision_date
    ]
    result = observe_trend(
        [
            DailyClose(bar.trading_date, bar.close, bar.completed_at, bar.received_at, True)
            for bar in bars
        ],
        expected_trading_dates=expected,
        decision_date=snapshot.decision_date,
        cutoff=snapshot.cutoff,
        calendar_verified=True,
        market_timezone=calendar.timezone,
        session_close_by_date={item.trading_date: item.close_at for item in calendar.sessions},
    )
    if latest.status != result.status or latest.reason_code != result.reason_code:
        _reject()
    for key in ("ma5", "ma20"):
        stored, computed = getattr(latest, key), getattr(result, key)
        if computed is None:
            if stored is not None:
                _reject()
        elif (
            type(stored) is not Decimal
            or not stored.is_finite()
            or stored <= 0
            or stored != computed
        ):
            _reject()
    delay = (
        timedelta(hours=2, minutes=30) if snapshot.data_mode == "real" else timedelta(minutes=30)
    )
    quality, expiry = summaries._quality(calendar, snapshot.decision_date, checked_at, delay=delay)
    return FixedMaMarker(
        state="recorded",
        observation={
            key: getattr(latest, key)
            for key in (
                "id",
                "kind",
                "status",
                "reason_code",
                "decision_date",
                "observed_at",
                "snapshot_id",
                "input_hash",
                "strategy_version_id",
            )
        },
        quality=quality,
    ), expiry


def _load(session, *, checked_at):
    configured = configured_instruments()
    if (
        len(configured) != 2
        or [item.asset_type for item in configured] != ["etf", "stock"]
        or len({item.id for item in configured}) != 2
    ):
        _reject()
    test = [item.id.startswith("TEST:") for item in configured]
    if test not in ([False, False], [True, True]):
        _reject()
    scope = "fixture" if all(test) else "real"
    database = session.get_bind().engine.url.database
    if (
        type(database) is not str
        or session.scalar(text("SELECT current_database()")) != database
        or list(session.scalars(text("SELECT version_num FROM alembic_version")))
        != [SCHEMA_REVISION]
    ):
        _reject()
    if scope == "fixture" and "test" not in database.lower().split("_"):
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
        summaries._identity(next((row for row in rows if row.id == item.id), None), item)
        for item in configured
    ]
    instruments = {row.id: row for row in identities}
    if any(
        (scope == "fixture") != (row.venue == "TEST")
        or row.id != f"{row.venue}:{row.symbol}"
        or (scope == "fixture" and row.verification_status != "fixture")
        for row in identities
    ):
        _reject()
    counts = _registrations(session, instruments, scope, now)
    items, expiry = [], now + TTL
    for identity in identities:
        marker, boundary = _fixed_ma(session, identity, now)
        expiry = min(expiry, boundary)
        items.append(
            {
                "instrument": summaries._instrument(identity),
                "registered_release_count": counts[identity.id],
                "fixed_ma": marker,
            }
        )
    return AnalysisMarkers(
        contract=CONTRACT,
        scope=scope,
        checked_at=now,
        expires_at=expiry,
        capacity=CAPACITY,
        items=tuple(items),
    ).model_dump(mode="json")


def load_markers(session, *, checked_at=None):
    """Caller-owned RR/READ ONLY; no repair, locks, flushes, queues or live state."""
    try:
        with session.no_autoflush:
            return _load(session, checked_at=checked_at)
    except AnalysisMarkersRejected:
        raise
    except Exception:
        _reject()


def _error(status, code):
    return HTTPException(
        status,
        detail={"code": code, "message": "分析标记暂不可读取；登记数不代表在线运行或交易许可。"},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/market-analysis-markers", response_model=None)
def analysis_markers(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if request.query_params:
        raise _error(422, "INVALID_MARKET_ANALYSIS_MARKERS_QUERY")
    try:
        engine = request.app.state.engine
        if engine is None:
            _reject()
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                with Session(connection, autoflush=False) as session:
                    return load_markers(session)
    except AnalysisMarkersRejected as error:
        raise _error(error.status, error.code) from None
    except Exception:
        raise _error(503, "MARKET_ANALYSIS_MARKERS_UNAVAILABLE") from None
