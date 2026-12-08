"""Independent T18 arithmetic oracle; explicit TEST dates, never a service clock.

These checks do not approve inputs or replace the real service/PG acceptance.
Expected values below are hand-derived from cash flows, not production reports.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from laicai.execution import corporate_actions, kernel, readiness, replay, signals, valuation

D = Decimal
IDENTITY = "TEST:current-chain-math-review"
DAY0 = datetime(2026, 1, 10, 15, tzinfo=UTC)
CREATED = DAY0 - timedelta(hours=3)
RULES = kernel.Rules(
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
DIVIDEND = kernel.Dividend(
    "current-chain-dividend",
    IDENTITY,
    "CNY",
    DAY0 + timedelta(days=2, hours=-1),
    DAY0 + timedelta(days=3, hours=-1),
    DAY0 + timedelta(days=4, hours=-1),
    CREATED - timedelta(days=1),
    D("1"),
    D("0.1"),
    D("0.01"),
)
SPLIT = readiness.SplitEvent(
    "current-chain-split",
    IDENTITY,
    "CNY",
    DAY0 + timedelta(days=5, hours=-1),
    CREATED - timedelta(days=1),
    D("2"),
)
EXPECTED = {
    # cash, quantity, cost, receivable, payable, equity, cumulative fees, net paid, tax paid
    "strategy": {
        1: ("69970", "300", "30030", "0", "0", "99970", "30", "0", "0"),
        2: ("69970", "300", "30030", "0", "0", "99970", "30", "0", "0"),
        3: ("69970", "300", "30030", "300", "30", "99940", "30", "0", "0"),
        4: ("70240", "300", "30030", "0", "0", "99940", "30", "270", "30"),
        5: ("70240", "600", "30030", "0", "0", "99940", "30", "270", "30"),
        6: ("70240", "600", "30030", "0", "0", "103240", "30", "270", "30"),
    },
    "benchmark": {
        1: ("9910", "900", "90090", "0", "0", "99910", "90", "0", "0"),
        2: ("9910", "900", "90090", "0", "0", "99910", "90", "0", "0"),
        3: ("9910", "900", "90090", "900", "90", "99820", "90", "0", "0"),
        4: ("10720", "900", "90090", "0", "0", "99820", "90", "810", "90"),
        5: ("10720", "1800", "90090", "0", "0", "99820", "90", "810", "90"),
        6: ("10720", "1800", "90090", "0", "0", "109720", "90", "810", "90"),
    },
}
PRICES = {1: "100", 2: "100", 3: "99", 4: "99", 5: "49.5", 6: "55"}


def initial(role):
    return kernel.Account("TEST:review-" + role, "CNY", D("100000"), CREATED)


def holding(role):
    account = initial(role)
    calendar = kernel.Calendar(
        tuple(
            kernel.Session(DAY0 + timedelta(days=day, hours=-6), DAY0 + timedelta(days=day))
            for day in range(0, 9)
        ),
        CREATED - timedelta(days=1),
        DAY0 + timedelta(days=9),
        CREATED - timedelta(days=1),
    )
    quantity, budget = (D("300"), D("40000")) if role == "strategy" else (D("900"), D("100000"))
    request = kernel.Request(
        role + "-order",
        role + "-intent",
        IDENTITY,
        "buy",
        quantity,
        budget,
        DAY0 + timedelta(minutes=2),
        DAY0 + timedelta(minutes=1),
        DAY0 + timedelta(minutes=2),
        D("100000"),
        DAY0,
        DAY0 + timedelta(minutes=1),
    )
    account = kernel.submit_order(account, request, RULES, calendar)
    opening = account.orders[0].session.opens_at
    evidence = kernel.OpenEvidence(
        role + "-open", IDENTITY, opening, opening + timedelta(seconds=1), "tradable", D("100")
    )
    account = kernel.confirm_open(
        account, request.order_id, evidence, DAY0 + timedelta(days=1, minutes=1)
    )
    assert account.orders[0].status == "filled"
    assert (
        account.orders[0].filled_quantity == quantity and account.orders[0].cancelled_quantity == 0
    )
    return account


def apply_phase(account, event, phase, at):
    payload = {
        "action_key": event.action_id,
        "phase": phase,
        "terms_hash": corporate_actions.terms_hash(event),
        "action": corporate_actions.action_payload(event),
        "receipt": {
            "id": replay.digest({"event": event.action_id, "phase": phase}),
            "source_id": "TEST:independent-review",
            "input_hash": "b" * 64,
            "available_at": replay.encode(at),
            "recorded_at": replay.encode(at),
            "finalized_at": replay.encode(event.available_at),
            "payment_confirmed_at": replay.encode(event.pay_at) if phase == "pay" else None,
        },
    }
    result = corporate_actions.apply(account, payload, at)
    assert corporate_actions.apply(result, payload, at) == result, "each repeated phase is a no-op"
    return result


def through(role, day):
    account = holding(role)
    for stage, event, phase in (
        (2, DIVIDEND, "record"),
        (3, DIVIDEND, "accrue"),
        (4, DIVIDEND, "pay"),
        (5, SPLIT, "split"),
    ):
        if day >= stage:
            account = apply_phase(account, event, phase, DAY0 + timedelta(days=stage, minutes=1))
    return account


def test_shared_planner_reserves_fees_and_keeps_the_frozen_strategy_cash_budget():
    planned = signals.plan_quantity(
        initial("strategy"), RULES, IDENTITY, D("100"), D("0.4"), D("0.6")
    )
    assert planned["outcome"] == "trade" and planned["quantity"] == D("300")
    assert planned["cash_budget"] == D("40000")
    assert planned["planning"]["required_cash_reserve"] == "60000.0"
    # Independent benchmark budget: 1000 lots at 99.95 cost 100049.95 including
    # fees, so only 900 shares fit. Actual opening execution uses 100, not 99.95.
    assert D("1000") * D("99.95") * D("1.001") > D("100000")
    assert D("900") * D("99.95") * D("1.001") <= D("100000")


@pytest.mark.parametrize("role", ["strategy", "benchmark"])
@pytest.mark.parametrize("day", range(1, 7))
def test_each_stage_matches_independent_cash_flow_equity_and_split_cost(role, day):
    account = through(role, day)
    balances = kernel.project(account)
    as_of = DAY0 + timedelta(days=day)
    known_at = as_of + timedelta(minutes=5)
    price = kernel.Price(
        IDENTITY, "CNY", D(PRICES[day]), as_of, as_of + timedelta(seconds=1), "raw"
    )
    coverage = valuation.ActionCoverage(
        "TEST:independent-review",
        "c" * 64,
        IDENTITY,
        "CNY",
        CREATED,
        DAY0 + timedelta(days=9),
        CREATED,
        CREATED,
        True,
        (DIVIDEND, SPLIT),
    )
    result = valuation.evaluate(
        account,
        instrument_id=IDENTITY,
        revision=len(account.events),
        state_hash=replay.account_hash(account),
        binding_hash="d" * 64,
        last_fact_at=max(event.booked_at for event in account.events),
        as_of=as_of,
        known_at=known_at,
        prices=(
            valuation.PriceReceipt(
                "TEST:price", "e" * 64, "f" * 64, "a" * 64, price, price.available_at
            ),
        ),
        actions=coverage,
    )
    assert result["status"] == "complete"
    paid = [event for event in account.events if event.kind == "dividend_payment"]
    actual = (
        balances.cash,
        balances.position(IDENTITY).quantity,
        balances.position(IDENTITY).cost,
        sum((amount for _, amount in balances.receivables), D(0)),
        sum((amount for _, amount in balances.payables), D(0)),
        D(result["components"]["equity"]),
        balances.fees,
        sum((event.cash for event in paid), D(0)),
        sum((-event.payable for event in paid), D(0)),
    )
    assert actual == tuple(map(D, EXPECTED[role][day]))
    assert balances.frozen == 0
    if day >= 5:
        assert balances.position(IDENTITY).cost / balances.position(IDENTITY).quantity == D("50.05")
        assert account.entitlements[0].quantity == D("300" if role == "strategy" else "900")


def test_final_cumulative_returns_and_excess_use_independent_principal_not_cash_or_cost():
    strategy = D(EXPECTED["strategy"][6][5]) / D("100000") - 1
    benchmark = D(EXPECTED["benchmark"][6][5]) / D("100000") - 1
    assert (strategy, benchmark, strategy - benchmark) == (D("0.0324"), D("0.0972"), D("-0.0648"))
