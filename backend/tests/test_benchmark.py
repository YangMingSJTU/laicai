"""Pure one-shot benchmark and exact frozen authority replay regressions."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal, localcontext

import pytest
from resume_fixtures import fixture_inputs

from laicai.execution import benchmark, benchmark_sources, kernel, readiness, replay


def prepared_inputs():
    request, bundle, registry = fixture_inputs()
    report = readiness.check_readiness(request, bundle, registry)
    sample = bundle.market.samples[-1]
    proof = replay.encode(
        {
            "contract": "benchmark-readiness/v1",
            "instrument_id": request.instrument_id,
            "currency": request.currency,
            "data_mode": "fixture",
            "checked_at": request.checked_at,
            "valid_until": report.valid_until,
            "snapshot_id": "a" * 64,
            "snapshot_hash": "b" * 64,
            "observation_id": "c" * 64,
            "calendar_id": "d" * 64,
            "evidence_hashes": {
                category: readiness.evidence_digest(getattr(bundle, category))
                for category in readiness.CATEGORIES
            },
            "registry_hash": replay.digest(benchmark_sources.evidence_payload(registry)),
            "execution_code_hash": readiness.EXECUTION_CODE_HASH,
            "inputs": benchmark_sources.evidence_payload(
                {"request": request, "bundle": bundle, "registry": registry}
            ),
        }
    )
    prepared = replay.encode(
        {
            "calendar": bundle.calendar.calendar,
            "proof": proof,
            "reference": {
                "snapshot_id": "a" * 64,
                "input_hash": "b" * 64,
                "bar_id": "e" * 64,
                "source_id": "test-only",
                "close": sample.close,
                "volume": sample.volume,
                "closes_at": sample.closes_at,
                "available_at": sample.available_at,
                "recorded_at": sample.recorded_at,
            },
        }
    )
    account = kernel.Account("test-benchmark", "CNY", Decimal("100000"), request.checked_at)
    return account, bundle.rules.rules, prepared


def test_initial_plan_and_actual_submission_have_separate_clocks_and_fixed_budget():
    account, rules, prepared = prepared_inputs()
    frozen = benchmark.plan(account, rules, prepared)
    at = account.created_at + timedelta(seconds=7)
    payload = benchmark.submission(
        account, frozen, pair_id="f" * 64, policy_hash="a" * 64, submitted_at=at
    )
    result = replay.apply_operation(account, "submit", payload, processed_at=at, event_id="submit")
    order = result.orders[0]
    assert order.request.decision_at == account.created_at and order.request.submitted_at == at
    assert order.request.quantity == Decimal("9900") and order.request.cash_budget == Decimal(
        "100000"
    )
    assert kernel.project(result).cash == kernel.project(result).frozen == Decimal("100000")
    assert result.account_id == account.account_id


def test_plan_is_independent_of_ambient_decimal_precision():
    account, rules, prepared = prepared_inputs()
    expected = benchmark.plan(account, rules, prepared)
    with localcontext() as context:
        context.prec = 5
        assert benchmark.plan(account, rules, prepared) == expected


@pytest.mark.parametrize(
    "field,value",
    [
        ("quantity", "10000"),
        ("cash_budget", "99999"),
        ("currency", "USD"),
        ("instrument_id", "TEST:OTHER"),
        ("opens_at", "2030-01-01T00:00:00+00:00"),
        ("extra", True),
    ],
)
def test_frozen_plan_fields_cannot_be_rewritten(field, value):
    account, rules, prepared = prepared_inputs()
    frozen = benchmark.plan(account, rules, prepared)
    frozen[field] = value
    with pytest.raises(benchmark.BenchmarkRejected):
        benchmark.submission(
            account, frozen, pair_id="f" * 64, policy_hash="a" * 64, submitted_at=account.created_at
        )


@pytest.mark.parametrize(
    "change",
    [
        "extra_proof",
        "missing_proof",
        "unapproved",
        "currency",
        "expired",
        "future",
        "wrong_price",
        "wrong_volume",
        "wrong_calendar",
    ],
)
def test_proof_and_all_four_approvals_are_revalidated(change):
    account, rules, original = prepared_inputs()
    prepared = deepcopy(original)
    proof = prepared["proof"]
    if change == "extra_proof":
        proof["approved"] = True
    elif change == "missing_proof":
        del proof["registry_hash"]
    elif change == "unapproved":
        proof["inputs"]["registry"]["approvals"] = []
        proof["registry_hash"] = replay.digest(proof["inputs"]["registry"])
    elif change == "currency":
        proof["currency"] = "USD"
    elif change == "expired":
        proof["valid_until"] = replay.encode(account.created_at)
    elif change == "future":
        prepared["reference"]["recorded_at"] = replay.encode(
            account.created_at + timedelta(seconds=1)
        )
    elif change == "wrong_price":
        prepared["reference"]["close"] = "5"
    elif change == "wrong_volume":
        prepared["reference"]["volume"] = "500000"
    else:
        prepared["calendar"]["sessions"].pop()
    with pytest.raises(benchmark.BenchmarkRejected):
        benchmark.plan(account, rules, prepared)


def test_original_window_cannot_roll_forward_and_existing_account_is_not_retrofitted():
    account, rules, prepared = prepared_inputs()
    frozen = benchmark.plan(account, rules, prepared)
    with pytest.raises(benchmark.BenchmarkRejected, match="WINDOW_EXPIRED"):
        benchmark.submission(
            account,
            frozen,
            pair_id="f" * 64,
            policy_hash="a" * 64,
            submitted_at=replay._timestamp(frozen["cutoff_at"]),
        )
    occupied = replace(
        account,
        events=(
            kernel.Event(
                "state", "desired_state", account.created_at, account.created_at, reason="running"
            ),
        ),
    )
    with pytest.raises(benchmark.BenchmarkRejected, match="FRESH_ACCOUNT"):
        benchmark.plan(occupied, rules, prepared)


def test_partial_fill_leaves_cash_and_never_submits_a_second_order():
    account, rules, prepared = prepared_inputs()
    frozen = benchmark.plan(account, rules, prepared)
    payload = benchmark.submission(
        account, frozen, pair_id="f" * 64, policy_hash="a" * 64, submitted_at=account.created_at
    )
    account = benchmark.apply_initial(account, payload, account.created_at)
    order = account.orders[0]
    proof = kernel.OpenEvidence(
        "price",
        order.request.instrument_id,
        order.session.opens_at,
        order.session.closes_at,
        "tradable",
        Decimal("20"),
    )
    result = kernel.confirm_open(account, order.request.order_id, proof, order.session.closes_at)
    assert len(result.orders) == 1 and result.orders[0].status == "partial_cancelled"
    assert kernel.project(result).frozen == 0 and kernel.project(result).cash > 0
    with pytest.raises(benchmark.BenchmarkRejected, match="FRESH_ACCOUNT"):
        benchmark.apply_initial(result, payload, order.session.closes_at)
