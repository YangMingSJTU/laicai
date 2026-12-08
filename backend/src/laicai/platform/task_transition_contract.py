"""Delivered row transitions, not a claim about the latest mutable task state."""

import hashlib
import json
from typing import Literal

from pydantic import AwareDatetime, StrictBool, model_validator

from laicai.platform.task_source_contract import (
    AttemptState,
    BacktestIdentity,
    CaptureModel,
    Counter,
    Hash,
    Positive,
    Reason,
    ResearchIdentity,
    TaskSourceEvent,
)

TASK_SOURCE_KINDS = frozenset(
    {
        "market_research",
        "registered_observation",
        "backtest",
        "order_confirmation",
    }
)
Assessment = Literal[
    "fault",
    "continuing",
    "cancelled",
    "success_verified",
    "success_unverified",
    "source_unverified",
]
FAULT_STATUSES = frozenset({"failed", "missed", "blocked", "expired", "retry_wait"})


def source_fingerprint(source: TaskSourceEvent) -> str:
    raw = json.dumps(
        source.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def task_identity(source: TaskSourceEvent):
    identity = source.context if isinstance(source.after, AttemptState) else source.after
    if identity.data_mode not in {"real", "fixture"}:
        raise ValueError("Captured task scope is not verified")
    if isinstance(identity, ResearchIdentity):
        if identity.kind == "unknown":
            raise ValueError("Captured research kind is not verified")
        kind = (
            "registered_observation"
            if identity.job_type == "registered_strategy_observation/v1"
            else "market_research"
        )
    else:
        kind = "backtest"
    if (identity.data_mode == "fixture") != identity.instrument_id.startswith("TEST:"):
        raise ValueError("Captured instrument does not match its isolated scope")
    return kind, identity.data_mode, identity.instrument_id


def captured_identity(source: TaskSourceEvent):
    row = source.context if isinstance(source.after, AttemptState) else source.after
    model = ResearchIdentity if isinstance(row, ResearchIdentity) else BacktestIdentity
    return {field: getattr(row, field) for field in model.model_fields}


def source_occurred_at(source: TaskSourceEvent):
    row = source.after
    return (
        row.finished_at or row.started_at or row.queued_at
        if isinstance(row, AttemptState)
        else row.updated_at
    )


def assessment_state(assessment: Assessment):
    return {
        "fault": "open",
        "continuing": "waiting",
        "cancelled": "closed",
        "success_verified": "recovered",
        "success_unverified": "unverified",
        "source_unverified": "unverified",
    }[assessment]


class TaskFaultReference(CaptureModel):
    origin: Literal["source", "sample"]
    source_event_id: Positive | None
    platform_event_id: Hash | None
    status: Literal["failed", "missed", "blocked", "expired", "retry_wait"]
    reason_code: Reason | None
    attempt: Counter
    occurred_at: AwareDatetime

    @model_validator(mode="after")
    def exact_origin(self):
        if (self.origin == "source") != (self.source_event_id is not None) or (
            self.origin == "sample"
        ) != (self.platform_event_id is not None):
            raise ValueError("Fault evidence needs exactly its original reference")
        return self


class TaskResultProof(CaptureModel):
    status: Literal["verified", "unverified"]
    reason: Literal[
        "VERIFIED",
        "MISSING_REFERENCE",
        "IDENTITY_MISMATCH",
        "HASH_MISMATCH",
        "INCOMPLETE_RESULT",
        "REUSED_RESULT",
        "ATTEMPT_UNCONFIRMED",
        "SOURCE_UNRECOGNIZED",
    ]
    artifact_kind: Literal["observation", "strategy_observation", "backtest_report"]
    artifact_id: Hash | None
    run_source_event_id: Positive | None
    attempt_source_event_id: Positive | None
    verification: Literal["hash_and_captured_identity"]

    @model_validator(mode="after")
    def exact_proof(self):
        if (self.status == "verified") != (self.reason == "VERIFIED") or (
            self.status == "verified"
            and any(
                value is None
                for value in (
                    self.artifact_id,
                    self.run_source_event_id,
                    self.attempt_source_event_id,
                )
            )
        ):
            raise ValueError("Recovery needs an exact artifact and delivered run/attempt pair")
        return self


class TaskTransitionEvidence(CaptureModel):
    source: TaskSourceEvent
    capture_started_at: AwareDatetime
    source_fingerprint: Hash
    basis_event_id: Hash | None
    assessment: Assessment
    fault: TaskFaultReference
    historical: StrictBool
    result: TaskResultProof | None

    @model_validator(mode="after")
    def controlled_transition(self):
        task_identity(self.source)
        row = self.source.after
        success = self.assessment in {"success_verified", "success_unverified"}
        if self.source.before is not None and not isinstance(row, AttemptState):
            if any(
                getattr(self.source.before, field) != value
                for field, value in captured_identity(self.source).items()
            ):
                raise ValueError("A task transition cannot move its captured identity")
        if (
            self.source.captured_at < self.capture_started_at
            or self.source_fingerprint != source_fingerprint(self.source)
            or (self.fault.status == "missed" and not self.historical)
            or (
                self.fault.source_event_id is not None
                and self.fault.source_event_id > self.source.id
            )
            or (self.result is not None) != success
            or (self.assessment == "fault" and row.status not in FAULT_STATUSES)
            or (
                self.assessment == "fault"
                and (
                    row.reason_code == "TASK_REASON_UNRECOGNIZED"
                    or (row.status == "retry_wait" and row.reason_code is None)
                )
            )
            or (
                self.assessment == "continuing"
                and row.status not in {"queued", "running", "retry_wait"}
            )
            or (self.assessment == "cancelled" and row.status != "cancelled")
            or (success and row.status != "succeeded")
        ):
            raise ValueError("Invalid delivered task assessment")
        if self.result is not None and (
            (self.result.status == "verified") != (self.assessment == "success_verified")
            or any(
                value is not None and value > self.source.id
                for value in (self.result.run_source_event_id, self.result.attempt_source_event_id)
            )
        ):
            raise ValueError("Result proof cannot use an undelivered future source")
        if self.fault.source_event_id == self.source.id and (
            self.fault.status != row.status
            or self.fault.reason_code != row.reason_code
            or self.fault.occurred_at != source_occurred_at(self.source)
            or self.fault.attempt != (row.number if isinstance(row, AttemptState) else row.attempt)
        ):
            raise ValueError("A source fault preserves its own exact captured fields")
        if self.assessment == "success_verified" and row.reason_code in {
            "INSUFFICIENT_SAMPLES",
            "OBSERVATION_ALREADY_EFFECTIVE",
            "TASK_REASON_UNRECOGNIZED",
        }:
            raise ValueError("Insufficient or reused output does not prove this task recovered")
        return self


class TaskTransitionSnapshot(CaptureModel):
    contract: Literal["platform-task-transition/v1"]
    task_transition: TaskTransitionEvidence

    @property
    def task(self):
        return None

    @property
    def scan(self):
        return None

    @property
    def monitor(self):
        return None
