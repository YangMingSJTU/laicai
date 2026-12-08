"""Build the reviewed 2026 SSE calendar from complete BaoStock metadata.

The independent closure ranges below were checked against SSE announcement
2025/45 on 2026-10-11 using scripts/source_calendar_audit.py's strict parser.
They are reviewed facts, not dates inferred from available prices. A new year
requires a new review; runtime collection never extrapolates the calendar.
"""

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from laicai.research.pipeline import CalendarInput, CalendarSession, PipelineRejected

REVIEWED_YEAR = 2026
SSE_NOTICE_URL = (
    "https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml"
)
SSE_NOTICE_SHA256 = "4e260b815ce1309175ed994e6490a4ccd51b998a5f92bcdc41cec00fc6823dc7"
_ZONE = ZoneInfo("Asia/Shanghai")
_CLOSURES = (
    (date(2026, 1, 1), date(2026, 1, 4)),
    (date(2026, 2, 15), date(2026, 2, 23)),
    (date(2026, 4, 4), date(2026, 4, 6)),
    (date(2026, 5, 1), date(2026, 5, 5)),
    (date(2026, 6, 19), date(2026, 6, 21)),
    (date(2026, 9, 25), date(2026, 9, 27)),
    (date(2026, 10, 1), date(2026, 10, 7)),
)
_FIELDS = {"calendar_date", "is_trading_day"}


def calendar_from_rows(
    rows: list[dict[str, str]],
    *,
    now: datetime,
    year: int,
    evidence_hash: str,
    evidence_refs: tuple[str, ...],
) -> CalendarInput:
    """Validate each civil day and cross-check the reviewed SSE closure ranges.

    ``now`` is the caller's actual metadata receipt time. Upstream timestamps are
    not accepted as the calendar's ``as_of``. Loading a stored calendar must also
    check that its ``as_of`` is not later than the current clock.
    """
    if (
        type(year) is not int
        or year != REVIEWED_YEAR
        or not isinstance(now, datetime)
        or now.tzinfo is None
        or now.utcoffset() is None
        or now.astimezone(_ZONE).year != REVIEWED_YEAR
    ):
        raise PipelineRejected("CALENDAR_COVERAGE_INCOMPLETE")
    if (
        not isinstance(evidence_hash, str)
        or re.fullmatch(r"[0-9a-f]{64}", evidence_hash) is None
        or type(evidence_refs) is not tuple
        or not evidence_refs
        or any(not isinstance(ref, str) or not ref.strip() for ref in evidence_refs)
    ):
        raise PipelineRejected("INVALID_CALENDAR_EVIDENCE")
    start, end = date(year, 1, 1), date(year, 12, 31)
    count = (end - start).days + 1
    if type(rows) is not list or len(rows) != count:
        raise PipelineRejected("CALENDAR_COVERAGE_INCOMPLETE")
    sessions: list[CalendarSession] = []
    for offset, row in enumerate(rows):
        if (
            type(row) is not dict
            or row.keys() != _FIELDS
            or type(row["calendar_date"]) is not str
            or type(row["is_trading_day"]) is not str
            or row["is_trading_day"] not in ("0", "1")
        ):
            raise PipelineRejected("INVALID_CALENDAR_ROWS")
        day = start + timedelta(days=offset)
        # Comparing the canonical string enforces order, uniqueness, coverage,
        # and strict YYYY-MM-DD formatting without permissive date coercion.
        if row["calendar_date"] != day.isoformat():
            raise PipelineRejected("INVALID_CALENDAR_ORDER")
        is_open = day.weekday() < 5 and not any(first <= day <= last for first, last in _CLOSURES)
        if (row["is_trading_day"] == "1") != is_open:
            raise PipelineRejected("CALENDAR_SSE_MISMATCH")
        if is_open:
            sessions.append(
                CalendarSession(
                    trading_date=day,
                    close_at=datetime.combine(day, time(15), tzinfo=_ZONE),
                )
            )
    refs = tuple(dict.fromkeys((*evidence_refs, SSE_NOTICE_URL, f"sha256:{SSE_NOTICE_SHA256}")))
    return CalendarInput(
        calendar_id="baostock-xshg-2026",
        evidence_hash=evidence_hash,
        venue="XSHG",
        timezone="Asia/Shanghai",
        covered_start=start,
        covered_end=end,
        as_of=now,
        verified=True,
        sessions=tuple(sessions),
        evidence_refs=refs,
    )
