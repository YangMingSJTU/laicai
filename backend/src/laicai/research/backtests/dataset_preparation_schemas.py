"""Closed summary-only preparation protocol; never accept execution input from HTTP."""

import re
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from laicai.research.backtests import baostock_review as review

Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
CONTEXT = re.compile(r"v1:([0-9a-f]{64}):(none|[0-9a-f]{64}):([1-9][0-9]{0,18})\Z")
LABEL = "沪深300ETF · 2026上半年 · 真实价格受限研究"
REASONS = frozenset(
    {
        "SEALED_INPUT_REQUIRED",
        "DATASET_INSTRUMENT_UNSUPPORTED",
        "FROZEN_STRATEGY_UNAVAILABLE",
        "DATASET_TIMING_MISMATCH",
        "DATASET_INTERVAL_MISMATCH",
        "IDENTITY_NOT_VERIFIED",
        "CALENDAR_NOT_APPROVED",
        "SEALED_INPUT_MISMATCH",
        "TRADING_DAY_GAP",
        "EXECUTION_DATA_NOT_APPROVED",
        "REVIEWED_SOURCE_MISMATCH",
    }
)
Reason = Literal[
    "SEALED_INPUT_REQUIRED",
    "DATASET_INSTRUMENT_UNSUPPORTED",
    "FROZEN_STRATEGY_UNAVAILABLE",
    "DATASET_TIMING_MISMATCH",
    "DATASET_INTERVAL_MISMATCH",
    "IDENTITY_NOT_VERIFIED",
    "CALENDAR_NOT_APPROVED",
    "SEALED_INPUT_MISMATCH",
    "TRADING_DAY_GAP",
    "EXECUTION_DATA_NOT_APPROVED",
    "REVIEWED_SOURCE_MISMATCH",
]


def uuid_string(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise ValueError("Canonical UUID required")
    return value


def context_string(value):
    match = CONTEXT.fullmatch(value) if type(value) is str else None
    if match is None or int(match[3]) > 2**63 - 1:
        raise ValueError("Canonical market context required")
    return value


def utc_clock(value):
    if type(value) is not str or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)", value
    ):
        raise ValueError("UTC timestamp required")
    result = datetime.fromisoformat(value)
    if result.utcoffset() != UTC.utcoffset(result):
        raise ValueError("UTC timestamp required")
    return result


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class DatasetRules(Closed):
    currency: Literal["CNY"]
    lot_size: str
    tick_size: str
    max_order_quantity: str
    buy_fee_rate: str
    sell_fee_rate: str
    minimum_fee: str
    buy_tax_rate: str
    sell_tax_rate: str
    slippage_bps: str
    money_quantum: str
    participation: str
    cash_buffer: str
    cutoff_minutes: StrictInt

    @model_validator(mode="after")
    def reviewed(self):
        if self.model_dump() != review.EVIDENCE["rules"]:
            raise ValueError("Original reviewed rules required")
        return self


class DatasetCoverage(Closed):
    complete: Literal[True]
    starts_at: str
    ends_at: str
    evidence_hash: Hash

    @field_validator("complete", mode="before")
    @classmethod
    def boolean_flag(cls, value):
        if type(value) is not bool:
            raise ValueError("Boolean required")
        return value

    @model_validator(mode="after")
    def reviewed(self):
        if (
            utc_clock(self.starts_at) != datetime(2026, 2, 1, 16, tzinfo=UTC)
            or utc_clock(self.ends_at) != datetime(2026, 6, 30, 16, tzinfo=UTC)
            or self.evidence_hash != review.EVIDENCE_HASH
        ):
            raise ValueError("Original reviewed coverage required")
        return self


class DatasetBasis(Closed):
    label: Literal[LABEL]
    price_basis: Literal["unadjusted"]
    bar_count: Annotated[StrictInt, Field(ge=1, le=5000)]
    captured_from: str
    captured_through: str
    unknown_publication_count: Annotated[StrictInt, Field(ge=1, le=5000)]
    source_refs: list[str]
    execution_model: Literal["daily_open_proxy"]

    @model_validator(mode="after")
    def reviewed(self):
        if (
            utc_clock(self.captured_from) > utc_clock(self.captured_through)
            or self.unknown_publication_count != self.bar_count
            or self.source_refs != review.EVIDENCE["public_refs"]
        ):
            raise ValueError("Original provenance summary required")
        return self


class DatasetTerms(Closed):
    label: Literal[LABEL]
    data_mode: Literal["real"]
    currency: Literal["CNY"]
    start_at: str
    end_at: str
    availability_policy: Literal["assume_after_close"]
    decision_delay_minutes: Literal[180]
    rules: DatasetRules
    corporate_action_coverage: DatasetCoverage
    derived_export_allowed: Literal[False]
    basis: DatasetBasis

    @field_validator("derived_export_allowed", mode="before")
    @classmethod
    def boolean_flag(cls, value):
        if type(value) is not bool:
            raise ValueError("Boolean required")
        return value

    @model_validator(mode="after")
    def interval(self):
        if utc_clock(self.start_at) != datetime(2026, 2, 2, 10, tzinfo=UTC) or utc_clock(
            self.end_at
        ) != datetime(2026, 6, 30, 10, tzinfo=UTC):
            raise ValueError("Original reviewed interval required")
        return self


class Candidate(DatasetTerms):
    snapshot_id: Hash
    warmup_start: Literal["2026-01-05"]


class PreparedDataset(DatasetTerms):
    id: Hash
    instrument_id: Literal["XSHG:510300"]
    created_at: str

    @field_validator("created_at")
    @classmethod
    def created_clock(cls, value):
        utc_clock(value)
        return value


class Preparation(Closed):
    contract: Literal["backtest-dataset-preparation/v1"]
    release_id: str
    instrument_id: str
    checked_at: str
    state: Literal["no_input", "blocked", "ready", "registered"]
    reason_code: Reason | None
    review_id: Literal["baostock-510300-retrospective-h1-2026/v1"]
    review_hash: Hash
    view_context_id: str | None
    dataset_id: Hash | None
    candidate: Candidate | None

    @field_validator("release_id")
    @classmethod
    def release_uuid(cls, value):
        return uuid_string(value)

    @model_validator(mode="after")
    def bindings(self):
        checked = utc_clock(self.checked_at)
        if self.review_hash != review.EVIDENCE_HASH:
            raise ValueError("Original review required")
        if self.view_context_id is not None:
            context_string(self.view_context_id)
        if self.state == "no_input":
            if self.reason_code != "SEALED_INPUT_REQUIRED" or any(
                value is not None
                for value in (self.view_context_id, self.dataset_id, self.candidate)
            ):
                raise ValueError("No-input state must contain no candidate")
        elif self.state in {"ready", "registered"}:
            if self.reason_code is not None or any(
                value is None for value in (self.view_context_id, self.dataset_id, self.candidate)
            ):
                raise ValueError("Admitted candidate required")
        elif self.reason_code is None:
            raise ValueError("Blocked reason required")
        if self.candidate is None:
            if self.dataset_id is not None:
                raise ValueError("Dataset ID requires a candidate")
        elif (
            self.instrument_id != "XSHG:510300"
            or self.view_context_id is None
            or self.dataset_id is None
            or self.view_context_id.split(":")[1] != self.candidate.snapshot_id
            or utc_clock(self.candidate.basis.captured_through) > checked
        ):
            raise ValueError("Candidate identity/receipt mismatch")
        return self


class ReviewedRegistration(Closed):
    release_id: str
    view_context_id: str
    review_hash: Hash
    expected_dataset_id: Hash

    @field_validator("release_id")
    @classmethod
    def release_uuid(cls, value):
        return uuid_string(value)

    @field_validator("view_context_id")
    @classmethod
    def original_context(cls, value):
        return context_string(value)


class Registration(Closed):
    contract: Literal["backtest-dataset-registration/v1"]
    release_id: str
    view_context_id: str
    dataset: PreparedDataset

    @field_validator("release_id")
    @classmethod
    def release_uuid(cls, value):
        return uuid_string(value)

    @model_validator(mode="after")
    def context(self):
        context_string(self.view_context_id)
        return self
