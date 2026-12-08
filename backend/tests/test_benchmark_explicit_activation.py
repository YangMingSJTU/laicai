"""The benchmark starts with explicit enable, never at a backdated creation clock."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest
from test_benchmark import prepared_inputs

from laicai.execution import benchmark, replay


def pending():
    original, rules, prepared = prepared_inputs()
    return (
        replace(
            original, created_at=original.created_at - timedelta(days=1), desired_state="created"
        ),
        rules,
        prepared,
        original.created_at,
    )


def test_planning_does_not_activate_or_backdate_a_previously_created_pair():
    account, rules, prepared, planned_at = pending()
    frozen = benchmark.plan(account, rules, prepared, planned_at=planned_at)
    assert frozen["contract"] == "benchmark-plan/v2"
    assert frozen["created_at"] == replay.encode(account.created_at)
    assert frozen["planned_at"] == replay.encode(planned_at)
    assert account.desired_state == "created" and account.orders == account.events == ()
    assert replay._timestamp(frozen["opens_at"]) > planned_at


def test_first_benchmark_fact_atomically_activates_and_submits_with_original_clocks():
    account, rules, prepared, planned_at = pending()
    instrument = prepared["proof"]["instrument_id"]
    frozen = benchmark.plan(
        account, rules, prepared, planned_at=planned_at, expected_instrument_id=instrument
    )
    submitted_at = planned_at + timedelta(seconds=7)
    payload = benchmark.submission(
        account,
        frozen,
        pair_id="a" * 64,
        policy_hash="b" * 64,
        submitted_at=submitted_at,
        expected_instrument_id=instrument,
    )
    result = replay.apply_operation(
        account,
        "submit",
        payload,
        processed_at=submitted_at,
        event_id="TEST:benchmark-first",
        expected_instrument_id=instrument,
    )
    assert result.desired_state == "running" and len(result.orders) == 1
    assert result.events[0].kind == "desired_state" and result.events[0].reason == "running"
    assert result.events[0].booked_at == submitted_at
    assert result.orders[0].request.decision_at == planned_at
    assert result.orders[0].request.submitted_at == submitted_at
    assert account.desired_state == "created" and account.events == account.orders == ()
    fact = {
        "sequence": 1,
        "operation": "submit",
        "payload": payload,
        "payload_hash": replay.digest(payload),
        "processed_at": replay.encode(submitted_at),
        "event_id": "TEST:benchmark-first",
        "previous_hash": replay.account_hash(account),
        "result_hash": replay.account_hash(result),
        "events": replay.encode(result.events),
    }
    assert replay.replay(account, [fact], expected_instrument_id=instrument) == result


def test_activation_never_reuses_a_passed_original_opportunity():
    account, rules, prepared, planned_at = pending()
    frozen = benchmark.plan(account, rules, prepared, planned_at=planned_at)
    with pytest.raises(benchmark.BenchmarkRejected):
        benchmark.request_for(
            account, frozen, pair_id="a" * 64, submitted_at=replay._timestamp(frozen["cutoff_at"])
        )
    changed = deepcopy(frozen)
    changed["planned_at"] = replay.encode(planned_at + timedelta(days=1))
    with pytest.raises(benchmark.BenchmarkRejected):
        benchmark.request_for(
            account,
            changed,
            pair_id="a" * 64,
            submitted_at=planned_at + timedelta(days=1, seconds=7),
        )


@pytest.mark.parametrize("instrument", [None, "XSHG:510300", "TEST:other"])
def test_fixture_readiness_cannot_become_real_benchmark_authority(instrument):
    account, rules, prepared, planned_at = pending()
    with pytest.raises(benchmark.BenchmarkRejected):
        benchmark.plan(
            account,
            rules,
            prepared,
            planned_at=planned_at,
            expected_mode="real",
            expected_instrument_id=instrument,
        )
