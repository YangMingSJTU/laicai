"""Public lifecycle contract; decimal values use strings in all JSON responses."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_serializer, field_validator

from laicai.research.predictions.schemas import PredictionTarget


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RiskLimits(InputModel):
    max_position_weight: Decimal = Decimal("0.9")
    min_cash_weight: Decimal = Decimal("0.1")

    @field_serializer("max_position_weight", "min_cash_weight", when_used="json")
    def decimal_json(self, value: Decimal) -> str:
        return format(value, "f")

    @field_validator("max_position_weight", "min_cash_weight", mode="before")
    @classmethod
    def require_decimal(cls, value):
        if isinstance(value, (float, bool)):
            raise ValueError("Use decimal strings, not binary floating point")
        return value

    @field_validator("max_position_weight", "min_cash_weight")
    @classmethod
    def finite_unit_ratio(cls, value: Decimal) -> Decimal:
        if not value.is_finite() or not Decimal(0) <= value <= Decimal(1):
            raise ValueError("A finite ratio between zero and one is required")
        if value.as_tuple().exponent < -10:
            raise ValueError("At most ten decimal places are supported")
        return value


class TimingRules(InputModel):
    frequency: Literal["1d"] = "1d"
    data_source_type: Literal["completed_daily_bars"] = "completed_daily_bars"
    required_fields: tuple[Literal["close"], ...] = ("close",)
    calendar_rule: Literal["instrument_verified_calendar"] = "instrument_verified_calendar"
    trigger: Literal["after_session_close"] = "after_session_close"
    completed_data_required: Literal[True] = True
    delay_minutes: Annotated[StrictInt, Field(ge=30, le=180)] = 30
    deadline_minutes: Annotated[StrictInt, Field(ge=60, le=360)] = 360
    max_data_delay_sessions: Annotated[StrictInt, Field(ge=0, le=5)] = 0


class StrategyConfig(InputModel):
    name: str = Field(min_length=1, max_length=80)
    hypothesis: str = Field(min_length=1, max_length=2000)
    algorithm_id: Literal["dual-ma", "price-momentum"]
    instrument_ids: tuple[str, ...] = Field(min_length=1, max_length=1)
    parameters: dict[str, StrictInt | str]
    minimum_history: Annotated[StrictInt, Field(ge=2, le=5000)]
    timing: TimingRules = Field(default_factory=TimingRules)
    risk: RiskLimits = Field(default_factory=RiskLimits)
    output_type: Literal["direction_and_target_weight"] = "direction_and_target_weight"
    trade_mapping: Literal["bullish_long_otherwise_cash_next_open"] = (
        "bullish_long_otherwise_cash_next_open"
    )
    note: str = Field(default="", max_length=2000)
    prediction_target: PredictionTarget | None = None

    @field_validator("name", "hypothesis")
    @classmethod
    def nonblank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Text must not be blank")
        return value


CommandKey = Annotated[str, Field(min_length=8, max_length=128, pattern=r"^[a-zA-Z0-9_.:-]+$")]


class CreateDraft(InputModel):
    config: StrategyConfig
    idempotency_key: CommandKey


class UpdateDraft(CreateDraft):
    expected_revision: Annotated[StrictInt, Field(ge=1)]


class RevisionCommand(InputModel):
    expected_revision: Annotated[StrictInt, Field(ge=1)]
    idempotency_key: CommandKey


class CopyRelease(InputModel):
    idempotency_key: CommandKey
    name: str | None = Field(default=None, min_length=1, max_length=80)


class InstanceCommand(RevisionCommand):
    desired_state: Literal["disabled", "running", "paused", "stopped"]


class VisibilityCommand(RevisionCommand):
    archived: bool
