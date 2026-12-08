"""Frozen order-limit contracts and source guards, using only synthetic inputs."""

import json
from dataclasses import replace
from decimal import Decimal

import pytest
from test_backtest_engine import fixed_decisions, make_input

from laicai.execution import accounts, kernel, replay
from laicai.research.backtest import engine
from laicai.research.backtest.types import BacktestRejected, input_from_dict, input_to_dict
from laicai.research.backtests.service import environment_manifest

D = Decimal


@pytest.mark.parametrize("maximum", [None, D("1000000")])
def test_frozen_input_json_preserves_nullable_max_order_quantity(maximum):
    spec = make_input()
    spec = replace(spec, rules=replace(spec.rules, max_order_quantity=maximum))
    encoded = json.loads(json.dumps(input_to_dict(spec)))
    assert encoded["rules"]["max_order_quantity"] == (None if maximum is None else "1000000")
    assert input_from_dict(encoded) == spec
    result = engine.run_backtest(spec, fixture_evaluator=fixed_decisions)
    assert json.loads(result.manifest_json)["input"]["rules"] == encoded["rules"]
    assert result.strategy_account.orders[0].rules.max_order_quantity == maximum
    assert result.benchmark_account.orders[0].rules.max_order_quantity == maximum


@pytest.mark.parametrize(
    "invalid",
    [
        True,
        False,
        1000000,
        1000000.0,
        "0",
        "-100",
        "NaN",
        "Infinity",
        "1e6",
        " 100",
        "01",
        "1000001",
        "10000000000000000000",
        "0.0000000000001",
    ],
)
def test_frozen_input_max_order_quantity_rejects_lossy_or_invalid_values(invalid):
    encoded = input_to_dict(make_input())
    encoded["rules"]["max_order_quantity"] = invalid
    with pytest.raises(BacktestRejected):
        input_from_dict(encoded)


def test_frozen_input_requires_explicit_max_order_quantity_even_when_null():
    encoded = input_to_dict(make_input())
    del encoded["rules"]["max_order_quantity"]
    with pytest.raises(BacktestRejected, match="INPUT_FIELDS_MISMATCH"):
        input_from_dict(encoded)


@pytest.mark.parametrize(
    "constant,source",
    [
        ("EXECUTION_CODE_HASH", "execution/kernel.py"),
        ("INPUT_CONTRACT_CODE_HASH", "research/backtest/types.py"),
    ],
)
def test_backtest_source_hash_guard_rejects_loaded_kernel_or_contract_drift(
    monkeypatch, constant, source
):
    assert environment_manifest()["source_hashes"][source] == getattr(engine, constant)
    monkeypatch.setattr(engine, constant, "f" * 64)
    with pytest.raises(ValueError, match="loaded calculation code differs from files on disk"):
        environment_manifest()


@pytest.mark.parametrize("module", [kernel, replay])
def test_forward_source_hash_guard_rejects_kernel_or_replay_drift(monkeypatch, module):
    assert accounts.environment_manifest()["source_hashes"][module.__name__]
    original = accounts._source_hash
    monkeypatch.setattr(
        accounts, "_source_hash", lambda item: "f" * 64 if item is module else original(item)
    )
    with pytest.raises(accounts.AccountConflict, match="LOADED_ARTIFACT_MISMATCH"):
        accounts.environment_manifest()
