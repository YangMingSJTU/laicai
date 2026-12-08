"""Fixed evidence comparisons never fabricate prices, prefix history or returns."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal, Inexact, localcontext

import pytest

from laicai.execution import comparison, replay

D = Decimal
CREATED = datetime(2026, 9, 14, 16, 30, 1, 123456, tzinfo=UTC)
FIRST = datetime(2026, 9, 15, 15, tzinfo=UTC)
ROLES = ("strategy", "benchmark")


def hash_of(value):
    return replay.digest(value)


def fixture_input():
    return {
        "contract": "comparison-input/v1",
        "pair": {
            "id": hash_of("pair"),
            "strategy_account_id": "strategy-account",
            "benchmark_account_id": "benchmark-account",
            "instrument_id": "TEST:COMPARISON",
            "currency": "CNY",
            "initial_cash": "100000",
            "created_at": replay.encode(CREATED),
            "strategy_binding_hash": hash_of("strategy-binding"),
            "benchmark_binding_hash": hash_of("benchmark-binding"),
            "policy_hash": hash_of("policy"),
        },
        "heads": {role: {"revision": 100, "state_hash": hash_of(role + "-head")} for role in ROLES},
        "watermarks": dict.fromkeys(ROLES, 1000),
        "valuation_blocks": dict.fromkeys(ROLES),
        "calendar": {"verified_by_service": True},
        "points": [],
    }


def reference(
    inputs,
    role,
    at=FIRST,
    *,
    equity="100000",
    revision=1,
    sequence=1,
    quantity="0",
    unit_price="100",
    bar_id=None,
    snapshot_id="snapshot-original",
    fees="0",
    net="0",
    tax="0",
    complete=True,
):
    pair = inputs["pair"]
    quantity, unit_price, equity = D(quantity), D(unit_price), D(equity)
    with localcontext() as context:
        context.prec = 40
        market = quantity * unit_price
        cash = equity - market
    identifier = hash_of((role, replay.encode(at), sequence))
    known = at + timedelta(hours=1)
    recorded = known + timedelta(seconds=1)
    bar_id = bar_id or "bar-" + replay.encode(at)
    state_hash = hash_of((role, revision))
    source = {
        "instrument_id": pair["instrument_id"],
        "source_id": "fixture-raw-close/v1",
        "snapshot_id": snapshot_id,
        "bar_id": bar_id,
        "price_as_of": replay.encode(at),
        "available_at": replay.encode(at + timedelta(minutes=1)),
        "recorded_at": replay.encode(at + timedelta(minutes=2)),
        "input_hash": hash_of((bar_id, str(unit_price))),
    }
    valuation = replay.encode(
        {
            "contract": "account-valuation/v1",
            "account_id": pair[role + "_account_id"],
            "instrument_id": pair["instrument_id"],
            "currency": pair["currency"],
            "account_revision": revision,
            "account_state_hash": state_hash,
            "binding_hash": pair[role + "_binding_hash"],
            "as_of": at,
            "known_at": known,
            "status": "complete" if complete else "incomplete",
            "components": {
                "cash": cash,
                "frozen_cash": "0",
                "available_cash": cash,
                "fees": fees,
                "held_market_value": market if complete else None,
                "receivables": "0",
                "payables": "0",
                "equity": equity if complete else None,
            },
            "positions": [
                {
                    "instrument_id": pair["instrument_id"],
                    "quantity": quantity,
                    "cost": market,
                    "unit_price": unit_price,
                    "market_value": market if complete else None,
                    "source_ref": bar_id,
                }
            ]
            if quantity
            else [],
            "sources": [source] if quantity else [],
            "reasons": []
            if complete
            else [
                {
                    "code": "ACTIONS_COVERAGE_MISSING",
                    "message": "Corporate-action evidence is unavailable.",
                    "instrument_id": pair["instrument_id"],
                }
            ],
            "report_id": identifier,
            "data_mode": "fixture",
            "published_at": recorded,
        }
    )
    return {
        "report_id": identifier,
        "sequence": sequence,
        "account_id": pair[role + "_account_id"],
        "account_revision": revision,
        "state_hash": state_hash,
        "binding_hash": pair[role + "_binding_hash"],
        "last_fact_id": hash_of((role, revision, "fact")) if revision else None,
        "as_of": replay.encode(at),
        "known_at": replay.encode(known),
        "recorded_at": replay.encode(recorded),
        "input_hash": hash_of((identifier, "inputs")),
        "manifest_hash": hash_of("valuation-manifest"),
        "payload_hash": hash_of(valuation),
        "valuation": valuation,
        "dividend_net_paid": net,
        "dividend_tax_paid": tax,
        "invalid_reasons": [],
        "price_key": {
            "instrument_id": pair["instrument_id"],
            "currency": pair["currency"],
            "basis": "raw",
            "bar_id": bar_id,
            "source_id": source["source_id"],
            "price_as_of": replay.encode(at),
            "unit_price": replay.encode(unit_price),
        }
        if quantity
        else None,
    }


def add_point(inputs, at=FIRST, *, strategy=None, benchmark=None, **kwargs):
    point = {
        "as_of": replay.encode(at),
        "strategy": reference(inputs, "strategy", at, **(strategy or kwargs)),
        "benchmark": reference(inputs, "benchmark", at, **(benchmark or kwargs)),
    }
    inputs["points"].append(point)
    return point


def rehash(reference):
    reference["payload_hash"] = hash_of(reference["valuation"])


def reject(inputs, code):
    with pytest.raises(comparison.ComparisonRejected) as caught:
        comparison.evaluate(inputs)
    assert caught.value.code == code


def test_inception_is_the_actual_creation_instant_not_a_synthetic_market_close():
    inputs = fixture_input()
    result = comparison.evaluate(inputs)
    assert result["contract"] == "account-comparison/v1"
    assert result["start_at"] == result["end_at"] == replay.encode(CREATED)
    assert result["status"] == "complete"
    assert len(result["points"]) == 1
    point = result["points"][0]
    assert point["kind"] == "inception" and point["comparable"]
    for role in ROLES:
        assert point[role] == {
            "status": "complete",
            "valuation_report_id": None,
            "account_revision": 0,
            "equity": "100000",
            "nav": "1",
            "cumulative_return": "0",
            "fees": "0",
            "dividend_net_paid": "0",
            "dividend_tax_paid": "0",
            "reasons": [],
        }
        assert result["summary"][role]["period_return"] == "0"
    assert result["summary"]["excess_return"] == "0"


def test_cash_side_has_no_price_dependency_and_fees_taxes_are_not_double_charged():
    inputs = fixture_input()
    add_point(
        inputs,
        strategy={"equity": "99999", "fees": "1"},
        benchmark={"equity": "100160", "quantity": "400", "fees": "20", "net": "180", "tax": "20"},
    )
    result = comparison.evaluate(inputs)
    point = result["points"][-1]
    assert point["comparable"]
    assert point["strategy"]["nav"] == "0.99999"
    assert point["benchmark"]["nav"] == "1.0016"
    assert point["benchmark"]["cumulative_return"] == "0.0016"
    assert result["summary"]["benchmark"]["period_fees"] == "20"
    assert result["summary"]["benchmark"]["period_dividend_tax_paid"] == "20"
    assert result["summary"]["benchmark"]["period_dividend_net_paid"] == "180"
    assert result["summary"]["excess_return"] == "-0.00161"
    assert json.loads(json.dumps(result)) == result


def test_missing_middle_date_is_retained_and_both_lines_break_but_endpoints_can_compare():
    inputs = fixture_input()
    add_point(inputs, equity="110000")
    gap = add_point(inputs, FIRST + timedelta(days=1))
    gap["benchmark"] = None
    add_point(inputs, FIRST + timedelta(days=2), equity="121000")
    result = comparison.evaluate(inputs)
    assert len(result["points"]) == 4
    point = result["points"][2]
    assert point["strategy"]["equity"] == "100000"
    assert point["benchmark"]["equity"] is None
    assert point["benchmark"]["status"] == "missing"
    assert "VALUATION_MISSING" in point["reasons"]
    for role in ROLES:
        assert point[role]["nav"] is None
        assert point[role]["cumulative_return"] is None
    assert result["status"] == "incomplete"
    assert result["summary"]["strategy"]["period_return"] == "0.21"
    assert result["summary"]["comparable_points"] == 3


def test_latest_incomplete_at_actual_end_never_falls_back_to_an_older_complete_point():
    inputs = fixture_input()
    add_point(inputs, equity="110000")
    point = add_point(inputs, FIRST + timedelta(days=1))
    point["benchmark"] = reference(inputs, "benchmark", FIRST + timedelta(days=1), complete=False)
    result = comparison.evaluate(inputs)
    assert result["end_at"] == point["as_of"]
    assert result["summary"]["strategy"]["end_equity"] == "100000"
    assert result["summary"]["benchmark"]["end_equity"] is None
    for role in ROLES:
        assert result["summary"][role]["end_nav"] is None
        assert result["summary"][role]["period_return"] is None
        assert result["summary"][role]["cumulative_return"] is None
    assert result["summary"]["excess_return"] is None
    assert result["status"] == "incomplete"


def test_retrospective_invalidity_preserves_equity_but_invalidates_both_returns():
    inputs = fixture_input()
    point = add_point(inputs)
    point["strategy"]["invalid_reasons"] = ["RETROSPECTIVE_FINANCIAL_CHANGE"]
    result = comparison.evaluate(inputs)
    latest = result["points"][-1]
    assert latest["strategy"]["status"] == "invalid"
    assert latest["strategy"]["equity"] == "100000"
    assert latest["benchmark"]["status"] == "complete"
    assert all(latest[role]["nav"] is None for role in ROLES)
    assert "RETROSPECTIVE_FINANCIAL_CHANGE" in result["reasons"]


def test_same_price_in_different_bar_revisions_is_not_comparable():
    inputs = fixture_input()
    add_point(
        inputs,
        strategy={"quantity": "10", "bar_id": "revision-a"},
        benchmark={"quantity": "20", "bar_id": "revision-b"},
    )
    result = comparison.evaluate(inputs)
    assert result["status"] == "incomplete"
    assert result["points"][-1]["reasons"] == ["COMPARISON_PRICE_MISMATCH"]
    assert all(result["points"][-1][role]["nav"] is None for role in ROLES)


def test_same_bar_in_different_snapshots_is_comparable_with_canonical_decimals():
    inputs = fixture_input()
    point = add_point(
        inputs,
        strategy={"quantity": "10", "snapshot_id": "snapshot-a"},
        benchmark={"quantity": "20", "snapshot_id": "snapshot-b"},
    )
    point["strategy"]["price_key"]["unit_price"] = "100.000"
    point["benchmark"]["price_key"]["price_as_of"] = "2026-09-15T23:00:00+08:00"
    result = comparison.evaluate(inputs)
    assert result["status"] == "complete"
    assert result["points"][-1]["comparable"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("unit_price", "101"),
        ("source_id", "another-source"),
        ("price_as_of", "2026-09-15T14:59:00Z"),
        ("currency", "USD"),
        ("instrument_id", "TEST:OTHER"),
        ("basis", "adjusted"),
    ],
)
def test_same_bar_with_different_identity_is_corruption_not_a_gap(field, value):
    inputs = fixture_input()
    point = add_point(inputs, quantity="10")
    point["benchmark"]["price_key"][field] = value
    reject(inputs, "COMPARISON_PRICE_CORRUPT")


def test_same_bar_cannot_silently_change_across_dates():
    inputs = fixture_input()
    add_point(inputs, quantity="10", bar_id="one-bar")
    add_point(inputs, FIRST + timedelta(days=1), quantity="10", bar_id="one-bar")
    reject(inputs, "COMPARISON_PRICE_CORRUPT")


def test_incomplete_positive_position_can_have_no_price_key_without_fabricating_zero():
    inputs = fixture_input()
    point = add_point(inputs, quantity="10", complete=False)
    for role in ROLES:
        item = point[role]
        item["price_key"] = None
        item["valuation"]["sources"] = []
        item["valuation"]["positions"][0].update(unit_price=None, source_ref=None)
        rehash(item)
    result = comparison.evaluate(inputs)
    assert result["status"] == "incomplete"
    assert result["points"][-1]["strategy"]["equity"] is None
    assert result["points"][-1]["strategy"]["nav"] is None


def test_complete_positive_position_requires_price_identity():
    inputs = fixture_input()
    point = add_point(inputs, quantity="10")
    point["strategy"]["price_key"] = None
    reject(inputs, "COMPARISON_PRICE_REQUIRED")


@pytest.mark.parametrize(
    "mutate",
    [
        "cash_price",
        "position_price",
        "position_source",
        "source_id",
        "source_time",
        "source_missing",
        "source_duplicate",
        "market_value",
        "total_value",
        "currency",
        "basis",
    ],
)
def test_price_key_must_match_exact_positive_position_and_valuation_source(mutate):
    inputs = fixture_input()
    point = add_point(inputs, quantity="10")
    item = point["strategy"]
    valuation = item["valuation"]
    if mutate == "cash_price":
        valuation["positions"] = []
    elif mutate == "position_price":
        valuation["positions"][0]["unit_price"] = "101"
    elif mutate == "position_source":
        valuation["positions"][0]["source_ref"] = "another-bar"
    elif mutate == "source_id":
        valuation["sources"][0]["source_id"] = "another-source"
    elif mutate == "source_time":
        valuation["sources"][0]["price_as_of"] = replay.encode(FIRST - timedelta(seconds=1))
    elif mutate == "source_missing":
        valuation["sources"] = []
    elif mutate == "source_duplicate":
        valuation["sources"] *= 2
    elif mutate == "market_value":
        valuation["positions"][0]["market_value"] = "1001"
    elif mutate == "total_value":
        valuation["components"]["held_market_value"] = "1001"
        valuation["components"]["equity"] = "100001"
    elif mutate == "currency":
        item["price_key"]["currency"] = "USD"
    else:
        item["price_key"]["basis"] = "adjusted"
    rehash(item)
    reject(inputs, "COMPARISON_REFERENCE_INVALID")


def test_prefix_regression_is_rejected_even_across_missing_dates():
    inputs = fixture_input()
    add_point(inputs, revision=3)
    gap = add_point(inputs, FIRST + timedelta(days=1), revision=3)
    gap["strategy"] = None
    add_point(inputs, FIRST + timedelta(days=2), revision=2)
    reject(inputs, "COMPARISON_PREFIX_REGRESSED")


@pytest.mark.parametrize("field", ["state_hash", "last_fact_id"])
def test_same_revision_cannot_have_conflicting_hash_or_fact_anchor(field):
    inputs = fixture_input()
    add_point(inputs, revision=3)
    point = add_point(inputs, FIRST + timedelta(days=1), revision=3)
    point["strategy"][field] = hash_of("different")
    reject(inputs, "COMPARISON_PREFIX_CONFLICT")


def test_same_revision_can_have_newer_price_and_valuation_report():
    inputs = fixture_input()
    add_point(inputs, quantity="10", equity="100000", revision=3, sequence=8)
    add_point(
        inputs,
        FIRST + timedelta(days=1),
        quantity="10",
        unit_price="101",
        equity="100010",
        revision=3,
        sequence=10,
    )
    result = comparison.evaluate(inputs)
    assert result["status"] == "complete"
    assert result["points"][-1]["strategy"]["nav"] == "1.0001"


@pytest.mark.parametrize("field,value", [("sequence", 1001), ("account_revision", 101)])
def test_reference_cannot_exceed_fixed_report_watermarks_or_account_heads(field, value):
    inputs = fixture_input()
    point = add_point(inputs)
    point["strategy"][field] = value
    reject(inputs, "COMPARISON_WATERMARK_EXCEEDED")


def test_equal_head_revision_requires_the_exact_head_hash():
    inputs = fixture_input()
    add_point(inputs, revision=100)
    reject(inputs, "COMPARISON_PREFIX_CONFLICT")


@pytest.mark.parametrize("revision,last_fact_id", [(0, hash_of("unexpected")), (1, None)])
def test_zero_revision_has_no_fact_and_positive_revision_has_a_hash(revision, last_fact_id):
    inputs = fixture_input()
    point = add_point(inputs, revision=revision)
    point["strategy"]["last_fact_id"] = last_fact_id
    reject(inputs, "COMPARISON_PREFIX_CONFLICT" if revision == 0 else "COMPARISON_HASH_INVALID")


@pytest.mark.parametrize(
    "field,value", [("account_id", "another-account"), ("binding_hash", hash_of("another-binding"))]
)
def test_reference_is_bound_to_its_pair_side(field, value):
    inputs = fixture_input()
    point = add_point(inputs)
    point["strategy"][field] = value
    reject(inputs, "COMPARISON_REFERENCE_INVALID")


@pytest.mark.parametrize(
    "field,value",
    [
        ("currency", "USD"),
        ("account_id", "another-account"),
        ("instrument_id", "TEST:ANOTHER"),
        ("account_revision", 2),
        ("account_state_hash", hash_of("different")),
        ("report_id", hash_of("different-report")),
        ("data_mode", "real"),
        ("contract", "another/v1"),
        ("published_at", replay.encode(FIRST)),
    ],
)
def test_valuation_metadata_is_checked_even_when_attacker_rehashes_payload(field, value):
    inputs = fixture_input()
    point = add_point(inputs)
    point["strategy"]["valuation"][field] = value
    rehash(point["strategy"])
    reject(inputs, "COMPARISON_REFERENCE_INVALID")


def test_payload_hash_detects_changed_equity():
    inputs = fixture_input()
    point = add_point(inputs)
    point["strategy"]["valuation"]["components"]["equity"] = "110000"
    reject(inputs, "COMPARISON_PAYLOAD_HASH_INVALID")


@pytest.mark.parametrize(
    "field,value",
    [
        ("as_of", FIRST + timedelta(seconds=1)),
        ("known_at", FIRST - timedelta(seconds=1)),
        ("recorded_at", FIRST),
    ],
)
def test_reference_time_cannot_disagree_with_point_or_internal_publication_order(field, value):
    inputs = fixture_input()
    point = add_point(inputs)
    point["strategy"][field] = replay.encode(value)
    reject(inputs, "COMPARISON_REFERENCE_TIME_INVALID")


def test_range_period_return_is_a_ratio_not_a_difference_of_cumulative_returns():
    inputs = fixture_input()
    first = add_point(
        inputs,
        strategy={"equity": "110000", "fees": "10", "net": "100", "tax": "10"},
        benchmark={"equity": "120000"},
    )
    last = add_point(
        inputs,
        FIRST + timedelta(days=1),
        strategy={"equity": "121000", "fees": "30", "net": "280", "tax": "30"},
        benchmark={"equity": "126000"},
    )
    original = comparison.evaluate(inputs)
    original.update(
        report_id=hash_of("comparison-report"),
        known_at=last["strategy"]["known_at"],
        published_at=last["strategy"]["recorded_at"],
    )
    untouched = deepcopy(original)
    selected = comparison.select_range(original, start_at=first["as_of"], end_at=last["as_of"])
    assert selected["start_at"] == first["as_of"]
    assert selected["report_id"] == original["report_id"]
    assert selected["summary"]["strategy"]["cumulative_return"] == "0.21"
    assert selected["summary"]["strategy"]["period_return"] == "0.1"
    assert selected["summary"]["benchmark"]["period_return"] == "0.05"
    assert selected["summary"]["excess_return"] == "0.05"
    assert selected["summary"]["strategy"]["period_fees"] == "20"
    assert selected["summary"]["strategy"]["period_dividend_net_paid"] == "180"
    assert selected["summary"]["strategy"]["period_dividend_tax_paid"] == "20"
    assert selected["points"][0]["strategy"]["nav"] == "1.1"
    assert original == untouched
    assert comparison.select_range(original) == original


@pytest.mark.parametrize(
    "start,end",
    [
        (FIRST - timedelta(seconds=1), None),
        (None, FIRST + timedelta(seconds=1)),
        (FIRST, CREATED),
        (CREATED - timedelta(days=1), FIRST),
    ],
)
def test_range_endpoints_must_be_exact_existing_points(start, end):
    inputs = fixture_input()
    add_point(inputs)
    result = comparison.evaluate(inputs)
    with pytest.raises(comparison.ComparisonRejected, match="COMPARISON_RANGE_ENDPOINT_INVALID"):
        comparison.select_range(result, start_at=start, end_at=end)


def test_equivalent_timezone_range_is_the_same_exact_instant():
    inputs = fixture_input()
    add_point(inputs, equity="110000")
    selected = comparison.select_range(
        comparison.evaluate(inputs), start_at="2026-09-15T23:00:00+08:00", end_at=FIRST
    )
    assert selected["summary"]["strategy"]["period_return"] == "0"
    assert selected["summary"]["strategy"]["cumulative_return"] == "0.1"


def test_zero_equity_is_not_missing_but_zero_denominator_has_no_range_return():
    inputs = fixture_input()
    add_point(inputs, equity="0")
    add_point(inputs, FIRST + timedelta(days=1), equity="10")
    result = comparison.evaluate(inputs)
    assert result["points"][1]["strategy"]["nav"] == "0"
    assert result["points"][1]["strategy"]["cumulative_return"] == "-1"
    selected = comparison.select_range(result, start_at=FIRST)
    assert selected["summary"]["strategy"]["period_return"] is None
    assert selected["summary"]["excess_return"] is None
    assert "RANGE_START_NAV_ZERO" in selected["reasons"]
    assert selected["summary"]["strategy"]["end_nav"] == "0.0001"


def test_missing_range_endpoint_does_not_fall_back_or_invent_zero_dividend_totals():
    inputs = fixture_input()
    add_point(inputs)
    point = add_point(inputs, FIRST + timedelta(days=1))
    point["strategy"] = None
    selected = comparison.select_range(comparison.evaluate(inputs), start_at=FIRST)
    assert selected["summary"]["strategy"]["end_equity"] is None
    assert selected["summary"]["strategy"]["cumulative_fees"] is None
    assert selected["summary"]["strategy"]["period_dividend_tax_paid"] is None


def test_math_is_independent_of_ambient_precision_and_inexact_traps():
    inputs = fixture_input()
    inputs["pair"]["initial_cash"] = "3"
    add_point(inputs, equity="1.000000000000000000000000000001")
    expected = comparison.evaluate(inputs)
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        actual = comparison.evaluate(inputs)
        selected = comparison.select_range(actual)
    assert actual == expected == selected
    assert actual["points"][-1]["strategy"]["nav"] == "0.3333333333333333333333333333336666666667"


@pytest.mark.parametrize("value", [1.2, "NaN", "Infinity", "-1", "1e3", True, None])
def test_money_inputs_are_finite_plain_nonnegative_decimal_text(value):
    inputs = fixture_input()
    point = add_point(inputs)
    point["strategy"]["dividend_tax_paid"] = value
    with pytest.raises(comparison.ComparisonRejected):
        comparison.evaluate(inputs)


@pytest.mark.parametrize("value", ["0", "-0", "-1", 100000, "NaN"])
def test_initial_principal_is_strictly_positive_decimal_text(value):
    inputs = fixture_input()
    inputs["pair"]["initial_cash"] = value
    with pytest.raises(comparison.ComparisonRejected):
        comparison.evaluate(inputs)


def test_sub_cent_decimal_values_are_not_rounded_to_display_precision():
    inputs = fixture_input()
    inputs["pair"]["initial_cash"] = "1"
    add_point(inputs, equity="1.000000000000000001", fees="0.000000000000000007")
    point = comparison.evaluate(inputs)["points"][-1]
    assert point["strategy"]["nav"] == "1.000000000000000001"
    assert point["strategy"]["cumulative_return"] == "0.000000000000000001"
    assert point["strategy"]["fees"] == "0.000000000000000007"


@pytest.mark.parametrize(
    "change",
    [
        "input_extra",
        "pair_extra",
        "reference_extra",
        "valuation_extra",
        "point_extra",
        "head_bool",
        "sequence_bool",
        "revision_bool",
        "negative_watermark",
        "calendar_float",
        "real_instrument",
        "same_account",
    ],
)
def test_exact_contract_rejects_extra_fields_wrong_types_and_non_fixture_identities(change):
    inputs = fixture_input()
    point = add_point(inputs)
    if change == "input_extra":
        inputs["current_price"] = "100"
    elif change == "pair_extra":
        inputs["pair"]["extra"] = None
    elif change == "reference_extra":
        point["strategy"]["extra"] = None
    elif change == "valuation_extra":
        point["strategy"]["valuation"]["extra"] = None
        rehash(point["strategy"])
    elif change == "point_extra":
        point["extra"] = None
    elif change == "head_bool":
        inputs["heads"]["strategy"]["revision"] = True
    elif change == "sequence_bool":
        point["strategy"]["sequence"] = True
    elif change == "revision_bool":
        point["strategy"]["account_revision"] = True
    elif change == "negative_watermark":
        inputs["watermarks"]["benchmark"] = -1
    elif change == "calendar_float":
        inputs["calendar"]["data"] = 1.5
    elif change == "real_instrument":
        inputs["pair"]["instrument_id"] = "SH:600000"
    else:
        inputs["pair"]["strategy_account_id"] = inputs["pair"]["benchmark_account_id"]
    with pytest.raises(comparison.ComparisonRejected):
        comparison.evaluate(inputs)


@pytest.mark.parametrize("at", [CREATED, CREATED - timedelta(seconds=1), FIRST])
def test_points_are_strictly_after_inception_and_in_strict_order(at):
    inputs = fixture_input()
    add_point(inputs)
    add_point(inputs, at)
    reject(inputs, "COMPARISON_POINT_ORDER_INVALID")


def test_valuation_component_equations_are_checked_not_only_hashes():
    inputs = fixture_input()
    point = add_point(inputs)
    point["strategy"]["valuation"]["components"]["available_cash"] = "99999"
    rehash(point["strategy"])
    reject(inputs, "COMPARISON_REFERENCE_INVALID")


def test_dividend_receivables_and_payables_are_already_in_equity():
    inputs = fixture_input()
    point = add_point(inputs)
    for role in ROLES:
        point[role]["valuation"]["components"].update(
            receivables="200", payables="20", equity="100180"
        )
        rehash(point[role])
    result = comparison.evaluate(inputs)
    assert result["points"][-1]["strategy"]["nav"] == "1.0018"
    assert result["points"][-1]["strategy"]["dividend_net_paid"] == "0"


def test_input_and_fixed_report_are_not_mutated():
    inputs = fixture_input()
    add_point(inputs, quantity="10")
    original = deepcopy(inputs)
    result = comparison.evaluate(inputs)
    selected = comparison.select_range(result)
    selected["points"][0]["strategy"]["equity"] = "1"
    assert inputs == original
    assert result["points"][0]["strategy"]["equity"] == "100000"


def test_frozen_valuation_block_is_not_a_reason_to_resurrect_the_previous_complete_result():
    inputs = fixture_input()
    first = add_point(inputs)
    last = add_point(inputs, FIRST + timedelta(days=1))
    inputs["valuation_blocks"]["strategy"] = {
        "status": "blocked",
        "reason_code": "PRICE_SOURCE_UNAPPROVED",
        "last_checked_at": last["strategy"]["recorded_at"],
        "last_seen_revision": 1,
        "last_report_id": last["strategy"]["report_id"],
    }
    last["strategy"]["invalid_reasons"] = ["COMPARISON_VALUATION_BLOCKED"]
    result = comparison.evaluate(inputs)
    assert result["status"] == "incomplete"
    assert result["points"][-1]["strategy"]["nav"] is None
    assert result["summary"]["strategy"]["period_return"] is None
    assert "COMPARISON_VALUATION_BLOCKED" in result["reasons"]
    assert comparison.select_range(result, end_at=first["as_of"])["status"] == "complete"


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "ready"),
        ("reason_code", "bad code"),
        ("last_checked_at", "2026-09-15T00:00:00"),
        ("last_seen_revision", True),
        ("last_seen_revision", None),
        ("last_seen_revision", -1),
        ("last_report_id", "not-a-hash"),
        ("extra", None),
    ],
)
def test_valuation_block_snapshot_is_exact_and_typed(field, value):
    inputs = fixture_input()
    block = {
        "status": "blocked",
        "reason_code": "PRICE_SOURCE_UNAPPROVED",
        "last_checked_at": replay.encode(FIRST),
        "last_seen_revision": 0,
        "last_report_id": None,
    }
    block[field] = value
    inputs["valuation_blocks"]["strategy"] = block
    with pytest.raises(comparison.ComparisonRejected):
        comparison.evaluate(inputs)


def test_blocked_job_can_have_no_reason_or_previous_report_but_has_a_revision():
    inputs = fixture_input()
    inputs["valuation_blocks"]["strategy"] = {
        "status": "blocked",
        "reason_code": None,
        "last_checked_at": replay.encode(FIRST),
        "last_seen_revision": 0,
        "last_report_id": None,
    }
    assert comparison.evaluate(inputs)["points"][0]["comparable"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("recorded_at", replay.encode(FIRST + timedelta(days=1))),
        ("available_at", replay.encode(FIRST - timedelta(seconds=1))),
    ],
)
def test_price_source_receipt_cannot_come_from_future_or_precede_the_price(field, value):
    inputs = fixture_input()
    point = add_point(inputs, quantity="10")
    point["strategy"]["valuation"]["sources"][0][field] = value
    rehash(point["strategy"])
    reject(inputs, "COMPARISON_REFERENCE_TIME_INVALID")


def test_boolean_valuation_revision_cannot_alias_integer_metadata():
    inputs = fixture_input()
    point = add_point(inputs)
    point["strategy"]["valuation"]["account_revision"] = True
    rehash(point["strategy"])
    reject(inputs, "COMPARISON_INPUT_INVALID")


@pytest.mark.parametrize(
    "field,value",
    [("equity", 1.5), ("cumulative_return", "0.01"), ("nav", None), ("status", "unknown")],
)
def test_fixed_range_rejects_malformed_or_inconsistent_output_point(field, value):
    inputs = fixture_input()
    add_point(inputs)
    result = comparison.evaluate(inputs)
    result["points"][-1]["strategy"][field] = value
    with pytest.raises(comparison.ComparisonRejected):
        comparison.select_range(result)
