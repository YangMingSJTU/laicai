"""Fictional action accounting only; no source approval or real market claims."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta, timezone
from decimal import Decimal, Inexact, localcontext

import pytest
from test_execution_kernel import (
    CLOSE,
    INSTRUMENT,
    OPEN,
    SECOND_CLOSE,
    SECOND_OPEN,
    START,
    account,
    bought,
    calendar,
    dividend,
    evidence,
    request,
    rules,
)

from laicai.execution import corporate_actions as actions
from laicai.execution import kernel, replay
from laicai.execution.readiness import SplitEvent, UnsupportedAction

__all__ = ["account", "calendar", "rules"]
D = Decimal


def split(**changes):
    return replace(SplitEvent("split-1", INSTRUMENT, "CNY", SECOND_OPEN, CLOSE, D("2")), **changes)


def payload(event, phase, at):
    encoded = actions.action_payload(event)
    receipt = {
        "source_id": "fixture-corporate-actions/v1",
        "input_hash": replay.digest(encoded),
        "available_at": replay.encode(event.available_at),
        "recorded_at": replay.encode(at),
        "finalized_at": replay.encode(event.available_at),
        "payment_confirmed_at": replay.encode(event.pay_at) if phase == "pay" else None,
    }
    return {
        "action_key": event.action_id,
        "phase": phase,
        "terms_hash": actions.terms_hash(event),
        "action": encoded,
        "receipt": {"id": replay.digest(receipt), **receipt},
    }


def apply(account, event, phase, at):
    return actions.apply(account, payload(event, phase, at), at)


@pytest.fixture
def holding(account, rules, calendar):
    return bought(account, rules, calendar)


def sold(holding, rules, calendar):
    sell = request(
        order_id="sell",
        intent_id="sell",
        side="sell",
        cash_budget=D("0"),
        decision_at=CLOSE + timedelta(minutes=3),
        data_available_at=CLOSE,
        submitted_at=CLOSE + timedelta(minutes=4),
    )
    accepted = kernel.submit_order(holding, sell, rules, calendar)
    return kernel.confirm_open(
        accepted,
        "sell",
        evidence(
            "11",
            opens_at=SECOND_OPEN,
            available_at=SECOND_CLOSE,
        ),
        SECOND_CLOSE,
    )


@pytest.mark.parametrize("event", [dividend(), split()])
def test_tagged_action_roundtrip_is_exact_and_canonical(event):
    encoded = actions.action_payload(event)
    assert actions.decode_action(encoded) == event
    assert actions.terms_hash(event) == replay.digest(encoded)
    changed = replace(
        event, available_at=event.available_at.astimezone(timezone(timedelta(hours=8)))
    )
    assert actions.terms_hash(changed) == actions.terms_hash(event)
    if isinstance(event, SplitEvent):
        assert actions.terms_hash(replace(event, ratio=D("2.000"))) == actions.terms_hash(event)


@pytest.mark.parametrize(
    "change",
    [
        {"extra": "bad"},
        {"kind": "rights_issue"},
        {"gross_per_share": 1.0},
        {"gross_per_share": 1},
        {"gross_per_share": True},
        {"gross_per_share": "NaN"},
        {"gross_per_share": "1e2"},
        {"gross_per_share": "-1"},
        {"withholding_rate": "1.1"},
        {"money_quantum": "0.03"},
        {"record_at": "2026-09-14T08:00:00"},
        {"record_at": "2026-99-99T08:00:00Z"},
        {"action_id": ""},
        {"instrument_id": None},
    ],
)
def test_invalid_dividend_fields_are_rejected(change):
    value = actions.action_payload(dividend()) | change
    with pytest.raises(actions.ActionRejected, match="ACTION_INPUT_INVALID"):
        actions.decode_action(value)


@pytest.mark.parametrize("value", [None, [], {}, "split", {"kind": []}])
def test_invalid_action_shapes_are_rejected(value):
    with pytest.raises(actions.ActionRejected, match="ACTION_INPUT_INVALID"):
        actions.decode_action(value)


@pytest.mark.parametrize("ratio", ["0", "-1", "0.0000000000001", "1000000000000000001", 2.0])
def test_split_ratio_is_strict_and_bounded(ratio):
    value = actions.action_payload(split()) | {"ratio": ratio}
    with pytest.raises(actions.ActionRejected, match="ACTION_INPUT_INVALID"):
        actions.decode_action(value)


def test_dividend_record_accrual_payment_do_not_double_cash_or_trade_fees(holding):
    event = dividend()
    registered = apply(holding, event, "record", event.record_at)
    assert registered.entitlements[0].quantity == D("1000")
    accrued = apply(registered, event, "accrue", event.ex_at)
    before = kernel.project(holding)
    balances = kernel.project(accrued)
    assert balances.cash == before.cash == D("89990")
    assert dict(balances.receivables)["dividend:" + event.action_id] == D("1000")
    assert dict(balances.payables)["dividend:" + event.action_id] == D("100")
    assert balances.available_cash == before.available_cash
    paid = apply(accrued, event, "pay", event.pay_at)
    balances = kernel.project(paid)
    assert balances.cash == D("90890")
    assert all(value == 0 for _, value in (*balances.receivables, *balances.payables))
    assert balances.fees == D("10") and balances.realized_pnl == 0
    assert all(item.tax == 0 for item in paid.events if item.kind.startswith("dividend"))
    assert kernel.project(holding) == before


def test_late_registration_uses_original_record_quantity_not_current_position(
    holding, rules, calendar
):
    event = dividend()
    flat = sold(holding, rules, calendar)
    at = event.pay_at + timedelta(days=4)
    registered = apply(flat, event, "record", at)
    assert kernel.project(registered).position(INSTRUMENT).quantity == 0
    assert registered.entitlements[0].quantity == 1000
    last = registered.events[-1]
    assert last.effective_at == event.record_at and last.booked_at == at
    paid = apply(apply(registered, event, "accrue", at), event, "pay", at)
    assert kernel.project(paid).cash == kernel.project(flat).cash + 900
    assert [item.booked_at for item in paid.events[-3:]] == [at, at, at]
    assert [item.effective_at for item in paid.events[-3:]] == [
        event.record_at,
        event.ex_at,
        event.pay_at,
    ]


def test_registration_does_not_include_post_record_purchase(account, rules, calendar):
    event = replace(
        dividend(), record_at=OPEN - timedelta(hours=1), ex_at=CLOSE + timedelta(hours=1)
    )
    holding = bought(account, rules, calendar)
    registered = apply(holding, event, "record", event.pay_at)
    assert registered.entitlements[0].quantity == 0
    paid = apply(apply(registered, event, "accrue", event.pay_at), event, "pay", event.pay_at)
    assert kernel.project(paid).cash == kernel.project(holding).cash
    assert actions.phase_status(paid, event, event.pay_at)["complete"]


@pytest.mark.parametrize("state", ["running", "paused", "stopped"])
def test_actions_do_not_change_desired_state(holding, state):
    holding = replace(holding, desired_state=state)
    event = dividend()
    paid = holding
    for phase in ("record", "accrue", "pay"):
        paid = apply(paid, event, phase, event.pay_at)
    assert paid.desired_state == state and kernel.project(paid).cash == D("90890")


@pytest.mark.parametrize("phase", ["record", "accrue", "pay"])
def test_exact_phase_retry_returns_original_object(holding, phase):
    event = dividend()
    result = holding
    for current in ("record", "accrue", "pay"):
        result = apply(result, event, current, event.pay_at)
        if current == phase:
            break
    assert apply(result, event, phase, event.pay_at + timedelta(days=1)) is result


@pytest.mark.parametrize("status", ["accepted", "pending"])
def test_record_blocks_unknown_old_execution(account, rules, calendar, status):
    accepted = kernel.submit_order(account, request(), rules, calendar)
    if status == "pending":
        accepted = kernel.confirm_open(accepted, "buy-1", None, CLOSE)
    event = dividend()
    with pytest.raises(actions.ActionRejected, match="ACTION_EXECUTION_UNRESOLVED"):
        apply(accepted, event, "record", event.pay_at)
    assert not accepted.entitlements


def test_record_allows_future_execution_that_cannot_change_entitlement(holding, rules, calendar):
    event = dividend()
    pending_request = request(
        order_id="later",
        intent_id="later",
        decision_at=CLOSE + timedelta(minutes=3),
        data_available_at=CLOSE,
        submitted_at=CLOSE + timedelta(minutes=4),
    )
    accepted = kernel.submit_order(holding, pending_request, rules, calendar)
    registered = apply(accepted, event, "record", event.record_at)
    assert registered.entitlements[0].quantity == 1000
    assert registered.orders[-1].status == "accepted"


@pytest.mark.parametrize(
    "phase,code", [("accrue", "ACTION_RECORD_MISSING"), ("pay", "ACTION_RECORD_MISSING")]
)
def test_missing_registration_cannot_be_inferred(holding, phase, code):
    event = dividend()
    with pytest.raises(actions.ActionRejected, match=code):
        apply(holding, event, phase, event.pay_at)


def test_payment_requires_accrual(holding):
    event = dividend()
    registered = apply(holding, event, "record", event.record_at)
    with pytest.raises(actions.ActionRejected, match="ACTION_ACCRUAL_MISSING"):
        apply(registered, event, "pay", event.pay_at)


@pytest.mark.parametrize("phase", ["record", "accrue", "pay"])
def test_phases_cannot_be_booked_before_economic_time(holding, phase):
    event = dividend()
    result = holding
    if phase != "record":
        result = apply(result, event, "record", event.record_at)
    if phase == "pay":
        result = apply(result, event, "accrue", event.ex_at)
    when = {"record": event.record_at, "accrue": event.ex_at, "pay": event.pay_at}[phase]
    at = when - timedelta(microseconds=1)
    value = payload(event, phase, at)
    # A payment receipt cannot attest payment before the contractual payment date.
    code = "ACTION_PAYMENT_CONFIRMATION_INVALID" if phase == "pay" else "ACTION_NOT_DUE"
    with pytest.raises(actions.ActionRejected, match=code):
        actions.apply(result, value, at)


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("id", "bad", "ACTION_RECEIPT_INVALID"),
        ("input_hash", "A" * 64, "ACTION_RECEIPT_INVALID"),
        ("source_id", "", "ACTION_INPUT_INVALID"),
        ("recorded_at", None, "ACTION_RECEIPT_INVALID"),
        ("available_at", None, "ACTION_RECEIPT_INVALID"),
        ("finalized_at", None, "ACTION_TERMS_NOT_FINAL"),
        ("payment_confirmed_at", None, "ACTION_PAYMENT_UNCONFIRMED"),
    ],
)
def test_receipt_fields_are_strict(holding, field, value, code):
    event = dividend()
    result = apply(apply(holding, event, "record", event.record_at), event, "accrue", event.ex_at)
    operation = payload(event, "pay", event.pay_at)
    operation["receipt"][field] = value
    with pytest.raises(actions.ActionRejected, match=code):
        actions.apply(result, operation, event.pay_at)


@pytest.mark.parametrize(
    "field,stamp,code",
    [
        (
            "recorded_at",
            dividend().pay_at + timedelta(microseconds=1),
            "ACTION_RECEIPT_FROM_FUTURE",
        ),
        (
            "available_at",
            dividend().pay_at + timedelta(microseconds=1),
            "ACTION_RECEIPT_FROM_FUTURE",
        ),
        (
            "finalized_at",
            dividend().available_at - timedelta(microseconds=1),
            "ACTION_FINALIZATION_INVALID",
        ),
        (
            "finalized_at",
            dividend().pay_at + timedelta(microseconds=1),
            "ACTION_FINALIZATION_INVALID",
        ),
        (
            "payment_confirmed_at",
            dividend().pay_at - timedelta(microseconds=1),
            "ACTION_PAYMENT_CONFIRMATION_INVALID",
        ),
        (
            "payment_confirmed_at",
            dividend().pay_at + timedelta(microseconds=1),
            "ACTION_PAYMENT_CONFIRMATION_INVALID",
        ),
    ],
)
def test_receipt_clock_boundaries(holding, field, stamp, code):
    event = dividend()
    operation = payload(event, "pay", event.pay_at)
    operation["receipt"][field] = replay.encode(stamp)
    with pytest.raises(actions.ActionRejected, match=code):
        actions.apply(holding, operation, event.pay_at)


@pytest.mark.parametrize(
    "change,code",
    [
        ({"phase": "automatic"}, "ACTION_PHASE_INVALID"),
        ({"phase": "split"}, "ACTION_PHASE_INVALID"),
        ({"action_key": "different"}, "ACTION_KEY_MISMATCH"),
        ({"terms_hash": "0" * 64}, "ACTION_TERMS_HASH_MISMATCH"),
        ({"unexpected": True}, "ACTION_INPUT_INVALID"),
    ],
)
def test_operation_payload_is_strict(holding, change, code):
    event = dividend()
    value = payload(event, "record", event.record_at) | change
    with pytest.raises(actions.ActionRejected, match=code):
        actions.apply(holding, value, event.record_at)


def test_noncanonical_terms_cannot_create_an_alternate_binding(holding):
    event = dividend()
    value = payload(event, "record", event.record_at)
    value["action"]["gross_per_share"] = "1.00"
    value["terms_hash"] = replay.digest(value["action"])
    with pytest.raises(actions.ActionRejected, match="ACTION_TERMS_HASH_MISMATCH"):
        actions.apply(holding, value, event.record_at)


@pytest.mark.parametrize("event", [replace(dividend(), currency="USD"), split(currency="USD")])
def test_cross_currency_action_is_rejected(holding, event):
    phase = "record" if isinstance(event, kernel.Dividend) else "split"
    with pytest.raises(actions.ActionRejected, match="ACTION_CURRENCY_MISMATCH"):
        apply(holding, event, phase, SECOND_CLOSE)


def test_changed_dividend_terms_and_action_kind_cannot_reuse_key(holding):
    event = dividend()
    result = apply(holding, event, "record", event.record_at)
    changed = replace(event, gross_per_share=D("2"))
    with pytest.raises(actions.ActionRejected, match="ACTION_TERMS_CONFLICT"):
        apply(result, changed, "accrue", event.ex_at)
    other_kind = split(action_id=event.action_id)
    with pytest.raises(actions.ActionRejected, match="ACTION_TERMS_CONFLICT"):
        apply(result, other_kind, "split", SECOND_CLOSE)
    status = actions.phase_status(result, changed, event.ex_at)
    assert not status["complete"] and status["reasons"] == ["ACTION_TERMS_CONFLICT"]


@pytest.mark.parametrize("ratio,quantity", [("2", "2000"), ("0.5", "500"), ("1", "1000")])
def test_integer_split_preserves_cash_cost_and_retry(holding, ratio, quantity):
    event = split(ratio=D(ratio))
    result = apply(holding, event, "split", SECOND_OPEN)
    before, after = kernel.project(holding), kernel.project(result)
    assert after.position(INSTRUMENT).quantity == D(quantity)
    assert after.position(INSTRUMENT).cost == before.position(INSTRUMENT).cost
    assert after.cash == before.cash and after.fees == before.fees
    assert result.events[-1].reason == "terms_hash=" + actions.terms_hash(event)
    assert apply(result, event, "split", SECOND_CLOSE) is result
    assert actions.phase_status(result, event, SECOND_CLOSE)["complete"]


def test_split_fractional_result_has_no_partial_financial_effect(holding):
    original = replay.account_payload(holding)
    with pytest.raises(actions.ActionRejected, match="ACTION_FRACTIONAL_UNSUPPORTED"):
        apply(holding, split(ratio=D("0.0005")), "split", SECOND_OPEN)
    assert replay.account_payload(holding) == original and holding.issues == ()


@pytest.mark.parametrize("status", ["accepted", "pending"])
def test_split_blocks_all_unresolved_orders(account, rules, calendar, status):
    accepted = kernel.submit_order(account, request(), rules, calendar)
    if status == "pending":
        accepted = kernel.confirm_open(accepted, "buy-1", None, CLOSE)
    with pytest.raises(actions.ActionRejected, match="ACTION_EXECUTION_UNRESOLVED"):
        apply(accepted, split(), "split", SECOND_OPEN)


@pytest.mark.parametrize("delta", [timedelta(0), timedelta(microseconds=1)])
def test_late_split_cannot_rebase_already_filled_new_units(holding, rules, calendar, delta):
    next_buy = request(
        order_id="later",
        intent_id="later",
        decision_at=CLOSE + timedelta(minutes=3),
        data_available_at=CLOSE,
        submitted_at=CLOSE + timedelta(minutes=4),
    )
    accepted = kernel.submit_order(holding, next_buy, rules, calendar)
    filled = kernel.confirm_open(
        accepted,
        "later",
        evidence(
            "5",
            opens_at=SECOND_OPEN,
            available_at=SECOND_CLOSE,
        ),
        SECOND_CLOSE,
    )
    event = split(effective_at=SECOND_OPEN - delta)
    with pytest.raises(actions.ActionRejected, match="ACTION_SPLIT_ORDERING_CONFLICT"):
        apply(filled, event, "split", SECOND_CLOSE)
    assert kernel.project(filled).position(INSTRUMENT).quantity == 2000


def test_split_then_new_unit_trade_preserves_cost_and_original_split_retry(
    holding, rules, calendar
):
    event = split(effective_at=CLOSE + timedelta(minutes=3))
    result = apply(holding, event, "split", event.effective_at)
    sell = request(
        order_id="sell-new-units",
        intent_id="sell-new-units",
        side="sell",
        quantity=D("2000"),
        cash_budget=D(0),
        decision_at=event.effective_at,
        data_available_at=CLOSE,
        submitted_at=event.effective_at + timedelta(minutes=1),
    )
    accepted = kernel.submit_order(result, sell, rules, calendar)
    filled = kernel.confirm_open(
        accepted,
        sell.order_id,
        evidence(
            "5",
            opens_at=SECOND_OPEN,
            available_at=SECOND_CLOSE,
        ),
        SECOND_CLOSE,
    )
    balances = kernel.project(filled)
    assert balances.position(INSTRUMENT).quantity == 0
    assert balances.position(INSTRUMENT).cost == 0
    assert balances.cash == D("99980") and balances.fees == 20
    assert apply(filled, event, "split", SECOND_CLOSE) is filled


def test_same_split_key_with_revised_terms_is_rejected(holding):
    event = split()
    result = apply(holding, event, "split", SECOND_OPEN)
    with pytest.raises(actions.ActionRejected, match="ACTION_TERMS_CONFLICT"):
        apply(result, replace(event, ratio=D("3")), "split", SECOND_CLOSE)


@pytest.mark.parametrize("delta", [timedelta(0), timedelta(microseconds=1)])
def test_split_cannot_revise_units_of_already_fixed_dividend_entitlement(holding, delta):
    event = dividend()
    registered = apply(holding, event, "record", event.record_at)
    earlier_split = split(effective_at=event.record_at - delta)
    with pytest.raises(actions.ActionRejected, match="ACTION_SPLIT_ORDERING_CONFLICT"):
        apply(registered, earlier_split, "split", event.ex_at)
    assert registered.entitlements[0].quantity == 1000


def test_split_after_dividend_record_keeps_original_entitlement_units(holding):
    event = dividend()
    registered = apply(holding, event, "record", event.record_at)
    doubled = apply(registered, split(), "split", SECOND_OPEN)
    paid = apply(apply(doubled, event, "accrue", SECOND_OPEN), event, "pay", event.pay_at)
    assert paid.entitlements[0].quantity == 1000
    assert kernel.project(paid).position(INSTRUMENT).quantity == 2000
    assert kernel.project(paid).cash == D("90890")


def test_phase_status_only_requires_phases_due_as_of(holding):
    event = dividend()
    assert actions.phase_status(holding, event, event.record_at - timedelta(microseconds=1)) == {
        "action_key": event.action_id,
        "kind": "cash_dividend",
        "terms_hash": actions.terms_hash(event),
        "required_phase": None,
        "completed_phase": None,
        "complete": True,
        "reasons": [],
    }
    assert actions.phase_status(holding, event, event.record_at)["reasons"] == [
        "ACTION_RECORD_MISSING"
    ]
    registered = apply(holding, event, "record", event.record_at)
    assert actions.phase_status(registered, event, event.record_at)["complete"]
    assert actions.phase_status(registered, event, event.ex_at)["reasons"] == [
        "ACTION_ACCRUAL_MISSING"
    ]
    accrued = apply(registered, event, "accrue", event.ex_at)
    assert actions.phase_status(accrued, event, event.pay_at - timedelta(microseconds=1))[
        "complete"
    ]
    assert actions.phase_status(accrued, event, event.pay_at)["reasons"] == [
        "ACTION_PAYMENT_UNCONFIRMED"
    ]
    paid = apply(accrued, event, "pay", event.pay_at)
    assert actions.phase_status(paid, event, event.pay_at)["complete"]
    assert actions.phase_status(paid, event, event.record_at)["completed_phase"] == "record"


def test_split_status_and_pre_creation_actions(account):
    event = split()
    assert actions.phase_status(account, event, event.effective_at)["reasons"] == [
        "ACTION_SPLIT_MISSING"
    ]
    old = replace(event, effective_at=START - timedelta(days=1))
    assert actions.phase_status(account, old, START)["complete"]
    with pytest.raises(actions.ActionRejected, match="ACTION_BEFORE_ACCOUNT"):
        apply(account, old, "split", SECOND_OPEN)


def test_server_clock_cannot_regress(holding):
    event = dividend()
    late = apply(holding, event, "record", event.pay_at)
    with pytest.raises(actions.ActionRejected, match="ACTION_CLOCK_REGRESSED"):
        apply(late, event, "accrue", event.ex_at)


def test_fixed_precision_and_rounding_ignore_ambient_traps(holding):
    event = replace(
        dividend(), gross_per_share=D("0.123456789012"), withholding_rate=D("0.123456789012")
    )
    baseline = holding
    for phase in ("record", "accrue", "pay"):
        baseline = apply(baseline, event, phase, event.pay_at)
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        actual = holding
        for phase in ("record", "accrue", "pay"):
            actual = apply(actual, event, phase, event.pay_at)
        assert actions.phase_status(actual, event, event.pay_at)["complete"]
    assert actual == baseline


def test_receipt_and_account_inputs_are_not_mutated(holding):
    event = dividend()
    value = payload(event, "record", event.record_at)
    old = deepcopy(value)
    result = actions.apply(holding, value, event.record_at)
    assert value == old and not holding.entitlements and result.entitlements


@pytest.mark.parametrize("kind", ["dividend", "split"])
def test_coverage_checks_bound_actions_before_time_filtering(holding, kind):
    event = dividend() if kind == "dividend" else split()
    phase = "record" if kind == "dividend" else "split"
    state = apply(holding, event, phase, SECOND_CLOSE)
    assert actions.coverage_status(state, (event,)) == []
    assert actions.coverage_status(state, ()) == ["ACTION_HISTORY_OMITTED"]
    for stamp in (START - timedelta(days=1), dividend().pay_at + timedelta(days=20)):
        if kind == "dividend":
            changed = replace(
                event,
                record_at=stamp,
                ex_at=stamp + timedelta(days=1),
                pay_at=stamp + timedelta(days=2),
            )
        else:
            changed = replace(event, effective_at=stamp)
        assert actions.coverage_status(state, (changed,)) == ["ACTION_TERMS_CONFLICT"]


def test_coverage_paid_dividend_remains_bound_and_new_actions_are_not_due_checks(holding):
    event = dividend()
    state = holding
    for phase in ("record", "accrue", "pay"):
        state = apply(state, event, phase, event.pay_at)
    assert actions.coverage_status(state, (event, split())) == []
    assert actions.coverage_status(state, (split(),)) == ["ACTION_HISTORY_OMITTED"]


def test_coverage_duplicate_and_unsupported_are_explicit(holding):
    event = dividend()
    assert actions.coverage_status(holding, (event, event)) == ["ACTION_DUPLICATE_KEY"]
    unsupported = UnsupportedAction("rights", INSTRUMENT, "CNY", SECOND_OPEN, START, "rights")
    assert actions.coverage_status(holding, (unsupported,)) == ["ACTION_UNSUPPORTED"]
    assert actions.coverage_status(holding, (unsupported, unsupported)) == ["ACTION_UNSUPPORTED"]


def test_coverage_invalid_shapes_and_terms_are_never_approved(holding):
    assert actions.coverage_status(holding, None) == ["ACTION_INPUT_INVALID"]
    assert actions.coverage_status(None, ()) == ["ACTION_INPUT_INVALID"]
    assert actions.coverage_status(holding, (split(ratio=D("0")),)) == ["ACTION_INPUT_INVALID"]
