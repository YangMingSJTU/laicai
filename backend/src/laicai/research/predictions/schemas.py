"""Immutable prediction contracts; directions and weights are not probabilities."""

from datetime import date
from decimal import Context, Decimal, localcontext
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    field_serializer,
    field_validator,
    model_validator,
)

from laicai.research.predictions.use_review import (
    PredictionUseReview,
    validate_prediction_review,
    validate_review_instances,
)

Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[str, Field(min_length=1, max_length=128)]
Direction = Literal["bullish", "bearish", "neutral"]


def reject_float(value):
    if isinstance(value, (float, bool)):
        raise ValueError("Use decimal strings or Decimal, never floats or booleans")
    return value


def exact_decimal(value: Decimal) -> Decimal:
    if not value.is_finite() or value.copy_abs() >= Decimal("1e18"):
        raise ValueError("A finite Decimal below 10^18 is required")
    if value.as_tuple().exponent < -10:
        raise ValueError("At most ten decimal places are supported")
    return value


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PredictionTarget(FrozenModel):
    kind: Literal["direction"] = "direction"
    return_basis: Literal["close_to_close_price"] = "close_to_close_price"
    price_basis: Literal["unadjusted"] = "unadjusted"
    horizon_sessions: Annotated[StrictInt, Field(ge=1, le=60)]
    up_threshold: Decimal
    down_threshold: Decimal

    @field_serializer("up_threshold", "down_threshold", when_used="json")
    def decimal_strings(self, value: Decimal) -> str:
        return format(value, "f")

    @field_validator("up_threshold", "down_threshold", mode="before")
    @classmethod
    def strict_decimal(cls, value):
        return reject_float(value)

    @field_validator("up_threshold", "down_threshold")
    @classmethod
    def precision(cls, value):
        return exact_decimal(value)

    @model_validator(mode="after")
    def ordered_thresholds(self):
        if not Decimal(0) < self.up_threshold <= 1 or not -1 <= self.down_threshold < 0:
            raise ValueError("Up must be in (0,1]; down must be in [-1,0)")
        return self


class ResolvedTarget(FrozenModel):
    calendar_id: Identifier
    calendar_evidence_hash: Hash
    calendar_hash: Hash
    venue: Annotated[str, Field(min_length=1, max_length=16)]
    timezone: Annotated[str, Field(min_length=1, max_length=64)]
    calendar_as_of: AwareDatetime
    cutoff: AwareDatetime
    horizon_sessions: Annotated[StrictInt, Field(ge=1, le=60)]
    start_date: date
    end_date: date
    start_close_at: AwareDatetime
    end_close_at: AwareDatetime

    @model_validator(mode="after")
    def coherent_interval(self):
        if not self.start_date < self.end_date or not self.start_close_at < self.end_close_at:
            raise ValueError("The maturity session must follow the starting session")
        if self.calendar_as_of > self.cutoff or self.start_close_at > self.cutoff:
            raise ValueError("The starting close and calendar must be known at cutoff")
        try:
            zone = ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("A known market timezone is required") from None
        if (
            self.start_close_at.astimezone(zone).date() != self.start_date
            or self.end_close_at.astimezone(zone).date() != self.end_date
        ):
            raise ValueError("Closing timestamps must belong to their local trading dates")
        return self


class FrozenPrediction(FrozenModel):
    prediction_id: Identifier
    release_id: Identifier
    config_hash: Hash
    strategy_code_hash: Hash
    evaluation_code_hash: Hash
    schema_code_hash: Hash
    instrument_id: Annotated[str, Field(min_length=1, max_length=64)]
    data_mode: Literal["real", "fixture"]
    kind: Literal["formal", "backfill"]
    use_review: PredictionUseReview | None
    snapshot_id: Identifier
    calendar_id: Identifier
    data_as_of: AwareDatetime
    info_available_at: AwareDatetime
    generated_at: AwareDatetime
    recorded_at: AwareDatetime
    target: PredictionTarget
    resolved_target: ResolvedTarget
    start_close: Decimal
    valid_until: AwareDatetime
    action_not_before: AwareDatetime
    action_condition: Literal["next_legal_open_after_generation"] = (
        "next_legal_open_after_generation"
    )
    direction: Direction
    target_weight: Decimal
    cash_weight: Decimal
    input_hash: Hash
    explanation: Annotated[str, Field(min_length=1, max_length=2000)]
    limitations: tuple[str, ...] = Field(default=(), max_length=30)

    @model_validator(mode="before")
    @classmethod
    def closed_review_instances(cls, value):
        if isinstance(value, cls):
            validate_review_instances(value.use_review)
        elif isinstance(value, dict):
            validate_review_instances(value.get("use_review"))
        return value

    @field_serializer("start_close", "target_weight", "cash_weight", when_used="json")
    def decimal_strings(self, value: Decimal) -> str:
        return format(value, "f")

    @field_validator("start_close", "target_weight", "cash_weight", mode="before")
    @classmethod
    def strict_decimal(cls, value):
        return reject_float(value)

    @field_validator("start_close", "target_weight", "cash_weight")
    @classmethod
    def precision(cls, value):
        return exact_decimal(value)

    @model_validator(mode="after")
    def coherent_prediction(self):
        resolved = self.resolved_target
        if (self.data_mode == "fixture") != self.instrument_id.startswith("TEST:"):
            raise ValueError("Fixture and real instrument identities cannot be mixed")
        if self.data_mode == "fixture":
            if self.use_review is not None:
                raise ValueError("Synthetic predictions cannot claim a real use review")
        else:
            validate_prediction_review(
                self.use_review,
                instrument_id=self.instrument_id,
                generated_at=self.generated_at,
                resolved_target=resolved,
            )
        if self.instrument_id.partition(":")[0] != resolved.venue:
            raise ValueError("The instrument and calendar must belong to the same venue")
        if (
            self.calendar_id != resolved.calendar_id
            or self.target.horizon_sessions != resolved.horizon_sessions
        ):
            raise ValueError("The frozen target and calendar context must match")
        if self.data_as_of != resolved.start_close_at or self.valid_until != resolved.end_close_at:
            raise ValueError("The target's price times and validity must match the frozen interval")
        if not self.data_as_of <= self.info_available_at <= self.generated_at <= self.recorded_at:
            raise ValueError("Prediction inputs, generation and recording must be time ordered")
        if self.info_available_at > resolved.cutoff:
            raise ValueError("Inputs cannot become available after the frozen information cutoff")
        if self.generated_at < resolved.cutoff or self.action_not_before < self.generated_at:
            raise ValueError("Generation cannot precede cutoff or authorize retroactive action")
        if self.kind == "formal" and self.generated_at >= resolved.end_close_at:
            raise ValueError("A formal prediction must be generated before maturity")
        if (
            self.start_close <= 0
            or not 0 <= self.target_weight <= 1
            or not 0 <= self.cash_weight <= 1
        ):
            raise ValueError("A positive start price and unit-interval weights are required")
        with localcontext(Context(prec=40)):
            if self.target_weight + self.cash_weight != 1:
                raise ValueError("Long-only target and cash weights must sum to one")
        if self.direction != "bullish" and self.target_weight != 0:
            raise ValueError("Neutral and bearish long-only outputs hold cash")
        return self


class PriceEvidence(FrozenModel):
    """Source claims may be internally inconsistent; the evaluator marks those anomalous."""

    evidence_id: Identifier
    instrument_id: Annotated[str, Field(min_length=1, max_length=64)]
    trading_date: date
    close_at: AwareDatetime
    completed_at: AwareDatetime
    available_at: AwareDatetime
    recorded_at: AwareDatetime
    close: Decimal | None
    price_basis: Literal["unadjusted", "adjusted", "unknown"] = "unadjusted"
    status: Literal["valid", "missing", "anomalous"] = "valid"
    source_hash: Hash

    @field_validator("close", mode="before")
    @classmethod
    def strict_decimal(cls, value):
        return reject_float(value)

    @field_validator("close")
    @classmethod
    def precision(cls, value):
        return exact_decimal(value) if value is not None else None


class PredictionEvaluation(FrozenModel):
    evaluation_id: Identifier
    prediction_id: Identifier
    prediction_hash: Hash
    evaluation_code_hash: Hash
    schema_code_hash: Hash
    evaluated_at: AwareDatetime
    status: Literal["pending", "evaluated", "missing", "anomalous"]
    reason_code: str | None
    predicted_direction: Direction
    actual_direction: Direction | None
    start_close: Decimal
    end_close: Decimal | None
    price_return: Decimal | None
    matched: bool | None
    end_price_evidence_id: Identifier | None
    end_price_evidence_hash: Hash | None
    replaces_evaluation_id: Identifier | None = None
    revision_reason: Annotated[str | None, Field(max_length=1000)] = None
    report_hash: Hash

    @field_serializer("start_close", "end_close", "price_return", when_used="json")
    def decimal_strings(self, value: Decimal | None) -> str | None:
        return format(value, "f") if value is not None else None
