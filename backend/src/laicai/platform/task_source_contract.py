"""Closed SQL-row capture DTOs, not task outcomes or financial permissions.

These models read detached journal records. They never query mutable task rows,
invent an intermediate Python assignment, or convert capture time to commit time.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    field_validator,
    model_validator,
)

CONTRACT = "platform-task-source/v1"
MAX_SAFE = 9007199254740991
Counter = Annotated[StrictInt, Field(ge=0, le=MAX_SAFE)]
Positive = Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]
RunId = Annotated[
    str,
    Field(strict=True, pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"),
]
Hash = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
InstrumentId = Annotated[
    str, Field(strict=True, max_length=64, pattern=r"^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$")
]
Mode = Literal["real", "fixture", "unknown"]
ResearchKind = Literal["formal", "initialization", "backfill", "revision", "unknown"]
JobType = Literal["market_research", "registered_strategy_observation/v1"]
Status = Literal[
    "queued",
    "running",
    "retry_wait",
    "succeeded",
    "failed",
    "missed",
    "blocked",
    "cancelled",
    "expired",
    "unknown",
]
Reason = Literal[
    "WINDOW_EXPIRED",
    "ATTEMPTS_EXHAUSTED",
    "LEASE_EXPIRED",
    "SOURCE_TEMPORARILY_UNAVAILABLE",
    "SOURCE_NOT_VERIFIED",
    "INPUT_NOT_READY",
    "INVALID_FROZEN_INPUT",
    "RESEARCH_DISABLED",
    "INSTANCE_REVISION_CHANGED",
    "FROZEN_ENVIRONMENT_UNAVAILABLE",
    "COMPUTE_TIME_LIMIT",
    "PROCESSING_FAILED",
    "TASK_FAILURE_UNKNOWN",
    "INSUFFICIENT_SAMPLES",
    "OBSERVATION_ALREADY_EFFECTIVE",
    "USER_CANCELLED",
    "TASK_REASON_UNRECOGNIZED",
]


class CaptureModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    @field_validator("*", mode="after")
    @classmethod
    def utc_fields(cls, value):
        if isinstance(value, datetime) and value.utcoffset() != timedelta(0):
            raise ValueError("Source capture clocks must be UTC")
        return value


class TaskSourceCapture(CaptureModel):
    singleton: Literal[True]
    contract: Literal["platform-task-source/v1"]
    started_at: AwareDatetime

    @field_validator("singleton", mode="before")
    @classmethod
    def exact_singleton(cls, value):
        if value is not True:
            raise ValueError("Capture needs its exact installation marker")
        return value


class ResearchIdentity(CaptureModel):
    job_type: JobType
    instrument_id: InstrumentId
    data_mode: Mode
    kind: ResearchKind
    decision_date: date
    window_start: AwareDatetime
    window_end: AwareDatetime
    release_id: RunId | None
    instance_revision: Positive | None

    @model_validator(mode="after")
    def identity_shape(self):
        if self.window_start > self.window_end or (
            self.job_type == "market_research"
            and (self.release_id is not None or self.instance_revision is not None)
        ):
            raise ValueError("Invalid captured research identity")
        return self


class BacktestIdentity(CaptureModel):
    release_id: RunId
    dataset_id: Hash
    instrument_id: InstrumentId
    data_mode: Mode


class RunState(CaptureModel):
    id: RunId
    status: Status
    reason_code: Reason | None
    attempt: Counter
    created_at: AwareDatetime
    updated_at: AwareDatetime
    next_attempt_at: AwareDatetime | None
    lease_until: AwareDatetime | None

    @model_validator(mode="after")
    def run_clocks(self):
        if self.created_at > self.updated_at:
            raise ValueError("Invalid captured run clocks")
        return self


class ResearchRunState(RunState, ResearchIdentity):
    observation_id: Hash | None
    snapshot_id: Hash | None


class BacktestRunState(RunState, BacktestIdentity):
    report_id: Hash | None


class AttemptState(CaptureModel):
    run_id: RunId
    number: Positive
    status: Status
    reason_code: Reason | None
    queued_at: AwareDatetime
    started_at: AwareDatetime | None
    finished_at: AwareDatetime | None

    @model_validator(mode="after")
    def attempt_clocks(self):
        if (self.started_at is not None and self.started_at < self.queued_at) or (
            self.finished_at is not None and self.finished_at < (self.started_at or self.queued_at)
        ):
            raise ValueError("Invalid captured attempt clocks")
        return self


OwnRow = ResearchRunState | BacktestRunState | AttemptState


class TaskSourceEvent(CaptureModel):
    id: Positive
    contract: Literal["platform-task-source/v1"]
    source_relation: Literal[
        "research_runs", "research_attempts", "backtest_runs", "backtest_attempts"
    ]
    run_id: RunId
    captured_at: AwareDatetime
    operation: Literal["insert", "update"]
    before: OwnRow | None
    after: OwnRow
    context: ResearchIdentity | BacktestIdentity | None

    @model_validator(mode="after")
    def row_shape(self):
        row_type = {
            "research_runs": ResearchRunState,
            "backtest_runs": BacktestRunState,
            "research_attempts": AttemptState,
            "backtest_attempts": AttemptState,
        }[self.source_relation]
        if (self.before is None) != (self.operation == "insert") or any(
            row is not None and not isinstance(row, row_type) for row in (self.before, self.after)
        ):
            raise ValueError("Capture must contain the actual relation's own row shape")
        if self.before == self.after:
            raise ValueError("No-op projections are not source changes")
        expected_context = (
            ResearchIdentity if self.source_relation == "research_attempts" else BacktestIdentity
        )
        attempt = isinstance(self.after, AttemptState)
        if (attempt and not isinstance(self.context, expected_context)) or (
            not attempt and self.context is not None
        ):
            raise ValueError("Attempt parent identity is a separate capture-time context")
        for row in (self.before, self.after):
            if row is not None:
                identifier = row.run_id if isinstance(row, AttemptState) else row.id
                if identifier != self.run_id:
                    raise ValueError("Captured row must belong to its exact run")
        if attempt and self.before is not None and self.before.number != self.after.number:
            raise ValueError("An update cannot move the attempt to another identity")
        return self


def validate_source_event(value, *, capture_started_at=None):
    """Normalize a detached PostgreSQL outer clock, never mutate stored payloads."""
    raw = dict(value)
    clock = raw.get("captured_at")
    if isinstance(clock, datetime) and clock.utcoffset() is not None:
        raw["captured_at"] = clock.astimezone(UTC)
    event = TaskSourceEvent.model_validate(raw)
    if capture_started_at is not None and (
        not isinstance(capture_started_at, datetime)
        or capture_started_at.utcoffset() is None
        or event.captured_at < capture_started_at
    ):
        raise ValueError("Capture cannot precede its installation")
    return event
