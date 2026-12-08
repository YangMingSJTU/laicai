"""Linear market-only admission preserves the frozen full-calendar verifier."""

from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import patch

import pytest
from market_seal_performance_support import detached_case, long_batch
from market_summaries_test_support import no_external_resources as no_external_resources
from test_market_coverage import real_case

from laicai.market import etf_seals
from laicai.market.summary_contract import utc
from laicai.research.pipeline import CalendarInput, prepare_batch
from laicai.research.predictions import input_contract


def read(case):
    identity = case.identities[0] if hasattr(case, "identities") else case.identity
    return etf_seals.seal_etf(case.session, identity, case.observation, case.now)


def reference_read(case):
    identity = case.identities[0] if hasattr(case, "identities") else case.identity
    full = input_contract.validate_calendar_seal(
        case.calendar if hasattr(case, "members") else case.stored,
        identity=identity,
        mode=case.snapshot.data_mode,
        evidence_cutoff=utc(case.snapshot.cutoff),
    )

    def original(bar, *, calendar, **kwargs):
        return input_contract.validate_bar_seal(bar, calendar=full, **kwargs)

    with patch.object(etf_seals, "validate_bar_seal", original):
        return read(case)


def test_each_bar_keeps_the_original_verifier_with_only_its_exact_calendar_session(monkeypatch):
    case = detached_case(count=190)
    original = input_contract.validate_bar_seal
    full = input_contract.validate_calendar_seal(
        case.calendar,
        identity=case.identities[0],
        mode="fixture",
        evidence_cutoff=case.snapshot.cutoff,
    )
    remaining, seen = list(full.sessions), []

    def witness(bar, *, calendar, **kwargs):
        expected = remaining.pop(0)
        assert calendar.sessions == (expected,)
        assert calendar.model_dump(exclude={"sessions"}) == full.model_dump(exclude={"sessions"})
        result = original(bar, calendar=calendar, **kwargs)
        assert result == original(bar, calendar=full, **kwargs)
        seen.append(bar.id)
        return result

    monkeypatch.setattr(etf_seals, "validate_bar_seal", witness)
    snapshot, returned, bars = read(case)
    assert not remaining and seen == [bar.id for _, bar in case.members]
    assert returned == full and len(returned.sessions) == 190
    assert snapshot is case.snapshot and bars == [bar for _, bar in case.members]


def test_calendar_serialization_work_is_linear_not_one_full_calendar_per_bar(monkeypatch):
    case = detached_case(count=1250)
    original = CalendarInput.model_dump
    session_counts = []

    def counted(calendar, *args, **kwargs):
        session_counts.append(len(calendar.sessions))
        return original(calendar, *args, **kwargs)

    monkeypatch.setattr(CalendarInput, "model_dump", counted)
    _, calendar, bars = read(case)
    assert len(calendar.sessions) == len(bars) == 1250
    assert session_counts.count(1250) == 1
    assert session_counts.count(1) == 1250
    assert sum(session_counts) == 2500


@pytest.mark.parametrize("count", [1, 20, 190, 1250, 5000])
def test_normal_prepared_members_and_complete_calendar_are_preserved(count):
    case = detached_case(count=count)
    before = deepcopy((case.snapshot, case.calendar, case.observation, case.members))
    snapshot, calendar, bars = read(case)
    assert snapshot.id == case.snapshot.id and len(bars) == count
    assert len(calendar.sessions) == count
    assert before == (case.snapshot, case.calendar, case.observation, case.members)


@pytest.mark.parametrize("position", [0, 70, 189])
@pytest.mark.parametrize(
    "field,value",
    [
        ("close", Decimal("0")),
        ("open", True),
        ("high", Decimal("99")),
        ("low", Decimal("999999")),
        ("volume", Decimal("-1")),
        ("turnover", Decimal("-1")),
        ("currency", "USD"),
        ("volume_unit", "lot"),
        ("instrument_id", "TEST:OTHER"),
        ("data_mode", "real"),
        ("source_id", "OTHER"),
        ("source_evidence", {}),
        ("content_hash", "0" * 64),
        ("id", "0" * 64),
        ("raw_hash", "invalid"),
        ("source_published_at", "not-a-time"),
    ],
)
def test_first_middle_and_last_corruption_still_reject_like_full_calendar(position, field, value):
    case = detached_case(count=190)
    setattr(case.members[position][1], field, value)
    with pytest.raises(etf_seals.EtfSealRejected):
        reference_read(case)
    with pytest.raises(etf_seals.EtfSealRejected):
        read(case)


@pytest.mark.parametrize("field", ["completed_at", "received_at", "source_published_at"])
def test_original_time_boundaries_still_reject_like_full_calendar(field):
    case = detached_case(count=190)
    bar = case.members[70][1]
    setattr(bar, field, case.now + timedelta(days=1))
    with pytest.raises(etf_seals.EtfSealRejected):
        reference_read(case)
    with pytest.raises(etf_seals.EtfSealRejected):
        read(case)


@pytest.mark.parametrize("change", ["missing_other_day", "other_day_close", "other_day_duplicate"])
def test_entire_calendar_is_checked_before_any_local_bar_projection(monkeypatch, change):
    case = detached_case(count=190)
    if change == "missing_other_day":
        del case.calendar.sessions[70]
    elif change == "other_day_close":
        case.calendar.sessions[70]["close_at"] = "2026-08-01T00:00:00Z"
    else:
        case.calendar.sessions[70] = deepcopy(case.calendar.sessions[69])

    def forbidden(*_args, **_kwargs):
        pytest.fail("BAR_VERIFIER_REACHED_BEFORE_FULL_CALENDAR_ADMISSION")

    monkeypatch.setattr(etf_seals, "validate_bar_seal", forbidden)
    with pytest.raises(etf_seals.EtfSealRejected):
        read(case)


def test_a_previous_success_never_caches_trust_for_a_changed_saved_bar():
    case = detached_case(count=190)
    read(case)
    case.members[0][1].content_hash = "0" * 64
    with pytest.raises(etf_seals.EtfSealRejected):
        read(case)


def test_real_review_and_1730_guard_are_unchanged():
    case = real_case()
    assert read(case) == reference_read(case)
    case.bars[0].completed_at -= timedelta(minutes=1)
    with pytest.raises(etf_seals.EtfSealRejected):
        read(case)


@pytest.mark.parametrize("count", [True, 0, -1, 5001, 1.5])
def test_synthetic_support_cannot_exceed_writer_limit(count):
    with pytest.raises(ValueError, match="INVALID_SYNTHETIC_PERFORMANCE_INPUT"):
        long_batch(count=count)


def test_long_input_uses_explicit_synthetic_sessions_not_real_five_year_history():
    batch = long_batch(count=1250)
    assert batch.instrument_id.startswith("TEST:") and batch.data_mode == "fixture"
    assert any(session.trading_date.weekday() == 6 for session in batch.calendar.sessions)
    assert len(prepare_batch(batch).bar_hashes) == 1250


def test_benchmark_nearest_rank_retains_raw_order_without_dropping_slow_samples():
    spec = spec_from_file_location(
        "seal_benchmark", Path(__file__).resolve().parents[2] / "scripts/benchmark_market_seals.py"
    )
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    samples = list(range(20, 0, -1))
    result = module.summary(samples)
    assert result["elapsed_ns"] == samples
    assert result["p95_ms"] == 19 / 1_000_000
    assert result["median_ms"] == 10.5 / 1_000_000
    for invalid in ([], [True], [0], [-1], [1.5]):
        with pytest.raises(ValueError, match="INVALID_BENCHMARK_SAMPLES"):
            module.summary(invalid)
