"""Fictional daily-clock research; these results are not real market performance."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from laicai.execution import kernel
from laicai.research.backtest.engine import EXECUTION_CODE_HASH, report_to_dict, run_backtest
from laicai.research.backtest.types import (
    BacktestInput,
    BacktestRejected,
    Coverage,
    FrozenStrategy,
    HistoricalBar,
    Split,
    input_from_dict,
    input_to_dict,
)
from laicai.research.strategies.registry import CODE_HASH

D = Decimal


def make_input(prices=("10", "10", "10", "11", "11"), *, manual=True):
    sessions = tuple(
        kernel.Session(
            datetime(2026, 1, 1, 9, tzinfo=UTC) + timedelta(days=index),
            datetime(2026, 1, 1, 15, tzinfo=UTC) + timedelta(days=index),
        )
        for index in range(len(prices))
    )
    start = sessions[1].closes_at + timedelta(minutes=30)
    end = sessions[-1].closes_at + timedelta(minutes=30)
    calendar = kernel.Calendar(
        sessions,
        sessions[0].opens_at - timedelta(days=1),
        end + timedelta(days=1),
        sessions[0].opens_at - timedelta(days=1),
    )
    coverage = Coverage(True, calendar.covers_from, calendar.covers_through, "a" * 64)
    bars = tuple(
        HistoricalBar(
            session.opens_at,
            D(price),
            D(price) + 1,
            D(price) - 1,
            D(price),
            D("1000000"),
            session.closes_at + timedelta(minutes=30),
            datetime(2026, 9, 16, tzinfo=UTC),
            f"{index:064x}",
            "tradable",
        )
        for index, (session, price) in enumerate(zip(sessions, prices, strict=True))
    )
    rules = kernel.Rules(
        "CNY",
        D("100"),
        D("0.01"),
        D("0.001"),
        D("0.001"),
        D("0"),
        D("0"),
        D("0"),
        D("0"),
        D("0.01"),
        D("0.1"),
        D("0"),
    )
    strategy = FrozenStrategy(
        "fixture-release",
        "fixture:manual" if manual else "dual-ma",
        () if manual else (("fast_period", 1), ("slow_period", 2)),
        "b" * 64 if manual else CODE_HASH,
        D("1"),
        D("0"),
        2,
    )
    return BacktestInput(
        "fixture-dataset",
        "c" * 64,
        EXECUTION_CODE_HASH,
        "fixture",
        "TEST:BACKTEST",
        "CNY",
        start,
        end,
        D("100000"),
        D("10010"),
        strategy,
        calendar,
        bars,
        rules,
        coverage,
        coverage,
        (),
        (),
        "strict",
        30,
    )


def fixed_decisions(strategy, closes):
    return {2: D("0.1001"), 4: D("0")}.get(len(closes))


def test_order_limit_exact_boundary_preserves_economics_but_freezes_new_report_identity():
    spec = make_input()
    unbounded = run_backtest(spec, fixture_evaluator=fixed_decisions)
    bounded = run_backtest(
        replace(spec, rules=replace(spec.rules, max_order_quantity=D("1000"))),
        fixture_evaluator=fixed_decisions,
    )
    assert bounded.strategy_metrics == unbounded.strategy_metrics
    assert bounded.benchmark_metrics == unbounded.benchmark_metrics
    assert bounded.input_hash != unbounded.input_hash
    assert bounded.report_hash != unbounded.report_hash
    assert [order.request.quantity for order in bounded.strategy_account.orders] == [
        D("1000"),
        D("1000"),
    ]
    assert bounded.benchmark_account.orders[0].request.quantity == D("1000")


def test_order_limit_excess_is_an_explicit_strategy_skip_and_incomplete_benchmark():
    spec = make_input()
    result = run_backtest(
        replace(spec, rules=replace(spec.rules, max_order_quantity=D("900"))),
        fixture_evaluator=fixed_decisions,
    )
    assert result.decisions[0].target_weight == D("0.1001")
    assert result.decisions[0].reason_code == "ORDER_QUANTITY_LIMIT_EXCEEDED"
    assert result.decisions[0].order_id is None
    assert result.strategy_account.orders == result.benchmark_account.orders == ()
    assert kernel.project(result.strategy_account).frozen == 0
    assert kernel.project(result.benchmark_account).frozen == 0
    assert result.strategy_metrics.fill_count == result.benchmark_metrics.fill_count == 0
    assert not any(event.kind == "order_accepted" for event in result.strategy_account.events)
    assert not any(event.kind == "order_accepted" for event in result.benchmark_account.events)
    assert result.strategy_metrics.complete and not result.benchmark_metrics.complete
    assert "BENCHMARK_NOT_STARTED:ORDER_QUANTITY_LIMIT_EXCEEDED" in result.warnings
    assert result.return_difference is None
    assert result.status == "incomplete"


def test_order_limit_also_skips_a_sell_after_a_whole_lot_split_without_truncation():
    spec = make_input(("10", "10", "10", "5", "5"))
    split = Split(
        "doubled-holding", D("2"), spec.calendar.sessions[3].opens_at, spec.start_at, spec.end_at
    )
    result = run_backtest(
        replace(spec, rules=replace(spec.rules, max_order_quantity=D("1000")), splits=(split,)),
        fixture_evaluator=fixed_decisions,
    )
    exit_decision = next(decision for decision in result.decisions if decision.target_weight == 0)
    assert exit_decision.reason_code == "ORDER_QUANTITY_LIMIT_EXCEEDED"
    assert exit_decision.order_id is None
    assert len(result.strategy_account.orders) == result.strategy_metrics.fill_count == 1
    assert result.strategy_account.orders[0].request.side == "buy"
    assert kernel.project(result.strategy_account).position(spec.instrument_id).quantity == D(
        "2000"
    )
    assert kernel.project(result.strategy_account).frozen == 0


def test_shared_ledger_exact_prd_nav_not_a_price_return_curve():
    result = run_backtest(make_input(), fixture_evaluator=fixed_decisions)
    assert result.status == "completed"
    assert [point.strategy.nav for point in result.series] == [
        D("1"),
        D("0.9999"),
        D("1.0099"),
        D("1.00979"),
    ]
    assert result.strategy_metrics.equity == D("100979")
    assert result.strategy_metrics.nav == result.series[-1].strategy.nav
    assert (
        result.strategy_metrics.cumulative_return
        == result.series[-1].strategy.cumulative_return
        == D("0.00979")
    )
    assert result.strategy_metrics.fees == 21
    assert result.strategy_metrics.fill_count == result.strategy_metrics.order_count == 2
    assert result.benchmark_metrics.fill_count == 1
    assert result.benchmark_metrics.nav == D("1.0099")
    assert kernel.project(result.strategy_account).position("TEST:BACKTEST").quantity == 0
    assert (
        result.strategy_account.orders[0].session.opens_at
        == make_input().calendar.sessions[2].opens_at
    )
    assert (
        result.strategy_account.orders[0].request.submitted_at
        < result.strategy_account.orders[0].cutoff_at
    )
    assert result.strategy_metrics.maximum_drawdown == D(
        "0.0001089216754134072680463412219031587286"
    )


def test_independent_benchmark_starts_without_bullish_strategy_signal():
    result = run_backtest(make_input(), fixture_evaluator=lambda strategy, closes: D("0"))
    assert result.strategy_metrics.fill_count == 0
    assert result.strategy_metrics.nav == 1
    assert result.benchmark_metrics.fill_count == 1
    assert result.benchmark_account.orders[0].request.decision_at == make_input().start_at
    assert result.benchmark_metrics.nav == D("1.0099")


def test_registered_algorithm_contract_and_frozen_hash():
    result = run_backtest(make_input(manual=False))
    assert result.decisions[0].target_weight == 0
    assert result.decisions[2].target_weight == 1
    assert result.strategy_metrics.fill_count == 1
    spec = make_input(manual=False)
    with pytest.raises(BacktestRejected, match="STRATEGY_VERSION_MISMATCH"):
        run_backtest(replace(spec, strategy=replace(spec.strategy, code_hash="f" * 64)))
    with pytest.raises(BacktestRejected, match="EXECUTION_VERSION_MISMATCH"):
        run_backtest(replace(spec, execution_code_hash="f" * 64))


def test_same_frozen_input_produces_byte_identical_report_and_event_replay():
    spec = make_input()
    one = run_backtest(spec, fixture_evaluator=fixed_decisions)
    two = run_backtest(input_from_dict(input_to_dict(spec)), fixture_evaluator=fixed_decisions)
    assert one == two
    assert report_to_dict(one) == report_to_dict(two)
    assert json.loads(one.manifest_json)["input"] == input_to_dict(spec)
    rebuilt = replace(one.strategy_account, events=tuple(one.strategy_account.events))
    assert kernel.project(rebuilt) == kernel.project(one.strategy_account)
    assert report_to_dict(one)["strategy_metrics"]["nav"] == "1.00979"


def test_future_ohlcv_does_not_choose_current_orders_or_past_decisions():
    spec = make_input()
    original = run_backtest(spec, fixture_evaluator=fixed_decisions)
    future = replace(spec.bars[2], high=D("999"), low=D("1"), close=D("12"), volume=D("99999999"))
    changed = run_backtest(
        replace(spec, bars=(*spec.bars[:2], future, *spec.bars[3:])),
        fixture_evaluator=fixed_decisions,
    )
    first = original.strategy_account.orders[0]
    other = changed.strategy_account.orders[0]
    assert (first.request.quantity, first.request.cash_budget, first.liquidity_cap) == (
        other.request.quantity,
        other.request.cash_budget,
        other.liquidity_cap,
    )
    assert first.request.historical_volume == spec.bars[1].volume
    assert original.decisions[0].history_hash == changed.decisions[0].history_hash
    assert first.execution_price == other.execution_price


def test_future_availability_is_not_used_and_does_not_compress_sample_gap():
    spec = make_input()
    late = replace(spec.bars[3], available_at=spec.end_at + timedelta(days=1))
    result = run_backtest(
        replace(spec, bars=(*spec.bars[:3], late, spec.bars[4])), fixture_evaluator=fixed_decisions
    )
    assert result.decisions[2].history_count == 0
    assert result.decisions[2].target_weight is None
    assert result.series[2].strategy.nav is None
    assert result.strategy_metrics.maximum_drawdown is None
    assert result.return_difference is None


def test_unknown_historical_availability_is_explicit_limited_policy_not_a_fake_capture():
    spec = make_input()
    unknown = tuple(replace(bar, available_at=None) for bar in spec.bars)
    with pytest.raises(BacktestRejected, match="HISTORICAL_AVAILABILITY_UNKNOWN"):
        run_backtest(replace(spec, bars=unknown), fixture_evaluator=fixed_decisions)
    spec = replace(spec, bars=unknown, availability_policy="assume_after_close")
    result = run_backtest(spec, fixture_evaluator=fixed_decisions)
    assert result.research_quality == "limited"
    assert "HISTORICAL_AVAILABILITY_ASSUMED_AFTER_CLOSE" in result.warnings
    manifest = json.loads(result.manifest_json)
    assert manifest["input"]["bars"][0]["available_at"] is None
    assert manifest["input"]["bars"][0]["captured_at"] == "2026-09-16T00:00:00+00:00"
    assert result.strategy_metrics.nav == D("1.00979")


def test_missing_open_remains_pending_and_missing_close_is_not_zero():
    spec = make_input()
    missing = replace(spec.bars[2], open=None, state="missing", close=None)
    result = run_backtest(
        replace(spec, bars=(*spec.bars[:2], missing, *spec.bars[3:])),
        fixture_evaluator=fixed_decisions,
    )
    assert result.status == "incomplete"
    assert result.strategy_account.orders[0].status == "pending"
    assert kernel.project(result.strategy_account).frozen == D("10010")
    assert result.series[1].strategy.equity is None
    assert result.strategy_metrics.maximum_drawdown is None
    assert result.return_difference is None


@pytest.mark.parametrize("state", ["suspended", "zero_volume", "price_limit_blocked"])
def test_explicit_nonexecution_releases_reservation_instead_of_pending(state):
    spec = make_input()
    no_fill = replace(spec.bars[2], open=None, state=state)
    result = run_backtest(
        replace(spec, bars=(*spec.bars[:2], no_fill, *spec.bars[3:])),
        fixture_evaluator=fixed_decisions,
    )
    assert result.strategy_account.orders[0].status == "cancelled"
    assert result.strategy_account.orders[0].reason == state
    assert kernel.project(result.strategy_account).frozen == 0
    assert result.strategy_metrics.nav == 1


def test_partial_fill_uses_previous_day_volume_and_cancels_remainder():
    spec = make_input()
    shallow = replace(spec.bars[1], volume=D("2500"))
    result = run_backtest(
        replace(spec, bars=(spec.bars[0], shallow, *spec.bars[2:])),
        fixture_evaluator=fixed_decisions,
    )
    order = result.strategy_account.orders[0]
    assert order.liquidity_cap == 200
    assert order.filled_quantity == 200
    assert order.cancelled_quantity == 800
    assert order.status == "partial_cancelled"


def test_rule_calendar_and_corporate_action_coverage_are_not_guessed():
    spec = make_input()
    with pytest.raises(BacktestRejected, match="EXECUTION_RULE_COVERAGE_REQUIRED"):
        run_backtest(
            replace(spec, rules_coverage=replace(spec.rules_coverage, complete=False)),
            fixture_evaluator=fixed_decisions,
        )
    with pytest.raises(BacktestRejected, match="EXECUTION_CALENDAR_COVERAGE_REQUIRED"):
        run_backtest(
            replace(
                spec,
                calendar=replace(
                    spec.calendar,
                    covers_from=spec.start_at + timedelta(seconds=1),
                    sessions=spec.calendar.sessions[2:],
                ),
            ),
            fixture_evaluator=fixed_decisions,
        )
    result = run_backtest(
        replace(
            spec, corporate_action_coverage=replace(spec.corporate_action_coverage, complete=False)
        ),
        fixture_evaluator=fixed_decisions,
    )
    assert result.status == "incomplete"
    assert result.strategy_metrics.nav is None
    assert result.strategy_account.orders == ()


def test_dividend_record_receivable_payment_affect_strategy_and_independent_benchmark_once():
    spec = make_input(("10", "10", "10", "9", "9", "9"))
    terms = kernel.Dividend(
        "dividend",
        spec.instrument_id,
        spec.currency,
        spec.calendar.sessions[2].closes_at + timedelta(hours=1),
        spec.calendar.sessions[3].opens_at,
        spec.calendar.sessions[4].opens_at,
        spec.start_at,
        D("1"),
        D("0"),
        D("0.01"),
    )
    result = run_backtest(
        replace(spec, dividends=(terms,)),
        fixture_evaluator=lambda strategy, closes: D("0.1001") if len(closes) == 2 else None,
    )
    assert result.status == "completed"
    assert result.series[2].strategy.receivables == 1000
    assert result.series[2].strategy.cash == 89990
    assert result.series[3].strategy.receivables == 0
    assert result.series[3].strategy.cash == 90990
    assert result.strategy_metrics.nav == result.benchmark_metrics.nav == D("0.9999")
    assert (
        len([event for event in result.strategy_account.events if event.kind == "dividend_payment"])
        == 1
    )


def test_split_changes_units_not_equity_for_both_independent_accounts():
    spec = make_input(("10", "10", "10", "5", "5"))
    split = Split("split", D("2"), spec.calendar.sessions[3].opens_at, spec.start_at, spec.end_at)
    result = run_backtest(
        replace(spec, splits=(split,)),
        fixture_evaluator=lambda strategy, closes: D("0.1001") if len(closes) == 2 else None,
    )
    assert result.status == "completed"
    assert kernel.project(result.strategy_account).position(spec.instrument_id).quantity == 2000
    assert kernel.project(result.strategy_account).position(spec.instrument_id).cost == 10010
    assert result.strategy_metrics.nav == result.benchmark_metrics.nav == D("0.9999")


def test_split_with_unconfirmed_order_downgrades_instead_of_guessing_share_units():
    spec = make_input()
    split = Split("split", D("2"), spec.calendar.sessions[2].opens_at, spec.start_at, spec.end_at)
    result = run_backtest(replace(spec, splits=(split,)), fixture_evaluator=fixed_decisions)
    assert result.status == "incomplete"
    assert "SPLIT_ORDER_CONFLICT:split" in result.warnings
    assert result.strategy_account.orders[0].status == "pending"
    assert result.strategy_metrics.nav is None


def test_cancellation_returns_partial_report_not_fake_completion():
    spec = make_input()
    checks = iter([False, False, True])
    result = run_backtest(spec, cancelled=lambda: next(checks), fixture_evaluator=fixed_decisions)
    assert result.status == "cancelled"
    assert len(result.series) == 2
    assert result.strategy_metrics.maximum_drawdown is None
    assert result.return_difference is None
    immediately = run_backtest(spec, cancelled=lambda: True, fixture_evaluator=fixed_decisions)
    assert immediately.status == "cancelled" and len(immediately.series) == 1


@pytest.mark.parametrize(
    "key,value",
    [
        ("initial_cash", "NaN"),
        ("initial_cash", 100000.0),
        ("initial_cash", "-1"),
        ("initial_cash", "1.0000000000001"),
        ("start_at", "2026-01-01T00:00:00"),
        ("unexpected", True),
        ("calendar", None),
    ],
)
def test_json_input_rejects_unknown_fields_invalid_numbers_and_naive_times(key, value):
    payload = input_to_dict(make_input())
    payload[key] = value
    with pytest.raises(BacktestRejected):
        input_from_dict(payload)


def test_custom_evaluator_is_fixture_only_and_weights_are_checked():
    spec = make_input()
    with pytest.raises(BacktestRejected, match="CUSTOM_EVALUATOR_FIXTURE_ONLY"):
        run_backtest(
            replace(spec, data_mode="real", instrument_id="XSHG:510300"),
            fixture_evaluator=fixed_decisions,
        )
    for bad in (D("-1"), D("1.1"), D("NaN"), 1.0):
        with pytest.raises(BacktestRejected, match="INVALID_TARGET_WEIGHT"):
            run_backtest(spec, fixture_evaluator=lambda strategy, closes, value=bad: value)


def test_input_calendar_missing_day_and_before_close_availability_are_rejected():
    spec = make_input()
    with pytest.raises(BacktestRejected, match="BAR_SESSION_MISMATCH"):
        run_backtest(
            replace(spec, calendar=replace(spec.calendar, sessions=spec.calendar.sessions[1:])),
            fixture_evaluator=fixed_decisions,
        )
    early = replace(spec.bars[0], available_at=spec.calendar.sessions[0].opens_at)
    with pytest.raises(BacktestRejected, match="DAILY_BAR_AVAILABLE_BEFORE_CLOSE"):
        run_backtest(replace(spec, bars=(early, *spec.bars[1:])), fixture_evaluator=fixed_decisions)


def test_later_corporate_action_knowledge_does_not_change_earlier_orders():
    spec = make_input()
    split = Split(
        "late",
        D("2"),
        spec.calendar.sessions[3].opens_at,
        spec.calendar.sessions[4].opens_at,
        spec.end_at,
    )
    result = run_backtest(replace(spec, splits=(split,)), fixture_evaluator=fixed_decisions)
    assert len(result.strategy_account.orders) == 2
    assert result.strategy_account.orders[1].request.submitted_at < split.available_at
    assert result.strategy_account.orders[1].status == "pending"
    issues = [event for event in result.strategy_account.events if event.kind == "integrity_issue"]
    assert issues[0].booked_at == split.available_at
    assert result.status == "incomplete"


def test_dividend_payment_after_close_changes_only_the_next_daily_cash():
    spec = make_input(("10", "10", "10", "9", "9", "9"))
    dividend = kernel.Dividend(
        "after-close",
        spec.instrument_id,
        spec.currency,
        spec.calendar.sessions[2].closes_at + timedelta(hours=1),
        spec.calendar.sessions[3].opens_at,
        spec.calendar.sessions[4].closes_at + timedelta(minutes=10),
        spec.start_at,
        D("1"),
        D("0"),
        D("0.01"),
    )
    result = run_backtest(
        replace(spec, dividends=(dividend,)),
        fixture_evaluator=lambda strategy, closes: D("0.1001") if len(closes) == 2 else None,
    )
    assert result.status == "completed"
    assert result.series[3].strategy.cash == 89990
    assert result.series[3].strategy.receivables == 1000
    assert result.series[4].strategy.cash == 90990
    assert result.series[4].strategy.receivables == 0


def test_report_exposes_decimal_positions_trades_and_same_series_summary():
    result = run_backtest(make_input(), fixture_evaluator=fixed_decisions)
    assert result.strategy_positions == ()
    assert result.benchmark_positions[0].average_cost == D("10.01")
    assert [trade.commission for trade in result.strategy_trades] == [D("10"), D("11")]
    assert all(trade.assumed_executed_at < trade.confirmed_at for trade in result.strategy_trades)
    assert report_to_dict(result)["strategy_trades"][0]["quantity"] == "1000"
    assert result.strategy_metrics.nav == result.series[-1].strategy.nav


def test_explicit_slippage_and_costs_change_real_fills_and_equity():
    spec = make_input()
    rules = replace(
        spec.rules, buy_fee_rate=D("0.01"), sell_fee_rate=D("0.01"), slippage_bps=D("10")
    )
    result = run_backtest(replace(spec, rules=rules), fixture_evaluator=fixed_decisions)
    assert result.strategy_trades[0].price == D("10.01")
    assert result.strategy_trades[0].quantity == 900
    assert result.strategy_metrics.fees > 21
    assert result.strategy_metrics.nav < D("1.00979")


def test_registered_momentum_uses_past_closes_and_same_execution_contract():
    spec = make_input(manual=False)
    strategy = replace(
        spec.strategy,
        algorithm_id="price-momentum",
        parameters=(("lookback", 1), ("threshold_ratio", "0.01")),
    )
    result = run_backtest(replace(spec, strategy=strategy))
    assert result.decisions[0].target_weight == 0
    assert result.decisions[2].target_weight == 1
    assert result.strategy_metrics.order_count == 1


def test_report_stops_at_final_daily_confirmation_not_later_knowledge():
    spec = make_input()
    later = spec.end_at + timedelta(hours=1)
    split = Split("late-outside-report", D("2"), spec.calendar.sessions[-1].opens_at, later, later)
    result = run_backtest(
        replace(spec, end_at=later, splits=(split,)), fixture_evaluator=fixed_decisions
    )
    assert result.status == "completed"
    assert result.strategy_account.issues == ()
    assert result.strategy_metrics.nav == D("1.00979")
    assert result.series[-1].known_at == spec.end_at


def test_registry_rejection_uses_stable_backtest_error_contract():
    spec = make_input(manual=False)
    with pytest.raises(BacktestRejected, match="ALGORITHM_NOT_REGISTERED"):
        run_backtest(replace(spec, strategy=replace(spec.strategy, algorithm_id="other")))
    with pytest.raises(BacktestRejected, match="PERIODS_INVALID"):
        run_backtest(
            replace(
                spec,
                strategy=replace(
                    spec.strategy, parameters=(("fast_period", 2), ("slow_period", 1))
                ),
            )
        )


def test_whole_share_split_that_creates_odd_lot_cannot_pretend_to_fully_exit():
    spec = make_input(("10", "10", "10", "66.67", "66.67"))
    split = Split(
        "odd-lot", D("0.15"), spec.calendar.sessions[3].opens_at, spec.start_at, spec.end_at
    )
    result = run_backtest(replace(spec, splits=(split,)), fixture_evaluator=fixed_decisions)
    assert result.status == "incomplete"
    assert "UNSUPPORTED_ODD_LOT" in result.warnings
    assert result.strategy_positions[0].quantity == 150


def test_missing_prior_liquidity_is_not_reported_as_unrestricted_research():
    spec = make_input()
    bars = tuple(
        replace(bar, volume=None) if index == 3 else bar for index, bar in enumerate(spec.bars)
    )
    result = run_backtest(replace(spec, bars=bars), fixture_evaluator=fixed_decisions)
    assert result.research_quality == "limited"
    assert "PRIOR_PRICE_OR_LIQUIDITY_MISSING" in result.warnings
    assert result.strategy_metrics.fill_count == 1


def test_action_published_at_same_clock_as_fill_is_checked_before_confirmation():
    spec = make_input()
    split = Split(
        "late-with-close", D("2"), spec.calendar.sessions[3].opens_at, spec.end_at, spec.end_at
    )
    result = run_backtest(replace(spec, splits=(split,)), fixture_evaluator=fixed_decisions)
    assert result.status == "incomplete"
    assert result.strategy_account.orders[1].status == "pending"
    assert result.strategy_metrics.fill_count == 1
