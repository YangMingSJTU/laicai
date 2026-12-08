"""Two registered, deterministic long-only rules; no database or account access."""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Literal


class StrategyInputError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Evaluation:
    status: Literal["valid", "insufficient"]
    direction: Literal["bullish", "bearish", "neutral"] | None
    target_weight: Decimal | None
    cash_weight: Decimal | None
    reason_code: str | None
    explanation: str
    code_hash: str


@dataclass(frozen=True)
class PriceSample:
    trading_date: date
    close: Decimal
    completed_at: datetime
    available_at: datetime | None


@dataclass(frozen=True)
class EvaluationSnapshot:
    instrument_id: str
    snapshot_id: str
    decision_date: date
    decision_at: datetime
    valid_until: datetime
    expected_trading_dates: tuple[date, ...]
    prices: tuple[PriceSample, ...]
    historical_research: bool = False


def _decimal(value: object, code: str) -> Decimal:
    if not isinstance(value, (Decimal, str)):
        raise StrategyInputError(code)
    try:
        parsed = Decimal(value)
    except InvalidOperation:
        raise StrategyInputError(code) from None
    if not parsed.is_finite():
        raise StrategyInputError(code)
    return parsed


def parameters_for(algorithm_id: str, parameters: Mapping[str, int | str]) -> dict:
    if algorithm_id == "dual-ma":
        if set(parameters) != {"fast_period", "slow_period"}:
            raise StrategyInputError("PARAMETERS_INVALID")
        fast, slow = parameters["fast_period"], parameters["slow_period"]
        if type(fast) is not int or type(slow) is not int or not 1 <= fast < slow <= 252:
            raise StrategyInputError("PERIODS_INVALID")
        return {"fast_period": fast, "slow_period": slow}
    if algorithm_id == "price-momentum":
        if set(parameters) != {"lookback", "threshold_ratio"}:
            raise StrategyInputError("PARAMETERS_INVALID")
        lookback = parameters["lookback"]
        if type(lookback) is not int or not 1 <= lookback <= 252:
            raise StrategyInputError("LOOKBACK_INVALID")
        threshold = _decimal(parameters["threshold_ratio"], "THRESHOLD_INVALID")
        if not 0 <= threshold <= Decimal("0.5") or threshold.as_tuple().exponent < -10:
            raise StrategyInputError("THRESHOLD_INVALID")
        return {"lookback": lookback, "threshold_ratio": threshold}
    raise StrategyInputError("ALGORITHM_NOT_REGISTERED")


def minimum_history(algorithm_id: str, parameters: Mapping[str, int | str]) -> int:
    values = parameters_for(algorithm_id, parameters)
    return values["slow_period"] if algorithm_id == "dual-ma" else values["lookback"] + 1


def validate_weights(max_position_weight: Decimal, min_cash_weight: Decimal) -> None:
    position = _decimal(max_position_weight, "RISK_LIMITS_INVALID")
    cash = _decimal(min_cash_weight, "RISK_LIMITS_INVALID")
    if not 0 <= position <= 1 or not 0 <= cash <= 1 or position + cash > 1:
        raise StrategyInputError("RISK_LIMITS_INVALID")


def evaluate(
    algorithm_id: str,
    parameters: Mapping[str, int | str],
    closes: Sequence[Decimal],
    *,
    max_position_weight: Decimal = Decimal("0.9"),
    min_cash_weight: Decimal = Decimal("0.1"),
) -> Evaluation:
    """Clock-owning callers supply only past closes. None weight means no signal, not cash."""
    params = parameters_for(algorithm_id, parameters)
    max_position_weight = _decimal(max_position_weight, "RISK_LIMITS_INVALID")
    min_cash_weight = _decimal(min_cash_weight, "RISK_LIMITS_INVALID")
    validate_weights(max_position_weight, min_cash_weight)
    for value in closes:
        if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
            raise StrategyInputError("INVALID_PRICE")
    required = minimum_history(algorithm_id, parameters)
    if len(closes) < required:
        return Evaluation(
            "insufficient",
            None,
            None,
            None,
            "INSUFFICIENT_SAMPLES",
            f"至少需要 {required} 个完整日线样本。",
            CODE_HASH,
        )
    with localcontext() as ctx:
        ctx.prec = 50
        if algorithm_id == "dual-ma":
            fast = sum(closes[-params["fast_period"] :], Decimal(0)) / params["fast_period"]
            slow = sum(closes[-params["slow_period"] :], Decimal(0)) / params["slow_period"]
            direction = "bullish" if fast > slow else "neutral"
            explanation = f"短均线 {fast:f} {'高于' if fast > slow else '不高于'}长均线 {slow:f}。"
        else:
            change = closes[-1] / closes[-params["lookback"] - 1] - 1
            threshold = params["threshold_ratio"]
            direction = (
                "bullish"
                if change > threshold
                else ("bearish" if change < -threshold else "neutral")
            )
            explanation = (
                f"过去 {params['lookback']} 个交易间隔价格变化 {change:f}；阈值 {threshold:f}。"
            )
        target = max_position_weight if direction == "bullish" else Decimal(0)
        cash = Decimal(1) - target
    if target < 0 or target > max_position_weight or cash < min_cash_weight or target + cash != 1:
        raise StrategyInputError("OUTPUT_WEIGHT_INVALID")
    return Evaluation("valid", direction, target, cash, None, explanation, CODE_HASH)


def evaluate_snapshot(config, snapshot: EvaluationSnapshot) -> dict:
    """Validate time and pool boundaries before invoking a registered pure algorithm."""
    from pydantic import ValidationError

    from laicai.research.strategies.schemas import StrategyConfig

    try:
        config = StrategyConfig.model_validate(config.model_dump())
    except ValidationError:
        raise StrategyInputError("INVALID_CONFIG") from None
    if snapshot.instrument_id not in config.instrument_ids or not snapshot.snapshot_id:
        raise StrategyInputError("INSTRUMENT_OR_SNAPSHOT_MISMATCH")
    if snapshot.decision_at.utcoffset() is None or snapshot.valid_until.utcoffset() is None:
        raise StrategyInputError("NAIVE_TIME")
    if snapshot.valid_until <= snapshot.decision_at:
        raise StrategyInputError("INVALID_VALIDITY_WINDOW")
    dates = [point.trading_date for point in snapshot.prices]
    expected = list(snapshot.expected_trading_dates)
    if dates != sorted(set(dates)) or expected != sorted(set(expected)):
        raise StrategyInputError("INVALID_DATE_ORDER")
    if not dates or dates[-1] != snapshot.decision_date or dates != expected[-len(dates) :]:
        raise StrategyInputError("TRADING_DAY_GAP")
    unknown = False
    for point in snapshot.prices:
        if point.completed_at.utcoffset() is None or point.completed_at > snapshot.decision_at:
            raise StrategyInputError("FUTURE_OR_INCOMPLETE_INPUT")
        if point.available_at is None:
            unknown = True
        elif point.available_at.utcoffset() is None or point.available_at > snapshot.decision_at:
            raise StrategyInputError("FUTURE_INPUT")
        elif point.available_at < point.completed_at:
            raise StrategyInputError("INVALID_AVAILABILITY_TIME")
    if unknown and not snapshot.historical_research:
        raise StrategyInputError("HISTORICAL_AVAILABILITY_UNKNOWN")
    if len(dates) < config.minimum_history:
        result = Evaluation(
            "insufficient",
            None,
            None,
            None,
            "INSUFFICIENT_SAMPLES",
            "未达到该发布配置的最小历史长度。",
            CODE_HASH,
        )
    else:
        result = evaluate(
            config.algorithm_id,
            config.parameters,
            [point.close for point in snapshot.prices],
            max_position_weight=config.risk.max_position_weight,
            min_cash_weight=config.risk.min_cash_weight,
        )
    return {
        "evaluation": result,
        "snapshot_id": snapshot.snapshot_id,
        "instrument_id": snapshot.instrument_id,
        "decision_at": snapshot.decision_at,
        "valid_until": snapshot.valid_until,
        "quality": "restricted_research" if unknown else "valid",
        "limitations": ["历史信息可用时点未知，不能用于正式前瞻。"] if unknown else [],
    }


def algorithm_manifest(algorithm_id: str) -> dict:
    if algorithm_id not in ("dual-ma", "price-momentum"):
        raise StrategyInputError("ALGORITHM_NOT_REGISTERED")
    return {
        "id": algorithm_id,
        "code_hash": CODE_HASH,
        "rule_version": algorithm_id + "/v1",
        "frequency": "1d",
        "required_fields": ["close"],
        "asset_types": ["etf"],
        "output_type": "direction_and_target_weight",
        "trade_mapping_available": True,
        "account_write_access": False,
    }


# Canonical newlines keep the artifact identifier stable across Windows/Linux checkouts.
CODE_HASH = hashlib.sha256(Path(__file__).read_text(encoding="utf-8").encode()).hexdigest()
