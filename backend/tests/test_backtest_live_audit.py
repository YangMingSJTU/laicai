"""Synthetic positive/negative checks for the independent sealed-bar audit oracle."""

import ast
import inspect
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal, Inexact, localcontext

import backtest_live_audit
import pytest
from backtest_live_audit import AuditUnsupported, audit_dual_ma_price_only
from test_backtest_engine import make_input

from laicai.research.backtest.engine import report_to_dict, run_backtest

D = Decimal


def test_independent_oracle_has_only_standard_library_imports_and_no_production_finance_calls():
    tree = ast.parse(inspect.getsource(backtest_live_audit))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module.split(".")[0])
    assert names == {"hashlib", "json", "dataclasses", "datetime", "decimal"}


@pytest.fixture
def completed():
    spec = make_input(("10", "10", "12", "11", "9", "8", "10", "12", "10"), manual=False)
    spec = replace(
        spec,
        rules=replace(
            spec.rules,
            slippage_bps=D("7"),
            minimum_fee=D("5"),
            buy_tax_rate=D("0.0003"),
            sell_tax_rate=D("0.001"),
            participation=D("0.0002"),
            cash_buffer=D("100"),
        ),
    )
    return spec, report_to_dict(run_backtest(spec))


def test_independent_oracle_covers_ma_next_open_fees_liquidity_full_series_and_metrics(completed):
    spec, report = completed
    original = deepcopy(report)
    summary = audit_dual_ma_price_only(spec, report)
    assert summary["source_bar_count"] == 9
    assert summary["series_count"] == summary["decision_count"] == 8
    assert summary["strategy_fills"] > 1
    assert summary["benchmark_fills"] == 1
    assert report == original
    # The final values below are data, not golden values used by the oracle.
    assert summary["strategy_nav"] == report["strategy_metrics"]["nav"]


def test_independent_oracle_uses_explicit_assumed_clock_and_ignores_callers_decimal_context():
    spec = make_input(("10", "10", "12", "11", "9", "8"), manual=False)
    spec = replace(
        spec,
        availability_policy="assume_after_close",
        bars=tuple(replace(bar, available_at=None) for bar in spec.bars),
    )
    report = report_to_dict(run_backtest(spec))
    with localcontext() as context:
        context.prec = 3
        context.traps[Inexact] = True
        assert audit_dual_ma_price_only(spec, report)["benchmark_fills"] == 1


def test_independent_oracle_matches_a_hand_calculated_two_trade_example():
    spec = make_input(("9", "10", "11", "10", "10"), manual=False)
    spec = replace(
        spec,
        strategy=replace(spec.strategy, max_position_weight=D("0.1001")),
        bars=(*spec.bars[:2], replace(spec.bars[2], open=D("10")), *spec.bars[3:]),
    )
    report = report_to_dict(run_backtest(spec))
    summary = audit_dual_ma_price_only(spec, report)
    # Buy 1000 @10 +10 commission, then sell 1000 @10 -10 commission.
    assert summary["strategy_nav"] == "0.9998"
    assert summary["strategy_fills"] == 2
    assert report["strategy_metrics"]["equity"] == "99980.00"
    assert report["strategy_metrics"]["fees"] == "20.00"
    with localcontext() as context:
        context.prec = 40
        assert D(report["strategy_metrics"]["maximum_drawdown"]) == -(D("0.9998") / D("1.0099") - 1)
    # The independently initialized benchmark buys once and retains 1000 shares.
    assert summary["benchmark_nav"] == "0.9999"
    assert summary["benchmark_fills"] == 1


@pytest.mark.parametrize(
    "path,value",
    [
        (("decisions", 1, "target_weight"), "0.8"),
        (("decisions", 1, "history_count"), 0),
        (("strategy_trades", 0, "price"), "1"),
        (("strategy_trades", 0, "commission"), "0"),
        (("strategy_trades", 0, "tax"), "0"),
        (("strategy_trades", 0, "assumed_executed_at"), "2026-01-01T09:00:00+00:00"),
        (("strategy_account", "orders", 0, "request", "historical_volume"), "99999999"),
        (("strategy_account", "orders", 0, "request", "cash_budget"), "0"),
        (("strategy_account", "orders", 0, "liquidity_cap"), "1000000"),
        (("strategy_account", "events", 1, "cost"), "0"),
        (("series", 2, "strategy", "cash"), "100000"),
        (("series", 2, "strategy", "nav"), "1"),
        (("series", 2, "strategy_daily_return"), "0"),
        (("strategy_metrics", "maximum_drawdown"), "0"),
        (("strategy_metrics", "turnover"), "0"),
        (("benchmark_metrics", "fees"), "0"),
        (("return_difference",), "0"),
    ],
)
def test_independent_oracle_rejects_report_corruption_at_precise_field_paths(
    completed, path, value
):
    spec, report = completed
    changed = deepcopy(report)
    target = changed
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(AssertionError):
        audit_dual_ma_price_only(spec, changed)


def test_independent_oracle_detects_omitted_trade_and_different_external_bar(completed):
    spec, report = completed
    missing = deepcopy(report)
    missing["strategy_trades"].pop()
    with pytest.raises(AssertionError, match="strategy_trades"):
        audit_dual_ma_price_only(spec, missing)
    altered = replace(spec.bars[3], open=spec.bars[3].open + D("0.01"))
    other_spec = replace(spec, bars=(*spec.bars[:3], altered, *spec.bars[4:]))
    with pytest.raises(AssertionError, match="input_hash"):
        audit_dual_ma_price_only(other_spec, report)


def test_independent_oracle_rejects_unsupported_actions_and_benchmark_skip(completed):
    spec, report = completed
    with pytest.raises(AuditUnsupported, match="complete frozen"):
        audit_dual_ma_price_only(
            replace(
                spec,
                corporate_action_coverage=replace(spec.corporate_action_coverage, complete=False),
            ),
            report,
        )
    too_small = replace(spec, rules=replace(spec.rules, max_order_quantity=D("100")))
    skipped = report_to_dict(run_backtest(too_small))
    with pytest.raises(AuditUnsupported, match="benchmark cannot initialize"):
        audit_dual_ma_price_only(too_small, skipped)
