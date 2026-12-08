"""All market/calendar/cost inputs here are fictional offline mechanism fixtures."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, Inexact, localcontext

import pytest

from laicai.execution.kernel import (
    Account,
    Calendar,
    Dividend,
    Event,
    OpenEvidence,
    Price,
    Request,
    Rules,
    Session,
    accrue_dividend,
    apply_split,
    cancel_before_cutoff,
    confirm_open,
    fees_for,
    mark_incomplete,
    next_legal_session,
    pay_dividend,
    project,
    register_dividend,
    set_desired_state,
    submit_buy_and_hold,
    submit_order,
    value_account,
)

D = Decimal
START = datetime(2026, 9, 11, 8, tzinfo=UTC)  # Friday after this fictional market's close.
OPEN = datetime(2026, 9, 14, 1, 30, tzinfo=UTC)
CLOSE = OPEN + timedelta(hours=5, minutes=30)
SECOND_OPEN = OPEN + timedelta(days=1)
SECOND_CLOSE = CLOSE + timedelta(days=1)
INSTRUMENT = "TEST:ASSET"


@pytest.fixture
def rules():
    return Rules(
        currency="CNY",
        lot_size=D("100"),
        tick_size=D("0.01"),
        buy_fee_rate=D("0.001"),
        sell_fee_rate=D("0.001"),
        minimum_fee=D("0"),
        buy_tax_rate=D("0"),
        sell_tax_rate=D("0"),
        slippage_bps=D("0"),
        money_quantum=D("0.01"),
        participation=D("0.1"),
        cash_buffer=D("0"),
    )


@pytest.fixture
def calendar():
    return Calendar(
        (Session(OPEN, CLOSE), Session(SECOND_OPEN, SECOND_CLOSE)),
        START - timedelta(days=1),
        SECOND_CLOSE + timedelta(days=1),
        START,
    )


@pytest.fixture
def account():
    return Account("test-account", "CNY", D("100000"), START)


def request(**changes):
    values = dict(
        order_id="buy-1",
        intent_id="intent-buy-1",
        instrument_id=INSTRUMENT,
        side="buy",
        quantity=D("1000"),
        cash_budget=D("10010"),
        decision_at=START,
        data_available_at=START,
        submitted_at=START + timedelta(minutes=1),
        historical_volume=D("100000"),
        historical_volume_at=START - timedelta(hours=1),
        historical_volume_available_at=START,
    )
    return Request(**(values | changes))


def evidence(price="10", **changes):
    values = dict(
        evidence_id="open-1",
        instrument_id=INSTRUMENT,
        opens_at=OPEN,
        available_at=CLOSE + timedelta(minutes=1),
        state="tradable",
        open_price=D(price) if price is not None else None,
    )
    return OpenEvidence(**(values | changes))


def bought(account, rules, calendar):
    account = submit_order(account, request(), rules, calendar)
    return confirm_open(account, "buy-1", evidence(), CLOSE + timedelta(minutes=2))


@pytest.mark.parametrize(
    "invalid",
    [
        True,
        False,
        1000000,
        1000000.0,
        D("0"),
        D("-100"),
        D("NaN"),
        D("Infinity"),
        D("1000001"),
        D("1e19"),
        D("100.0000000000001"),
    ],
)
def test_max_order_quantity_requires_a_positive_finite_decimal_of_whole_lots(rules, invalid):
    with pytest.raises(ValueError, match="max_order_quantity"):
        replace(rules, max_order_quantity=invalid)


def test_max_order_quantity_is_frozen_and_decimal_context_independent(rules):
    with localcontext() as context:
        context.prec = 3
        context.traps[Inexact] = True
        bounded = replace(rules, max_order_quantity=D("1000000"))
    assert bounded.max_order_quantity == D("1000000")
    with pytest.raises(FrozenInstanceError):
        bounded.max_order_quantity = D("2000000")


@pytest.mark.parametrize("benchmark", [False, True])
def test_buy_and_benchmark_accept_the_exact_limit_and_reject_above_it(rules, calendar, benchmark):
    fresh = Account("TEST:large-account", "CNY", D("1e12"), START)
    bounded = replace(rules, max_order_quantity=D("1000000"))
    submit = submit_buy_and_hold if benchmark else submit_order
    at_limit = request(quantity=D("1000000"), cash_budget=D("10010000"), historical_volume=D("1e8"))
    accepted = submit(fresh, at_limit, bounded, calendar)
    assert accepted.orders[0].request.quantity == D("1000000")
    assert accepted.orders[0].rules == bounded
    assert submit(accepted, at_limit, bounded, calendar) is accepted
    with pytest.raises(ValueError, match="different content"):
        submit(accepted, at_limit, replace(bounded, max_order_quantity=None), calendar)
    over_limit = replace(at_limit, quantity=D("1000100"), historical_volume=D("0"))
    with pytest.raises(ValueError, match="quantity exceeds the frozen maximum order quantity"):
        submit(fresh, over_limit, bounded, calendar)
    assert fresh.orders == fresh.events == ()
    assert project(fresh).frozen == 0


def test_none_does_not_guess_a_market_limit_and_sell_uses_the_same_bound(rules, calendar):
    fresh = Account("TEST:large-account", "CNY", D("1e12"), START)
    assert rules.max_order_quantity is None
    buy = request(quantity=D("1000100"), cash_budget=D("10011001"), historical_volume=D("1e8"))
    accepted = submit_order(fresh, buy, rules, calendar)
    held = confirm_open(accepted, buy.order_id, evidence(), CLOSE + timedelta(minutes=2))
    assert project(held).position(INSTRUMENT).quantity == D("1000100")
    sell = request(
        order_id="sell-large",
        intent_id="intent-sell-large",
        side="sell",
        cash_budget=D("0"),
        quantity=D("1000000"),
        decision_at=CLOSE + timedelta(minutes=3),
        submitted_at=CLOSE + timedelta(minutes=4),
        data_available_at=CLOSE + timedelta(minutes=2),
        historical_volume=D("1e8"),
    )
    bounded = replace(rules, max_order_quantity=D("1000000"))
    sold = submit_order(held, sell, bounded, calendar)
    assert sold.orders[-1].request.quantity == D("1000000")
    before = project(held)
    previous_orders, previous_events = held.orders, held.events
    with pytest.raises(ValueError, match="quantity exceeds the frozen maximum order quantity"):
        submit_order(held, replace(sell, quantity=D("1000100")), bounded, calendar)
    assert project(held) == before
    assert held.orders == previous_orders and held.events == previous_events


def quote(amount="10", at=CLOSE):
    return Price(INSTRUMENT, "CNY", D(amount), at, at + timedelta(minutes=1), "raw")


def valuation(account, amount="10", at=CLOSE):
    return value_account(
        account, (quote(amount, at),), price_at=at, known_at=at + timedelta(hours=1)
    )


def dividend():
    return Dividend(
        "distribution-1",
        INSTRUMENT,
        "CNY",
        CLOSE + timedelta(hours=1),
        SECOND_OPEN,
        SECOND_CLOSE + timedelta(days=1),
        CLOSE,
        D("1"),
        D("0.1"),
        D("0.01"),
    )


def test_prd_exact_cash_cost_and_nav_fixture(account, rules, calendar):
    reserved = submit_order(account, request(), rules, calendar)
    opening = value_account(
        reserved, (), price_at=START + timedelta(minutes=1), known_at=START + timedelta(minutes=1)
    )
    assert opening.equity == D("100000")  # Frozen 10010 is already inside cash.
    assert opening.frozen == D("10010")
    after_buy = confirm_open(reserved, "buy-1", evidence(), CLOSE + timedelta(minutes=2))
    assert project(after_buy).cash == D("89990")
    assert project(after_buy).position(INSTRUMENT).cost == D("10010")
    assert project(after_buy).position(INSTRUMENT).average_cost == D("10.01")
    assert valuation(after_buy).equity == D("99990")
    assert valuation(after_buy).nav == D("0.9999")
    assert valuation(after_buy, "11").equity == D("100990")
    assert valuation(after_buy, "11").nav == D("1.0099")
    sell_request = request(
        order_id="sell-1",
        intent_id="intent-sell-1",
        side="sell",
        cash_budget=D("0"),
        decision_at=CLOSE + timedelta(minutes=3),
        submitted_at=CLOSE + timedelta(minutes=4),
        data_available_at=CLOSE + timedelta(minutes=2),
    )
    accepted = submit_order(after_buy, sell_request, rules, calendar)
    sell_evidence = evidence(
        "11", evidence_id="open-2", opens_at=SECOND_OPEN, available_at=SECOND_CLOSE
    )
    sold = confirm_open(accepted, "sell-1", sell_evidence, SECOND_CLOSE)
    result = value_account(sold, (), price_at=SECOND_CLOSE, known_at=SECOND_CLOSE)
    assert result.cash == result.equity == D("100979")
    assert result.nav == D("1.00979")
    assert result.cumulative_return == D("0.00979")
    assert project(sold).fees == D("21")
    assert project(sold).realized_pnl == D("979")
    assert project(sold).position(INSTRUMENT).quantity == 0
    assert project(sold).position(INSTRUMENT).cost == 0
    assert reserved.events == after_buy.events[:1]  # Earlier snapshots were not mutated.


def test_decimal_context_does_not_change_results(account, rules, calendar):
    with localcontext() as context:
        context.prec = 3
        context.traps[Inexact] = True
        result = bought(account, rules, calendar)
        assert valuation(result).nav == D("0.9999")
        assert project(result).available_cash == D("89990")


@pytest.mark.parametrize("invalid", [D("NaN"), D("Infinity"), D("-1"), 1.0, "100"])
def test_illegal_cash_is_rejected(invalid):
    with pytest.raises(ValueError):
        Account("a", "CNY", invalid, START)


@pytest.mark.parametrize(
    "changes",
    [
        {"quantity": D("0")},
        {"quantity": D("NaN")},
        {"historical_volume": D("-1")},
        {"side": "short"},
        {"cash_budget": D("Infinity")},
        {"data_available_at": START + timedelta(seconds=1)},
        {"submitted_at": START - timedelta(seconds=1)},
        {"historical_volume_at": SECOND_CLOSE},
        {"historical_volume_available_at": SECOND_CLOSE},
        {"submitted_at": START.replace(tzinfo=None)},
    ],
)
def test_invalid_or_future_request_inputs_are_rejected(changes):
    with pytest.raises(ValueError):
        request(**changes)


@pytest.mark.parametrize(
    "changes",
    [
        {"tick_size": D("0")},
        {"lot_size": D("-1")},
        {"slippage_bps": D("10000")},
        {"participation": D("1.1")},
        {"buy_fee_rate": D("NaN")},
        {"minimum_fee": D("-1")},
        {"money_quantum": D("0.05")},
        {"cutoff_minutes": True},
    ],
)
def test_invalid_rules_are_rejected(rules, changes):
    with pytest.raises(ValueError):
        replace(rules, **changes)


def test_calendar_skips_closed_days_but_not_a_missed_cutoff(account, rules, calendar):
    assert next_legal_session(START, calendar).opens_at == OPEN
    cutoff = OPEN - timedelta(minutes=15)
    accepted = submit_order(
        account, request(submitted_at=cutoff - timedelta(microseconds=1)), rules, calendar
    )
    assert accepted.orders[0].session.opens_at == OPEN
    for submitted in (cutoff, OPEN, CLOSE):
        with pytest.raises(ValueError, match="cutoff"):
            submit_order(account, request(submitted_at=submitted), rules, calendar)


def test_no_weekday_fallback_or_unknown_calendar(account, rules, calendar):
    with pytest.raises(ValueError, match="coverage"):
        next_legal_session(SECOND_CLOSE, calendar)
    with pytest.raises(ValueError, match="coverage"):
        next_legal_session(START - timedelta(days=3), calendar)
    with pytest.raises(ValueError, match="available"):
        submit_order(account, request(), rules, replace(calendar, available_at=OPEN))
    with pytest.raises(ValueError):
        replace(calendar, sessions=tuple(reversed(calendar.sessions)))


def test_lot_tick_and_single_currency_boundaries(account, rules, calendar):
    with pytest.raises(ValueError, match="lots"):
        submit_order(account, request(quantity=D("101")), rules, calendar)
    with pytest.raises(ValueError, match="currency"):
        submit_order(account, request(), replace(rules, currency="USD"), calendar)
    accepted = submit_order(account, request(), rules, calendar)
    with pytest.raises(ValueError, match="tick"):
        confirm_open(accepted, "buy-1", evidence("10.001"), CLOSE + timedelta(minutes=2))


def test_affordability_includes_fee_and_deterministic_partial_cancel(account, rules, calendar):
    constrained = request(cash_budget=D("10000"))
    accepted = submit_order(account, constrained, rules, calendar)
    result = confirm_open(accepted, "buy-1", evidence(), CLOSE + timedelta(minutes=2))
    order = result.orders[0]
    assert order.status == "partial_cancelled"
    assert order.filled_quantity == 900
    assert order.cancelled_quantity == 100
    assert order.reason == "budget_or_liquidity_limit"
    assert project(result).cash == D("90991")
    assert project(result).frozen == 0
    assert project(result).fees == 9
    assert result.events[-1].kind == "remainder_cancelled"
    assert result == confirm_open(accepted, "buy-1", evidence(), CLOSE + timedelta(minutes=2))


def test_precommitted_history_cap_never_uses_execution_day_volume(account, rules, calendar):
    accepted = submit_order(account, request(historical_volume=D("2400")), rules, calendar)
    assert accepted.orders[0].liquidity_cap == 200
    result = confirm_open(accepted, "buy-1", evidence(), CLOSE + timedelta(minutes=2))
    assert result.orders[0].filled_quantity == 200
    assert result.orders[0].cancelled_quantity == 800
    assert "volume" not in OpenEvidence.__dataclass_fields__
    assert all(key not in OpenEvidence.__dataclass_fields__ for key in ("high", "low", "close"))


def test_cash_reservation_buffer_and_other_orders(account, rules, calendar):
    accepted = submit_order(account, request(cash_budget=D("99000")), rules, calendar)
    second = request(order_id="second", intent_id="second", cash_budget=D("1001"))
    with pytest.raises(ValueError, match="cash budget"):
        submit_order(accepted, second, rules, calendar)
    with pytest.raises(ValueError, match="cash budget"):
        submit_order(
            account, request(cash_budget=D("100000")), replace(rules, cash_buffer=D("1")), calendar
        )


def test_insufficient_execution_budget_cancels_without_negative_cash(account, rules, calendar):
    accepted = submit_order(account, request(cash_budget=D("1")), rules, calendar)
    result = confirm_open(accepted, "buy-1", evidence(), CLOSE + timedelta(minutes=2))
    assert result.orders[0].status == "cancelled"
    assert result.orders[0].filled_quantity == 0
    assert project(result).cash == 100000
    assert project(result).frozen == 0


def test_slippage_rounds_against_account_and_fees_are_explicit(account, rules, calendar):
    altered = replace(rules, slippage_bps=D("1"), minimum_fee=D("5"), buy_tax_rate=D("0.002"))
    accepted = submit_order(
        account, request(quantity=D("100"), cash_budget=D("2000")), altered, calendar
    )
    result = confirm_open(accepted, "buy-1", evidence("10"), CLOSE + timedelta(minutes=2))
    assert result.orders[0].execution_price == D("10.01")
    assert project(result).fees == D("7.00")
    assert project(result).cash == D("98992.00")
    assert fees_for(D("0"), D("10"), "buy", altered) == (0, 0)


@pytest.mark.parametrize("state", ["suspended", "zero_volume", "price_limit_blocked"])
def test_explicit_no_execution_is_not_missing_evidence(account, rules, calendar, state):
    accepted = submit_order(account, request(), rules, calendar)
    result = confirm_open(
        accepted, "buy-1", evidence(None, state=state), CLOSE + timedelta(minutes=2)
    )
    assert result.orders[0].status == "cancelled"
    assert result.orders[0].reason == state
    assert project(result).cash == 100000
    assert project(result).frozen == 0
    assert value_account(result, (), price_at=CLOSE, known_at=CLOSE + timedelta(hours=1)).complete


@pytest.mark.parametrize("missing", [None, "missing", "tradable"])
def test_missing_open_stays_pending_freezes_and_blocks_new_orders(
    account, rules, calendar, missing
):
    accepted = submit_order(account, request(), rules, calendar)
    missing_evidence = evidence(None, state=missing) if missing else None
    result = confirm_open(accepted, "buy-1", missing_evidence, CLOSE + timedelta(minutes=2))
    assert result.orders[0].status == "pending"
    assert project(result).cash == 100000
    assert project(result).frozen == 10010
    incomplete = value_account(result, (), price_at=CLOSE, known_at=CLOSE + timedelta(hours=1))
    assert incomplete.equity is None
    assert "unresolved_execution" in incomplete.reasons
    with pytest.raises(ValueError, match="unknown execution"):
        submit_order(result, request(order_id="new", intent_id="new"), rules, calendar)
    with pytest.raises(ValueError, match="unlocked"):
        cancel_before_cutoff(result, "buy-1", CLOSE + timedelta(hours=1))
    resolved = confirm_open(result, "buy-1", evidence(), CLOSE + timedelta(hours=1))
    assert resolved.orders[0].status == "filled"
    assert project(resolved).frozen == 0


def test_actual_confirmation_time_and_immutable_trade_evidence(account, rules, calendar):
    accepted = submit_order(account, request(), rules, calendar)
    with pytest.raises(ValueError, match="before the session closes"):
        confirm_open(accepted, "buy-1", evidence(), OPEN)
    with pytest.raises(ValueError, match="not yet available"):
        confirm_open(accepted, "buy-1", evidence(), CLOSE)
    with pytest.raises(ValueError, match="another"):
        confirm_open(accepted, "buy-1", evidence(instrument_id="OTHER"), CLOSE + timedelta(hours=1))
    result = confirm_open(accepted, "buy-1", evidence(), CLOSE + timedelta(hours=1))
    assert result.events[-1].effective_at == OPEN
    assert result.events[-1].booked_at == CLOSE + timedelta(hours=1)
    assert confirm_open(result, "buy-1", evidence(), SECOND_CLOSE) is result
    with pytest.raises(ValueError, match="rewritten"):
        confirm_open(result, "buy-1", evidence("11"), SECOND_CLOSE)


def test_order_intent_idempotency_and_immutable_snapshots(account, rules, calendar):
    first = submit_order(account, request(), rules, calendar)
    assert submit_order(first, request(), rules, calendar) is first
    with pytest.raises(ValueError, match="different content"):
        submit_order(first, request(cash_budget=D("20000")), rules, calendar)
    with pytest.raises(ValueError, match="intent"):
        submit_order(first, request(order_id="another"), rules, calendar)
    with pytest.raises(FrozenInstanceError):
        first.initial_cash = D("2")
    assert account.events == ()


def test_cancel_before_cutoff_and_pause_after_cutoff(account, rules, calendar):
    accepted = submit_order(account, request(), rules, calendar)
    cancelled = cancel_before_cutoff(accepted, "buy-1", OPEN - timedelta(hours=1))
    assert project(cancelled).frozen == 0
    assert cancel_before_cutoff(cancelled, "buy-1", OPEN) is cancelled
    with pytest.raises(ValueError, match="unlocked"):
        cancel_before_cutoff(accepted, "buy-1", OPEN - timedelta(minutes=15))
    paused = set_desired_state(accepted, "paused", OPEN + timedelta(hours=1), "pause-1")
    assert paused.orders[0].status == "accepted"
    confirmed = confirm_open(paused, "buy-1", evidence(), CLOSE + timedelta(minutes=2))
    assert confirmed.desired_state == "paused"
    assert valuation(confirmed).nav == D("0.9999")
    with pytest.raises(ValueError, match="eligible"):
        submit_order(confirmed, request(order_id="next", intent_id="next"), rules, calendar)


def test_selling_reserves_shares_and_never_shorts(account, rules, calendar):
    with pytest.raises(ValueError, match="long position"):
        submit_order(account, request(side="sell", cash_budget=D("0")), rules, calendar)
    holding = bought(account, rules, calendar)
    first_request = request(
        order_id="sell-a",
        intent_id="sell-a",
        side="sell",
        cash_budget=D("0"),
        quantity=D("600"),
        decision_at=CLOSE + timedelta(minutes=3),
        submitted_at=CLOSE + timedelta(minutes=4),
        data_available_at=CLOSE,
    )
    accepted = submit_order(holding, first_request, rules, calendar)
    with pytest.raises(ValueError, match="long position"):
        submit_order(
            accepted, replace(first_request, order_id="sell-b", intent_id="sell-b"), rules, calendar
        )


def test_dividend_record_ex_receivable_payment_and_duplicate_events(account, rules, calendar):
    holding = bought(account, rules, calendar)
    terms = dividend()
    registered = register_dividend(holding, terms, terms.record_at)
    assert registered.entitlements[0].quantity == 1000
    assert project(registered).receivables == ()
    assert (
        register_dividend(registered, terms, terms.record_at + timedelta(minutes=1)) is registered
    )
    accrued = accrue_dividend(registered, terms.action_id, terms.ex_at)
    balances = project(accrued)
    assert balances.cash == 89990
    assert sum(value for _, value in balances.receivables) == 1000
    assert sum(value for _, value in balances.payables) == 100
    assert accrue_dividend(accrued, terms.action_id, terms.ex_at + timedelta(minutes=1)) is accrued
    before = value_account(
        accrued,
        (quote("9", SECOND_CLOSE),),
        price_at=SECOND_CLOSE,
        known_at=SECOND_CLOSE + timedelta(hours=1),
    )
    assert before.equity == 99890
    assert before.equity != 100890  # Cash did not also increase on ex-date.
    paid = pay_dividend(accrued, terms.action_id, terms.pay_at)
    assert project(paid).cash == 90890
    assert sum(value for _, value in project(paid).receivables) == 0
    assert sum(value for _, value in project(paid).payables) == 0
    assert pay_dividend(paid, terms.action_id, terms.pay_at + timedelta(days=1)) is paid
    after = value_account(
        paid,
        (quote("9", terms.pay_at),),
        price_at=terms.pay_at,
        known_at=terms.pay_at + timedelta(hours=1),
    )
    assert after.equity == before.equity
    with pytest.raises(ValueError, match="before ex-date"):
        accrue_dividend(registered, terms.action_id, terms.ex_at - timedelta(seconds=1))
    with pytest.raises(ValueError, match="payment date"):
        pay_dividend(accrued, terms.action_id, terms.pay_at - timedelta(seconds=1))
    with pytest.raises(ValueError, match="revised"):
        register_dividend(registered, replace(terms, gross_per_share=D("2")), terms.record_at)


def test_receivables_cannot_fund_new_orders(account, rules, calendar):
    holding = bought(account, rules, calendar)
    terms = dividend()
    accrued = accrue_dividend(
        register_dividend(holding, terms, terms.record_at), terms.action_id, terms.ex_at
    )
    next_request = request(
        order_id="next",
        intent_id="next",
        decision_at=SECOND_OPEN,
        data_available_at=SECOND_OPEN,
        submitted_at=SECOND_OPEN,
        cash_budget=D("90000"),
    )
    extra_calendar = replace(
        calendar,
        sessions=(
            *calendar.sessions,
            Session(SECOND_OPEN + timedelta(days=1), SECOND_CLOSE + timedelta(days=1)),
        ),
        covers_through=SECOND_CLOSE + timedelta(days=2),
    )
    with pytest.raises(ValueError, match="cash budget"):
        submit_order(accrued, next_request, rules, extra_calendar)


def test_split_adjusts_quantity_and_average_cost_not_total_equity(account, rules, calendar):
    holding = bought(account, rules, calendar)
    result = apply_split(holding, "split-1", INSTRUMENT, D("2"), SECOND_OPEN, CLOSE, SECOND_OPEN)
    position = project(result).position(INSTRUMENT)
    assert position.quantity == 2000
    assert position.cost == 10010
    assert position.average_cost == D("5.005")
    assert valuation(result, "5", SECOND_CLOSE).equity == valuation(holding, "10").equity
    assert (
        apply_split(result, "split-1", INSTRUMENT, D("2"), SECOND_OPEN, CLOSE, SECOND_CLOSE)
        is result
    )
    with pytest.raises(ValueError, match="revised"):
        apply_split(result, "split-1", INSTRUMENT, D("3"), SECOND_OPEN, CLOSE, SECOND_CLOSE)
    with pytest.raises(ValueError, match="not effective"):
        apply_split(holding, "split-2", INSTRUMENT, D("2"), SECOND_OPEN, CLOSE, CLOSE)


def test_split_and_entitlement_do_not_guess_unresolved_execution(account, rules, calendar):
    accepted = submit_order(account, request(), rules, calendar)
    with pytest.raises(ValueError, match="outstanding orders"):
        apply_split(accepted, "split", INSTRUMENT, D("2"), OPEN, START, OPEN)
    with pytest.raises(ValueError, match="unresolved"):
        register_dividend(accepted, dividend(), dividend().record_at)


def test_missing_stale_unknown_action_and_stopped_valuations(account, rules, calendar):
    holding = bought(account, rules, calendar)
    missing = value_account(holding, (), price_at=CLOSE, known_at=CLOSE + timedelta(hours=1))
    assert not missing.complete and missing.nav is None
    assert missing.reasons == (f"missing_price:{INSTRUMENT}",)
    stale = value_account(
        holding, (quote(),), price_at=SECOND_CLOSE, known_at=SECOND_CLOSE + timedelta(hours=1)
    )
    assert stale.reasons == (f"stale_price:{INSTRUMENT}",)
    stopped = set_desired_state(holding, "stopped", CLOSE + timedelta(minutes=3), "stop-1")
    assert valuation(stopped, "11").nav == D("1.0099")
    incomplete = mark_incomplete(
        stopped, "unsupported_corporate_action", CLOSE + timedelta(minutes=4), "unknown-1"
    )
    assert not valuation(incomplete).complete
    assert valuation(incomplete).equity is None
    with pytest.raises(ValueError, match="future"):
        value_account(holding, (quote("10", SECOND_CLOSE),), price_at=CLOSE, known_at=SECOND_CLOSE)


def test_rebuilding_projection_detects_duplicate_or_impossible_events(account, rules, calendar):
    result = bought(account, rules, calendar)
    assert project(replace(result)) == project(result)
    with pytest.raises(ValueError, match="duplicate"):
        project(replace(result, events=(*result.events, result.events[-1])))
    corrupt = Event("bad", "bad", START, START, cash=D("-100001"))
    with pytest.raises(ValueError, match="no-leverage"):
        project(replace(account, events=(corrupt,)))


def test_buy_hold_is_independent_and_starts_without_bullish_signal(account, rules, calendar):
    baseline = replace(account, account_id="independent-benchmark")
    baseline = submit_buy_and_hold(baseline, request(), rules, calendar)
    assert baseline.orders[0].session.opens_at == OPEN
    assert account.orders == ()
    assert (
        confirm_open(baseline, "buy-1", evidence(), CLOSE + timedelta(minutes=2)).orders[0].status
        == "filled"
    )
    assert submit_buy_and_hold(baseline, request(), rules, calendar) is baseline
    with pytest.raises(ValueError, match="fresh"):
        submit_buy_and_hold(
            baseline, request(order_id="another", intent_id="another"), rules, calendar
        )
    with pytest.raises(ValueError, match="experiment creation"):
        submit_buy_and_hold(
            account, request(decision_at=START + timedelta(seconds=1)), rules, calendar
        )


def test_reverse_split_and_fractional_settlement_boundary(account, rules, calendar):
    holding = bought(account, rules, calendar)
    result = apply_split(holding, "reverse", INSTRUMENT, D("0.5"), SECOND_OPEN, CLOSE, SECOND_OPEN)
    assert project(result).position(INSTRUMENT).quantity == 500
    assert project(result).position(INSTRUMENT).average_cost == D("20.02")
    assert valuation(result, "20", SECOND_CLOSE).nav == D("0.9999")
    fractional = apply_split(
        holding, "fractional", INSTRUMENT, D("0.0005"), SECOND_OPEN, CLOSE, SECOND_OPEN
    )
    assert project(fractional).position(INSTRUMENT).quantity == D("0.5")
    assert project(fractional).position(INSTRUMENT).cost == D("10010")
    assert valuation(fractional, "20000", SECOND_CLOSE).nav is None
    assert fractional.issues == ("fractional_split_entitlement",)


def test_sell_slippage_tax_and_partial_cost_allocation(account, rules, calendar):
    holding = bought(account, rules, calendar)
    sell_rules = replace(rules, slippage_bps=D("1"), sell_tax_rate=D("0.001"))
    sell_request = request(
        order_id="sell",
        intent_id="sell",
        side="sell",
        quantity=D("1000"),
        cash_budget=D("0"),
        decision_at=CLOSE + timedelta(minutes=3),
        data_available_at=CLOSE,
        submitted_at=CLOSE + timedelta(minutes=4),
        historical_volume=D("5000"),
    )
    accepted = submit_order(holding, sell_request, sell_rules, calendar)
    confirmed = confirm_open(
        accepted,
        "sell",
        evidence("11", opens_at=SECOND_OPEN, available_at=SECOND_CLOSE),
        SECOND_CLOSE,
    )
    assert confirmed.orders[-1].execution_price == D("10.99")
    assert confirmed.orders[-1].filled_quantity == 500
    assert confirmed.orders[-1].cancelled_quantity == 500
    assert project(confirmed).position(INSTRUMENT).cost == D("5005")
    assert project(confirmed).position(INSTRUMENT).quantity == 500
    assert project(confirmed).realized_pnl == D("479.00")
    assert project(confirmed).fees == D("21.00")


def test_fee_rounding_is_fixed_and_tiny_sell_cannot_create_negative_cash(account, rules, calendar):
    assert fees_for(D("100"), D("10.05"), "buy", rules) == (D("1.01"), D("0.00"))
    holding = bought(account, rules, calendar)
    excessive = replace(rules, minimum_fee=D("20000"))
    sell_request = request(
        order_id="sell",
        intent_id="sell",
        side="sell",
        cash_budget=D("0"),
        decision_at=CLOSE + timedelta(minutes=3),
        data_available_at=CLOSE,
        submitted_at=CLOSE + timedelta(minutes=4),
    )
    accepted = submit_order(holding, sell_request, excessive, calendar)
    result = confirm_open(
        accepted,
        "sell",
        evidence("11", opens_at=SECOND_OPEN, available_at=SECOND_CLOSE),
        SECOND_CLOSE,
    )
    assert result.orders[-1].status == "cancelled"
    assert project(result).cash == D("89990")
    assert project(result).position(INSTRUMENT).quantity == 1000


def test_entitlement_uses_record_date_holdings_not_later_position(account, rules, calendar):
    holding = bought(account, rules, calendar)
    terms = replace(
        dividend(), ex_at=SECOND_CLOSE + timedelta(days=1), pay_at=SECOND_CLOSE + timedelta(days=2)
    )
    sell_request = request(
        order_id="sell",
        intent_id="sell",
        side="sell",
        cash_budget=D("0"),
        decision_at=CLOSE + timedelta(minutes=3),
        data_available_at=CLOSE,
        submitted_at=CLOSE + timedelta(minutes=4),
    )
    accepted = submit_order(holding, sell_request, rules, calendar)
    sold = confirm_open(
        accepted,
        "sell",
        evidence("11", opens_at=SECOND_OPEN, available_at=SECOND_CLOSE),
        SECOND_CLOSE,
    )
    registered = register_dividend(sold, terms, SECOND_CLOSE)
    assert project(registered).position(INSTRUMENT).quantity == 0
    assert registered.entitlements[0].quantity == 1000
    accrued = accrue_dividend(registered, terms.action_id, terms.ex_at)
    assert sum(amount for _, amount in project(accrued).receivables) == 1000


def test_valuation_cannot_precede_account_or_use_adjusted_prices(account, rules, calendar):
    with pytest.raises(ValueError, match="valuation time"):
        value_account(account, (), price_at=START - timedelta(days=1), known_at=START)
    with pytest.raises(ValueError, match="unadjusted"):
        replace(quote(), basis="total_return")
    with pytest.raises(ValueError, match="supported"):
        replace(account, initial_cash=D("1e100"))
    with pytest.raises(ValueError, match="supported"):
        replace(rules, tick_size=D("1e-30"))


def test_calendar_uses_timezone_aware_sessions_across_dst():
    before = datetime.fromisoformat("2026-03-06T16:00:00-05:00")
    opening = datetime.fromisoformat("2026-03-09T09:30:00-04:00")
    closing = datetime.fromisoformat("2026-03-09T16:00:00-04:00")
    calendar = Calendar((Session(opening, closing),), before, closing + timedelta(days=1), before)
    assert next_legal_session(before, calendar).opens_at.astimezone(UTC).hour == 13
