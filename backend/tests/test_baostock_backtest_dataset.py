"""Synthetic, in-memory converter boundaries; no real coverage or registration claim.

All price records use TEST: identities. Tests of the source-check branch replace
only converter-local review constants with a TEST contract; they do not change
production approval maps, register a dataset, connect a DB, or contact BaoStock.
"""

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from laicai.research.backtests import baostock_dataset as dataset
from laicai.research.backtests import baostock_review as review
from laicai.research.backtests.service import BacktestConflict
from laicai.research.backtests.service import digest as evidence_digest
from laicai.research.pipeline import digest, utc_string

D = Decimal
RECEIVED = datetime(2026, 10, 11, 9, tzinfo=UTC)
CUTOFF = RECEIVED + timedelta(minutes=1)
TEST_INSTRUMENT = "TEST:ETF001"
TEST_SOURCE = "test-converter-source"
TEST_HASH = "a" * 64
TEST_NORMALIZATION = "test-converter/v1"


def synthetic_bar(**changes):
    """Never persisted; mode is merely an input to a local rejection branch."""
    day = date(2026, 2, 2)
    bar = SimpleNamespace(
        instrument_id=TEST_INSTRUMENT,
        data_mode="real",
        trading_date=day,
        open=D("4"),
        high=D("4.5"),
        low=D("3.5"),
        close=D("4"),
        volume=D("123400"),
        turnover=D("493600"),
        received_at=RECEIVED,
        completed_at=dataset.completed_at(day),
        source_published_at=None,
        source_id=TEST_SOURCE,
        normalization_version=TEST_NORMALIZATION,
        currency="CNY",
        volume_unit="share",
        price_basis="unadjusted",
        raw_hash="b" * 64,
        source_evidence={
            "source_id": TEST_SOURCE,
            "evidence_hash": TEST_HASH,
            "identity_verified": True,
            "usage_verified": True,
            "units_verified": True,
            "completion_verified": True,
            "reviewed_at": "2026-10-01T00:00:00+00:00",
            "covered_start": "2026-01-05",
            "covered_end": "2026-12-31",
            "normalization_version": TEST_NORMALIZATION,
            "price_basis": "unadjusted",
            "currency": "CNY",
            "volume_unit": "share",
            "evidence_refs": ["synthetic-converter-test-only"],
        },
    )
    bar.__dict__.update(changes)
    seal_synthetic_bar(bar)
    return bar


def seal_synthetic_bar(bar):
    payload = {
        "instrument_id": bar.instrument_id,
        "data_mode": bar.data_mode,
        "source_id": bar.source_id,
        "evidence_hash": bar.source_evidence["evidence_hash"],
        "normalization_version": bar.normalization_version,
        "currency": bar.currency,
        "volume_unit": bar.volume_unit,
        "price_basis": bar.price_basis,
        "trading_date": bar.trading_date.isoformat(),
        **{
            key: str(getattr(bar, key).normalize())
            for key in ("open", "high", "low", "close", "volume", "turnover")
        },
        "completed_at": utc_string(bar.completed_at),
    }
    bar.content_hash = digest(payload)
    bar.id = digest({"instrument": bar.instrument_id, "bar": bar.content_hash})


@pytest.fixture
def test_source_contract(monkeypatch):
    local_evidence = deepcopy(review.EVIDENCE)
    local_evidence["instrument_id"] = TEST_INSTRUMENT
    monkeypatch.setattr(review, "EVIDENCE", local_evidence)
    monkeypatch.setattr(dataset, "SOURCE_ID", TEST_SOURCE)
    monkeypatch.setattr(dataset, "SOURCE_EVIDENCE_HASH", TEST_HASH)
    monkeypatch.setattr(dataset, "NORMALIZATION_VERSION", TEST_NORMALIZATION)


def test_review_freezes_interval_costs_assumptions_and_nonforward_scope():
    assert (review.WARMUP_DATE, review.START_DATE, review.END_DATE) == (
        "2026-01-05",
        "2026-02-02",
        "2026-06-30",
    )
    assert review.DECISION_DELAY == 180
    assert review.EVIDENCE_HASH == evidence_digest(review.EVIDENCE)
    assert review.EVIDENCE["availability_policy"] == "assume_after_close"
    assert review.EVIDENCE["forward_permission"] is False
    assert "no hosting or redistribution approval" in review.EVIDENCE["scope"]
    assert "research assumptions" in review.EVIDENCE["cost_policy"]
    rules = dataset.reviewed_rules()
    assert (rules.lot_size, rules.tick_size, rules.max_order_quantity) == (
        D("100"),
        D("0.001"),
        D("1000000"),
    )
    assert (rules.buy_fee_rate, rules.sell_fee_rate, rules.minimum_fee) == (
        D("0.0003"),
        D("0.0003"),
        D("5"),
    )
    assert (rules.buy_tax_rate, rules.sell_tax_rate, rules.slippage_bps) == (D(0), D(0), D(5))


def test_local_decision_and_open_proxy_clocks_are_distinct_utc_instants():
    assert dataset.clock(date(2026, 2, 2), 18) == datetime(2026, 2, 2, 10, tzinfo=UTC)
    assert dataset.clock(date(2026, 6, 30), 18) == datetime(2026, 6, 30, 10, tzinfo=UTC)
    assert dataset.clock(date(2026, 2, 3), 9, 30) == datetime(2026, 2, 3, 1, 30, tzinfo=UTC)


def test_historical_proxy_preserves_raw_ex_dividend_price_volume_and_actual_receipt():
    # Deliberately synthetic raw ex-dividend discontinuity, not a 510300 quote.
    bar = synthetic_bar(
        trading_date=date(2026, 1, 19),
        open=D("3.877"),
        close=D("3.877"),
        low=D("3.877"),
        completed_at=dataset.completed_at(date(2026, 1, 19)),
    )
    converted = dataset.historical_bar(bar, D("4"))
    assert converted.session_open == dataset.clock(date(2026, 1, 19), 9, 30)
    assert converted.state == "tradable"
    assert converted.open == converted.close == D("3.877")
    assert converted.volume == D("123400")  # No ETF share/lot multiplier.
    assert converted.captured_at == RECEIVED
    assert converted.available_at is None  # Never replace current receipt with historical time.


@pytest.mark.parametrize("price", ["4.400", "4.401", "3.600", "3.599", "4.397", "3.602"])
def test_proxy_blocks_raw_limit_or_slippage_equal_to_or_beyond_limit(price):
    bar = synthetic_bar(open=D(price))
    converted = dataset.historical_bar(bar, D("4"))
    assert converted.state == "price_limit_blocked"
    assert converted.open is None
    assert converted.close == bar.close
    assert converted.volume == bar.volume  # Daily liquidity does not prove opening liquidity.


@pytest.mark.parametrize("price", ["4.396", "3.603", "4.000"])
def test_proxy_inside_rounded_limits_remains_only_a_research_proxy(price):
    converted = dataset.historical_bar(synthetic_bar(open=D(price)), D("4"))
    assert converted.state == "tradable"
    assert converted.open == D(price)
    assert converted.available_at is None


def test_zero_volume_blocks_without_fabricating_an_open_or_erasing_close():
    converted = dataset.historical_bar(synthetic_bar(volume=D(0)), D("4"))
    assert converted.state == "zero_volume"
    assert converted.open is None
    assert converted.close == D("4")


def test_source_check_accepts_only_local_test_contract_not_a_real_approval(test_source_contract):
    # Proves later negative cases reach the source seal branch. No persistence follows.
    assert dataset._source_bar(synthetic_bar(), CUTOFF) is None


def test_production_source_check_rejects_test_identity_without_registration():
    with pytest.raises(BacktestConflict, match="REVIEWED_SOURCE_MISMATCH"):
        dataset._source_bar(synthetic_bar(), CUTOFF)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("instrument_id", "TEST:OTHER"),
        ("data_mode", "fixture"),
        ("source_id", "test-unreviewed-source"),
        ("normalization_version", "test-other/v1"),
        ("price_basis", "adjusted"),
        ("currency", "USD"),
        ("volume_unit", "lot"),
        ("source_published_at", datetime(2026, 2, 2, 9, 30, tzinfo=UTC)),
        ("received_at", RECEIVED + timedelta(hours=1)),
        ("received_at", datetime(2026, 2, 2, 9, 29, tzinfo=UTC)),
        ("completed_at", datetime(2026, 2, 2, 9, 31, tzinfo=UTC)),
        ("content_hash", "c" * 64),
        ("id", "d" * 64),
    ],
)
def test_source_identity_receipt_completion_and_seal_mismatches_fail_closed(
    test_source_contract, field, value
):
    bar = synthetic_bar()
    setattr(bar, field, value)
    with pytest.raises(BacktestConflict):
        dataset._source_bar(bar, CUTOFF)


@pytest.mark.parametrize("raw_hash", [None, "", "b" * 63, "z" * 64, "B" * 64])
def test_missing_or_malformed_raw_hash_never_becomes_an_authorized_digest(
    test_source_contract, raw_hash
):
    bar = synthetic_bar()
    bar.raw_hash = raw_hash
    with pytest.raises(BacktestConflict):
        dataset._source_bar(bar, CUTOFF)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("evidence_hash", "e" * 64),
        ("identity_verified", False),
        ("usage_verified", False),
        ("units_verified", False),
        ("completion_verified", False),
        ("reviewed_at", "2026-10-12T00:00:00+00:00"),
        ("covered_start", "2026-02-03"),
        ("covered_end", "2026-02-01"),
        ("evidence_refs", []),
    ],
)
def test_unapproved_or_incomplete_source_evidence_cannot_authorize_prices(
    test_source_contract, field, value
):
    bar = synthetic_bar()
    bar.source_evidence[field] = value
    with pytest.raises((BacktestConflict, ValidationError)):
        dataset._source_bar(bar, CUTOFF)


@pytest.mark.parametrize("source_evidence", [{}, None])
def test_missing_source_evidence_is_rejected_before_any_registration(
    test_source_contract, source_evidence
):
    bar = synthetic_bar()
    bar.source_evidence = source_evidence
    with pytest.raises((BacktestConflict, ValidationError)):
        dataset._source_bar(bar, CUTOFF)


def test_mutating_a_price_after_sealing_is_rejected_even_inside_same_profile(test_source_contract):
    bar = synthetic_bar()
    bar.close = D("4.001")
    with pytest.raises(BacktestConflict, match="SEALED_INPUT_MISMATCH"):
        dataset._source_bar(bar, CUTOFF)
