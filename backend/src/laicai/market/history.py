"""Read immutable views; financial values remain decimal strings on the wire."""

import base64
import binascii
import calendar
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from laicai.market import coverage
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
)
from laicai.market.schemas import InstrumentSummary
from laicai.research.pipeline import STRATEGY_ID, utc_string


class HistoryRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def decimal_string(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def observation_dict(item: Observation) -> dict:
    return {
        "id": item.id,
        "strategy_version_id": item.strategy_version_id,
        "kind": item.kind,
        "status": item.status,
        "reason_code": item.reason_code,
        "decision_date": item.decision_date.isoformat(),
        "observed_at": utc_string(item.observed_at),
        "ma5": decimal_string(item.ma5),
        "ma20": decimal_string(item.ma20),
        "snapshot_id": item.snapshot_id,
        "input_hash": item.input_hash,
        "run_id": item.run_id,
        "attempt": item.attempt,
        "revises_id": item.revises_id,
    }


@dataclass(frozen=True)
class MarketView:
    id: str
    snapshot: DataSnapshot
    strategy: Observation | None
    watermark: int

    def context(self) -> dict:
        return {
            "id": self.id,
            "instrument_id": self.snapshot.instrument_id,
            "quote_cutoff": utc_string(self.snapshot.cutoff),
            "strategy_result_id": self.strategy.id if self.strategy else None,
            "snapshot_id": self.snapshot.id,
        }


def load_view(
    session: Session, instrument_id: str, context: str | None = None
) -> MarketView | None:
    watermark = session.scalar(
        select(func.max(Observation.sequence)).where(
            Observation.instrument_id == instrument_id,
            Observation.strategy_version_id == STRATEGY_ID,
        )
    )
    if context is not None:
        fields = context.split(":")
        if (
            len(fields) != 4
            or fields[0] != "v1"
            or len(fields[1]) != 64
            or not fields[3].isascii()
            or not fields[3].isdigit()
            or len(fields[3]) > 19
        ):
            raise HistoryRejected("VIEW_CONTEXT_MISMATCH")
        requested_watermark = int(fields[3])
        if watermark is None or not 0 < requested_watermark <= watermark:
            raise HistoryRejected("VIEW_CONTEXT_MISMATCH")
        snapshot = session.get(DataSnapshot, fields[1])
        strategy = None if fields[2] == "none" else session.get(Observation, fields[2])
        if (
            snapshot is None
            or snapshot.instrument_id != instrument_id
            or (fields[2] != "none" and strategy is None)
            or (
                strategy is not None
                and (
                    strategy.instrument_id != instrument_id
                    or strategy.sequence > requested_watermark
                    or strategy.decision_date > snapshot.decision_date
                    or strategy.kind not in ("formal", "initialization")
                    or strategy.status not in ("bullish", "neutral")
                    or strategy.strategy_version_id != STRATEGY_ID
                )
            )
        ):
            raise HistoryRejected("VIEW_CONTEXT_MISMATCH")
        referenced = session.scalar(
            select(Observation.id)
            .where(
                Observation.snapshot_id == snapshot.id,
                Observation.strategy_version_id == STRATEGY_ID,
                Observation.sequence <= requested_watermark,
            )
            .limit(1)
        )
        if referenced is None:
            raise HistoryRejected("VIEW_CONTEXT_MISMATCH")
        return MarketView(context, snapshot, strategy, requested_watermark)
    if watermark is None:
        if (
            session.scalar(
                select(DataSnapshot.id).where(DataSnapshot.instrument_id == instrument_id).limit(1)
            )
            is not None
        ):
            raise coverage.CoverageRejected()
        return None
    if type(watermark) is not int or watermark < 1:
        raise coverage.CoverageRejected()
    latest = session.scalar(
        select(Observation)
        .where(
            Observation.instrument_id == instrument_id,
            Observation.strategy_version_id == STRATEGY_ID,
            Observation.sequence <= watermark,
        )
        .order_by(Observation.decision_date.desc(), Observation.sequence.desc())
        .limit(1)
    )
    if latest is None:
        raise coverage.CoverageRejected()
    snapshot = session.get(DataSnapshot, latest.snapshot_id)
    if snapshot is None:
        raise coverage.CoverageRejected()
    strategy = session.scalar(
        select(Observation)
        .where(
            Observation.instrument_id == instrument_id,
            Observation.strategy_version_id == STRATEGY_ID,
            Observation.sequence <= watermark,
            Observation.kind.in_(("formal", "initialization")),
            Observation.decision_date <= snapshot.decision_date,
            Observation.status != "unavailable",
        )
        .order_by(Observation.decision_date.desc(), Observation.sequence.desc())
        .limit(1)
    )
    # Backfill/revision output is visible in history, never silently promoted to a formal judgment.
    context = f"v1:{snapshot.id}:{strategy.id if strategy else 'none'}:{watermark}"
    return MarketView(context, snapshot, strategy, watermark)


def snapshot_bars(session: Session, snapshot_id: str) -> list[BarRevision]:
    return list(
        session.scalars(
            select(BarRevision)
            .join(SnapshotBar, SnapshotBar.bar_id == BarRevision.id)
            .where(SnapshotBar.snapshot_id == snapshot_id)
            .order_by(SnapshotBar.position)
        )
    )


def snapshot_evidence(session: Session, snapshot_id: str) -> tuple[int, list[BarRevision]]:
    count = session.scalar(
        select(func.count()).select_from(SnapshotBar).where(SnapshotBar.snapshot_id == snapshot_id)
    )
    recent = list(
        session.scalars(
            select(BarRevision)
            .join(SnapshotBar, SnapshotBar.bar_id == BarRevision.id)
            .where(SnapshotBar.snapshot_id == snapshot_id)
            .order_by(SnapshotBar.position.desc())
            .limit(20)
        )
    )
    return count, recent[::-1]


def bar_dict(bar: BarRevision) -> dict:
    return {
        "id": bar.id,
        "trading_date": bar.trading_date.isoformat(),
        **{
            key: decimal_string(getattr(bar, key))
            for key in ("open", "high", "low", "close", "volume", "turnover")
        },
        "completed_at": utc_string(bar.completed_at),
        "received_at": utc_string(bar.received_at),
        "source_published_at": (
            utc_string(bar.source_published_at) if bar.source_published_at else None
        ),
        "raw_hash": bar.raw_hash,
        "source_id": bar.source_id,
        "price_basis": bar.price_basis,
        "currency": bar.currency,
        "volume_unit": bar.volume_unit,
        "normalization_version": bar.normalization_version,
        "revises_id": bar.revises_id,
    }


def overview_data(session: Session, instrument: dict, view: MarketView) -> dict:
    identity = InstrumentSummary.model_validate(
        instrument or session.get(Instrument, view.snapshot.instrument_id), from_attributes=True
    )
    covered, bars, _calendar = coverage.etf_coverage(
        session, identity, view, now=coverage.utc_now()
    )
    latest = bars[-1]
    previous = bars[-2].close if len(bars) > 1 else None
    change = latest.close - previous if previous is not None else None
    strategy = observation_dict(view.strategy) if view.strategy else None
    calendar = session.get(CalendarSnapshot, view.snapshot.calendar_id)
    expired_calendar = covered["status"] == "calendar_unknown"
    stale = covered["status"] != "complete"
    return {
        "instrument": instrument,
        "data_mode": view.snapshot.data_mode,
        "quote": {
            **bar_dict(latest),
            "previous_close": decimal_string(previous),
            "change": decimal_string(change),
            "change_ratio": decimal_string(change / previous) if previous else None,
            "as_of": utc_string(latest.completed_at),
        },
        "metrics": [
            {
                "key": "turnover",
                "label": "成交额",
                "value": decimal_string(latest.turnover),
                "unit": latest.currency,
                "as_of": latest.trading_date.isoformat(),
                "status": "valid",
            }
        ],
        "strategy": strategy,
        "strategy_lagging": view.strategy is None
        or view.strategy.decision_date != latest.trading_date
        or view.strategy.snapshot_id != view.snapshot.id,
        "strategy_inputs_changed": view.strategy is not None
        and view.strategy.snapshot_id != view.snapshot.id,
        "quality": {
            "status": "stale" if stale else "valid",
            "reason_code": "CALENDAR_COVERAGE_EXPIRED"
            if stale and expired_calendar
            else ("LATER_COMPLETED_SESSION" if stale else None),
            "reason": (
                "日历范围外覆盖未知，不能判断后续交易日。"
                if expired_calendar
                else "所选历史快照未覆盖较晚已完成交易日；不代表其它快照尚未采集。"
            )
            if stale
            else "已完成日线；不复权价格可能受除权除息影响，不代表总收益。",
        },
        "view_context": view.context(),
        "provenance": {
            "source_id": latest.source_id,
            "source_evidence": latest.source_evidence,
            "calendar_id": calendar.id,
            "calendar_covered_start": calendar.covered_start.isoformat(),
            "calendar_covered_end": calendar.covered_end.isoformat(),
            "calendar_as_of": utc_string(calendar.as_of),
            "calendar_evidence": calendar.evidence,
            "input_hash": view.snapshot.input_hash,
            "snapshot_id": view.snapshot.id,
            "cutoff": utc_string(view.snapshot.cutoff),
        },
    }


def subtract_months(day: date, months: int) -> date:
    value = day.year * 12 + day.month - 1 - months
    year, month = divmod(value, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def bars_data(session: Session, view: MarketView, interval: str, *, identity=None) -> dict:
    if identity is None:
        identity = InstrumentSummary.model_validate(
            session.get(Instrument, view.snapshot.instrument_id), from_attributes=True
        )
    covered, bars, calendar = coverage.etf_coverage(session, identity, view, now=coverage.utc_now())
    return {
        **_project_bars(view, bars, interval),
        "coverage": covered,
        "session_projection": coverage.session_projection(calendar, covered),
    }


def _project_bars(view: MarketView, bars: list, interval: str) -> dict:
    """Pure range and prewarmed MA projection, without any read/coverage claim."""
    start = (
        None
        if interval == "all"
        else subtract_months(
            view.snapshot.decision_date, {"1m": 1, "3m": 3, "6m": 6, "1y": 12}[interval]
        )
    )
    points, closes = [], []
    for bar in bars:
        closes.append(bar.close)
        if start is not None and bar.trading_date < start:
            continue
        with localcontext() as decimal_context:
            decimal_context.prec = 50
            points.append(
                {
                    **bar_dict(bar),
                    "ma5": decimal_string(sum(closes[-5:], Decimal(0)) / 5)
                    if len(closes) >= 5
                    else None,
                    "ma20": decimal_string(sum(closes[-20:], Decimal(0)) / 20)
                    if len(closes) >= 20
                    else None,
                }
            )
    return {
        "instrument_id": view.snapshot.instrument_id,
        "data_mode": view.snapshot.data_mode,
        "quality": view.snapshot.quality,
        "items": points,
        "summary": {"price_basis": "unadjusted", "ma5_period": 5, "ma20_period": 20},
        "as_of": view.snapshot.decision_date.isoformat(),
        "next_cursor": None,
        "view_context": view.context(),
    }


def encode_cursor(context: str, before: int) -> str:
    return base64.urlsafe_b64encode(json.dumps([context, before]).encode()).decode()


def decode_cursor(cursor: str) -> tuple[str, int]:
    try:
        if len(cursor) > 1024:
            raise ValueError
        fields = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
        if (
            not isinstance(fields, list)
            or len(fields) != 2
            or not isinstance(fields[0], str)
            or type(fields[1]) is not int
            or fields[1] < 1
        ):
            raise ValueError
        return fields[0], fields[1]
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError):
        raise HistoryRejected("INVALID_CURSOR") from None


def observation_page(
    session: Session,
    view: MarketView,
    *,
    limit: int,
    before: int | None = None,
) -> dict:
    query = select(Observation).where(
        Observation.instrument_id == view.snapshot.instrument_id,
        Observation.strategy_version_id == STRATEGY_ID,
        Observation.sequence <= view.watermark,
    )
    if before is not None:
        if before > view.watermark:
            raise HistoryRejected("INVALID_CURSOR")
        query = query.where(Observation.sequence < before)
    rows = list(session.scalars(query.order_by(Observation.sequence.desc()).limit(limit + 1)))
    items = []
    for item in rows[:limit]:
        snapshot = session.get(DataSnapshot, item.snapshot_id)
        sample_count, bars = snapshot_evidence(session, snapshot.id)
        items.append(
            {
                **observation_dict(item),
                "inputs": {
                    "calendar_id": snapshot.calendar_id,
                    "cutoff": utc_string(snapshot.cutoff),
                    "sample_count": sample_count,
                    "bars": [bar_dict(bar) for bar in bars],
                },
            }
        )
    return {
        "instrument_id": view.snapshot.instrument_id,
        "data_mode": view.snapshot.data_mode,
        "quality": {"status": "valid", "reason_code": None, "reason": "不可覆盖的观察记录。"},
        "items": items,
        "summary": {"strategy_version_id": STRATEGY_ID, "query_cutoff": view.watermark},
        "as_of": utc_string(view.snapshot.cutoff),
        "next_cursor": encode_cursor(view.id, rows[limit - 1].sequence)
        if len(rows) > limit
        else None,
        "view_context": view.context(),
    }
