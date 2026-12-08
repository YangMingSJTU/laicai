"""Closed normal simulation-creation input and server-owned preview contract."""

import re
from decimal import Decimal
from typing import Annotated, Literal, TypedDict
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from laicai.research.strategies.schemas import CommandKey

PROFILE_ID = "daily-next-open-eod/v1"
LIMITATIONS = (
    "模拟使用下一合法时段开盘价格假设，日线实际可得后才确认，不是实盘成交。",
    "历史成交量只作提交前的保守数量上限，不证明开盘排队或流动性。",
    "创建不启用、不提交订单；来源或交易规则不完整时继续阻断。",
)


class ReleaseReference(TypedDict):
    id: str
    version: int
    algorithm_id: str
    published_at: str
    config_hash: str
    code_hash: str


class InstrumentReference(TypedDict):
    id: str
    venue: str
    currency: str
    timezone: str
    data_mode: str


class FirstDecision(TypedDict):
    closes_at: str
    window_start: str
    window_end: str
    opens_at: str
    execution_closes_at: str


class ExecutionPreview(TypedDict):
    id: str
    matching: Literal["next_open_eod"]
    rules: dict
    benchmark: Literal["independent_buy_and_hold"]
    first_decision: FirstDecision


class CreationPreview(TypedDict):
    contract: Literal["simulation-creation-check/v1"]
    request: dict
    release: ReleaseReference
    instrument: InstrumentReference
    checked_at: str
    status: Literal["ready", "blocked"]
    creation_allowed: bool
    check_id: str | None
    valid_until: str | None
    execution: ExecutionPreview | None
    reasons: list[dict[str, str]]  # Each reason has exactly category and code.
    limitations: list[str]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class CreationInput(Closed):
    scope: Literal["real", "fixture"]
    release_id: str
    name: Annotated[str, Field(min_length=1, max_length=80)]
    initial_cash: str
    execution_profile_id: Literal["daily-next-open-eod/v1"]

    @field_validator("release_id")
    @classmethod
    def canonical_uuid(cls, value):
        if str(UUID(value)) != value:
            raise ValueError("A canonical release UUID is required")
        return value

    @field_validator("name")
    @classmethod
    def visible_name(cls, value):
        if value != value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("Use a visible name without surrounding whitespace")
        return value

    @field_validator("initial_cash")
    @classmethod
    def exact_cash(cls, value):
        if re.fullmatch(r"(?:0|[1-9][0-9]{0,18})(?:\.[0-9]{1,12})?", value) is None:
            raise ValueError("Use a positive plain decimal string")
        if not Decimal(0) < Decimal(value) <= Decimal("1e18"):
            raise ValueError("Capital exceeds the execution kernel boundary")
        return value


class CreationCommand(CreationInput):
    check_id: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    idempotency_key: CommandKey
    confirmed: StrictBool

    @field_validator("confirmed")
    @classmethod
    def explicit_confirmation(cls, value):
        if value is not True:
            raise ValueError("Explicit confirmation is required")
        return value

    def inputs(self) -> CreationInput:
        return CreationInput.model_validate(
            {name: getattr(self, name) for name in CreationInput.model_fields}
        )


def admit_input(value) -> CreationInput:
    """Revalidate copied Pydantic objects without serializing unknown fields away."""
    if isinstance(value, BaseModel):
        value = {**value.__dict__, **(value.__pydantic_extra__ or {})}
    return CreationInput.model_validate(value)


def admit_command(value) -> CreationCommand:
    if isinstance(value, BaseModel):
        value = {**value.__dict__, **(value.__pydantic_extra__ or {})}
    return CreationCommand.model_validate(value)
