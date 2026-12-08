"""Bounded saved ETF publication seals, without financial or prediction admission."""

from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import select

from laicai.market.baostock_review import NORMALIZATION_VERSION, SOURCE_EVIDENCE_HASH, SOURCE_ID
from laicai.market.models import BarRevision, CalendarSnapshot, DataSnapshot, SnapshotBar
from laicai.market.summary_contract import utc
from laicai.research.pipeline import STRATEGY_CODE_HASH, STRATEGY_ID, digest, utc_string
from laicai.research.predictions.input_contract import validate_bar_seal, validate_calendar_seal

MAX_BARS = 5000


class EtfSealRejected(ValueError):
    def __init__(self):
        super().__init__("MARKET_COVERAGE_UNAVAILABLE")


def _reject():
    raise EtfSealRejected()


def seal_etf(session, identity, latest, checked_at):
    try:
        return _seal_etf(session, identity, latest, checked_at)
    except (ValueError, TypeError, AttributeError, KeyError, IndexError, OverflowError):
        raise EtfSealRejected() from None


def _seal_etf(session, identity, latest, checked_at):
    """Verify this publisher's complete snapshot, including MA-unavailable prices."""
    snapshot = session.get(DataSnapshot, latest.snapshot_id)
    if snapshot is None:
        _reject()
    stored = session.get(CalendarSnapshot, snapshot.calendar_id)
    if stored is None:
        _reject()
    calendar = validate_calendar_seal(
        stored, identity=identity, mode=snapshot.data_mode, evidence_cutoff=utc(snapshot.cutoff)
    )
    if (
        snapshot.instrument_id != identity.id
        or latest.instrument_id != identity.id
        or latest.strategy_version_id != STRATEGY_ID
        or latest.snapshot_id != snapshot.id
        or latest.decision_date != snapshot.decision_date
        or latest.input_hash != snapshot.input_hash
        or latest.status not in ("bullish", "neutral", "unavailable")
        or latest.kind not in ("formal", "initialization", "backfill", "revision")
        or type(latest.sequence) is not int
        or latest.sequence < 1
        or not utc(snapshot.cutoff) <= utc(latest.observed_at) <= checked_at
        or type(snapshot.quality) is not dict
        or set(snapshot.quality) != {"status", "sample_count", "price_basis"}
        or snapshot.quality.get("status") != "valid"
        or snapshot.quality.get("price_basis") != "unadjusted"
    ):
        _reject()
    members = list(
        session.execute(
            select(SnapshotBar.position, BarRevision)
            .outerjoin(BarRevision, BarRevision.id == SnapshotBar.bar_id)
            .where(SnapshotBar.snapshot_id == snapshot.id)
            .order_by(SnapshotBar.position)
            .limit(MAX_BARS + 1)
        )
    )
    bars = [item[1] for item in members]
    if (
        not 1 <= len(bars) <= MAX_BARS
        or any(bar is None for bar in bars)
        or type(snapshot.quality.get("sample_count")) is not int
        or snapshot.quality["sample_count"] != len(bars)
        or any(type(item[0]) is not int for item in members)
        or [item[0] for item in members] != list(range(len(bars)))
        or len({bar.id for bar in bars}) != len(bars)
    ):
        _reject()
    dates = [bar.trading_date for bar in bars]
    days = [item.trading_date for item in calendar.sessions]
    if (
        dates != sorted(set(dates))
        or dates[-1] != snapshot.decision_date
        or dates != [day for day in days if dates[0] <= day <= snapshot.decision_date]
    ):
        _reject()
    # The full calendar seal and exact member dates have already been checked.
    # The bar verifier only needs this bar's original session and the unchanged
    # calendar bounds. Do not reparse every other session once per bar (B*C).
    # These local projections never replace the sealed calendar returned below.
    sessions = {item.trading_date: item for item in calendar.sessions}
    for bar in bars:
        bar_calendar = calendar.model_copy(update={"sessions": (sessions[bar.trading_date],)})
        validate_bar_seal(
            bar,
            identity=identity,
            calendar=bar_calendar,
            mode=snapshot.data_mode,
            receipt_cutoff=utc(snapshot.cutoff),
        )
        if snapshot.data_mode == "real" and (
            (bar.source_id, bar.normalization_version, bar.source_evidence["evidence_hash"])
            != (SOURCE_ID, NORMALIZATION_VERSION, SOURCE_EVIDENCE_HASH)
            or utc(bar.completed_at)
            != datetime.combine(
                bar.trading_date, time(17, 30), ZoneInfo(calendar.timezone)
            ).astimezone(UTC)
        ):
            _reject()
    original = digest(
        {
            "bars": [bar.id for bar in bars],
            "calendar": snapshot.calendar_id,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": snapshot.decision_date.isoformat(),
        }
    )
    if (
        snapshot.input_hash != original
        or snapshot.id != digest({"input_hash": original, "cutoff": utc_string(snapshot.cutoff)})
        or latest.id
        != digest({"input_hash": original, "instrument": identity.id, "kind": latest.kind})
    ):
        _reject()
    return snapshot, calendar, bars
