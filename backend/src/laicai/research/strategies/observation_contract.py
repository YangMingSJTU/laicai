"""Pure registered evaluations over already sealed input, with an actual live clock.

The database loader must prove exact SnapshotBar membership. This module verifies
the frozen values and their hashes; it neither loads data nor submits any trades.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from laicai.market import source_policy
from laicai.market.models import BarRevision, CalendarSnapshot, DataSnapshot, Observation
from laicai.research.pipeline import (
    STRATEGY_CODE_HASH,
    STRATEGY_ID,
    BarInput,
    CalendarInput,
    SourceEvidence,
    digest,
    utc_string,
)
from laicai.research.strategies import registry
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.schemas import StrategyConfig

CONTRACT = "registered-observation/v1"


class ObservationRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PreparedStrategyObservation:
    result: dict

    def values(self) -> dict:
        # Callers add task identity and the actual publication receipt in one transaction.
        return dict(self.result)


def _aware(*values: datetime) -> None:
    if any(not isinstance(value, datetime) or value.utcoffset() is None for value in values):
        raise ObservationRejected("NAIVE_TIME")


def _calendar(value: CalendarSnapshot, mode: str, cutoff: datetime) -> CalendarInput:
    try:
        calendar = CalendarInput.model_validate({**value.evidence, "sessions": value.sessions})
    except (ValidationError, TypeError, ValueError):
        raise ObservationRejected("CALENDAR_INVALID") from None
    if (
        value.data_mode != mode
        or value.venue != calendar.venue
        or value.timezone != calendar.timezone
        or value.covered_start != calendar.covered_start
        or value.covered_end != calendar.covered_end
        or value.as_of != calendar.as_of
        or value.verified is not True
        or calendar.verified is not True
        or value.id != digest({"mode": mode, **calendar.model_dump(mode="json")})
    ):
        raise ObservationRejected("CALENDAR_BINDING_MISMATCH")
    if calendar.as_of > cutoff:
        raise ObservationRejected("EVIDENCE_NOT_YET_AVAILABLE")
    if mode == "real" and (
        source_policy.REAL_CALENDAR_APPROVALS.get(calendar.calendar_id) != calendar.evidence_hash
    ):
        raise ObservationRejected("CALENDAR_NOT_APPROVED")
    if mode == "fixture" and calendar.venue != "TEST":
        raise ObservationRejected("FIXTURE_IDENTITY_REQUIRED")
    return calendar


def _source(bar: BarRevision, mode: str, cutoff: datetime, local_day) -> SourceEvidence:
    try:
        evidence = SourceEvidence.model_validate(bar.source_evidence)
    except (ValidationError, TypeError, ValueError):
        raise ObservationRejected("SOURCE_EVIDENCE_INVALID") from None
    if (
        evidence.source_id != bar.source_id
        or evidence.normalization_version != bar.normalization_version
        or evidence.price_basis != bar.price_basis
        or evidence.currency != bar.currency
        or evidence.volume_unit != bar.volume_unit
    ):
        raise ObservationRejected("SOURCE_BINDING_MISMATCH")
    if evidence.reviewed_at > cutoff:
        raise ObservationRejected("EVIDENCE_NOT_YET_AVAILABLE")
    if not evidence.covered_start <= bar.trading_date <= evidence.covered_end:
        raise ObservationRejected("SOURCE_COVERAGE_INCOMPLETE")
    if mode == "real" and (
        not all(
            (
                evidence.identity_verified,
                evidence.usage_verified,
                evidence.units_verified,
                evidence.completion_verified,
            )
        )
        or source_policy.REAL_SOURCE_APPROVALS.get(evidence.source_id) != evidence.evidence_hash
    ):
        raise ObservationRejected("SOURCE_NOT_VERIFIED")
    # Approval coverage cannot be stretched by replaying a still-readable old snapshot.
    if mode == "real" and local_day > evidence.covered_end:
        raise ObservationRejected("SOURCE_COVERAGE_INCOMPLETE")
    return evidence


def _metrics(config: StrategyConfig, prices: Sequence[Decimal], valid: bool) -> list[dict]:
    if not valid:
        return []
    with localcontext() as context:
        context.prec = 50
        if config.algorithm_id == "dual-ma":
            result = []
            for key in ("fast_period", "slow_period"):
                period = config.parameters[key]
                average = sum(prices[-period:], Decimal(0)) / period
                result.append(
                    {
                        "key": key.replace("period", "ma"),
                        "label": f"MA{period}",
                        "value": format(average, "f"),
                        "unit": "price",
                    }
                )
            return result
        lookback = config.parameters["lookback"]
        change = prices[-1] / prices[-lookback - 1] - 1
        return [
            {
                "key": "change_ratio",
                "label": f"{lookback} 日动量",
                "value": format(change, "f"),
                "unit": "ratio",
            },
            {
                "key": "threshold_ratio",
                "label": "判断阈值",
                "value": str(config.parameters["threshold_ratio"]),
                "unit": "ratio",
            },
        ]


def prepare_observation(
    release: StrategyRelease,
    snapshot: DataSnapshot,
    source_observation: Observation,
    calendar: CalendarSnapshot,
    bars: Sequence[BarRevision],
    *,
    kind: str,
    generated_at: datetime,
) -> PreparedStrategyObservation:
    _aware(generated_at, release.published_at, snapshot.cutoff, source_observation.observed_at)
    if kind not in ("formal", "initialization"):
        raise ObservationRejected("OBSERVATION_KIND_INVALID")
    try:
        config = StrategyConfig.model_validate(release.config)
        registry.parameters_for(config.algorithm_id, config.parameters)
        registry.validate_weights(config.risk.max_position_weight, config.risk.min_cash_weight)
        if config.minimum_history < registry.minimum_history(
            config.algorithm_id, config.parameters
        ):
            raise ObservationRejected("RELEASE_CONFIG_INVALID")
    except (ValidationError, registry.StrategyInputError):
        raise ObservationRejected("RELEASE_CONFIG_INVALID") from None
    if release.config_hash != digest(config.model_dump(mode="json")):
        raise ObservationRejected("RELEASE_CONFIG_HASH_MISMATCH")
    loaded_hash = hashlib.sha256(
        Path(registry.__file__).read_text(encoding="utf-8").encode()
    ).hexdigest()
    if release.code_hash != registry.CODE_HASH or loaded_hash != registry.CODE_HASH:
        raise ObservationRejected("RELEASE_CODE_HASH_MISMATCH")
    if config.timing.delay_minutes >= config.timing.deadline_minutes:
        raise ObservationRejected("RELEASE_TIMING_INVALID")
    mode = snapshot.data_mode
    if mode not in ("real", "fixture") or (mode == "fixture") != snapshot.instrument_id.startswith(
        "TEST:"
    ):
        raise ObservationRejected("INPUT_MODE_MISMATCH")
    if config.instrument_ids != (snapshot.instrument_id,):
        raise ObservationRejected("INSTRUMENT_MISMATCH")
    if (
        source_observation.instrument_id != snapshot.instrument_id
        or source_observation.strategy_version_id != STRATEGY_ID
        or source_observation.snapshot_id != snapshot.id
        or source_observation.decision_date != snapshot.decision_date
        or source_observation.input_hash != snapshot.input_hash
        or source_observation.status not in ("bullish", "neutral")
        or source_observation.kind not in ("formal", "initialization")
        or calendar.id != snapshot.calendar_id
        or snapshot.quality.get("status") != "valid"
    ):
        raise ObservationRejected("SEALED_INPUT_MISMATCH")
    if generated_at < max(release.published_at, snapshot.cutoff, source_observation.observed_at):
        raise ObservationRejected("FUTURE_INPUT")
    verified = _calendar(calendar, mode, snapshot.cutoff)
    try:
        zone = ZoneInfo(verified.timezone)
    except (ValueError, KeyError):
        raise ObservationRejected("CALENDAR_INVALID") from None
    local_day = generated_at.astimezone(zone).date()
    if not verified.covered_start <= local_day <= verified.covered_end:
        raise ObservationRejected("CALENDAR_COVERAGE_INCOMPLETE")
    dates = [item.trading_date for item in verified.sessions]
    if not dates or dates != sorted(set(dates)):
        raise ObservationRejected("CALENDAR_INVALID")
    for item in verified.sessions:
        if (
            not verified.covered_start <= item.trading_date <= verified.covered_end
            or item.close_at.astimezone(zone).date() != item.trading_date
        ):
            raise ObservationRejected("CALENDAR_INVALID")
    completed = [item for item in verified.sessions if item.close_at <= generated_at]
    if not completed or completed[-1].trading_date != snapshot.decision_date:
        raise ObservationRejected("HISTORICAL_INPUT_NOT_CURRENT")
    session_close = completed[-1].close_at
    start = session_close + timedelta(minutes=config.timing.delay_minutes)
    end = session_close + timedelta(minutes=config.timing.deadline_minutes)
    if kind == "formal" and (
        source_observation.kind != "formal" or not start <= generated_at <= end
    ):
        raise ObservationRejected("OUTSIDE_FORMAL_WINDOW")
    if kind == "initialization" and generated_at <= end:
        raise ObservationRejected("FORMAL_WINDOW_REQUIRES_FORMAL")
    next_closes = [item.close_at for item in verified.sessions if item.close_at > generated_at]
    if not next_closes:
        raise ObservationRejected("CALENDAR_FUTURE_COVERAGE_REQUIRED")
    valid_until = min(next_closes)
    if not bars or len(bars) > 5000 or snapshot.quality.get("sample_count") != len(bars):
        raise ObservationRejected("SNAPSHOT_MEMBERSHIP_INVALID")
    bar_dates = [bar.trading_date for bar in bars]
    if bar_dates != sorted(set(bar_dates)) or bar_dates[-1] != snapshot.decision_date:
        raise ObservationRejected("TRADING_DAY_GAP")
    expected = [day for day in dates if bar_dates[0] <= day <= snapshot.decision_date]
    if bar_dates != expected:
        raise ObservationRejected("TRADING_DAY_GAP")
    closes = {item.trading_date: item.close_at for item in verified.sessions}
    sources = {}
    for bar in bars:
        _aware(bar.completed_at, bar.received_at)
        if bar.instrument_id != snapshot.instrument_id or bar.data_mode != mode:
            raise ObservationRejected("INPUT_MODE_MISMATCH")
        source = _source(bar, mode, snapshot.cutoff, local_day)
        sources[(source.source_id, source.evidence_hash)] = source.evidence_refs
        try:
            BarInput.model_validate(
                {
                    "trading_date": bar.trading_date,
                    **{
                        key: getattr(bar, key)
                        for key in ("open", "high", "low", "close", "volume", "turnover")
                    },
                    "completed_at": bar.completed_at,
                    "received_at": bar.received_at,
                    "source_published_at": bar.source_published_at,
                    "raw_hash": bar.raw_hash,
                }
            )
        except ValidationError:
            raise ObservationRejected("BAR_INVALID") from None
        if (
            bar.completed_at < closes[bar.trading_date]
            or bar.received_at < bar.completed_at
            or bar.received_at > snapshot.cutoff
            or bar.completed_at > snapshot.cutoff
        ):
            raise ObservationRejected("FUTURE_OR_INCOMPLETE_INPUT")
        if bar.source_published_at is not None:
            _aware(bar.source_published_at)
            if not closes[bar.trading_date] <= bar.source_published_at <= bar.received_at:
                raise ObservationRejected("PUBLICATION_TIME_INVALID")
        if not (
            0 < bar.low <= bar.open <= bar.high
            and bar.low <= bar.close <= bar.high
            and bar.volume >= 0
            and bar.turnover >= 0
        ):
            raise ObservationRejected("BAR_INVALID")
        content_hash = digest(
            {
                "instrument_id": snapshot.instrument_id,
                "data_mode": mode,
                "source_id": source.source_id,
                "evidence_hash": source.evidence_hash,
                "normalization_version": source.normalization_version,
                "currency": source.currency,
                "volume_unit": source.volume_unit,
                "price_basis": source.price_basis,
                "trading_date": bar.trading_date.isoformat(),
                **{
                    key: str(getattr(bar, key).normalize())
                    for key in ("open", "high", "low", "close", "volume", "turnover")
                },
                "completed_at": utc_string(bar.completed_at),
            }
        )
        if content_hash != bar.content_hash or bar.id != digest(
            {"instrument": snapshot.instrument_id, "bar": content_hash}
        ):
            raise ObservationRejected("BAR_HASH_MISMATCH")
    original_hash = digest(
        {
            "bars": [bar.id for bar in bars],
            "calendar": calendar.id,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": snapshot.decision_date.isoformat(),
        }
    )
    if snapshot.input_hash != original_hash or snapshot.id != digest(
        {"input_hash": original_hash, "cutoff": utc_string(snapshot.cutoff)}
    ):
        raise ObservationRejected("SNAPSHOT_HASH_MISMATCH")
    evaluation_snapshot = registry.EvaluationSnapshot(
        snapshot.instrument_id,
        snapshot.id,
        snapshot.decision_date,
        snapshot.cutoff,
        valid_until,
        tuple(expected),
        tuple(
            registry.PriceSample(bar.trading_date, bar.close, bar.completed_at, bar.received_at)
            for bar in bars
        ),
    )
    try:
        evaluated = registry.evaluate_snapshot(config, evaluation_snapshot)
    except registry.StrategyInputError as error:
        raise ObservationRejected(error.code) from None
    result = evaluated["evaluation"]
    input_refs = {
        "snapshot_id": snapshot.id,
        "source_observation_id": source_observation.id,
        "calendar_snapshot_id": calendar.id,
        "calendar_id": verified.calendar_id,
        "calendar_evidence_hash": verified.evidence_hash,
        "cutoff": utc_string(snapshot.cutoff),
        "sample_count": len(bars),
        "bar_ids": [bar.id for bar in bars],
        "sources": [
            {"source_id": source, "evidence_hash": evidence, "evidence_refs": list(refs)}
            for (source, evidence), refs in sorted(sources.items())
        ],
    }
    return PreparedStrategyObservation(
        {
            "release_id": release.id,
            "strategy_version_id": release.strategy_version_id,
            "snapshot_id": snapshot.id,
            "source_observation_id": source_observation.id,
            "decision_date": snapshot.decision_date,
            "kind": kind,
            "data_mode": mode,
            "status": result.status,
            "direction": result.direction,
            "target_weight": result.target_weight,
            "cash_weight": result.cash_weight,
            "reason_code": result.reason_code,
            "explanation": result.explanation,
            "metrics": _metrics(config, [bar.close for bar in bars], result.status == "valid"),
            "limitations": ["仅趋势研究；目标仓位不是已提交订单，不代表账户已启用。"],
            "input_refs": input_refs,
            "input_hash": digest(
                {
                    "contract": CONTRACT,
                    "release": release.id,
                    "config": release.config_hash,
                    "code": release.code_hash,
                    "inputs": input_refs,
                }
            ),
            "config_hash": release.config_hash,
            "code_hash": release.code_hash,
            "contract_hash": CONTRACT_HASH,
            "generated_at": generated_at,
            "valid_until": valid_until,
        }
    )


CONTRACT_HASH = hashlib.sha256(Path(__file__).read_text(encoding="utf-8").encode()).hexdigest()
