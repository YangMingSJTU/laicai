"""Write-time public projections of private confirmation journal evidence.

The private source fingerprint is an opaque server reference, not a hash a
browser can reconstruct from this projection. No hidden account or submit ID
is copied to an incident event, including its OLD/NEW details and ACK snapshot.
"""

import hashlib
import json
from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from laicai.execution import subjects
from laicai.platform.confirmation_source_contract import Clock, ConfirmationReason
from laicai.platform.task_source_contract import (
    CaptureModel,
    Counter,
    Hash,
    InstrumentId,
    Positive,
    RunId,
)

CONTRACT = "platform-confirmation-transition/v1"
PROJECTION_CONTRACT = "platform-confirmation-projection/v1"
Assessment = Literal[
    "waiting",
    "fault",
    "continuing",
    "success_verified",
    "success_unverified",
    "source_unverified",
]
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
FAULT_STATUSES = frozenset({"failed", "expired", "retry_wait"})


def _digest(value):
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


class ConfirmationPublicIdentity(CaptureModel):
    account_id: RunId  # Always the visible strategy owner, never the hidden benchmark.
    account_role: Literal["strategy", "benchmark"]
    instrument_id: InstrumentId
    data_mode: Literal["fixture", "real"]
    currency: Annotated[str, Field(strict=True, pattern=r"^[A-Z]{3,8}$")]
    order_id: Hash
    due_at: Clock
    binding_fingerprint: Hash

    @model_validator(mode="after")
    def isolated_identity(self):
        subjects.require_mode(self.instrument_id, self.data_mode)
        return self


class ConfirmationPublicRun(CaptureModel):
    id: RunId
    status: RunStatus
    reason_code: ConfirmationReason | None
    attempt: Counter
    created_at: Clock
    updated_at: Clock
    next_attempt_at: Clock | None
    lease_until: Clock | None

    @model_validator(mode="after")
    def chronology(self):
        if self.created_at > self.updated_at:
            raise ValueError("Invalid confirmation run chronology")
        return self


class ConfirmationPublicAttempt(CaptureModel):
    run_id: RunId
    number: Positive
    status: AttemptStatus
    reason_code: ConfirmationReason | None
    queued_at: Clock
    started_at: Clock | None
    finished_at: Clock | None

    @model_validator(mode="after")
    def chronology(self):
        if (self.started_at is not None and self.started_at < self.queued_at) or (
            self.finished_at is not None and self.finished_at < (self.started_at or self.queued_at)
        ):
            raise ValueError("Invalid confirmation attempt chronology")
        return self


PublicRow = ConfirmationPublicRun | ConfirmationPublicAttempt


class ConfirmationSourceProjection(CaptureModel):
    contract: Literal["platform-confirmation-projection/v1"]
    id: Positive
    source_relation: Literal["confirmation_runs", "confirmation_attempts"]
    run_id: RunId
    captured_at: Clock
    operation: Literal["insert", "update"]
    identity: ConfirmationPublicIdentity
    before: PublicRow | None
    after: PublicRow

    @model_validator(mode="after")
    def exact_projection(self):
        expected = (
            ConfirmationPublicRun
            if self.source_relation == "confirmation_runs"
            else ConfirmationPublicAttempt
        )
        if (self.operation == "insert") != (self.before is None):
            raise ValueError("Projection edge needs its original OLD/NEW shape")
        for row in (self.before, self.after):
            if row is None:
                continue
            if not isinstance(row, expected):
                raise ValueError("Projection relation and row do not match")
            identity = row.id if isinstance(row, ConfirmationPublicRun) else row.run_id
            if identity != self.run_id:
                raise ValueError("Projection cannot move to another run")
            if isinstance(row, ConfirmationPublicRun):
                if row.created_at > self.identity.due_at:
                    raise ValueError("Run must precede its original execution close")
            elif row.queued_at < self.identity.due_at:
                raise ValueError("Attempt cannot run before the original execution close")
        if isinstance(self.after, ConfirmationPublicAttempt) and self.before is not None:
            if self.before.number != self.after.number:
                raise ValueError("Projection cannot move to another attempt")
        if projection_occurred_at(self) > self.captured_at:
            raise ValueError("Capture time is not a substitute for a future occurrence")
        return self


def projection_occurred_at(source):
    row = source.after
    return (
        row.finished_at or row.started_at or row.queued_at
        if isinstance(row, ConfirmationPublicAttempt)
        else row.updated_at
    )


def project_source(source):
    """Project once before append; never rewrite a previously hashed event."""
    context = source.context
    identity = ConfirmationPublicIdentity(
        account_id=context.visible_account_id,
        account_role=context.account_role,
        instrument_id=context.instrument_id,
        data_mode=context.data_mode,
        currency=context.currency,
        order_id=context.order_id,
        due_at=context.due_at,
        binding_fingerprint=_digest(
            {
                "contract": "confirmation-public-binding/v1",
                "private_identity": context.model_dump(mode="json"),
            }
        ),
    )
    model = (
        ConfirmationPublicRun
        if source.source_relation == "confirmation_runs"
        else ConfirmationPublicAttempt
    )

    def row(value):
        return (
            None
            if value is None
            else model.model_validate({key: getattr(value, key) for key in model.model_fields})
        )

    return ConfirmationSourceProjection(
        contract=PROJECTION_CONTRACT,
        id=source.id,
        source_relation=source.source_relation,
        run_id=source.run_id,
        captured_at=source.captured_at,
        operation=source.operation,
        identity=identity,
        before=row(source.before),
        after=row(source.after),
    )


class ConfirmationFaultReference(CaptureModel):
    origin: Literal["source", "sample"]
    source_event_id: Positive | None
    platform_event_id: Hash | None
    status: Literal["failed", "expired", "retry_wait", "sampled_notice"]
    reason_code: ConfirmationReason | None
    attempt: Counter | None
    occurred_at: Clock

    @model_validator(mode="after")
    def exact_origin(self):
        if (
            (self.origin == "source") != (self.source_event_id is not None)
            or (self.origin == "sample") != (self.platform_event_id is not None)
            or ((self.origin == "sample") != (self.status == "sampled_notice"))
            or (self.origin == "source" and self.attempt is None)
        ):
            raise ValueError("Confirmation fault needs its exact captured or sampled reference")
        return self


class ConfirmationResultProof(CaptureModel):
    status: Literal["verified", "unverified"]
    reason: Literal[
        "VERIFIED",
        "MISSING_REFERENCE",
        "IDENTITY_MISMATCH",
        "HASH_MISMATCH",
        "INCOMPLETE_RESULT",
        "ATTEMPT_UNCONFIRMED",
        "SOURCE_UNRECOGNIZED",
        "PREFIX_UNAVAILABLE",
    ]
    outcome: Literal["new_confirmation", "existing_terminal"] | None
    run_source_event_id: Positive | None
    attempt_source_event_id: Positive | None
    command_key: (
        Annotated[
            str,
            Field(
                strict=True,
                max_length=128,
                pattern=r"^confirm:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:[1-9][0-9]{0,15}$",
            ),
        ]
        | None
    )
    response_revision: Counter | None
    response_state_hash: Hash | None
    prefix_fingerprint: Hash | None
    confirmation_reference: Hash | None
    verification: Literal["immutable_command_and_replayed_prefix"]

    @model_validator(mode="after")
    def exact_result(self):
        anchors = (
            self.outcome,
            self.command_key,
            self.response_revision,
            self.response_state_hash,
            self.prefix_fingerprint,
        )
        if (self.status == "verified") != (self.reason == "VERIFIED"):
            raise ValueError("Confirmation result reason and verification do not match")
        if self.status == "verified":
            if any(
                value is None
                for value in (
                    *anchors,
                    self.run_source_event_id,
                    self.attempt_source_event_id,
                )
            ) or (self.outcome == "new_confirmation") != (self.confirmation_reference is not None):
                raise ValueError("Verified result needs exact immutable anchors and outcome")
        elif any(value is not None for value in (*anchors, self.confirmation_reference)):
            raise ValueError("An unverified result cannot publish trusted financial anchors")
        return self


class ConfirmationTransitionEvidence(CaptureModel):
    source_projection: ConfirmationSourceProjection
    capture_started_at: Clock
    source_fingerprint: Hash
    basis_event_id: Hash | None
    assessment: Assessment
    fault: ConfirmationFaultReference | None
    historical: StrictBool
    result: ConfirmationResultProof | None

    @model_validator(mode="after")
    def controlled_transition(self):
        source, fault, result = self.source_projection, self.fault, self.result
        row = source.after
        success = self.assessment in {"success_verified", "success_unverified"}
        if source.captured_at < self.capture_started_at or (result is not None) != success:
            raise ValueError("Confirmation transition must preserve its capture boundary")
        if (
            fault is not None
            and fault.source_event_id is not None
            and fault.source_event_id > source.id
        ):
            raise ValueError("A fault cannot use an undelivered future source")
        if self.assessment == "fault" and (
            fault is None
            or row.status not in FAULT_STATUSES
            or row.reason_code == "TASK_REASON_UNRECOGNIZED"
            or (row.status == "retry_wait" and row.reason_code is None)
        ):
            raise ValueError("Normal waits cannot become confirmation failures")
        if self.assessment in {"waiting", "continuing"} and (
            row.status not in {"waiting", "queued", "running", "waiting_evidence", "retry_wait"}
            or (self.assessment == "waiting") != (fault is None)
        ):
            raise ValueError("Waiting must preserve whether an actual prior fault exists")
        if success and (
            row.status != "succeeded"
            or ((result.status == "verified") != (self.assessment == "success_verified"))
            or (result.status == "verified" and row.reason_code is not None)
        ):
            raise ValueError("Task completion needs its own exact immutable proof")
        if result is not None:
            attempt = row.number if isinstance(row, ConfirmationPublicAttempt) else row.attempt
            if (
                any(
                    value is not None and value > source.id
                    for value in (
                        result.run_source_event_id,
                        result.attempt_source_event_id,
                    )
                )
                or (
                    result.command_key is not None
                    and result.command_key != f"confirm:{source.run_id}:{attempt}"
                )
                or (
                    result.status == "verified"
                    and source.id
                    not in {result.run_source_event_id, result.attempt_source_event_id}
                )
            ):
                raise ValueError("Result cannot refer to another run or future source")
        if (
            fault is not None
            and fault.source_event_id == source.id
            and (
                fault.status != row.status
                or fault.reason_code != row.reason_code
                or fault.occurred_at != projection_occurred_at(source)
                or fault.attempt
                != (row.number if isinstance(row, ConfirmationPublicAttempt) else row.attempt)
            )
        ):
            raise ValueError("Current source fault must retain its exact original fields")
        return self


def assessment_state(evidence):
    return {
        "waiting": "waiting",
        "fault": "open",
        "continuing": "waiting",
        "success_verified": "recovered" if evidence.fault is not None else "closed",
        "success_unverified": "unverified",
        "source_unverified": "unverified",
    }[evidence.assessment]


def validate_transition(previous, previous_event_id, snapshot):
    """Keep immutable public identities, fault references and actual event links."""
    evidence = snapshot.confirmation_transition
    source = evidence.source_projection
    if evidence.basis_event_id != previous_event_id:
        raise ValueError("Confirmation transition must advance the actual platform head")
    if previous is None:
        if evidence.assessment not in {"waiting", "fault", "source_unverified"}:
            raise ValueError("A first confirmation notice is not a recovery")
        if evidence.fault is not None and (
            evidence.fault.origin != "source" or evidence.fault.source_event_id != source.id
        ):
            raise ValueError("First fault must belong to this captured source")
        return
    if isinstance(previous, ConfirmationTransitionSnapshot):
        prior = previous.confirmation_transition
        old = prior.source_projection
        if (
            source.id <= old.id
            or source.run_id != old.run_id
            or source.identity != old.identity
            or evidence.capture_started_at != prior.capture_started_at
            or (prior.historical and not evidence.historical)
            or (prior.fault is not None and evidence.fault is None)
            or (
                prior.fault is not None
                and evidence.fault is not None
                and evidence.fault.occurred_at < prior.fault.occurred_at
            )
            or (
                evidence.fault != prior.fault
                and (
                    evidence.fault is None
                    or evidence.fault.origin != "source"
                    or evidence.fault.source_event_id != source.id
                )
            )
        ):
            raise ValueError("Confirmation history cannot change identity or erase its fault")
    else:
        task = previous.task
        if task is None or task.kind != "order_confirmation" or task.object_id != source.run_id:
            raise ValueError("Confirmation source cannot adopt an unrelated sampled notice")
        visible = task.confirmation
        if (
            task.instrument_id != source.identity.instrument_id
            or visible is None
            or (
                visible.account_id,
                visible.account_role,
                visible.order_id,
                visible.due_at,
            )
            != (
                source.identity.account_id,
                source.identity.account_role,
                source.identity.order_id,
                source.identity.due_at,
            )
        ):
            raise ValueError("Confirmation source cannot move its original visible owner")
        fault = evidence.fault
        current_fault = (
            fault is not None and fault.origin == "source" and fault.source_event_id == source.id
        )
        information_only = (
            task.reason_code == "CONFIRMATION_WAITING_EVIDENCE" and task.severity == "info"
        )
        if current_fault:
            if not information_only and fault.occurred_at < task.occurred_at:
                raise ValueError("A late older fault cannot replace the sampled notice")
        elif information_only:
            if fault is not None:
                raise ValueError("An information-only wait did not establish a fault")
        elif fault is None or (
            fault.origin,
            fault.platform_event_id,
            fault.status,
            fault.reason_code,
            fault.attempt,
            fault.occurred_at,
        ) != (
            "sample",
            previous_event_id,
            "sampled_notice",
            task.reason_code,
            task.attempt,
            task.occurred_at,
        ):
            raise ValueError("Sample handoff must retain the exact original fault notice")


class ConfirmationTransitionSnapshot(CaptureModel):
    contract: Literal["platform-confirmation-transition/v1"]
    confirmation_transition: ConfirmationTransitionEvidence

    @property
    def task(self):
        return None

    @property
    def scan(self):
        return None

    @property
    def monitor(self):
        return None
