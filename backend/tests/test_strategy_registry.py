from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from laicai.research.strategies.registry import (
    CODE_HASH,
    EvaluationSnapshot,
    PriceSample,
    StrategyInputError,
    algorithm_manifest,
    evaluate,
    evaluate_snapshot,
    minimum_history,
)
from laicai.research.strategies.schemas import StrategyConfig
from laicai.research.strategies.service import templates
from laicai.research.strategy_routes import router


def test_two_registered_templates_declare_requirements_and_no_account_access():
    items = templates()
    assert [item["id"] for item in items] == ["dual-ma", "price-momentum"]
    for item in items:
        config = StrategyConfig.model_validate(item["default_config"])
        assert config.minimum_history == minimum_history(config.algorithm_id, config.parameters)
        assert config.timing.frequency == "1d"
        assert item["account_write_access"] is False
        assert item["code_hash"] == CODE_HASH
        assert item["default_config"]["risk"]["min_cash_weight"] == "0.1"


def test_dual_ma_matches_hand_computation_and_exact_cash_constraint():
    result = evaluate(
        "dual-ma",
        {"fast_period": 2, "slow_period": 4},
        tuple(Decimal(x) for x in (10, 11, 12, 13)),
        max_position_weight=Decimal("0.7"),
        min_cash_weight=Decimal("0.2"),
    )
    assert result.status == "valid" and result.direction == "bullish"
    assert result.target_weight == Decimal("0.7") and result.cash_weight == Decimal("0.3")
    assert "12.5" in result.explanation and "11.5" in result.explanation
    assert result.target_weight + result.cash_weight == 1


@pytest.mark.parametrize(
    "closes,direction,weight",
    [
        (("10", "10", "11"), "bullish", "0.9"),
        (("10", "10", "9"), "bearish", "0"),
        (("10", "10", "10.1"), "neutral", "0"),
    ],
)
def test_momentum_requires_strict_threshold_and_bearish_never_opens_a_short(
    closes, direction, weight
):
    result = evaluate(
        "price-momentum", {"lookback": 2, "threshold_ratio": "0.01"}, tuple(map(Decimal, closes))
    )
    assert result.direction == direction
    assert result.target_weight == Decimal(weight)
    assert result.cash_weight == Decimal(1) - Decimal(weight)


def test_short_window_returns_no_signal_instead_of_implicit_zero_weight_trade():
    result = evaluate("dual-ma", {"fast_period": 5, "slow_period": 20}, (Decimal(1),))
    assert result.status == "insufficient"
    assert result.target_weight is None and result.direction is None and result.cash_weight is None


@pytest.mark.parametrize(
    "algorithm,parameters",
    [
        ("unknown", {}),
        ("dual-ma", {"fast_period": 5, "slow_period": 5}),
        ("dual-ma", {"fast_period": True, "slow_period": 20}),
        ("dual-ma", {"fast_period": 1, "slow_period": 253}),
        ("dual-ma", {"fast_period": 1, "slow_period": 2, "execute": "script"}),
        ("price-momentum", {"lookback": 0, "threshold_ratio": "0"}),
        ("price-momentum", {"lookback": 5, "threshold_ratio": "NaN"}),
        ("price-momentum", {"lookback": 5, "threshold_ratio": 0.1}),
    ],
)
def test_unregistered_or_invalid_parameters_are_rejected(algorithm, parameters):
    with pytest.raises(StrategyInputError):
        evaluate(algorithm, parameters, (Decimal(1),) * 30)


@pytest.mark.parametrize(
    "price", [1.1, Decimal("NaN"), Decimal("Infinity"), Decimal(0), Decimal(-1)]
)
def test_invalid_price_cannot_become_a_target_weight(price):
    with pytest.raises(StrategyInputError, match="INVALID_PRICE"):
        evaluate("dual-ma", {"fast_period": 1, "slow_period": 2}, (Decimal(1), price))


@pytest.mark.parametrize("position,cash", [("0.9", "0.2"), ("-0.1", "0.1"), ("1.1", "0")])
def test_invalid_output_risk_constraints_are_not_silently_clipped(position, cash):
    with pytest.raises(StrategyInputError, match="RISK_LIMITS_INVALID"):
        evaluate(
            "dual-ma",
            {"fast_period": 1, "slow_period": 2},
            (Decimal(1), Decimal(2)),
            max_position_weight=Decimal(position),
            min_cash_weight=Decimal(cash),
        )


def snapshot():
    days = tuple(date(2026, 8, 1) + timedelta(days=i) for i in range(20))
    decision = datetime(2026, 8, 20, 8, tzinfo=UTC)
    return EvaluationSnapshot(
        instrument_id="XSHG:510300",
        snapshot_id="test-snapshot",
        decision_date=days[-1],
        decision_at=decision,
        valid_until=decision + timedelta(hours=1),
        expected_trading_dates=days,
        prices=tuple(
            PriceSample(
                day,
                Decimal(100 + i),
                datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=7),
                decision,
            )
            for i, day in enumerate(days)
        ),
    )


def test_snapshot_contract_checks_fixed_time_pool_and_validity_window():
    config = StrategyConfig.model_validate(templates()[0]["default_config"])
    data = snapshot()
    result = evaluate_snapshot(config, data)
    assert result["evaluation"].status == "valid" and result["quality"] == "valid"
    assert result["valid_until"] > result["decision_at"]
    for invalid in (
        replace(data, instrument_id="UNKNOWN"),
        replace(data, prices=data.prices[:-1]),
        replace(data, valid_until=data.decision_at),
        replace(
            data,
            prices=(
                *data.prices[:-1],
                replace(data.prices[-1], available_at=data.decision_at + timedelta(seconds=1)),
            ),
        ),
    ):
        with pytest.raises(StrategyInputError):
            evaluate_snapshot(config, invalid)


def test_unknown_historical_availability_is_restricted_and_never_forward_eligible():
    config = StrategyConfig.model_validate(templates()[0]["default_config"])
    data = snapshot()
    unknown = replace(
        data, prices=tuple(replace(point, available_at=None) for point in data.prices)
    )
    with pytest.raises(StrategyInputError, match="HISTORICAL_AVAILABILITY_UNKNOWN"):
        evaluate_snapshot(config, unknown)
    result = evaluate_snapshot(config, replace(unknown, historical_research=True))
    assert result["quality"] == "restricted_research" and result["limitations"]


def test_config_rejects_uploaded_code_binary_ratios_and_multiple_active_assets():
    original = templates()[0]["default_config"]
    for invalid in (
        {**original, "script": "print('not permitted')"},
        {**original, "risk": {"max_position_weight": 0.9, "min_cash_weight": "0.1"}},
        {**original, "instrument_ids": ["XSHG:510300", "UNKNOWN"]},
    ):
        with pytest.raises(ValidationError):
            StrategyConfig.model_validate(invalid)


def test_templates_available_without_database_and_writes_guard_cross_origin():
    app = FastAPI()
    app.state.engine = None
    app.include_router(router, prefix="/api/v1")
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert len(client.get("/api/v1/strategies/templates").json()["items"]) == 2
        assert client.get("/api/v1/strategies/drafts").status_code == 503
        response = client.post(
            "/api/v1/strategies/drafts",
            json={
                "config": templates()[0]["default_config"],
                "idempotency_key": "test-cross-origin",
            },
            headers={"Origin": "https://untrusted.invalid"},
        )
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "ORIGIN_NOT_ALLOWED"


def test_registry_manifest_has_no_account_or_transaction_dependency():
    assert algorithm_manifest("price-momentum")["account_write_access"] is False
    with pytest.raises(StrategyInputError, match="ALGORITHM_NOT_REGISTERED"):
        algorithm_manifest("uploaded-python")
