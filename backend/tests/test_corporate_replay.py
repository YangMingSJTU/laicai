"""Rebuild v4 action and trade facts without fetching newer action receipts."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from test_corporate_actions import payload, split
from test_execution_kernel import (
    CLOSE,
    INSTRUMENT,
    SECOND_CLOSE,
    SECOND_OPEN,
    account,
    calendar,
    dividend,
    evidence,
    request,
    rules,
)
from test_execution_replay import fact

from laicai.execution import corporate_actions as actions
from laicai.execution import kernel, replay

__all__ = ["account", "calendar", "rules"]
D = Decimal


def confirmation(order_id, opening):
    encoded = replay.encode(opening)
    source = "fixture-open/v1"
    return {
        "order_id": order_id,
        "evidence": encoded,
        "receipt": {
            "id": replay.digest({"source_id": source, "evidence": encoded}),
            "source_id": source,
            "recorded_at": replay.encode(opening.available_at),
            "input_hash": replay.digest(encoded),
        },
    }


def bought_chain(account, rules, calendar):
    order = request()
    submitted, submit = fact(
        account,
        "submit",
        {
            "request": replay.encode(order),
            "rules": replay.encode(rules),
            "calendar": replay.encode(calendar),
        },
        at=order.submitted_at,
    )
    holding, confirm = fact(
        submitted,
        "confirm",
        confirmation(order.order_id, evidence()),
        at=CLOSE + timedelta(minutes=2),
        sequence=2,
    )
    return holding, [submit, confirm]


def append_action(account, facts, event, phase, at):
    result, command = fact(
        account, "action", payload(event, phase, at), at=at, sequence=len(facts) + 1
    )
    return result, [*facts, command]


def dividend_chain(account, rules, calendar):
    result, facts = bought_chain(account, rules, calendar)
    event = dividend()
    for phase in ("record", "accrue", "pay"):
        result, facts = append_action(result, facts, event, phase, event.pay_at)
    return result, facts


def test_late_dividend_replay_reconstructs_entitlement_claims_and_cash(account, rules, calendar):
    expected, facts = dividend_chain(account, rules, calendar)
    actual = replay.replay(account, facts)
    assert actual == expected and replay.account_hash(actual) == facts[-1]["result_hash"]
    assert kernel.project(actual).cash == D("90890")
    assert actual.entitlements[0].quantity == 1000
    assert actions.phase_status(actual, dividend(), dividend().pay_at)["complete"]
    for prefix in range(1, len(facts) + 1):
        partial = replay.replay(account, facts[:prefix])
        assert replay.account_hash(partial) == facts[prefix - 1]["result_hash"]


def test_split_followed_by_sale_replays_in_original_share_units(account, rules, calendar):
    result, facts = bought_chain(account, rules, calendar)
    event = split(effective_at=CLOSE + timedelta(minutes=3))
    result, facts = append_action(result, facts, event, "split", event.effective_at)
    sell = request(
        order_id="new-unit-sale",
        intent_id="new-unit-sale",
        side="sell",
        quantity=D("2000"),
        cash_budget=D(0),
        decision_at=event.effective_at,
        data_available_at=CLOSE,
        submitted_at=event.effective_at + timedelta(minutes=1),
    )
    result, submit = fact(
        result,
        "submit",
        {
            "request": replay.encode(sell),
            "rules": replay.encode(rules),
            "calendar": replay.encode(calendar),
        },
        at=sell.submitted_at,
        sequence=4,
    )
    result, confirm = fact(
        result,
        "confirm",
        confirmation(
            sell.order_id,
            evidence(
                "5",
                opens_at=SECOND_OPEN,
                available_at=SECOND_CLOSE,
            ),
        ),
        at=SECOND_CLOSE,
        sequence=5,
    )
    actual = replay.replay(account, [*facts, submit, confirm])
    assert actual == result
    balances = kernel.project(actual)
    assert balances.cash == D("99980") and balances.fees == 20
    assert balances.position(INSTRUMENT).quantity == balances.position(INSTRUMENT).cost == 0
    assert balances.realized_pnl == -20


@pytest.mark.parametrize("phase", ["record", "accrue", "pay"])
def test_separate_duplicate_commands_have_no_new_financial_events(account, rules, calendar, phase):
    result, facts = dividend_chain(account, rules, calendar)
    result, duplicate = fact(
        result,
        "action",
        payload(dividend(), phase, dividend().pay_at),
        at=dividend().pay_at,
        sequence=6,
    )
    assert duplicate["events"] == []
    assert duplicate["previous_hash"] == duplicate["result_hash"]
    assert replay.replay(account, [*facts, duplicate]) == result


def test_split_duplicate_does_not_double_quantity(account, rules, calendar):
    holding, facts = bought_chain(account, rules, calendar)
    result, facts = append_action(holding, facts, split(), "split", SECOND_OPEN)
    duplicate, facts = append_action(result, facts, split(), "split", SECOND_CLOSE)
    assert duplicate is result and facts[-1]["events"] == []
    assert kernel.project(replay.replay(account, facts)).position(INSTRUMENT).quantity == 2000


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "source_id",
        "input_hash",
        "available_at",
        "recorded_at",
        "finalized_at",
        "payment_confirmed_at",
    ],
)
def test_receipt_contents_are_covered_by_fact_payload_hash(account, rules, calendar, field):
    _, facts = dividend_chain(account, rules, calendar)
    changed = deepcopy(facts)
    changed[-1]["payload"]["receipt"][field] = "tampered"
    with pytest.raises(replay.ReplayError, match="payload hash mismatch"):
        replay.replay(account, changed)


@pytest.mark.parametrize(
    "field", ["gross_per_share", "withholding_rate", "pay_at", "record_at", "instrument_id"]
)
def test_rehashed_changed_action_terms_still_rejected(account, rules, calendar, field):
    _, facts = dividend_chain(account, rules, calendar)
    changed = deepcopy(facts)
    changed[-1]["payload"]["action"][field] = "tampered"
    changed[-1]["payload_hash"] = replay.digest(changed[-1]["payload"])
    code = "ACTION_TERMS_HASH_MISMATCH" if field == "instrument_id" else "ACTION_INPUT_INVALID"
    with pytest.raises(replay.ReplayError, match=code):
        replay.replay(account, changed)


def test_rehashed_revised_terms_cannot_change_existing_entitlement(account, rules, calendar):
    _, facts = dividend_chain(account, rules, calendar)
    changed = deepcopy(facts)
    revised = replace(dividend(), gross_per_share=D("2"))
    changed[-1]["payload"] = payload(revised, "pay", dividend().pay_at)
    changed[-1]["payload_hash"] = replay.digest(changed[-1]["payload"])
    with pytest.raises(replay.ReplayError, match="ACTION_TERMS_CONFLICT"):
        replay.replay(account, changed)


@pytest.mark.parametrize(
    "field,value", [("events", []), ("result_hash", "0" * 64), ("previous_hash", "0" * 64)]
)
def test_action_result_events_and_state_hash_are_validated(account, rules, calendar, field, value):
    _, facts = dividend_chain(account, rules, calendar)
    changed = deepcopy(facts)
    changed[-1][field] = value
    with pytest.raises(replay.ReplayError, match="mismatch"):
        replay.replay(account, changed)


def test_replay_cannot_pay_from_scheduled_date_without_receipt_confirmation(
    account, rules, calendar
):
    _, facts = dividend_chain(account, rules, calendar)
    changed = deepcopy(facts)
    changed[-1]["payload"]["receipt"]["payment_confirmed_at"] = None
    changed[-1]["payload_hash"] = replay.digest(changed[-1]["payload"])
    with pytest.raises(replay.ReplayError, match="ACTION_PAYMENT_UNCONFIRMED"):
        replay.replay(account, changed)


@pytest.mark.parametrize("target", ["operation", "action", "receipt"])
def test_action_replay_rejects_extra_fields_even_if_rehashed(account, rules, calendar, target):
    _, facts = dividend_chain(account, rules, calendar)
    changed = deepcopy(facts)
    value = changed[-1]["payload"]
    (value if target == "operation" else value[target])["untrusted_override"] = True
    changed[-1]["payload_hash"] = replay.digest(value)
    with pytest.raises(replay.ReplayError, match="ACTION_INPUT_INVALID"):
        replay.replay(account, changed)


def test_action_replay_rejects_gaps_and_regressed_booked_time(account, rules, calendar):
    _, facts = dividend_chain(account, rules, calendar)
    with pytest.raises(replay.ReplayError, match="contiguous"):
        replay.replay(account, [*facts[:2], *facts[3:]])
    changed = deepcopy(facts)
    changed[-1]["processed_at"] = replay.encode(dividend().ex_at)
    with pytest.raises(replay.ReplayError, match="chronological"):
        replay.replay(account, changed)


def test_unknown_operation_remains_rejected(account):
    with pytest.raises(replay.ReplayError, match="unknown account operation"):
        replay.apply_operation(
            account,
            "corporate_action_override",
            {},
            processed_at=account.created_at,
            event_id="unknown",
        )
