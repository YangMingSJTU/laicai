"""Canonical scheduled planning consumes the exact already published output."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Context, Decimal, localcontext
from types import SimpleNamespace

import pytest
from test_execution_signals import SUBMITTED
from test_execution_signals import setup as setup  # noqa: F401

from laicai.execution import kernel, registered_signal_contract, signals
from laicai.research.pipeline import digest


def registered_fixture(setup, monkeypatch):
    fact = SimpleNamespace(
        id="f" * 64,
        status="valid",
        direction="bullish",
        target_weight=Decimal("0.4"),
        cash_weight=Decimal("0.6"),
    )
    source = deepcopy(setup.observation)
    source.id = "6" * 64
    value = SimpleNamespace(
        fact=fact,
        snapshot=setup.snapshot,
        source=source,
        provenance={"registered_observation": {"id": fact.id}},
    )
    calls = []

    def load(session, **kwargs):
        assert session is setup.session
        calls.append(kwargs)
        return value

    monkeypatch.setattr(registered_signal_contract, "load_registered_signal", load)

    def forbidden(*_args, **_kwargs):
        pytest.fail("Scheduled planning must not recompute a different strategy output")

    monkeypatch.setattr(signals, "_evaluate", forbidden)
    # A market-only lookup cannot find a source. The exact registered receipt
    # supplies it; selecting an unrelated latest market observation is forbidden.
    setup.session.observation = None
    return value, calls


def build(setup, observation_id="f" * 64, **changes):
    return signals.build_registered_submission(
        setup.session,
        account=setup.account,
        release=setup.release,
        registered_observation_id=observation_id,
        rules=setup.rules,
        calendar=setup.calendar,
        submitted_at=changes.get("submitted_at", SUBMITTED),
    )


def decision(setup):
    return signals.build_registered_decision(
        setup.session,
        account=setup.account,
        release=setup.release,
        registered_observation_id="f" * 64,
        rules=setup.rules,
        calendar=setup.calendar,
        submitted_at=SUBMITTED,
    )


def test_scheduled_order_uses_published_target_and_exact_source(setup, monkeypatch):
    value, calls = registered_fixture(setup, monkeypatch)
    result = build(setup)
    assert result["request"]["quantity"] == "3900"
    assert result["request"]["cash_budget"] == "40000"
    assert result["provenance"]["target_weight"] == "0.4"
    assert result["provenance"]["cash_weight"] == "0.6"
    assert result["provenance"]["observation_id"] == value.source.id
    assert result["provenance"]["registered_observation"] == {"id": value.fact.id}
    assert result["provenance"]["kind"] == "registered_formal_fixture_submission"
    assert calls == [
        {
            "release": setup.release,
            "observation_id": value.fact.id,
            "account_created_at": setup.account.created_at,
            "resumed_at": None,
            "submitted_at": SUBMITTED,
            "expected_mode": "fixture",
            "expected_instrument_id": None,
        }
    ]
    assert setup.account.orders == ()
    assert setup.account.events == ()


def test_registered_fact_identity_is_in_order_idempotency(setup, monkeypatch):
    value, _ = registered_fixture(setup, monkeypatch)
    first = build(setup)
    later = build(setup, submitted_at=SUBMITTED + timedelta(minutes=1))
    expected = digest(
        {
            "account": setup.account.account_id,
            "release": setup.release.id,
            "observation": value.source.id,
            "snapshot": setup.snapshot.id,
            "registered_observation": value.fact.id,
        }
    )
    assert first["request"]["intent_id"] == later["request"]["intent_id"] == expected
    assert first["request"]["order_id"] == digest({"intent": expected, "operation": "order"})
    value.fact.id = "7" * 64
    other = build(setup, observation_id=value.fact.id)
    assert other["request"]["intent_id"] != expected


def test_registered_contract_failure_never_falls_back_to_market_plan(setup, monkeypatch):
    def denied(*_args, **_kwargs):
        raise registered_signal_contract.SignalContractRejected("REGISTERED_PUBLICATION_REQUIRED")

    monkeypatch.setattr(registered_signal_contract, "load_registered_signal", denied)
    with pytest.raises(signals.SignalRejected, match="REGISTERED_PUBLICATION_REQUIRED"):
        build(setup)
    assert setup.account.orders == ()
    assert setup.account.events == ()


def test_registered_trade_decision_keeps_the_original_complete_submission(setup, monkeypatch):
    registered_fixture(setup, monkeypatch)
    result = decision(setup)
    assert set(result) == {"outcome", "submission"}
    assert result["outcome"] == "trade"
    assert result["submission"] == build(setup)


@pytest.mark.parametrize(
    ("case", "reason", "equity", "gap", "reserve"),
    [
        ("cash-target", "TARGET_ALREADY_MET", "100000", "0", "10000"),
        ("cash-reserve", "CASH_RESERVE_LIMIT", "100000", "40000", "100000"),
        ("small-budget", "BELOW_LOT_SIZE", "10", "4", "1"),
        ("sub-quantum-gap", "BELOW_LOT_SIZE", "0.01", "0.004", "0.001"),
    ],
)
def test_no_trade_decision_retains_exact_published_proof_and_planning_without_money_changes(
    setup, monkeypatch, case, reason, equity, gap, reserve
):
    value, _ = registered_fixture(setup, monkeypatch)
    if case == "cash-target":
        value.fact.direction = "neutral"
        value.fact.target_weight = Decimal("0")
        value.fact.cash_weight = Decimal("1")
    elif case == "cash-reserve":
        setup.rules = replace(setup.rules, cash_buffer=Decimal("100000"))
    elif case == "sub-quantum-gap":
        setup.account = replace(setup.account, initial_cash=Decimal("0.01"))
    else:
        setup.account = replace(setup.account, initial_cash=Decimal("10"))
    before = deepcopy(setup.account)
    result = decision(setup)
    assert set(result) == {"outcome", "reason_code", "rules", "calendar", "provenance"}
    assert result["outcome"] == "no_trade" and result["reason_code"] == reason
    proof = result["provenance"]
    assert proof["registered_observation"] == {"id": value.fact.id}
    assert proof["observation_id"] == value.source.id
    assert proof["snapshot_id"] == setup.snapshot.id
    assert proof["release_config"] == setup.release.config
    assert Decimal(proof["planning"]["reference_equity"]) == Decimal(equity)
    assert Decimal(proof["planning"]["target_value_gap"]) == Decimal(gap)
    assert Decimal(proof["planning"]["required_cash_reserve"]) == Decimal(reserve)
    assert proof["planning"]["price_role"] == "planning_only_not_execution_price"
    assert setup.account == before
    with pytest.raises(signals.SignalRejected, match="^SIGNAL_NO_ORDER$"):
        build(setup)


@pytest.mark.parametrize("quantity", ["50", "1000", "4000"])
def test_registered_zero_target_sells_holdings_and_target_met_is_not_an_empty_target(
    setup, monkeypatch, quantity
):
    value, _ = registered_fixture(setup, monkeypatch)
    quantity = Decimal(quantity)
    previous = kernel.Event(
        "prior-fill",
        "fill",
        setup.account.created_at,
        setup.account.created_at,
        setup.identity.id,
        cash=-quantity * 10,
        quantity=quantity,
        cost=quantity * 10,
    )
    setup.account = replace(setup.account, events=(previous,))
    if quantity != 4000:
        value.fact.direction = "neutral"
        value.fact.target_weight = Decimal("0")
        value.fact.cash_weight = Decimal("1")
    before = deepcopy(setup.account)
    result = decision(setup)
    if quantity == 1000:
        assert result["outcome"] == "trade"
        assert result["submission"]["request"]["side"] == "sell"
        assert result["submission"]["request"]["quantity"] == "1000"
        assert result["submission"]["request"]["cash_budget"] == "0"
    else:
        assert result["outcome"] == "no_trade"
        assert result["reason_code"] == (
            "TARGET_ALREADY_MET" if quantity == 4000 else "BELOW_LOT_SIZE"
        )
    assert setup.account == before


@pytest.mark.parametrize("case", ["missing-target", "unavailable"])
def test_invalid_registered_output_cannot_become_a_successful_no_trade(setup, monkeypatch, case):
    value, _ = registered_fixture(setup, monkeypatch)
    value.fact.reason_code = "REGISTERED_OUTPUT_UNAVAILABLE"
    if case == "missing-target":
        value.fact.target_weight = None
    else:
        value.fact.status = "unavailable"
    with pytest.raises(signals.SignalRejected, match="^REGISTERED_OUTPUT_UNAVAILABLE$"):
        decision(setup)


@pytest.mark.parametrize(
    ("close", "target", "cash"),
    [
        (Decimal("NaN"), Decimal("0"), Decimal("1")),
        (Decimal("0"), Decimal("0"), Decimal("1")),
        (Decimal("10"), Decimal("1.1"), Decimal("0")),
        (Decimal("10"), None, Decimal("1")),
        (Decimal("10"), Decimal("0"), Decimal("Infinity")),
    ],
)
def test_shared_planner_rejects_invalid_numbers_not_as_no_trade(setup, close, target, cash):
    with pytest.raises(signals.SignalRejected, match="^SIGNAL_PLANNING_INVALID$"):
        signals.plan_quantity(setup.account, setup.rules, setup.identity.id, close, target, cash)


def test_no_trade_planning_is_independent_of_low_caller_decimal_precision(setup, monkeypatch):
    registered_fixture(setup, monkeypatch)
    setup.account = replace(setup.account, initial_cash=Decimal("10.12345"))
    expected = decision(setup)
    with localcontext(Context(prec=2)):
        assert decision(setup) == expected
    assert expected["outcome"] == "no_trade"
