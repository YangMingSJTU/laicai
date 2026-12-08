"""Pure synthetic forward-account facts; no data source or service clock involved."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, localcontext

import pytest

from laicai.execution import kernel
from laicai.execution.replay import (
    ReplayError,
    account_hash,
    account_payload,
    apply_operation,
    decode_calendar,
    decode_open_evidence,
    decode_request,
    decode_rules,
    digest,
    encode,
    replay,
)

D = Decimal
START = datetime(2026, 9, 11, 8, tzinfo=UTC)
SUBMITTED = START + timedelta(minutes=1)
OPEN = datetime(2026, 9, 14, 1, 30, tzinfo=UTC)
CLOSE = OPEN + timedelta(hours=5, minutes=30)
CUTOFF = OPEN - timedelta(minutes=15)


@pytest.fixture
def account():
    return kernel.Account("TEST:account", "CNY", D("100000.123456789012"), START)


@pytest.fixture
def rules():
    return kernel.Rules(
        "CNY",
        D("0.01"),
        D("0.01"),
        D("0.001"),
        D("0.002"),
        D("0"),
        D("0"),
        D("0.001"),
        D("1"),
        D("0.01"),
        D("0.1"),
        D("100"),
    )


@pytest.fixture
def calendar():
    return kernel.Calendar(
        (
            kernel.Session(OPEN, CLOSE),
            kernel.Session(OPEN + timedelta(days=1), CLOSE + timedelta(days=1)),
        ),
        START - timedelta(days=1),
        CLOSE + timedelta(days=2),
        START,
    )


@pytest.fixture
def order_request():
    return kernel.Request(
        "TEST:order-1",
        "TEST:intent-1",
        "TEST:asset",
        "buy",
        D("1000.01"),
        D("12345.123456789012"),
        START,
        START,
        SUBMITTED,
        D("100000"),
        START - timedelta(hours=1),
        START,
    )


@pytest.fixture
def submission(order_request, rules, calendar):
    return {"request": encode(order_request), "rules": encode(rules), "calendar": encode(calendar)}


def operation(account, name, payload, at=SUBMITTED, event_id="command:1"):
    return apply_operation(account, name, payload, processed_at=at, event_id=event_id)


def fact(account, name, payload, at=SUBMITTED, sequence=1):
    event_id = f"command:{sequence}"
    updated = operation(account, name, payload, at, event_id)
    return updated, {
        "sequence": sequence,
        "operation": name,
        "payload": payload,
        "payload_hash": digest(payload),
        "processed_at": encode(at),
        "event_id": event_id,
        "previous_hash": account_hash(account),
        "result_hash": account_hash(updated),
        "events": encode(updated.events[len(account.events) :]),
    }


def test_canonical_serialization_is_exact_and_context_independent(account):
    with localcontext() as context:
        context.prec = 3
        assert encode(D("12345.123456789012000")) == "12345.123456789012"
        assert account_payload(account)["initial_cash"] == "100000.123456789012"
    assert encode(D("-0.000")) == "0"
    assert encode(D("1E+4")) == "10000"
    assert digest({"a": D("1.000"), "b": (True, None)}) == digest({"b": [True, None], "a": D("1")})
    assert encode(START) == encode(START.astimezone(timezone(timedelta(hours=8))))


@pytest.mark.parametrize(
    "value",
    [
        1.0,
        float("nan"),
        D("NaN"),
        D("Infinity"),
        {1: "a"},
        {"a": [1.1]},
        {1, 2},
        datetime(2026, 1, 1),
        object(),
    ],
)
def test_unsupported_and_lossy_serialization_fails(value):
    with pytest.raises(ReplayError):
        encode(value)


def test_roundtrip_original_inputs(order_request, rules, calendar):
    assert decode_request(encode(order_request)) == order_request
    assert decode_rules(encode(rules)) == rules
    assert decode_calendar(encode(calendar)) == calendar


@pytest.mark.parametrize("maximum", [None, D("1000.01")])
def test_nullable_max_order_quantity_roundtrips_and_is_frozen_in_replay(
    account, submission, rules, maximum
):
    bounded = replace(rules, max_order_quantity=maximum)
    encoded = encode(bounded)
    assert encoded["max_order_quantity"] == (None if maximum is None else "1000.01")
    assert decode_rules(encoded) == bounded
    submission["rules"] = encoded
    submitted, record = fact(account, "submit", submission)
    assert replay(account, [record]) == submitted
    assert replay(account, [record]).orders[0].rules.max_order_quantity == maximum
    changed = deepcopy(record)
    changed["payload"]["rules"]["max_order_quantity"] = "2000" if maximum is None else None
    with pytest.raises(ReplayError, match="payload hash"):
        replay(account, [changed])


@pytest.mark.parametrize(
    "invalid",
    [
        True,
        False,
        1000,
        1000.01,
        "0",
        "-1",
        "NaN",
        "Infinity",
        "1e3",
        " 1000",
        "01",
        "1000.001",
        "10000000000000000000",
        "0.0000000000001",
    ],
)
def test_nullable_max_order_quantity_decode_is_strict(submission, invalid):
    submission["rules"]["max_order_quantity"] = invalid
    with pytest.raises(ReplayError):
        decode_rules(submission["rules"])


def test_missing_max_order_quantity_is_not_backfilled_in_old_replay_inputs(submission):
    del submission["rules"]["max_order_quantity"]
    with pytest.raises(ReplayError, match="requires exactly"):
        decode_rules(submission["rules"])


def test_replay_rejects_over_limit_instead_of_truncating(account, submission):
    submission["rules"]["max_order_quantity"] = "1000"
    with pytest.raises(ReplayError, match="quantity exceeds the frozen maximum order quantity"):
        operation(account, "submit", submission)
    assert account.orders == account.events == ()


@pytest.mark.parametrize(
    "decoder,source",
    [(decode_request, "request"), (decode_rules, "rules"), (decode_calendar, "calendar")],
)
def test_decode_rejects_missing_extra_fields_and_non_objects(decoder, source, submission):
    value = submission[source]
    for invalid in (
        None,
        [],
        {**value, "surprise": True},
        {key: item for key, item in value.items() if key != next(iter(value))},
    ):
        with pytest.raises(ReplayError):
            decoder(invalid)


@pytest.mark.parametrize(
    "invalid", [1, 1.2, True, None, "NaN", "Infinity", " 1", "1_0", "1e2", "01", "-1"]
)
def test_decode_rejects_invalid_decimal_fields(invalid, submission):
    submission["request"]["quantity"] = invalid
    with pytest.raises(ReplayError):
        decode_request(submission["request"])


@pytest.mark.parametrize(
    "invalid",
    [
        START,
        "2026-09-11",
        "2026-09-11T08:00:00",
        "2026-09-11T08:00:00.0000001Z",
        "2026-13-11T08:00:00Z",
        1,
        None,
    ],
)
def test_decode_rejects_invalid_timestamps(invalid, submission):
    submission["request"]["decision_at"] = invalid
    with pytest.raises(ReplayError):
        decode_request(submission["request"])


def test_nested_types_are_strict(submission):
    submission["rules"]["cutoff_minutes"] = True
    with pytest.raises(ReplayError):
        decode_rules(submission["rules"])
    submission["calendar"]["sessions"][0]["extra"] = 1
    with pytest.raises(ReplayError):
        decode_calendar(submission["calendar"])


def test_submit_replay_restores_full_orders_exact_cash_and_state(account, submission):
    submitted, first = fact(account, "submit", submission)
    stopped, second = fact(
        submitted, "state", {"state": "stopped"}, START + timedelta(minutes=2), 2
    )
    actual = replay(account, [first, second])
    assert actual == stopped
    assert actual.orders[0].request.cash_budget == D("12345.123456789012")
    assert actual.orders[0].status == "cancelled"
    assert kernel.project(actual).cash == account.initial_cash
    assert kernel.project(actual).frozen == 0
    assert actual.desired_state == "stopped"
    assert replay(account, []) == account


@pytest.mark.parametrize("offset", [-1, 1])
def test_submission_must_use_exact_processing_time(account, submission, offset):
    with pytest.raises(ReplayError, match="server timestamp"):
        operation(account, "submit", submission, SUBMITTED + timedelta(seconds=offset))


def test_future_liquidity_relative_to_decision_is_rejected(account, submission):
    submission["request"]["historical_volume_available_at"] = encode(START + timedelta(seconds=1))
    with pytest.raises(ReplayError, match="future liquidity"):
        operation(account, "submit", submission)


def test_full_calendar_payload_is_bound_even_when_selected_opening_unchanged(account, submission):
    _, record = fact(account, "submit", submission)
    record["payload"]["calendar"]["covers_through"] = encode(CLOSE + timedelta(days=3))
    with pytest.raises(ReplayError, match="payload hash"):
        replay(account, [record])


def test_duplicate_order_or_intent_never_bypasses_original_calendar_check(account, submission):
    submitted = operation(account, "submit", submission)
    submission["calendar"]["covers_through"] = encode(CLOSE + timedelta(days=3))
    with pytest.raises(ReplayError, match="second time"):
        operation(submitted, "submit", submission)
    submission["request"]["order_id"] = "different-order"
    with pytest.raises(ReplayError, match="second time"):
        operation(submitted, "submit", submission)


@pytest.mark.parametrize("state", ["paused", "stopped"])
@pytest.mark.parametrize(
    "at,expected",
    [
        (CUTOFF - timedelta(microseconds=1), "cancelled"),
        (CUTOFF, "accepted"),
        (CUTOFF + timedelta(seconds=1), "accepted"),
    ],
)
def test_pause_stop_cancel_only_unlocked_orders(account, submission, state, at, expected):
    submitted = operation(account, "submit", submission)
    result = operation(submitted, "state", {"state": state}, at, "pause")
    assert result.desired_state == state
    assert result.orders[0].status == expected
    assert kernel.project(result).frozen == (
        0 if expected == "cancelled" else D("12345.123456789012")
    )
    assert result.events[-1].kind == "desired_state"


def test_pause_preserves_pending_order_and_reservation(account, submission):
    submitted = operation(account, "submit", submission)
    pending = kernel.confirm_open(submitted, "TEST:order-1", None, CLOSE)
    paused = operation(pending, "state", {"state": "paused"}, CLOSE + timedelta(seconds=1), "pause")
    assert paused.orders == pending.orders
    assert kernel.project(paused).frozen == kernel.project(pending).frozen


def test_stop_is_terminal_and_pause_requires_a_resume_receipt(account, submission):
    submitted = operation(account, "submit", submission)
    paused = operation(submitted, "state", {"state": "paused"}, SUBMITTED, "pause")
    with pytest.raises(ReplayError, match="frozen readiness"):
        operation(paused, "state", {"state": "running"}, SUBMITTED, "resume")
    assert paused.orders[0].status == "cancelled"
    stopped = operation(paused, "state", {"state": "stopped"}, SUBMITTED, "stop")
    for state in ("paused", "running"):
        with pytest.raises(ReplayError, match="cannot resume"):
            operation(stopped, "state", {"state": state}, SUBMITTED, "resume")
    assert operation(stopped, "state", {"state": "stopped"}) is stopped


def test_explicit_cancel_uses_same_cutoff(account, submission):
    submitted = operation(account, "submit", submission)
    with pytest.raises(ReplayError, match="unlocked"):
        operation(submitted, "cancel", {"order_id": "TEST:order-1"}, CUTOFF)
    cancelled = operation(
        submitted, "cancel", {"order_id": "TEST:order-1"}, CUTOFF - timedelta(seconds=1)
    )
    assert kernel.project(cancelled).frozen == 0


@pytest.mark.parametrize(
    "name,payload",
    [
        ("unknown", {}),
        ("archive", {}),
        ("archive", {"archived": "true"}),
        ("state", {"state": "archived"}),
        ("state", {"state": ["paused"]}),
        ("state", {"state": "paused", "at": "fake"}),
        ("cancel", {"order_id": ""}),
        ("submit", {}),
    ],
)
def test_unknown_or_invalid_operations_fail(account, name, payload):
    with pytest.raises(ReplayError):
        operation(account, name, payload)


@pytest.mark.parametrize(
    "field,value,match",
    [
        ("sequence", 2, "contiguous"),
        ("sequence", True, "contiguous"),
        ("previous_hash", "0" * 64, "previous hash"),
        ("result_hash", "0" * 64, "result hash"),
        ("payload_hash", "0" * 64, "payload hash"),
        ("events", [], "events mismatch"),
        ("events", {}, "events mismatch"),
        ("event_id", "", "nonempty"),
        ("result_hash", "bad", "SHA-256"),
    ],
)
def test_tampered_facts_rejected(account, submission, field, value, match):
    _, record = fact(account, "submit", submission)
    record[field] = value
    with pytest.raises(ReplayError, match=match):
        replay(account, [record])


def test_event_amount_tampering_rejected(account, submission):
    _, record = fact(account, "submit", submission)
    record["events"][0]["frozen"] = "0"
    with pytest.raises(ReplayError, match="events mismatch"):
        replay(account, [record])


def test_order_gaps_clock_regressions_and_duplicate_command_ids_rejected(account, submission):
    submitted, first = fact(account, "submit", submission)
    _, second = fact(submitted, "state", {"state": "paused"}, SUBMITTED + timedelta(seconds=1), 2)
    for values, match in (([second, first], "contiguous"), ([first, first], "contiguous")):
        with pytest.raises(ReplayError, match=match):
            replay(account, values)
    backdated = deepcopy(second)
    backdated["processed_at"] = encode(SUBMITTED - timedelta(seconds=1))
    with pytest.raises(ReplayError, match="chronological"):
        replay(account, [first, backdated])
    second["event_id"] = first["event_id"]
    with pytest.raises(ReplayError, match="duplicate fact"):
        replay(account, [first, second])


def test_same_state_command_cannot_move_clock_backwards(account):
    paused, first = fact(account, "state", {"state": "paused"}, SUBMITTED)
    _, second = fact(paused, "state", {"state": "paused"}, SUBMITTED + timedelta(hours=1), 2)
    assert second["events"] == []
    _, third = fact(paused, "state", {"state": "stopped"}, SUBMITTED + timedelta(minutes=1), 3)
    with pytest.raises(ReplayError, match="chronological"):
        replay(account, [first, second, third])


def test_invalid_initial_account_or_history_rejected(account):
    with pytest.raises(ReplayError):
        replay(None, [])
    bad = replace(account, events=(kernel.Event("bad", "bad", START, START, frozen=D("9999999")),))
    with pytest.raises(ReplayError):
        replay(bad, [])
    with pytest.raises(ReplayError):
        replay(account, None)
    with pytest.raises(ReplayError, match="precedes"):
        operation(account, "state", {"state": "paused"}, START - timedelta(seconds=1))


def test_account_hash_covers_non_financial_state(account, submission):
    submitted = operation(account, "submit", submission)
    assert account_hash(submitted) != account_hash(replace(submitted, desired_state="paused"))
    assert account_hash(submitted) != account_hash(replace(submitted, orders=()))
    assert account_payload(submitted)["orders"][0]["request"]["quantity"] == "1000.01"


def test_provenance_is_retained_and_hash_bound(account, submission):
    submission["provenance"] = {"release_id": "frozen-release", "snapshot": {"id": "frozen-id"}}
    expected, record = fact(account, "submit", submission)
    assert replay(account, [record]) == expected
    record["payload"]["provenance"]["snapshot"]["id"] = "new-id"
    with pytest.raises(ReplayError, match="payload hash"):
        replay(account, [record])


@pytest.mark.parametrize("value", [[], "source", None, {"confidence": 0.5}])
def test_provenance_must_be_lossless_object(account, submission, value):
    submission["provenance"] = value
    with pytest.raises(ReplayError):
        operation(account, "submit", submission)


def test_archive_fact_preserves_cash_orders_and_state(account, submission):
    submitted, first = fact(account, "submit", submission)
    archived, second = fact(submitted, "archive", {"archived": True}, SUBMITTED, 2)
    assert archived is submitted
    assert second["events"] == []
    assert replay(account, [first, second]) == submitted


def test_pause_selectively_cancels_multiple_orders_without_releasing_locked_cash(
    account, submission
):
    first, first_fact = fact(account, "submit", submission)
    second_payload = deepcopy(submission)
    second_payload["request"].update(
        order_id="TEST:order-2",
        intent_id="TEST:intent-2",
        decision_at=encode(CLOSE),
        submitted_at=encode(CLOSE + timedelta(minutes=1)),
    )
    second, second_fact = fact(first, "submit", second_payload, CLOSE + timedelta(minutes=1), 2)
    paused, pause_fact = fact(second, "state", {"state": "paused"}, CLOSE + timedelta(minutes=2), 3)
    assert [order.status for order in paused.orders] == ["accepted", "cancelled"]
    assert kernel.project(paused).frozen == D("12345.123456789012")
    assert replay(account, [first_fact, second_fact, pause_fact]) == paused


def test_pausing_pending_order_still_retains_real_positions_and_fees(account, submission):
    submitted = operation(account, "submit", submission)
    filled = kernel.confirm_open(
        submitted,
        "TEST:order-1",
        kernel.OpenEvidence("TEST:open", "TEST:asset", OPEN, CLOSE, "tradable", D("10")),
        CLOSE,
    )
    paused = operation(filled, "state", {"state": "paused"}, CLOSE + timedelta(seconds=1))
    assert kernel.project(paused) == kernel.project(filled)
    assert kernel.project(paused).position("TEST:asset").quantity > 0


def test_unrepresentable_utc_timestamp_is_a_replay_error():
    edge = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=1)))
    with pytest.raises(ReplayError, match="represented in UTC"):
        encode(edge)


def confirmation(*, state="tradable", price="10", available_at=CLOSE, recorded_at=CLOSE):
    proof = kernel.OpenEvidence(
        "TEST:opening",
        "TEST:asset",
        OPEN,
        available_at,
        state,
        D(price) if price is not None else None,
    )
    encoded = encode(proof)
    return {
        "order_id": "TEST:order-1",
        "evidence": encoded,
        "receipt": {
            "id": digest({"source_id": "fixture-open/v1", "evidence": encoded}),
            "source_id": "fixture-open/v1",
            "recorded_at": encode(recorded_at),
            "input_hash": digest(encoded),
        },
    }


def test_open_evidence_strict_roundtrip():
    proof = confirmation()["evidence"]
    assert encode(decode_open_evidence(proof)) == proof
    for value in (
        None,
        [],
        {**proof, "high": "11"},
        {key: val for key, val in proof.items() if key != "state"},
    ):
        with pytest.raises(ReplayError):
            decode_open_evidence(value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("open_price", 10),
        ("open_price", 10.1),
        ("open_price", "NaN"),
        ("open_price", "0"),
        ("open_price", "-1"),
        ("state", "filled"),
        ("state", ["tradable"]),
        ("instrument_id", ""),
        ("evidence_id", None),
        ("available_at", encode(OPEN - timedelta(seconds=1))),
        ("opens_at", "2026-09-14T01:30:00"),
    ],
)
def test_open_evidence_rejects_invalid_fields(field, value):
    proof = confirmation()["evidence"]
    proof[field] = value
    with pytest.raises(ReplayError):
        decode_open_evidence(proof)


def test_confirm_fact_replays_fill_and_exact_terminal_evidence(account, submission):
    submitted, first = fact(account, "submit", submission)
    settled, second = fact(submitted, "confirm", confirmation(), CLOSE, 2)
    assert settled.orders[0].status == "filled"
    assert settled.orders[0].confirmed_at == CLOSE
    assert kernel.project(settled).frozen == 0
    assert replay(account, [first, second]) == settled
    assert operation(settled, "confirm", confirmation(), CLOSE + timedelta(minutes=1)) is settled
    with pytest.raises(ReplayError, match="terminal"):
        operation(settled, "confirm", confirmation(price="11"), CLOSE + timedelta(minutes=1))


def test_missing_then_available_proof_keeps_original_opportunity(account, submission):
    submitted, first = fact(account, "submit", submission)
    missing = {"order_id": "TEST:order-1", "evidence": None, "receipt": None}
    pending, second = fact(submitted, "confirm", missing, CLOSE, 2)
    assert pending.orders[0].status == "pending"
    assert kernel.project(pending).frozen == D("12345.123456789012")
    unchanged, third = fact(pending, "confirm", missing, CLOSE + timedelta(seconds=1), 3)
    assert unchanged is pending
    assert third["events"] == []
    later = confirmation(
        available_at=CLOSE + timedelta(minutes=1), recorded_at=CLOSE + timedelta(minutes=2)
    )
    settled, fourth = fact(pending, "confirm", later, CLOSE + timedelta(minutes=3), 4)
    assert settled.orders[0].session == submitted.orders[0].session
    assert replay(account, [first, second, third, fourth]) == settled


@pytest.mark.parametrize("state", ["suspended", "zero_volume", "price_limit_blocked"])
def test_explicit_nontradable_proof_releases_reservation(account, submission, state):
    submitted = operation(account, "submit", submission)
    result = operation(submitted, "confirm", confirmation(state=state, price=None), CLOSE)
    assert result.orders[0].status == "cancelled"
    assert result.orders[0].filled_quantity == 0
    assert kernel.project(result).cash == account.initial_cash
    assert kernel.project(result).frozen == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"order_id": "TEST:order-1", "evidence": None},
        {"order_id": "TEST:order-1", "evidence": None, "receipt": {}},
        {**confirmation(), "receipt": None},
        {**confirmation(), "receipt": {**confirmation()["receipt"], "approved": True}},
        {**confirmation(), "receipt": {**confirmation()["receipt"], "input_hash": "0" * 64}},
        {**confirmation(), "receipt": {**confirmation()["receipt"], "id": "0" * 64}},
        {**confirmation(), "receipt": {**confirmation()["receipt"], "source_id": ""}},
        {
            **confirmation(),
            "receipt": {
                **confirmation()["receipt"],
                "recorded_at": encode(CLOSE - timedelta(seconds=1)),
            },
        },
        {
            **confirmation(),
            "receipt": {
                **confirmation()["receipt"],
                "recorded_at": encode(CLOSE + timedelta(seconds=1)),
            },
        },
    ],
)
def test_confirmation_proof_receipt_pairing_and_integrity(account, submission, payload):
    submitted = operation(account, "submit", submission)
    with pytest.raises(ReplayError):
        operation(submitted, "confirm", payload, CLOSE)


def test_confirmation_before_session_close_is_rejected(account, submission):
    submitted = operation(account, "submit", submission)
    proof = confirmation(available_at=OPEN, recorded_at=OPEN)
    with pytest.raises(ReplayError, match="session closes"):
        operation(submitted, "confirm", proof, CLOSE - timedelta(seconds=1))


def test_paused_and_stopped_locked_orders_can_still_confirm(account, submission):
    submitted = operation(account, "submit", submission)
    for state in ("paused", "stopped"):
        inactive = operation(submitted, "state", {"state": state}, CUTOFF)
        settled = operation(inactive, "confirm", confirmation(), CLOSE)
        assert settled.desired_state == state
        assert settled.orders[0].status == "filled"


def test_confirmation_receipt_is_covered_by_fact_payload_hash(account, submission):
    submitted, first = fact(account, "submit", submission)
    _, second = fact(submitted, "confirm", confirmation(), CLOSE, 2)
    second["payload"]["receipt"]["recorded_at"] = encode(OPEN)
    with pytest.raises(ReplayError, match="payload hash"):
        replay(account, [first, second])


def test_partial_confirmation_replays_remainder_and_all_financial_events(account, submission):
    submission["request"]["historical_volume"] = "1000"
    submitted, first = fact(account, "submit", submission)
    settled, second = fact(submitted, "confirm", confirmation(), CLOSE, 2)
    assert settled.orders[0].status == "partial_cancelled"
    assert settled.orders[0].filled_quantity == D("100")
    assert settled.orders[0].cancelled_quantity == D("900.01")
    assert [event["kind"] for event in second["events"]] == ["fill", "remainder_cancelled"]
    assert kernel.project(settled).frozen == 0
    assert replay(account, [first, second]) == settled


@pytest.mark.parametrize("state", ["missing", "tradable"])
def test_receipted_missing_price_is_pending_not_zero_fill(account, submission, state):
    submitted = operation(account, "submit", submission)
    result = operation(submitted, "confirm", confirmation(state=state, price=None), CLOSE)
    assert result.orders[0].status == "pending"
    assert kernel.project(result).frozen == kernel.project(submitted).frozen


@pytest.mark.parametrize(
    "field,value",
    [("instrument_id", "TEST:another"), ("opens_at", encode(OPEN - timedelta(days=1)))],
)
def test_other_instrument_or_session_receipt_cannot_confirm(account, submission, field, value):
    submitted = operation(account, "submit", submission)
    payload = confirmation()
    payload["evidence"][field] = value
    payload["receipt"]["input_hash"] = digest(payload["evidence"])
    payload["receipt"]["id"] = digest(
        {"source_id": "fixture-open/v1", "evidence": payload["evidence"]}
    )
    with pytest.raises(ReplayError, match="another instrument or opening"):
        operation(submitted, "confirm", payload, CLOSE)
