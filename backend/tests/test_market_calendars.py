"""Offline boundary tests for the reviewed, independently checked calendar."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from laicai.market.calendars import SSE_NOTICE_SHA256, SSE_NOTICE_URL, calendar_from_rows
from laicai.research.pipeline import PipelineRejected

NOW = datetime(2026, 10, 11, 6, 30, tzinfo=UTC)
EVIDENCE = "a" * 64
REFS = ("https://www.baostock.com/mainContent?file=stockBasic.md",)


@pytest.fixture
def rows():
    # Independent fixture of the published 2026 holiday schedule, including
    # working weekends that remain closed on the exchange.
    holidays = {
        date(2026, month, day)
        for month, days in (
            (1, range(1, 5)),
            (2, range(15, 24)),
            (4, range(4, 7)),
            (5, range(1, 6)),
            (6, range(19, 22)),
            (9, range(25, 28)),
            (10, range(1, 8)),
        )
        for day in days
    }
    start = date(2026, 1, 1)
    return [
        {
            "calendar_date": (day := start + timedelta(days=offset)).isoformat(),
            "is_trading_day": "1" if day.weekday() < 5 and day not in holidays else "0",
        }
        for offset in range(365)
    ]


def build(rows, **kwargs):
    return calendar_from_rows(
        rows,
        **{"now": NOW, "year": 2026, "evidence_hash": EVIDENCE, "evidence_refs": REFS, **kwargs},
    )


def test_complete_calendar_has_exact_verified_coverage_and_local_closes(rows):
    before = [dict(row) for row in rows]
    calendar = build(rows)
    assert calendar.calendar_id == "baostock-xshg-2026"
    assert calendar.venue == "XSHG"
    assert calendar.timezone == "Asia/Shanghai"
    assert calendar.covered_start == date(2026, 1, 1)
    assert calendar.covered_end == date(2026, 12, 31)
    assert calendar.as_of == NOW
    assert calendar.verified is True
    assert len(calendar.sessions) == 242
    assert calendar.sessions[0].trading_date == date(2026, 1, 5)
    assert calendar.sessions[-1].trading_date == date(2026, 12, 31)
    assert calendar.evidence_hash == EVIDENCE
    assert SSE_NOTICE_URL in calendar.evidence_refs
    assert f"sha256:{SSE_NOTICE_SHA256}" in calendar.evidence_refs
    for session in calendar.sessions:
        close = session.close_at.astimezone(ZoneInfo("Asia/Shanghai"))
        assert close.date() == session.trading_date
        assert (close.hour, close.minute, close.second) == (15, 0, 0)
    assert rows == before


@pytest.mark.parametrize("delta", [-1, 1])
def test_rejects_missing_or_extra_civil_day(rows, delta):
    changed = rows[:-1] if delta < 0 else [*rows, rows[-1]]
    with pytest.raises(PipelineRejected, match="CALENDAR_COVERAGE_INCOMPLETE"):
        build(changed)


@pytest.mark.parametrize("index", [0, 99, 364])
def test_rejects_duplicate_missing_or_unordered_dates(rows, index):
    rows[index]["calendar_date"] = rows[(index + 1) % 365]["calendar_date"]
    with pytest.raises(PipelineRejected, match="INVALID_CALENDAR_ORDER"):
        build(rows)


@pytest.mark.parametrize(
    "value", ["2026-1-01", "2026-01-01T00:00:00", "2025-12-31", "2026-02-30", ""]
)
def test_rejects_noncanonical_or_out_of_year_date(rows, value):
    rows[0]["calendar_date"] = value
    with pytest.raises(PipelineRejected, match="INVALID_CALENDAR_ORDER"):
        build(rows)


@pytest.mark.parametrize(
    "day,flag",
    [
        ("2026-01-02", "1"),  # Weekday holiday, not visible in a weekday-only check.
        ("2026-02-23", "1"),
        ("2026-04-06", "1"),
        ("2026-05-05", "1"),
        ("2026-06-19", "1"),
        ("2026-09-25", "1"),
        ("2026-10-07", "1"),
        ("2026-10-10", "1"),  # Compensating workday, but exchange remains closed.
        ("2026-10-08", "0"),  # Explicit reopening date.
    ],
)
def test_rejects_calendar_disagreeing_with_independent_exchange_notice(rows, day, flag):
    next(row for row in rows if row["calendar_date"] == day)["is_trading_day"] = flag
    with pytest.raises(PipelineRejected, match="CALENDAR_SSE_MISMATCH"):
        build(rows)


@pytest.mark.parametrize("value", [1, 0, True, None, "true", " 1", "2", ""])
def test_requires_exact_string_trading_flag(rows, value):
    rows[0]["is_trading_day"] = value
    with pytest.raises(PipelineRejected, match="INVALID_CALENDAR_ROWS"):
        build(rows)


@pytest.mark.parametrize(
    "row",
    [
        {"calendar_date": "2026-01-01"},
        {"is_trading_day": "0"},
        {"calendar_date": date(2026, 1, 1), "is_trading_day": "0"},
        {"calendar_date": "2026-01-01", "is_trading_day": "0", "as_of": "2099-01-01"},
        ["2026-01-01", "0"],
        None,
    ],
)
def test_rejects_unexpected_metadata_fields_and_types(rows, row):
    rows[0] = row
    with pytest.raises(PipelineRejected, match="INVALID_CALENDAR_ROWS"):
        build(rows)


@pytest.mark.parametrize("year", [2025, 2027, True, "2026"])
def test_rejects_unreviewed_year(rows, year):
    with pytest.raises(PipelineRejected, match="CALENDAR_COVERAGE_INCOMPLETE"):
        build(rows, year=year)


@pytest.mark.parametrize(
    "now",
    [
        datetime(2026, 10, 11),
        datetime(2025, 12, 31, 15, 59, tzinfo=UTC),
        datetime(2026, 12, 31, 16, tzinfo=UTC),
        "2026-10-11T00:00:00Z",
    ],
)
def test_rejects_naive_clock_or_local_date_outside_reviewed_coverage(rows, now):
    with pytest.raises(PipelineRejected, match="CALENDAR_COVERAGE_INCOMPLETE"):
        build(rows, now=now)


def test_uses_shanghai_year_at_utc_boundary(rows):
    calendar = build(rows, now=datetime(2025, 12, 31, 16, tzinfo=UTC))
    assert calendar.as_of.astimezone(ZoneInfo("Asia/Shanghai")).date() == date(2026, 1, 1)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"evidence_hash": "A" * 64},
        {"evidence_hash": "a" * 63},
        {"evidence_hash": None},
        {"evidence_refs": ()},
        {"evidence_refs": ["public-ref"]},
        {"evidence_refs": (" ",)},
        {"evidence_refs": (None,)},
    ],
)
def test_rejects_invalid_review_evidence(rows, kwargs):
    with pytest.raises(PipelineRejected, match="INVALID_CALENDAR_EVIDENCE"):
        build(rows, **kwargs)


def test_deduplicates_public_notice_references(rows):
    refs = (*REFS, SSE_NOTICE_URL, SSE_NOTICE_URL, f"sha256:{SSE_NOTICE_SHA256}")
    calendar = build(rows, evidence_refs=refs)
    assert len(calendar.evidence_refs) == 3
