from decimal import Decimal
from typing import Annotated

from pydantic import Field, field_validator

from laicai.research.strategies.schemas import CommandKey, InputModel


class CreateBacktest(InputModel):
    release_id: Annotated[str, Field(min_length=1, max_length=64)]
    dataset_id: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    initial_cash: Decimal = Decimal("100000")
    idempotency_key: CommandKey
    replaces_report_id: Annotated[str | None, Field(pattern=r"^[0-9a-f]{64}$")] = None
    revision_reason: str | None = Field(default=None, max_length=1000)

    @field_validator("initial_cash", mode="before")
    @classmethod
    def require_decimal(cls, value):
        if isinstance(value, (bool, float)):
            raise ValueError("Use a decimal string")
        return value

    @field_validator("initial_cash")
    @classmethod
    def valid_cash(cls, value: Decimal) -> Decimal:
        if not value.is_finite() or not 0 < value <= Decimal("1000000000000"):
            raise ValueError("Initial cash must be positive and bounded")
        if value.as_tuple().exponent < -2:
            raise ValueError("Use at most two decimal places")
        return value
