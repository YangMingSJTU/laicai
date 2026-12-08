"""Synthetic adapter boundaries, not evidence of live BaoStock market coverage."""

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from laicai.market import source_policy
from laicai.market.providers.baostock_provider import (
    INSTRUMENT_ID,
    BaoStockProvider,
    completed_at,
)
from laicai.platform.research_jobs import Ticket, WindowSpec
from laicai.research.pipeline import (
    CalendarInput,
    CalendarSession,
    PipelineRejected,
    SourceEvidence,
    prepare_batch,
)

NOW = datetime(2026, 1, 24, 10, tzinfo=UTC)


@pytest.fixture
def data(monkeypatch):
    # Intentionally synthetic contiguous sessions; this is not an exchange calendar.
    days = [date(2026, 1, 5) + timedelta(days=index) for index in range(20)]
    source = SourceEvidence(
        source_id="test-reviewed-baostock",
        evidence_hash="a" * 64,
        identity_verified=True,
        usage_verified=True,
        units_verified=True,
        completion_verified=True,
        reviewed_at=datetime(2026, 1, 1, tzinfo=UTC),
        covered_start=days[0],
        covered_end=date(2026, 12, 31),
        normalization_version="test-normalization",
        currency="CNY",
        evidence_refs=("synthetic-source-evidence",),
    )
    calendar = CalendarInput(
        calendar_id="test-local-calendar",
        evidence_hash="b" * 64,
        venue="XSHG",
        covered_start=date(2026, 1, 1),
        covered_end=date(2026, 12, 31),
        as_of=NOW - timedelta(hours=3),
        verified=True,
        sessions=tuple(
            CalendarSession(
                trading_date=day, close_at=datetime(day.year, day.month, day.day, 7, tzinfo=UTC)
            )
            for day in days
        ),
        evidence_refs=("synthetic-calendar-evidence",),
    )
    rows = [
        dict(
            date=day.isoformat(),
            code="sh.510300",
            open="4.1",
            high="4.3",
            low="4.0",
            close="4.2",
            volume="123400",
            amount="498921.50",
            adjustflag="3",
        )
        for day in days
    ]
    monkeypatch.setitem(source_policy.REAL_SOURCE_APPROVALS, source.source_id, source.evidence_hash)
    monkeypatch.setitem(
        source_policy.REAL_CALENDAR_APPROVALS, calendar.calendar_id, calendar.evidence_hash
    )
    return SimpleNamespace(source=source, calendar=calendar, rows=rows)


def setup(data, *, rows=None, clock=lambda: NOW, calendar=None):
    calls = []

    def fetch(start, end):
        calls.append((start, end))
        return deepcopy(data.rows if rows is None else rows)

    provider = BaoStockProvider(
        data.source, calendar or data.calendar, fetch_rows=fetch, clock=clock
    )
    spec = WindowSpec(
        instrument_id=INSTRUMENT_ID,
        source_id=data.source.source_id,
        source_evidence_hash=data.source.evidence_hash,
        calendar_id=data.calendar.calendar_id,
        calendar_evidence_hash=data.calendar.evidence_hash,
        decision_date=date(2026, 1, 24),
        session_close=NOW - timedelta(hours=3),
        window_start=NOW - timedelta(hours=2, minutes=30),
        window_end=NOW + timedelta(hours=3),
    )
    return provider, Ticket("test-run", 1, "test-token", spec, NOW), calls


def test_formal_windows_are_stable_local_and_do_not_fetch(data):
    provider, _, calls = setup(data)
    first = list(provider.windows(NOW))[0]
    second = list(provider.windows(NOW + timedelta(minutes=1)))[0]
    assert first == second and calls == []
    assert first.window_start.hour == 7 and first.window_start.minute == 30
    assert first.window_end.hour == 13
    assert first.kind == "formal" and first.request_key == "scheduled"


@pytest.mark.parametrize(
    "change",
    [
        {"as_of": NOW + timedelta(seconds=1)},
        {"as_of": NOW - timedelta(hours=36, seconds=1)},
        {"covered_end": date(2026, 1, 23)},
        {"covered_start": date(2026, 1, 25)},
    ],
)
def test_stale_future_or_out_of_coverage_calendar_cannot_schedule_or_fetch(data, change):
    calendar = data.calendar.model_copy(update=change)
    provider, ticket, calls = setup(data, calendar=calendar)
    assert list(provider.windows(NOW)) == []
    with pytest.raises(PipelineRejected, match="^CALENDAR_COVERAGE_EXPIRED$"):
        provider.fetch(ticket)
    assert calls == []


def test_decimal_units_completion_and_actual_receipt_are_preserved(data):
    times = iter((NOW, NOW + timedelta(seconds=2)))
    provider, ticket, calls = setup(data, clock=lambda: next(times))
    batch = provider.fetch(ticket)
    prepared = prepare_batch(batch)
    assert calls == [(date(2026, 1, 5), date(2026, 1, 24))]
    assert prepared.result.status == "neutral" and prepared.result.ma20 == Decimal("4.2")
    assert batch.cutoff == NOW + timedelta(seconds=2)
    for bar in batch.bars:
        assert bar.volume == Decimal("123400") and bar.turnover == Decimal("498921.50")
        assert bar.completed_at == completed_at(bar.trading_date)
        assert bar.received_at == batch.cutoff and bar.source_published_at is None
        assert len(bar.raw_hash) == 64


def test_repeat_receipt_does_not_create_false_price_revision_hashes(data):
    provider, ticket, _ = setup(data)
    later, _, _ = setup(data, clock=lambda: NOW + timedelta(minutes=1))
    first, second = prepare_batch(provider.fetch(ticket)), prepare_batch(later.fetch(ticket))
    assert first.bar_hashes == second.bar_hashes
    assert first.batch.cutoff != second.batch.cutoff


def test_before_source_completion_is_retryable_without_network(data):
    provider, ticket, calls = setup(data, clock=lambda: NOW - timedelta(minutes=31))
    with pytest.raises(PipelineRejected, match="^INCOMPLETE_BAR$"):
        provider.fetch(ticket)
    assert calls == []


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("code", "sz.510300", "SOURCE_IDENTITY_MISMATCH"),
        ("adjustflag", "2", "SOURCE_PRICE_BASIS_MISMATCH"),
        ("close", 4.2, "SOURCE_RESPONSE_INVALID"),
        ("volume", "Infinity", "SOURCE_RESPONSE_INVALID"),
        ("amount", "-", "SOURCE_RESPONSE_INVALID"),
        ("close", "1.12345678901", "SOURCE_RESPONSE_INVALID"),
        ("date", "20260105", "SOURCE_RESPONSE_INVALID"),
        ("date", "2025-12-31", "SOURCE_RESPONSE_INVALID"),
    ],
)
def test_invalid_source_values_are_rejected_without_leaking_payload(data, field, value, code):
    rows = deepcopy(data.rows)
    rows[0][field] = value
    provider, ticket, _ = setup(data, rows=rows)
    with pytest.raises(PipelineRejected, match=f"^{code}$"):
        provider.fetch(ticket)


@pytest.mark.parametrize(
    "change,code",
    [
        (lambda rows: rows[:-1], "INCOMPLETE_BAR"),
        (lambda rows: [], "INCOMPLETE_BAR"),
        (lambda rows: rows[1:], "TRADING_DAY_GAP"),
        (lambda rows: rows[:5] + rows[6:], "TRADING_DAY_GAP"),
        (lambda rows: rows[:5] + rows[4:], "UNORDERED_OR_DUPLICATE_INPUT"),
        (lambda rows: [rows[1], rows[0], *rows[2:]], "UNORDERED_OR_DUPLICATE_INPUT"),
    ],
)
def test_no_silent_backfill_sorting_or_truncation(data, change, code):
    provider, ticket, _ = setup(data, rows=change(data.rows))
    with pytest.raises(PipelineRejected, match=f"^{code}$"):
        prepare_batch(provider.fetch(ticket))


def test_insufficient_samples_remain_unavailable(data):
    # A legitimately shorter reviewed history differs from a truncated response.
    data.source = data.source.model_copy(update={"covered_start": date(2026, 1, 6)})
    provider, ticket, _ = setup(data, rows=data.rows[-19:])
    prepared = prepare_batch(provider.fetch(ticket))
    assert prepared.result.status == "unavailable"
    assert prepared.result.reason_code == "INSUFFICIENT_SAMPLES"


def test_request_start_on_nontrading_day_uses_first_actual_session(data):
    data.source = data.source.model_copy(update={"covered_start": date(2026, 1, 1)})
    provider, ticket, calls = setup(data)
    prepared = prepare_batch(provider.fetch(ticket))
    assert calls == [(date(2026, 1, 1), ticket.spec.decision_date)]
    assert prepared.batch.bars[0].trading_date == date(2026, 1, 5)


@pytest.mark.parametrize(
    "field,value",
    [
        ("instrument_id", "XSHG:OTHER"),
        ("source_id", "other"),
        ("calendar_evidence_hash", "f" * 64),
        ("data_mode", "fixture"),
    ],
)
def test_mismatched_ticket_is_rejected_before_network(data, field, value):
    provider, ticket, calls = setup(data)
    altered = Ticket(
        ticket.run_id, 1, ticket.token, ticket.spec.model_copy(update={field: value}), NOW
    )
    with pytest.raises(PipelineRejected, match="^BATCH_RUN_CONTEXT_MISMATCH$"):
        provider.fetch(altered)
    assert calls == []


def test_regressed_receipt_clock_is_rejected(data):
    times = iter((NOW, NOW - timedelta(seconds=1)))
    provider, ticket, _ = setup(data, clock=lambda: next(times))
    with pytest.raises(PipelineRejected, match="^INVALID_RECEIPT_TIME$"):
        provider.fetch(ticket)


def test_calendar_expiring_during_fetch_is_not_published(data):
    calendar = data.calendar.model_copy(update={"as_of": NOW - timedelta(hours=36)})
    times = iter((NOW, NOW + timedelta(seconds=1)))
    provider, ticket, _ = setup(data, clock=lambda: next(times), calendar=calendar)
    with pytest.raises(PipelineRejected, match="^CALENDAR_COVERAGE_EXPIRED$"):
        provider.fetch(ticket)
