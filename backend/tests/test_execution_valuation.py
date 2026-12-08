"""Fictional account valuation and historical-prefix boundaries, never live prices."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal, Inexact, localcontext

import pytest
from test_execution_kernel import (
    CLOSE,
    INSTRUMENT,
    OPEN,
    SECOND_CLOSE,
    SECOND_OPEN,
    START,
    bought,
    dividend,
    evidence,
    request,
)
from test_execution_replay import fact

from laicai.execution import kernel, readiness, replay, valuation

D = Decimal


@pytest.fixture
def rules():
    return kernel.Rules(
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


@pytest.fixture
def calendar():
    return kernel.Calendar(
        (kernel.Session(OPEN, CLOSE), kernel.Session(SECOND_OPEN, SECOND_CLOSE)),
        START - timedelta(days=1),
        SECOND_CLOSE + timedelta(days=1),
        START,
    )


@pytest.fixture
def account():
    return kernel.Account("test-account", "CNY", D("100000"), START)


def price(amount="10", at=CLOSE):
    return valuation.PriceReceipt(
        "fixture-close/v1",
        "snapshot-1",
        "bar-1",
        "a" * 64,
        kernel.Price(INSTRUMENT, "CNY", D(amount), at, at + timedelta(minutes=1), "raw"),
        at + timedelta(minutes=2),
    )


def actions(at=CLOSE, **changes):
    return replace(
        valuation.ActionCoverage(
            "fixture-actions/v1",
            "b" * 64,
            INSTRUMENT,
            "CNY",
            START,
            at,
            at + timedelta(minutes=1),
            at + timedelta(minutes=2),
            True,
            (),
        ),
        **changes,
    )


def report(account, *, at=CLOSE, known=None, receipts=None, coverage="default", **changes):
    args = {
        "instrument_id": INSTRUMENT,
        "revision": 2,
        "state_hash": replay.account_hash(account),
        "binding_hash": "c" * 64,
        "last_fact_at": max(
            (event.booked_at for event in account.events), default=account.created_at
        ),
        "as_of": at,
        "known_at": known or at + timedelta(hours=1),
        "prices": (price(at=at),) if receipts is None else receipts,
        "actions": actions(at) if coverage == "default" else coverage,
        **changes,
    }
    return valuation.evaluate(account, **args)


def codes(value):
    return {reason["code"] for reason in value["reasons"]}


def confirm_payload(value=None, order_id="buy-1"):
    value = value or evidence()
    encoded = replay.encode(value)
    return {
        "order_id": order_id,
        "evidence": encoded,
        "receipt": {
            "source_id": "fixture-open/v1",
            "recorded_at": replay.encode(value.available_at),
            "input_hash": replay.digest(encoded),
            "id": replay.digest({"source_id": "fixture-open/v1", "evidence": encoded}),
        },
    }


def submit_payload(rules, calendar, value=None):
    return {
        "request": replay.encode(value or request()),
        "rules": replay.encode(rules),
        "calendar": replay.encode(calendar),
    }


def test_exact_components_fee_separation_and_no_nav_return_or_benchmark(account, rules, calendar):
    held = bought(account, rules, calendar)
    before = report(held)
    assert before["status"] == "complete"
    assert before["components"] == {
        "cash": "89990",
        "frozen_cash": "0",
        "available_cash": "89990",
        "fees": "10",
        "held_market_value": "10000",
        "receivables": "0",
        "payables": "0",
        "equity": "99990",
    }
    higher = report(held, receipts=(price("11"),))
    assert higher["components"]["equity"] == "100990"
    sell = request(
        order_id="sell-1",
        intent_id="sell-intent",
        side="sell",
        cash_budget=D("0"),
        decision_at=CLOSE + timedelta(minutes=3),
        submitted_at=CLOSE + timedelta(minutes=4),
        data_available_at=CLOSE + timedelta(minutes=2),
    )
    accepted = kernel.submit_order(held, sell, rules, calendar)
    sold = kernel.confirm_open(
        accepted,
        "sell-1",
        evidence("11", evidence_id="sell-open", opens_at=SECOND_OPEN, available_at=SECOND_CLOSE),
        SECOND_CLOSE,
    )
    final = report(sold, at=SECOND_CLOSE, receipts=())
    assert final["components"]["equity"] == "100979"
    assert final["components"]["fees"] == "21"
    assert final["positions"] == []
    assert final["components"]["held_market_value"] == "0"
    assert not {"nav", "return", "cumulative_return", "benchmark"} & final.keys()
    assert replay.encode(final) == final
    assert before["components"]["equity"] == "99990"


def test_zero_holdings_are_proven_zero_without_price_or_action_receipt(account):
    result = report(account, receipts=(), coverage=None, revision=0)
    assert result["status"] == "complete" and result["sources"] == []
    assert result["components"]["held_market_value"] == "0"
    assert result["components"]["equity"] == "100000"


def test_future_accepted_order_reserves_cash_without_double_counting(account, rules, calendar):
    accepted = kernel.submit_order(account, request(), rules, calendar)
    result = report(accepted, at=START + timedelta(minutes=1), receipts=(), coverage=None)
    assert result["status"] == "complete"
    assert result["components"]["cash"] == result["components"]["equity"] == "100000"
    assert result["components"]["frozen_cash"] == "10010"
    assert result["components"]["available_cash"] == "89990"


@pytest.mark.parametrize("at", [OPEN, OPEN + timedelta(seconds=1), CLOSE])
def test_unscanned_accepted_order_after_original_open_is_not_false_complete(
    account, rules, calendar, at
):
    accepted = kernel.submit_order(account, request(), rules, calendar)
    result = report(accepted, at=at, receipts=(), coverage=None)
    assert result["status"] == "incomplete"
    assert codes(result) == {"EXECUTION_UNRESOLVED"}
    assert result["components"]["cash"] == "100000"
    assert result["components"]["frozen_cash"] == "10010"
    assert result["components"]["held_market_value"] is result["components"]["equity"] is None


def test_pending_order_and_late_confirmation_produce_distinct_reports(account, rules, calendar):
    accepted = kernel.submit_order(account, request(), rules, calendar)
    pending = kernel.confirm_open(accepted, "buy-1", None, CLOSE + timedelta(minutes=1))
    before = report(pending, receipts=(), coverage=None)
    confirmed = kernel.confirm_open(pending, "buy-1", evidence(), CLOSE + timedelta(hours=2))
    after = report(confirmed, known=CLOSE + timedelta(hours=3), revision=3)
    assert before["status"] == "incomplete" and after["status"] == "complete"
    assert before["components"]["equity"] is None
    assert after["components"]["equity"] == "99990"
    assert before["account_state_hash"] != after["account_state_hash"]
    assert after["as_of"] == before["as_of"]
    assert after["known_at"] != before["known_at"]


@pytest.mark.parametrize("state", ["running", "paused", "stopped"])
def test_lifecycle_does_not_disable_valuation(account, rules, calendar, state):
    held = replace(bought(account, rules, calendar), desired_state=state)
    assert report(held)["components"]["equity"] == "99990"


@pytest.mark.parametrize("kind", ["missing", "stale"])
def test_missing_or_stale_price_is_null_not_zero(account, rules, calendar, kind):
    held = bought(account, rules, calendar)
    receipts = () if kind == "missing" else (price(at=CLOSE - timedelta(days=1)),)
    result = report(held, receipts=receipts)
    assert codes(result) == {"PRICE_MISSING" if kind == "missing" else "PRICE_STALE"}
    assert result["components"]["held_market_value"] is result["components"]["equity"] is None
    assert result["positions"][0]["unit_price"] is None
    assert result["positions"][0]["market_value"] is None
    assert result["positions"][0]["quantity"] == "1000"
    assert result["components"]["cash"] == "89990"


def test_position_and_source_reference_are_exact_and_json_safe(account, rules, calendar):
    result = report(bought(account, rules, calendar))
    assert result["positions"] == [
        {
            "instrument_id": INSTRUMENT,
            "quantity": "1000",
            "cost": "10010",
            "unit_price": "10",
            "market_value": "10000",
            "source_ref": "bar-1",
        }
    ]
    assert result["sources"][0] == {
        "instrument_id": INSTRUMENT,
        "source_id": "fixture-close/v1",
        "snapshot_id": "snapshot-1",
        "bar_id": "bar-1",
        "price_as_of": replay.encode(CLOSE),
        "available_at": replay.encode(CLOSE + timedelta(minutes=1)),
        "recorded_at": replay.encode(CLOSE + timedelta(minutes=2)),
        "input_hash": "a" * 64,
    }


@pytest.mark.parametrize(
    "kind",
    [
        "currency",
        "identity",
        "future_price",
        "future_receipt",
        "receipt_before_available",
        "duplicate",
        "bad_hash",
    ],
)
def test_wrong_or_future_receipts_are_rejected_not_silently_downgraded(
    account, rules, calendar, kind
):
    receipt = price()
    if kind == "currency":
        receipt = replace(receipt, price=replace(receipt.price, currency="USD"))
    elif kind == "identity":
        receipt = replace(receipt, price=replace(receipt.price, instrument_id="TEST:OTHER"))
    elif kind == "future_price":
        receipt = price(at=CLOSE + timedelta(minutes=1))
    elif kind == "future_receipt":
        receipt = replace(receipt, recorded_at=CLOSE + timedelta(hours=2))
    elif kind == "receipt_before_available":
        receipt = replace(receipt, recorded_at=CLOSE)
    elif kind == "bad_hash":
        receipt = replace(receipt, input_hash="fake")
    with pytest.raises(valuation.ValuationRejected):
        report(
            bought(account, rules, calendar),
            receipts=(receipt, receipt) if kind == "duplicate" else (receipt,),
        )


def test_source_denial_is_preserved_but_does_not_replace_bookkept_cash(account, rules, calendar):
    result = report(bought(account, rules, calendar), extra_reasons=("PRICE_SOURCE_NOT_APPROVED",))
    assert codes(result) == {"PRICE_SOURCE_NOT_APPROVED"}
    assert result["components"]["equity"] is None and result["components"]["cash"] == "89990"
    assert result["positions"][0]["unit_price"] == "10"
    assert result["positions"][0]["market_value"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"complete": False},
        {"covered_from": START + timedelta(microseconds=1)},
        {"covered_through": CLOSE - timedelta(microseconds=1)},
    ],
)
def test_known_empty_actions_need_complete_lifetime_coverage(account, rules, calendar, changes):
    result = report(bought(account, rules, calendar), coverage=actions(**changes))
    assert codes(result) == {"ACTION_COVERAGE_INCOMPLETE"}
    assert result["components"]["equity"] is None


def test_sold_out_position_still_requires_company_action_history(account, rules, calendar):
    held = bought(account, rules, calendar)
    sold = replace(
        held,
        events=(
            *held.events,
            kernel.Event(
                "synthetic-sell",
                "fill",
                CLOSE,
                CLOSE + timedelta(minutes=3),
                instrument_id=INSTRUMENT,
                quantity=D("-1000"),
                cost=D("-10010"),
                cash=D("10000"),
            ),
        ),
    )
    result = report(sold, receipts=(), coverage=None)
    assert result["positions"] == [] and codes(result) == {"ACTION_COVERAGE_MISSING"}
    assert result["components"]["equity"] is None


@pytest.mark.parametrize("kind", ["dividend", "split", "unsupported"])
@pytest.mark.parametrize(
    "when,blocked",
    [
        (START - timedelta(microseconds=1), False),
        (START, True),
        (CLOSE, True),
        (CLOSE + timedelta(microseconds=1), False),
    ],
)
def test_unprocessed_action_lifecycle_boundaries(account, rules, calendar, kind, when, blocked):
    if kind == "dividend":
        event = replace(
            dividend(),
            record_at=when,
            ex_at=when + timedelta(days=1),
            pay_at=when + timedelta(days=2),
            available_at=START,
        )
    elif kind == "split":
        event = readiness.SplitEvent("split", INSTRUMENT, "CNY", when, START, D("2"))
    else:
        event = readiness.UnsupportedAction(
            "unknown", INSTRUMENT, "CNY", when, START, "rights_issue"
        )
    result = report(bought(account, rules, calendar), coverage=actions(events=(event,)))
    assert (result["status"] == "incomplete") is blocked
    assert ("CORPORATE_ACTION_UNACCOUNTED" in codes(result)) is blocked


def test_existing_entitlement_is_not_assumed_accounted_even_with_empty_source(
    account, rules, calendar
):
    held = bought(account, rules, calendar)
    entitled = replace(held, entitlements=(kernel.Entitlement(dividend(), D("1000")),))
    assert codes(report(entitled)) == {"CORPORATE_ACTION_UNACCOUNTED", "ACTION_COVERAGE_INCOMPLETE"}


@pytest.mark.parametrize(
    "kind",
    [
        "wrong_currency",
        "wrong_instrument",
        "future",
        "availability",
        "duplicate",
        "wrong_event_identity",
    ],
)
def test_invalid_action_receipts_fail_closed(account, rules, calendar, kind):
    coverage = actions()
    if kind == "wrong_currency":
        coverage = replace(coverage, currency="USD")
    elif kind == "wrong_instrument":
        coverage = replace(coverage, instrument_id="TEST:OTHER")
    elif kind == "future":
        coverage = replace(coverage, recorded_at=CLOSE + timedelta(hours=2))
    elif kind == "availability":
        coverage = replace(coverage, available_at=CLOSE + timedelta(minutes=3))
    else:
        event = readiness.SplitEvent(
            "split",
            INSTRUMENT if kind == "duplicate" else "TEST:OTHER",
            "CNY",
            CLOSE,
            START,
            D("2"),
        )
        coverage = replace(coverage, events=(event, event) if kind == "duplicate" else (event,))
    with pytest.raises(valuation.ValuationRejected):
        report(bought(account, rules, calendar), coverage=coverage)


@pytest.mark.parametrize(
    "changes",
    [
        {"state_hash": "a" * 64},
        {"binding_hash": "bad"},
        {"revision": True},
        {"revision": -1},
        {"last_fact_at": START - timedelta(microseconds=1)},
        {"known_at": CLOSE - timedelta(microseconds=1)},
        {"as_of": START - timedelta(microseconds=1)},
        {"known_at": CLOSE.replace(tzinfo=None)},
    ],
)
def test_invalid_state_binding_or_clock_is_rejected(account, changes):
    with pytest.raises(valuation.ValuationRejected):
        report(account, **changes)


def test_later_financial_effect_cannot_be_mixed_into_past_eod(account, rules, calendar):
    accepted = kernel.submit_order(account, request(), rules, calendar)
    with pytest.raises(valuation.ValuationRejected, match="HISTORICAL_STATE_UNAVAILABLE"):
        report(accepted, at=START, known=CLOSE, receipts=(), coverage=None)


def test_ambient_decimal_precision_and_traps_do_not_change_valuation(account, rules, calendar):
    held = bought(account, rules, calendar)
    expected = report(held, receipts=(price("10.123456789012"),))
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        actual = report(held, receipts=(price("10.123456789012"),))
    assert actual == expected
    assert actual["components"]["held_market_value"] == "10123.456789012"


def test_account_integrity_issue_preserves_cash_but_never_equity(account):
    result = report(
        replace(account, issues=("unknown-corporate-action",)), receipts=(), coverage=None
    )
    assert codes(result) == {"ACCOUNT_INTEGRITY_ISSUE"}
    assert result["components"]["equity"] is None and result["components"]["cash"] == "100000"


def test_select_state_includes_late_old_confirmation_without_requiring_asof_after_booked(
    account, rules, calendar
):
    accepted, submit = fact(account, "submit", submit_payload(rules, calendar))
    confirmed, confirm = fact(accepted, "confirm", confirm_payload(), CLOSE + timedelta(hours=2), 2)
    old, revision, _, stamp = valuation.select_state(
        account, [submit, confirm], as_of=CLOSE, known_at=CLOSE + timedelta(hours=1)
    )
    assert old == accepted and revision == 1 and stamp == START + timedelta(minutes=1)
    new, revision, fact_id, stamp = valuation.select_state(
        account, [submit, confirm], as_of=CLOSE, known_at=CLOSE + timedelta(hours=3)
    )
    assert new == confirmed and revision == 2 and stamp == CLOSE + timedelta(hours=2)
    assert fact_id == replay.digest({"account_id": account.account_id, **confirm})
    assert (
        report(old, known=CLOSE + timedelta(hours=1), receipts=(), coverage=None)["status"]
        == "incomplete"
    )
    assert report(new, known=CLOSE + timedelta(hours=3))["status"] == "complete"


def test_select_state_excludes_whole_next_day_reservation_and_all_later_facts(
    account, rules, calendar
):
    accepted, submit = fact(account, "submit", submit_payload(rules, calendar))
    confirmed, confirm = fact(
        accepted, "confirm", confirm_payload(), CLOSE + timedelta(minutes=2), 2
    )
    later = request(
        order_id="next",
        intent_id="next",
        decision_at=CLOSE + timedelta(minutes=3),
        submitted_at=CLOSE + timedelta(minutes=3),
    )
    next_account, later_fact = fact(
        confirmed, "submit", submit_payload(rules, calendar, later), later.submitted_at, 3
    )
    _, stop = fact(next_account, "state", {"state": "stopped"}, SECOND_OPEN, 4)
    selected, revision, _, stamp = valuation.select_state(
        account, [submit, confirm, later_fact, stop], as_of=CLOSE, known_at=SECOND_CLOSE
    )
    assert selected == confirmed and revision == 2 and stamp == CLOSE + timedelta(minutes=2)
    assert len(selected.orders) == 1 and selected.desired_state == "running"


def test_select_state_rejects_old_effect_after_future_financial_prefix_cut(
    account, rules, calendar
):
    accepted, submit = fact(account, "submit", submit_payload(rules, calendar))
    later = request(
        order_id="next",
        intent_id="next",
        decision_at=CLOSE + timedelta(minutes=3),
        submitted_at=CLOSE + timedelta(minutes=3),
    )
    second, reserve = fact(
        accepted, "submit", submit_payload(rules, calendar, later), later.submitted_at, 2
    )
    _, late = fact(second, "confirm", confirm_payload(), CLOSE + timedelta(hours=2), 3)
    with pytest.raises(valuation.ValuationRejected, match="HISTORICAL_STATE_UNAVAILABLE"):
        valuation.select_state(
            account, [submit, reserve, late], as_of=CLOSE, known_at=CLOSE + timedelta(hours=3)
        )
    # An event not yet known cannot invalidate an earlier known-at report.
    earlier, revision, _, _ = valuation.select_state(
        account, [submit, reserve, late], as_of=CLOSE, known_at=CLOSE + timedelta(hours=1)
    )
    assert earlier == accepted and revision == 1


def test_nonfinancial_post_asof_facts_are_allowed_in_intact_prefix(account):
    updated, pause = fact(account, "state", {"state": "paused"}, CLOSE + timedelta(hours=1), 1)
    selected, revision, _, stamp = valuation.select_state(
        account, [pause], as_of=CLOSE, known_at=CLOSE + timedelta(hours=2)
    )
    assert selected == updated and revision == 1 and stamp > CLOSE
    assert (
        report(selected, receipts=(), coverage=None, known=CLOSE + timedelta(hours=2))["status"]
        == "complete"
    )


@pytest.mark.parametrize("tamper", ["id", "sequence", "events", "result_hash", "extra", "missing"])
def test_select_state_validates_full_fact_chain_and_optional_ids(account, rules, calendar, tamper):
    _, value = fact(account, "submit", submit_payload(rules, calendar))
    value = deepcopy(value)
    if tamper == "id":
        value["id"] = "wrong"
    elif tamper == "sequence":
        value["sequence"] = 2
    elif tamper == "events":
        value["events"][0]["frozen"] = "0"
    elif tamper == "result_hash":
        value["result_hash"] = "a" * 64
    elif tamper == "extra":
        value["approved"] = True
    else:
        del value["previous_hash"]
    with pytest.raises(valuation.ValuationRejected, match="VALUATION_HISTORY_INVALID"):
        valuation.select_state(account, [value], as_of=CLOSE, known_at=CLOSE)


def test_initial_prefix_and_exact_known_boundary_return_stable_revision(account, rules, calendar):
    accepted, value = fact(account, "submit", submit_payload(rules, calendar))
    value["id"] = replay.digest({"account_id": account.account_id, **value})
    assert valuation.select_state(account, [value], as_of=START, known_at=START) == (
        account,
        0,
        None,
        START,
    )
    assert valuation.select_state(account, [value], as_of=CLOSE, known_at=CLOSE) == (
        accepted,
        1,
        value["id"],
        START + timedelta(minutes=1),
    )


def test_fractional_positions_and_cash_keep_decimal_strings_without_float_roundtrip(account):
    fractional = replace(
        account,
        initial_cash=D("999999999999999.123456789012"),
        events=(
            kernel.Event(
                "fractional",
                "fill",
                START,
                START,
                instrument_id=INSTRUMENT,
                quantity=D("1.123456789012"),
                cost=D("10.123456789012"),
            ),
        ),
    )
    result = report(fractional, receipts=(price("1.000000000001"),))
    assert result["components"]["cash"] == "999999999999999.123456789012"
    assert result["positions"][0]["quantity"] == "1.123456789012"
    assert result["positions"][0]["cost"] == "10.123456789012"
    assert result["positions"][0]["market_value"] == "1.123456789013123456789012"
    assert isinstance(result["components"]["equity"], str)


def test_receipt_known_exact_boundary_allowed_but_one_microsecond_later_rejected(
    account, rules, calendar
):
    held = bought(account, rules, calendar)
    known = CLOSE + timedelta(hours=1)
    receipt = replace(price(), recorded_at=known)
    assert report(held, receipts=(receipt,), known=known)["status"] == "complete"
    with pytest.raises(valuation.ValuationRejected, match="PRICE_FROM_FUTURE"):
        report(
            held,
            receipts=(replace(receipt, recorded_at=known + timedelta(microseconds=1)),),
            known=known,
        )


def test_adjusted_price_cannot_be_smuggled_through_a_mutated_dataclass(account):
    supplied = price()
    object.__setattr__(supplied.price, "basis", "adjusted")
    with pytest.raises(valuation.ValuationRejected):
        report(account, receipts=(supplied,))


def test_invalid_ledger_never_returns_an_incomplete_zero_balance(account):
    broken = replace(
        account, events=(kernel.Event("broken", "fill", START, START, cash=D("-100001")),)
    )
    with pytest.raises(valuation.ValuationRejected):
        report(broken)


def test_archival_noop_is_preserved_as_revision_without_changing_value(account):
    updated, archived = fact(
        account, "archive", {"archived": True}, CLOSE + timedelta(minutes=1), 1
    )
    selected, revision, _, last = valuation.select_state(
        account, [archived], as_of=CLOSE, known_at=CLOSE + timedelta(hours=1)
    )
    assert selected == updated == account and revision == 1 and last == CLOSE + timedelta(minutes=1)
    result = report(selected, revision=revision, last_fact_at=last, receipts=(), coverage=None)
    assert result["status"] == "complete" and result["components"]["equity"] == "100000"
