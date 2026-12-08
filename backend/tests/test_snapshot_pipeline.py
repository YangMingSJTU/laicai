"""Pure source/calendar and immutable-input validation, no live network access."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from laicai.market.history import HistoryRejected, decimal_string, decode_cursor, encode_cursor
from laicai.research.pipeline import (
    BarInput,
    CalendarInput,
    CalendarSession,
    ObservationBatch,
    PipelineRejected,
    SourceEvidence,
    prepare_batch,
)


def make_batch(instrument_id="TEST:SNAPSHOT", count=30):
    days = [date(2026, 8, 1) + timedelta(days=i) for i in range(31)]
    cutoff = datetime(2026, 8, count, 8, tzinfo=UTC)
    sessions = tuple(
        CalendarSession(
            trading_date=day,
            close_at=datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=7),
        )
        for day in days
    )
    return ObservationBatch(
        instrument_id=instrument_id,
        data_mode="fixture",
        decision_date=days[count - 1],
        cutoff=cutoff,
        source=SourceEvidence(
            source_id="synthetic-unit-source",
            evidence_hash="a" * 64,
            reviewed_at=datetime(2026, 7, 1, tzinfo=UTC),
            covered_start=days[0],
            covered_end=days[-1],
            normalization_version="test/v1",
            currency="CNY",
            evidence_refs=("test fixture; no market-data claim",),
        ),
        calendar=CalendarInput(
            calendar_id="synthetic-calendar",
            evidence_hash="b" * 64,
            venue="TEST",
            covered_start=days[0],
            covered_end=days[-1],
            as_of=datetime(2026, 7, 1, tzinfo=UTC),
            verified=True,
            sessions=sessions,
            evidence_refs=("explicit synthetic dates",),
        ),
        bars=tuple(
            BarInput(
                trading_date=day,
                open=Decimal(100 + i),
                high=Decimal(102 + i),
                low=Decimal(99 + i),
                close=Decimal(101 + i),
                volume=Decimal("2000"),
                turnover=Decimal("250000"),
                completed_at=sessions[i].close_at,
                received_at=cutoff,
                raw_hash="c" * 64,
            )
            for i, day in enumerate(days[:count])
        ),
    )


def test_ma_preparation_matches_hand_calculation_and_preserves_decimal_protocol():
    prepared = prepare_batch(make_batch())
    assert prepared.result.ma5 == Decimal("128")
    assert prepared.result.ma20 == Decimal("120.5")
    assert prepared.result.status == "bullish"
    assert decimal_string(Decimal("3.1400000000")) == "3.14"
    assert decimal_string(Decimal("0E-10")) == "0"
    assert decimal_string(None) is None


def test_insufficient_samples_never_become_a_normal_trend():
    result = prepare_batch(make_batch(count=12)).result
    assert result.status == "unavailable"
    assert result.reason_code == "INSUFFICIENT_SAMPLES"
    assert result.ma20 is None


def test_real_gate_cannot_be_bypassed_by_self_reported_verified_booleans():
    batch = make_batch().model_copy(update={"instrument_id": "XSHG:510300", "data_mode": "real"})
    batch = batch.model_copy(
        update={
            "source": batch.source.model_copy(
                update=dict.fromkeys(
                    [
                        "identity_verified",
                        "usage_verified",
                        "units_verified",
                        "completion_verified",
                    ],
                    True,
                )
            )
        }
    )
    with pytest.raises(PipelineRejected, match="SOURCE_NOT_VERIFIED"):
        prepare_batch(batch)


def test_fixture_data_cannot_target_a_real_candidate_identity():
    with pytest.raises(PipelineRejected, match="FIXTURE_IDENTITY_REQUIRED"):
        prepare_batch(make_batch("XSHG:510300"))


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("verified", False, "CALENDAR_UNVERIFIED"),
        ("covered_end", date(2026, 8, 29), "CALENDAR_COVERAGE_INCOMPLETE"),
        ("covered_start", date(2026, 8, 2), "CALENDAR_COVERAGE_INCOMPLETE"),
        ("as_of", datetime(2026, 9, 1, tzinfo=UTC), "EVIDENCE_NOT_YET_AVAILABLE"),
    ],
)
def test_calendar_proof_and_coverage_are_required(field, value, code):
    batch = make_batch()
    batch = batch.model_copy(update={"calendar": batch.calendar.model_copy(update={field: value})})
    with pytest.raises(PipelineRejected, match=code):
        prepare_batch(batch)


def test_explicit_session_closes_and_dates_are_not_replaced_by_weekday_guesses():
    batch = make_batch()
    # Fixture deliberately includes weekends: its explicit dates are the only calendar authority.
    assert any(item.trading_date.weekday() == 6 for item in batch.calendar.sessions)
    calendar = batch.calendar.model_copy(update={"sessions": batch.calendar.sessions[:-2]})
    with pytest.raises(PipelineRejected, match="DECISION_NOT_TRADING_DAY"):
        prepare_batch(batch.model_copy(update={"calendar": calendar}))


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("is_complete", False, "INCOMPLETE_BAR"),
        ("received_at", datetime(2026, 9, 1, tzinfo=UTC), "FUTURE_INPUT"),
        ("completed_at", datetime(2026, 8, 30, 6, tzinfo=UTC), "BEFORE_SESSION_CLOSE"),
        ("low", Decimal("1000"), "INVALID_OHLCV"),
        ("volume", Decimal("-1"), "INVALID_OHLCV"),
        ("source_published_at", datetime(2026, 9, 1, tzinfo=UTC), "INVALID_PUBLICATION_TIME"),
    ],
)
def test_invalid_bars_reject_before_transaction(field, value, code):
    batch = make_batch()
    bar = batch.bars[-1].model_copy(update={field: value})
    with pytest.raises(PipelineRejected, match=code):
        prepare_batch(batch.model_copy(update={"bars": (*batch.bars[:-1], bar)}))


def test_gap_anywhere_in_snapshot_is_rejected_not_only_in_last_twenty():
    batch = make_batch()
    with pytest.raises(PipelineRejected, match="TRADING_DAY_GAP"):
        prepare_batch(batch.model_copy(update={"bars": (*batch.bars[:1], *batch.bars[2:])}))


def test_past_window_requires_backfill_and_formal_cutoff_cannot_be_late():
    batch = make_batch()
    late = batch.model_copy(update={"cutoff": datetime(2026, 8, 31, 8, tzinfo=UTC)})
    with pytest.raises(PipelineRejected, match="HISTORICAL_REQUIRES_BACKFILL"):
        prepare_batch(late)
    assert prepare_batch(late.model_copy(update={"kind": "backfill"})).result.status == "bullish"
    late = batch.model_copy(update={"cutoff": datetime(2026, 8, 30, 14, tzinfo=UTC)})
    with pytest.raises(PipelineRejected, match="OUTSIDE_FORMAL_WINDOW"):
        prepare_batch(late)
    assert (
        prepare_batch(late.model_copy(update={"kind": "initialization"})).result.status == "bullish"
    )


@pytest.mark.parametrize("value", [1.1, True, "1.00000000001", "Infinity", "1000000000000000000"])
def test_binary_float_nonfinite_or_rounded_financial_input_is_rejected(value):
    data = make_batch().bars[-1].model_dump()
    with pytest.raises(ValidationError):
        BarInput.model_validate({**data, "close": value})


def test_content_hash_ignores_collection_envelope_but_not_economic_correction():
    batch = make_batch()
    first = prepare_batch(batch)
    later = batch.model_copy(
        update={
            "bars": tuple(
                bar.model_copy(
                    update={
                        "received_at": bar.received_at - timedelta(minutes=1),
                        "raw_hash": "d" * 64,
                    }
                )
                for bar in batch.bars
            )
        }
    )
    assert first.bar_hashes == prepare_batch(later).bar_hashes
    changed = batch.bars[-1].model_copy(update={"close": batch.bars[-1].close + 1})
    assert (
        first.bar_hashes
        != prepare_batch(batch.model_copy(update={"bars": (*batch.bars[:-1], changed)})).bar_hashes
    )


@pytest.mark.parametrize("cursor", ["?", "e30=", "WzEsMl0=", "x" * 1025, "W10="])
def test_cursor_parser_rejects_malformed_or_unbounded_input(cursor):
    with pytest.raises(HistoryRejected, match="INVALID_CURSOR"):
        decode_cursor(cursor)


def test_cursor_round_trip_keeps_frozen_context():
    context = "v1:" + "a" * 64 + ":none:32"
    assert decode_cursor(encode_cursor(context, 20)) == (context, 20)


def test_adapter_model_copy_cannot_bypass_decimal_storage_precision_validation():
    batch = make_batch()
    copied = batch.model_copy(
        update={
            "bars": (
                *batch.bars[:-1],
                batch.bars[-1].model_copy(
                    update={
                        "close": Decimal("130.00000000001"),
                    }
                ),
            ),
        }
    )
    with pytest.raises(PipelineRejected, match="INVALID_BATCH"):
        prepare_batch(copied)
