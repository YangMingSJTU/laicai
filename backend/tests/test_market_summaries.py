"""Pure list-quote precision, full ETF seals and stock saved-receipt boundaries."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import localcontext

import pytest
from market_summaries_test_support import example
from market_summaries_test_support import no_external_resources as no_external_resources

from laicai.market import summaries
from laicai.market.summary_contract import compare


def read(monkeypatch, case):
    monkeypatch.setattr(summaries, "configured_instruments", lambda: case.configured)
    return summaries.load_summaries(case.session, checked_at=case.now)


@pytest.mark.parametrize(
    "price,reference,change,percent,direction",
    [
        ("101", "100", "1", "1.00", "up"),
        ("100", "100", "0", "0.00", "flat"),
        ("99", "100", "-1", "-1.00", "down"),
        ("100.0000000001", "100", "0.0000000001", "0.00", "up"),
        ("99.9999999999", "100", "-0.0000000001", "0.00", "down"),
        ("20001", "20000", "1", "0.01", "up"),
        ("19999", "20000", "-1", "-0.01", "down"),
        (
            "999999999999999999.9999999999",
            "0.0000000001",
            "999999999999999999.9999999998",
            "999999999999999999999999999800.00",
            "up",
        ),
    ],
)
def test_integer_rational_percent_is_exact_even_under_small_decimal_context(
    price, reference, change, percent, direction
):
    with localcontext() as context:
        context.prec = 2
        result = compare(price, reference, basis="source_preclose", reference_date=None)
    assert (result.change, result.change_percent, result.direction) == (change, percent, direction)


@pytest.mark.parametrize(
    "value",
    [True, 1, 1.0, "01", "+1", "1.0", "1e2", "NaN", "0.00000000001", "1000000000000000000", "0"],
)
def test_bad_prices_never_coerce_or_round(value):
    with pytest.raises(ValueError):
        compare(value, "100", basis="source_preclose", reference_date=None)


def test_two_independent_quotes_have_exact_keys_and_no_permission_or_strategy_fields(monkeypatch):
    case = example()
    before = deepcopy(
        (vars(case.snapshot), vars(case.calendar), vars(case.observation), vars(case.receipt))
    )
    value = read(monkeypatch, case)
    assert set(value) == {"contract", "checked_at", "expires_at", "items"}
    assert value["contract"] == "market-summaries/v1"
    assert datetime.fromisoformat(value["expires_at"]) == case.now + timedelta(seconds=60)
    etf, stock = value["items"]
    for item in value["items"]:
        assert set(item) == {"instrument", "availability", "reason_code", "quote", "quality"}
        assert set(item["instrument"]) == {
            "id",
            "symbol",
            "venue",
            "name",
            "asset_type",
            "currency",
            "timezone",
        }
        assert set(item["quote"]) == {
            "price",
            "price_basis",
            "unit",
            "trading_date",
            "completed_at",
            "received_at",
            "source_published_at",
            "recorded_at",
            "trade_status",
            "comparison",
            "anchors",
        }
    assert etf["quote"]["price"] == "102"
    assert etf["quote"]["comparison"]["basis"] == "prior_completed_close"
    assert etf["quote"]["comparison"]["reference_date"] == "2026-08-01"
    assert etf["quote"]["unit"] == "fund_unit"
    assert etf["quote"]["recorded_at"] is etf["quote"]["trade_status"] is None
    assert stock["quote"]["price"] == "101"
    assert stock["quote"]["comparison"]["reference_price"] == "100"
    assert stock["quote"]["comparison"]["reference_date"] is None
    assert stock["quote"]["comparison"]["basis"] == "source_preclose"
    assert stock["quote"]["unit"] == "share"
    assert stock["quote"]["completed_at"] is stock["quote"]["source_published_at"] is None
    assert stock["quote"]["trade_status"] == "trading"
    assert (
        vars(case.snapshot),
        vars(case.calendar),
        vars(case.observation),
        vars(case.receipt),
    ) == before
    assert all("FOR UPDATE" not in str(query) for query in case.queries)


def test_normal_ma_unavailable_does_not_reject_one_completed_quote(monkeypatch):
    case = example(count=1, stock=False)
    assert case.observation.status == "unavailable"
    case.now = case.observation.observed_at + timedelta(seconds=1)
    value = read(monkeypatch, case)
    item = value["items"][0]
    assert item["availability"] == "ready"
    assert item["quote"]["price"] == "101"
    assert item["quote"]["comparison"] is item["quote"]["anchors"]["previous_bar_id"] is None


def test_same_stock_preclose_is_not_replaced_with_previous_bar_close(monkeypatch):
    case = example()
    assert case.daily.payload["rows"][-2]["close"] == "101"
    comparison = read(monkeypatch, case)["items"][1]["quote"]["comparison"]
    assert comparison["reference_price"] == "100"
    assert comparison["change_percent"] == "1.00"


def test_calendar_completion_boundary_not_midnight_controls_quality_and_expiry(monkeypatch):
    case = example(count=1, stock=False)
    case.now = datetime(2026, 8, 2, 7, 29, 45, tzinfo=UTC)
    before = read(monkeypatch, case)
    assert before["items"][0]["quality"]["status"] == "latest_completed"
    assert before["expires_at"] == "2026-08-02T07:30:00Z"
    case.now += timedelta(seconds=15)
    after = read(monkeypatch, case)
    assert after["items"][0]["quality"] == {
        "status": "older_snapshot",
        "reason_code": "LATER_COMPLETED_SESSION",
    }


def test_calendar_coverage_end_has_independent_quality_and_expiry(monkeypatch):
    case = example(stock=False)
    case.now = datetime(2026, 8, 31, 15, 59, 45, tzinfo=UTC)
    value = read(monkeypatch, case)
    assert value["expires_at"] == "2026-08-31T16:00:00Z"
    case.now += timedelta(seconds=15)
    value = read(monkeypatch, case)
    assert value["items"][0]["quality"] == {
        "status": "older_snapshot",
        "reason_code": "CALENDAR_COVERAGE_ENDED",
    }


def test_entire_batch_uses_one_clock_sample_after_rr_snapshot_identity(monkeypatch):
    case = example()
    monkeypatch.setattr(summaries, "configured_instruments", lambda: case.configured)
    calls = []

    def clock():
        assert [query[1] for query in case.queries] == [
            "SELECT current_database()",
            "SELECT version_num FROM alembic_version",
        ]
        calls.append(True)
        return case.now

    monkeypatch.setattr(summaries, "utc_now", clock)
    value = summaries.load_summaries(case.session)
    assert calls == [True]
    assert value["checked_at"] == case.now.isoformat().replace("+00:00", "Z")


def test_both_normal_registered_uncollected_are_null_not_zero(monkeypatch):
    case = example(stock=False)
    case.observation = None
    for item in read(monkeypatch, case)["items"]:
        assert item["availability"] == "not_collected" and item["quote"] is None
        assert item["reason_code"] == "MARKET_SUMMARY_NOT_COLLECTED"
        assert item["quality"] == {"status": "unavailable", "reason_code": "NOT_COLLECTED"}


def test_explicit_capability_withdrawal_has_no_quote(monkeypatch):
    case = example(stock=False)
    case.identities = [
        item.model_copy(
            update={
                "capabilities": {
                    **item.capabilities,
                    "daily_bars": item.capabilities["daily_bars"].model_copy(
                        update={"status": "disabled", "reason_code": "WITHDRAWN"}
                    ),
                }
            }
        )
        for item in case.identities
    ]
    assert all(
        item["availability"] == "not_permitted" and item["quote"] is None
        for item in read(monkeypatch, case)["items"]
    )


def test_existing_stock_receipt_with_initial_capability_reset_is_withdrawn_not_uncollected(
    monkeypatch,
):
    case = example()
    stock = case.identities[1]
    case.identities[1] = stock.model_copy(
        update={
            "capabilities": {
                **stock.capabilities,
                "daily_bars": stock.capabilities["daily_bars"].model_copy(
                    update={
                        "status": "disabled",
                        "reason_code": "STOCK_DAILY_BARS_NOT_APPROVED",
                    }
                ),
            }
        }
    )
    etf, stock = read(monkeypatch, case)["items"]
    assert etf["availability"] == "ready" and etf["quote"]["price"] == "102"
    assert stock["availability"] == "not_permitted" and stock["quote"] is None
    assert stock["quality"] == {"status": "unavailable", "reason_code": "NOT_PERMITTED"}


@pytest.mark.parametrize(
    "change",
    [
        "missing_identity",
        "database",
        "head",
        "orphan",
        "stock_orphan",
        "missing_snapshot",
        "missing_calendar",
        "future",
        "mode",
        "instrument",
        "input",
        "snapshot_id",
        "observation_id",
        "kind",
        "quality",
        "bool_count",
        "position",
        "bool_position",
        "duplicate",
        "missing_member",
        "bar_hash",
        "bar_future",
        "source",
        "stock_receipt",
        "stock_fact",
        "stock_future",
    ],
)
def test_bad_latest_or_any_broken_anchor_rejects_whole_batch_without_fallback(monkeypatch, change):
    case = example()
    if change == "missing_identity":
        case.identities.pop()
    elif change == "database":
        case.database = "wrong_database"
    elif change == "head":
        case.revision = "0033_stock_profiles"
    elif change == "orphan":
        case.observation, case.orphan = None, True
    elif change == "stock_orphan":
        case.receipt, case.stock_orphan = None, True
    elif change == "missing_snapshot":
        case.snapshot = None
    elif change == "missing_calendar":
        case.calendar = None
    elif change == "future":
        case.observation.observed_at = case.now + timedelta(seconds=1)
    elif change == "mode":
        case.snapshot.data_mode = "real"
    elif change == "instrument":
        case.observation.instrument_id = "TEST:OTHER"
    elif change == "input":
        case.snapshot.input_hash = "a" * 64
    elif change == "snapshot_id":
        case.snapshot.id = "a" * 64
    elif change == "observation_id":
        case.observation.id = "a" * 64
    elif change == "kind":
        case.observation.kind = "private"
    elif change == "quality":
        case.snapshot.quality["status"] = "stale"
    elif change == "bool_count":
        case.snapshot.quality["sample_count"] = True
    elif change == "position":
        case.members[0] = (1, case.members[0][1])
    elif change == "bool_position":
        case.members[0] = (False, case.members[0][1])
    elif change == "duplicate":
        case.members[1] = (1, case.members[0][1])
    elif change == "missing_member":
        case.members.pop()
    elif change == "bar_hash":
        case.members[-1][1].content_hash = "a" * 64
    elif change == "bar_future":
        case.members[-1][1].received_at = case.now + timedelta(seconds=1)
    elif change == "source":
        case.members[-1][1].source_evidence["units_verified"] = "true"
    elif change == "stock_receipt":
        case.receipt.id = "a" * 64
    elif change == "stock_fact":
        case.daily.payload["rows"][-1]["close"] = "0"
    elif change == "stock_future":
        case.receipt.recorded_at = case.now + timedelta(seconds=1)
    with pytest.raises((ValueError, TypeError, AttributeError)):
        read(monkeypatch, case)


def test_weekend_uses_calendar_not_civil_age_and_next_boundary_shortens_ttl(monkeypatch):
    case = example()
    case.now = datetime(2026, 10, 23, 9, 29, 45, tzinfo=UTC)
    value = read(monkeypatch, case)
    assert value["items"][1]["quality"] == {
        "status": "older_snapshot",
        "reason_code": "LATER_COMPLETED_SESSION",
    }
    assert value["expires_at"] == "2026-10-23T09:30:00Z"
    # A Saturday with a Friday final fact stays latest; no inferred missing Saturday.
    raw = case.receipt.payload
    from stock_daily_test_support import collection

    from laicai.market.stock_daily_contract import admit, fact_digest, fact_payload, receipt_digest

    started = datetime(2026, 10, 23, 10, tzinfo=UTC)
    raw = collection(started_at=started)
    batch = admit(raw, now=started + timedelta(seconds=3))
    case.receipt.payload = batch.model_dump(mode="json")
    case.receipt.started_at, case.receipt.completed_at, case.receipt.recorded_at = (
        batch.started_at,
        batch.completed_at,
        started + timedelta(seconds=3),
    )
    case.receipt.id = receipt_digest(batch)
    case.daily.payload = fact_payload(batch)
    case.daily.id = case.receipt.snapshot_id = fact_digest(case.daily.payload)
    case.daily.first_receipt_id = case.receipt.id
    for key in ("started_at", "completed_at", "recorded_at"):
        setattr(case.daily, key, getattr(case.receipt, key))
    case.now = datetime(2026, 10, 24, 10, tzinfo=UTC)
    assert read(monkeypatch, case)["items"][1]["quality"] == {
        "status": "latest_completed",
        "reason_code": "LATEST_COMPLETED_SESSION",
    }
