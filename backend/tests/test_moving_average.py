from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from laicai.research.moving_average import DailyClose, observe_trend

CUTOFF = datetime(2026, 1, 30, 10, tzinfo=UTC)


@pytest.fixture
def inputs():
    # Synthetic calendar, explicitly a fixture; no claim these are exchange trading dates.
    dates = [date(2026, 1, 1) + timedelta(days=index) for index in range(20)]
    bars = [
        DailyClose(
            trading_date=day,
            close=Decimal(index + 1),
            completed_at=datetime(2026, 1, index + 1, 7, tzinfo=UTC),
            received_at=datetime(2026, 1, index + 1, 8, tzinfo=UTC),
            is_complete=True,
        )
        for index, day in enumerate(dates)
    ]
    return {
        "bars": bars,
        "expected_trading_dates": dates,
        "decision_date": dates[-1],
        "cutoff": CUTOFF,
        "calendar_verified": True,
        "market_timezone": "Asia/Shanghai",
        "session_close_by_date": {bar.trading_date: bar.completed_at for bar in bars},
    }


def test_ma_matches_hand_calculation(inputs):
    result = observe_trend(**inputs)
    assert result.status == "bullish"
    assert result.ma5 == Decimal("18")
    assert result.ma20 == Decimal("10.5")


def test_equal_averages_are_neutral(inputs):
    inputs["bars"] = [replace(bar, close=Decimal("5")) for bar in inputs["bars"]]
    assert observe_trend(**inputs).status == "neutral"


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("is_complete", False, "INCOMPLETE_BAR"),
        ("received_at", CUTOFF + timedelta(seconds=1), "FUTURE_INPUT"),
        ("completed_at", CUTOFF + timedelta(seconds=1), "FUTURE_INPUT"),
        ("close", Decimal("NaN"), "INVALID_PRICE"),
        ("close", Decimal("0"), "INVALID_PRICE"),
    ],
)
def test_invalid_window_never_produces_valid_judgment(inputs, field, value, reason):
    inputs["bars"][-1] = replace(inputs["bars"][-1], **{field: value})
    result = observe_trend(**inputs)
    assert result.reason_code == reason
    assert result.status == "unavailable"
    assert result.ma5 is None


def test_unknown_calendar_is_not_filled_with_weekdays(inputs):
    inputs["calendar_verified"] = False
    assert observe_trend(**inputs).reason_code == "CALENDAR_UNVERIFIED"


def test_missing_sample_is_not_silently_ignored(inputs):
    inputs["bars"] = inputs["bars"][1:]
    assert observe_trend(**inputs).reason_code == "INSUFFICIENT_SAMPLES"


def test_calendar_gap_is_rejected(inputs):
    inputs["bars"][5] = replace(inputs["bars"][5], trading_date=date(2025, 12, 31))
    inputs["bars"].sort(key=lambda bar: bar.trading_date)
    assert observe_trend(**inputs).reason_code == "TRADING_DAY_GAP"


def test_future_trading_date_is_rejected(inputs):
    inputs["bars"][-1] = replace(inputs["bars"][-1], trading_date=date(2026, 1, 21))
    assert observe_trend(**inputs).reason_code == "FUTURE_INPUT"


def test_naive_cutoff_is_rejected(inputs):
    inputs["cutoff"] = CUTOFF.replace(tzinfo=None)
    with pytest.raises(ValueError, match="timezone-aware"):
        observe_trend(**inputs)


def test_decision_day_cannot_be_future_even_if_metadata_claims_old_receipt(inputs):
    inputs["cutoff"] = datetime(2026, 1, 19, 10, tzinfo=UTC)
    assert observe_trend(**inputs).reason_code == "FUTURE_INPUT"


def test_completed_bar_cannot_have_been_received_before_completion(inputs):
    last = inputs["bars"][-1]
    inputs["bars"][-1] = replace(last, received_at=last.completed_at - timedelta(seconds=1))
    assert observe_trend(**inputs).reason_code == "INVALID_RECEIPT_TIME"


def test_bar_cannot_be_marked_complete_on_a_previous_market_day(inputs):
    last = inputs["bars"][-1]
    inputs["bars"][-1] = replace(last, completed_at=last.completed_at - timedelta(days=1))
    assert observe_trend(**inputs).reason_code == "INVALID_COMPLETION_TIME"


def test_source_cannot_claim_complete_before_verified_session_close(inputs):
    last = inputs["bars"][-1]
    inputs["bars"][-1] = replace(last, completed_at=last.completed_at - timedelta(minutes=1))
    assert observe_trend(**inputs).reason_code == "BEFORE_SESSION_CLOSE"


def test_unknown_session_close_is_not_assumed_from_time_of_day(inputs):
    inputs["session_close_by_date"].pop(inputs["decision_date"])
    assert observe_trend(**inputs).reason_code == "SESSION_CLOSE_UNKNOWN"
