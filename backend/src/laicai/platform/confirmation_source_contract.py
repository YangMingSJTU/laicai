"""Private confirmation SQL-row captures, never order/fill or cash assertions."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BeforeValidator, Field, model_validator

from laicai.execution import subjects
from laicai.platform.task_source_contract import (
    CaptureModel,
    Counter,
    Hash,
    InstrumentId,
    Positive,
    Reason,
    RunId,
)

CONTRACT = "platform-confirmation-source/v1"
ConfirmationReason = Literal[Reason, "OPEN_EVIDENCE_MISSING", "CORPORATE_EVIDENCE_WAIT"]
RunStatus = Literal[
    "waiting",
    "queued",
    "running",
    "retry_wait",
    "waiting_evidence",
    "succeeded",
    "failed",
    "unknown",
]
AttemptStatus = Literal[
    "queued",
    "running",
    "waiting_evidence",
    "succeeded",
    "failed",
    "expired",
    "unknown",
]


def _clock_input(value):
    if not isinstance(value, (str, datetime)):
        raise ValueError("Confirmation capture clocks need explicit timestamps")
    return value


Clock = Annotated[AwareDatetime, BeforeValidator(_clock_input)]


class ConfirmationContext(CaptureModel):
    account_id: RunId
    visible_account_id: RunId
    account_role: Literal["strategy", "benchmark"]
    binding_hash: Hash
    pair_id: Hash | None
    instrument_id: InstrumentId
    currency: Annotated[str, Field(strict=True, pattern=r"^[A-Z]{3,8}$")]
    data_mode: Literal["fixture", "real"]
    submit_fact_id: Hash
    order_id: Hash
    due_at: Clock

    @model_validator(mode="after")
    def isolated_identity(self):
        subjects.require_mode(self.instrument_id, self.data_mode)
        if (
            self.account_role == "strategy"
            and (self.visible_account_id != self.account_id or self.pair_id is not None)
        ) or (
            self.account_role == "benchmark"
            and (self.visible_account_id == self.account_id or self.pair_id is None)
        ):
            raise ValueError("Invalid captured confirmation ownership")
        return self


class ConfirmationRunState(CaptureModel):
    id: RunId
    status: RunStatus
    reason_code: ConfirmationReason | None
    attempt: Counter
    created_at: Clock
    updated_at: Clock
    next_attempt_at: Clock | None
    lease_until: Clock | None
    last_evidence_id: Hash | None

    @model_validator(mode="after")
    def run_clocks(self):
        if self.created_at > self.updated_at:
            raise ValueError("Invalid captured confirmation run clocks")
        return self


class ConfirmationAttemptState(CaptureModel):
    run_id: RunId
    number: Positive
    status: AttemptStatus
    reason_code: ConfirmationReason | None
    queued_at: Clock
    started_at: Clock | None
    finished_at: Clock | None
    evidence_id: Hash | None

    @model_validator(mode="after")
    def attempt_clocks(self):
        if (self.started_at is not None and self.started_at < self.queued_at) or (
            self.finished_at is not None and self.finished_at < (self.started_at or self.queued_at)
        ):
            raise ValueError("Invalid captured confirmation attempt clocks")
        return self


class ConfirmationSourceEvent(CaptureModel):
    id: Positive
    contract: Literal["platform-confirmation-source/v1"]
    source_relation: Literal["confirmation_runs", "confirmation_attempts"]
    run_id: RunId
    captured_at: Clock
    operation: Literal["insert", "update"]
    before: ConfirmationRunState | ConfirmationAttemptState | None
    after: ConfirmationRunState | ConfirmationAttemptState
    context: ConfirmationContext

    @model_validator(mode="after")
    def row_identity(self):
        expected = (
            ConfirmationRunState
            if self.source_relation == "confirmation_runs"
            else ConfirmationAttemptState
        )
        if (self.before is None) != (self.operation == "insert") or self.before == self.after:
            raise ValueError("Invalid captured confirmation edge")
        for row in (self.before, self.after):
            if row is None:
                continue
            if (
                not isinstance(row, expected)
                or (row.id if isinstance(row, ConfirmationRunState) else row.run_id) != self.run_id
            ):
                raise ValueError("Captured confirmation row belongs to another run")
            if isinstance(row, ConfirmationRunState) and row.created_at > self.context.due_at:
                raise ValueError("Captured confirmation predates its intent")
            if isinstance(row, ConfirmationAttemptState) and row.queued_at < self.context.due_at:
                raise ValueError("Captured attempt precedes its original close")
            occurred = (
                row.updated_at
                if isinstance(row, ConfirmationRunState)
                else row.finished_at or row.started_at or row.queued_at
            )
            if occurred > self.captured_at:
                raise ValueError("Confirmation capture cannot represent future processing")
        if self.before is not None and (
            isinstance(self.after, ConfirmationAttemptState)
            and (
                self.before.number != self.after.number
                or self.before.queued_at != self.after.queued_at
            )
            or isinstance(self.after, ConfirmationRunState)
            and self.before.created_at != self.after.created_at
        ):
            raise ValueError("Captured confirmation identity cannot change")
        return self


def validate_confirmation_source_event(value, *, capture_started_at=None):
    """Normalize only the detached database outer clock, preserving SQL payloads."""
    if type(value) is not dict:
        raise ValueError("Confirmation source object required")
    raw = dict(value)
    outer = raw.get("captured_at")
    if isinstance(outer, datetime) and outer.utcoffset() is not None:
        raw["captured_at"] = outer.astimezone(UTC)
    result = ConfirmationSourceEvent.model_validate(raw)
    if capture_started_at is not None and (
        not isinstance(capture_started_at, datetime)
        or capture_started_at.utcoffset() is None
        or result.captured_at < capture_started_at
    ):
        raise ValueError("Confirmation capture cannot precede its installation")
    return result


def source_fingerprint(source):
    if not isinstance(source, ConfirmationSourceEvent):
        raise ValueError("Confirmation source required")
    checked = ConfirmationSourceEvent.model_validate(source.model_dump(mode="python"))
    raw = json.dumps(
        checked.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
