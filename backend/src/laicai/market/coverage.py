"""Same-anchor coverage of saved facts, never a source or market-open inference."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from laicai.market.etf_seals import seal_etf
from laicai.market.models import Observation
from laicai.market.summary_contract import utc
from laicai.research.pipeline import STRATEGY_ID

TTL = timedelta(seconds=60)
REAL_DELAY = timedelta(hours=2, minutes=30)
FIXTURE_DELAY = timedelta(minutes=30)


class CoverageRejected(ValueError):
    def __init__(self):
        self.code = "MARKET_COVERAGE_UNAVAILABLE"
        super().__init__(self.code)


def utc_now():
    return datetime.now(UTC)


def _stamp(value):
    return utc(value).isoformat().replace("+00:00", "Z")


def completion_state(calendar, last_day, checked_at, *, delay):
    """Pure trusted-calendar boundaries; expired coverage is unknown, not zero."""
    checked_at = utc(checked_at)
    if delay not in (REAL_DELAY, FIXTURE_DELAY):
        raise CoverageRejected()
    zone = ZoneInfo(calendar.timezone)
    sessions = [(row.trading_date, utc(row.close_at) + delay) for row in calendar.sessions]
    if not sessions or last_day not in {day for day, _at in sessions}:
        raise CoverageRejected()
    last_completed = next(at for day, at in sessions if day == last_day)
    if last_completed > checked_at:
        raise CoverageRejected()
    known = [day for day, at in sessions if at <= checked_at]
    local_day = checked_at.astimezone(zone).date()
    unknown = not calendar.covered_start <= local_day <= calendar.covered_end
    later = None if unknown else sum(day > last_day for day in known)
    status = (
        "calendar_unknown" if unknown else ("later_completed_sessions" if later else "complete")
    )
    end = datetime.combine(calendar.covered_end + timedelta(days=1), time(), zone).astimezone(UTC)
    future = [at for _day, at in sessions if at > checked_at]
    boundaries = [checked_at + TTL, *future]
    if end > checked_at:
        boundaries.append(end)
    expiry = min(boundaries)
    return {
        "status": status,
        "checked_at": _stamp(checked_at),
        "expires_at": _stamp(expiry),
        "completion": {
            "rule": "baostock_1730" if delay == REAL_DELAY else "fixture_close_plus_30m",
            # This is the rule boundary, not a rewritten bar or receipt clock.
            "last_bar_completed_at": _stamp(last_completed),
            "next_session_completed_at": _stamp(min(future)) if future else None,
        },
        "later_completed_count": later,
        "latest_completed_date": None if unknown or not known else known[-1].isoformat(),
    }


def quality(calendar, last_day, checked_at, *, delay):
    state = completion_state(calendar, last_day, checked_at, delay=delay)
    status = state["status"]
    return {
        "status": "latest_completed" if status == "complete" else "older_snapshot",
        "reason_code": {
            "complete": "LATEST_COMPLETED_SESSION",
            "later_completed_sessions": "LATER_COMPLETED_SESSION",
            "calendar_unknown": "CALENDAR_COVERAGE_ENDED",
        }[status],
    }, utc(state["expires_at"])


def build_coverage(calendar, dates, checked_at, *, anchor, sealed_hash, delay):
    """Caller must have revalidated the matching original calendar and facts."""
    dates = list(dates)
    if not dates or dates != sorted(set(dates)):
        raise CoverageRejected()
    expected = [
        row.trading_date for row in calendar.sessions if dates[0] <= row.trading_date <= dates[-1]
    ]
    if dates != expected:
        raise CoverageRejected()
    return {
        "contract": "market-coverage/v1",
        **completion_state(calendar, dates[-1], checked_at, delay=delay),
        "anchor": anchor,
        "calendar": {
            "calendar_id": calendar.calendar_id,
            "evidence_hash": calendar.evidence_hash,
            "sealed_hash": sealed_hash,
            "timezone": calendar.timezone,
            "covered_start": calendar.covered_start.isoformat(),
            "covered_end": calendar.covered_end.isoformat(),
            "as_of": _stamp(calendar.as_of),
        },
        "range": {
            "first_date": dates[0].isoformat(),
            "last_date": dates[-1].isoformat(),
            "observed_count": len(dates),
            "expected_count": len(expected),
        },
    }


def session_projection(calendar, covered):
    """Project only later completed sessions from this response's original seal.

    Callers already admitted the full calendar and complete snapshot. This is
    not a source-collection diagnosis or permission to admit an internal gap.
    """
    if not 1 <= len(calendar.sessions) <= 10000:
        raise CoverageRejected()
    if covered["status"] == "calendar_unknown":
        return None
    delay = {
        "baostock_1730": REAL_DELAY,
        "fixture_close_plus_30m": FIXTURE_DELAY,
    }.get(covered["completion"]["rule"])
    if delay is None:
        raise CoverageRejected()
    checked_at = utc(covered["checked_at"])
    last_day = date.fromisoformat(covered["range"]["last_date"])
    missing = [
        row.trading_date.isoformat()
        for row in calendar.sessions
        if row.trading_date > last_day and utc(row.close_at) + delay <= checked_at
    ]
    if (
        missing != sorted(set(missing))
        or len(missing) != covered["later_completed_count"]
        or covered["status"] != ("later_completed_sessions" if missing else "complete")
        or (missing[-1] if missing else last_day.isoformat()) != covered["latest_completed_date"]
    ):
        raise CoverageRejected()
    return {"contract": "market-session-projection/v1", "missing_completed_dates": missing}


def etf_coverage(session, identity, view, *, now):
    try:
        return _etf_coverage(session, identity, view, now=now)
    except (ValueError, TypeError, AttributeError, KeyError, IndexError, OverflowError):
        raise CoverageRejected() from None


def _etf_coverage(session, identity, view, *, now):
    """Recheck the quote snapshot's own publisher, not its possibly older strategy."""
    if type(view.watermark) is not int or view.watermark < 1:
        raise CoverageRejected()
    publisher = session.scalar(
        select(Observation)
        .where(
            Observation.instrument_id == identity.id,
            Observation.snapshot_id == view.snapshot.id,
            Observation.strategy_version_id == STRATEGY_ID,
            Observation.sequence <= view.watermark,
        )
        .order_by(Observation.sequence.desc())
        .limit(1)
    )
    if (
        publisher is None
        or type(publisher.sequence) is not int
        or not 1 <= publisher.sequence <= view.watermark
        or publisher.snapshot_id != view.snapshot.id
        or view.snapshot.instrument_id != identity.id
    ):
        raise CoverageRejected()
    snapshot, calendar, bars = seal_etf(session, identity, publisher, utc(now))
    if snapshot.id != view.snapshot.id:
        raise CoverageRejected()
    value = build_coverage(
        calendar,
        [bar.trading_date for bar in bars],
        now,
        anchor={"kind": "etf", "view_context": view.context()},
        sealed_hash=snapshot.calendar_id,
        delay=REAL_DELAY if snapshot.data_mode == "real" else FIXTURE_DELAY,
    )
    return value, bars, calendar
