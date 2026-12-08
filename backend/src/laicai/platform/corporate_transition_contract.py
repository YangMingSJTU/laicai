"""Public captured action checks and replayed phases, never private account rows."""

import hashlib
import json
from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from laicai.execution import subjects
from laicai.platform.corporate_source_contract import (
    CORPORATE_WAIT_CODES,
    Clock,
    CorporateReason,
    JobStatus,
    stable_context,
)
from laicai.platform.task_source_contract import (
    CaptureModel,
    Counter,
    Hash,
    InstrumentId,
    Positive,
    RunId,
)

CONTRACT = "platform-corporate-transition/v1"
PROJECTION_CONTRACT = "platform-corporate-projection/v1"
Assessment = Literal[
    "waiting",
    "fault",
    "continuing",
    "progress_verified",
    "progress_unverified",
    "ready_verified",
    "ready_unverified",
    "source_unverified",
]
Phase = Literal["record", "accrue", "pay", "split"]


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


class CorporatePublicIdentity(CaptureModel):
    account_id: RunId
    account_role: Literal["strategy", "benchmark"]
    instrument_id: InstrumentId
    currency: Annotated[str, Field(strict=True, pattern=r"^[A-Z]{3,8}$")]
    data_mode: Literal["fixture", "real"]
    binding_fingerprint: Hash

    @model_validator(mode="after")
    def isolated(self):
        subjects.require_mode(self.instrument_id, self.data_mode)
        return self


class CorporatePublicJob(CaptureModel):
    status: JobStatus
    reason_code: CorporateReason | None
    last_seen_revision: Counter | None
    last_input_hash: Hash | None
    last_checked_at: Clock | None
    next_check_at: Clock

    @model_validator(mode="after")
    def chronology(self):
        if self.last_checked_at is None:
            if self.status != "waiting" or any(
                value is not None
                for value in (self.reason_code, self.last_seen_revision, self.last_input_hash)
            ):
                raise ValueError("An initial wait has no invented business check")
        elif self.last_seen_revision is None or self.last_checked_at >= self.next_check_at:
            raise ValueError("A check and its future plan are separate clocks")
        return self


class CorporateSourceProjection(CaptureModel):
    contract: Literal["platform-corporate-projection/v1"]
    id: Positive
    source_relation: Literal["action_jobs"]
    subject_reference: Hash
    captured_at: Clock
    operation: Literal["insert", "update"]
    identity: CorporatePublicIdentity
    head_revision: Counter
    head_fingerprint: Hash
    before: CorporatePublicJob | None
    after: CorporatePublicJob

    @model_validator(mode="after")
    def exact_edge(self):
        if (self.before is None) != (self.operation == "insert") or self.before == self.after:
            raise ValueError("Action projection preserves the actual row edge")
        for row in (self.before, self.after):
            if row is not None and (
                row.last_seen_revision is not None
                and row.last_seen_revision > self.head_revision
                or row.last_checked_at is not None
                and row.last_checked_at > self.captured_at
            ):
                raise ValueError("A captured row cannot adopt future progress")
        if (
            self.after.last_checked_at is not None
            and self.after.last_seen_revision != self.head_revision
        ):
            raise ValueError("Completed check describes its captured head")
        if (
            self.before is not None
            and self.before.last_checked_at is not None
            and (
                self.after.last_checked_at is None
                or self.after.last_checked_at < self.before.last_checked_at
                or self.after.last_seen_revision < self.before.last_seen_revision
            )
        ):
            raise ValueError("Action checks cannot erase progress")
        return self


def subject_reference(source):
    return hashlib.sha256(f"alerts/v1:corporate_action:{source.run_id}".encode()).hexdigest()


def head_fingerprint(source):
    return digest(
        {
            "contract": "corporate-captured-head/v1",
            "identity": stable_context(source.context),
            "revision": source.context.head_revision,
            "state_hash": source.context.head_state_hash,
            "fact_id": source.context.head_fact_id,
        }
    )


def project_source(source):
    context = source.context
    identity = CorporatePublicIdentity(
        account_id=context.visible_account_id,
        account_role=context.account_role,
        instrument_id=context.instrument_id,
        currency=context.currency,
        data_mode=context.data_mode,
        binding_fingerprint=digest(
            {"contract": "corporate-public-binding/v1", "identity": stable_context(context)}
        ),
    )

    def row(value):
        return (
            None
            if value is None
            else CorporatePublicJob.model_validate(
                {key: getattr(value, key) for key in CorporatePublicJob.model_fields}
            )
        )

    return CorporateSourceProjection(
        contract=PROJECTION_CONTRACT,
        id=source.id,
        source_relation=source.source_relation,
        subject_reference=subject_reference(source),
        captured_at=source.captured_at,
        operation=source.operation,
        identity=identity,
        head_revision=context.head_revision,
        head_fingerprint=head_fingerprint(source),
        before=row(source.before),
        after=row(source.after),
    )


def normal_wait(row):
    return (row.status == "waiting" and row.reason_code is None) or (
        row.status == "blocked" and row.reason_code in CORPORATE_WAIT_CODES
    )


def actual_fault(row):
    return (
        row.status == "blocked"
        and row.reason_code is not None
        and (
            row.reason_code not in CORPORATE_WAIT_CODES
            and row.reason_code != "CORPORATE_REASON_UNRECOGNIZED"
        )
    )


class CorporateFaultReference(CaptureModel):
    origin: Literal["source", "sample"]
    source_event_id: Positive | None
    platform_event_id: Hash | None
    status: Literal["blocked", "sampled_notice"]
    reason_code: CorporateReason | Literal["ACCOUNT_JOB_BLOCKED"]
    occurred_at: Clock
    head_revision: Counter | None
    checked_revision: Counter | None

    @model_validator(mode="after")
    def exact_origin(self):
        if (
            (self.origin == "source") != (self.source_event_id is not None)
            or (self.origin == "sample") != (self.platform_event_id is not None)
            or (self.origin == "sample") != (self.status == "sampled_notice")
            or (self.origin == "sample") != (self.reason_code == "ACCOUNT_JOB_BLOCKED")
            or self.origin == "source"
            and (
                self.head_revision is None
                or self.checked_revision is None
                or self.head_revision != self.checked_revision
                or self.reason_code in CORPORATE_WAIT_CODES
                or self.reason_code == "CORPORATE_REASON_UNRECOGNIZED"
            )
        ):
            raise ValueError("A fault needs its exact source or sampled notice")
        return self


class CorporateLegacyCheckReference(CaptureModel):
    platform_event_id: Hash
    verification: Literal["verified", "unverified"]
    reason_code: Literal["CORPORATE_RECEIPT_VERIFIED", "CORPORATE_RECOVERY_UNVERIFIED"]
    reference_kind: Literal["source_check", "platform_observation"]
    reference_at: Clock
    record_fingerprint: Hash
    source_checked_at: Clock | None
    next_check_at: Clock | None
    checked_revision: Counter | None
    receipt_id: Hash | None

    @model_validator(mode="after")
    def exact_check(self):
        anchors = self.source_checked_at, self.next_check_at, self.checked_revision, self.receipt_id
        if self.verification == "verified":
            if (
                self.reason_code != "CORPORATE_RECEIPT_VERIFIED"
                or any(v is None for v in anchors)
                or (not self.reference_at < self.source_checked_at < self.next_check_at)
            ):
                raise ValueError("Legacy checks retain their original references")
        elif self.reason_code != "CORPORATE_RECOVERY_UNVERIFIED" or (
            self.reference_kind != "platform_observation" or any(v is not None for v in anchors)
        ):
            raise ValueError("An unverified legacy check establishes no receipt")
        return self


class CorporatePublicReceiptReference(CaptureModel):
    receipt_id: Hash
    input_hash: Hash
    covered_from: Clock
    covered_through: Clock
    available_at: Clock
    recorded_at: Clock
    valid_until: Clock
    verification: Literal["frozen_source_gate"]

    @model_validator(mode="after")
    def original_times(self):
        if (
            self.covered_from > self.covered_through
            or self.available_at > self.recorded_at
            or (self.valid_until > self.covered_through)
        ):
            raise ValueError("Original receipt times and coverage remain unchanged")
        return self


class CorporatePhaseCounts(CaptureModel):
    record: Counter
    accrue: Counter
    pay: Counter
    split: Counter

    @model_validator(mode="after")
    def dividend_order(self):
        if not self.pay <= self.accrue <= self.record:
            raise ValueError("Recorded dividend stages cannot outrun their prerequisites")
        return self


class CorporatePublicPhaseReference(CaptureModel):
    fact_reference: Hash
    revision: Positive
    action_reference: Hash
    phase: Phase
    terms_fingerprint: Hash
    receipt_reference: Hash
    effective_at: Clock
    processed_at: Clock

    @model_validator(mode="after")
    def booked_after_effect(self):
        if self.effective_at > self.processed_at:
            raise ValueError("A recorded phase cannot precede its economic occurrence")
        return self


class CorporateResultProof(CaptureModel):
    status: Literal["verified", "unverified"]
    reason: Literal[
        "VERIFIED",
        "MISSING_REFERENCE",
        "IDENTITY_MISMATCH",
        "HASH_MISMATCH",
        "INCOMPLETE_RESULT",
        "SOURCE_UNRECOGNIZED",
        "PREFIX_UNAVAILABLE",
        "INPUT_UNVERIFIED",
        "RUNTIME_UNAVAILABLE",
        "CHECK_NOT_AFTER_REFERENCE",
    ]
    source_event_id: Positive | None
    outcome: Literal["check_progress", "check_ready"] | None
    source_checked_at: Clock | None
    checked_revision: Counter | None
    reference_change: Literal["first", "changed", "unchanged"] | None
    receipt: CorporatePublicReceiptReference | None
    phase_counts: CorporatePhaseCounts | None
    latest_phase: CorporatePublicPhaseReference | None
    remaining_phase_count: Counter | None
    phases_fingerprint: Hash | None
    head_fingerprint: Hash | None
    prefix_fingerprint: Hash | None
    verification: Literal["captured_check_frozen_inputs_and_replayed_phases"]

    @model_validator(mode="after")
    def exact_result(self):
        anchors = (
            self.outcome,
            self.source_checked_at,
            self.checked_revision,
            self.reference_change,
            self.receipt,
            self.phase_counts,
            self.remaining_phase_count,
            self.phases_fingerprint,
            self.head_fingerprint,
            self.prefix_fingerprint,
        )
        if (self.status == "verified") != (self.reason == "VERIFIED"):
            raise ValueError("Result status and reason disagree")
        if self.status == "verified":
            if self.source_event_id is None or any(v is None for v in anchors):
                raise ValueError("A verified check needs every fixed-prefix anchor")
            total = sum(self.phase_counts.model_dump().values())
            if (
                (total == 0) != (self.latest_phase is None)
                or total > self.checked_revision
                or (
                    (self.outcome == "check_ready") != (self.remaining_phase_count == 0)
                    or not self.receipt.covered_from
                    <= self.source_checked_at
                    <= self.receipt.covered_through
                    or not self.receipt.recorded_at
                    <= self.source_checked_at
                    < self.receipt.valid_until
                    or self.latest_phase is not None
                    and (
                        self.latest_phase.revision > self.checked_revision
                        or self.latest_phase.processed_at > self.source_checked_at
                        or getattr(self.phase_counts, self.latest_phase.phase) == 0
                    )
                )
            ):
                raise ValueError("Receipt, phases and remaining work must match this check")
        elif any(v is not None for v in (*anchors, self.latest_phase)):
            raise ValueError("Unverified checks withdraw all financial anchors")
        return self


def reference_change(source):
    old = source.before.last_input_hash if source.before is not None else None
    return (
        "first"
        if old is None
        else "unchanged"
        if old == source.after.last_input_hash
        else "changed"
    )


class CorporateTransitionEvidence(CaptureModel):
    source_projection: CorporateSourceProjection
    capture_started_at: Clock
    source_fingerprint: Hash
    basis_event_id: Hash | None
    assessment: Assessment
    fault: CorporateFaultReference | None
    legacy_check: CorporateLegacyCheckReference | None
    historical: StrictBool
    result: CorporateResultProof | None

    @model_validator(mode="after")
    def exact_transition(self):
        source, fault, result = self.source_projection, self.fault, self.result
        row = source.after
        with_result = self.assessment in {
            "progress_verified",
            "progress_unverified",
            "ready_verified",
            "ready_unverified",
        }
        if source.captured_at < self.capture_started_at or (result is not None) != with_result:
            raise ValueError("Installation and result boundaries must be preserved")
        if (
            fault is not None
            and fault.source_event_id is not None
            and fault.source_event_id > source.id
        ):
            raise ValueError("Fault cannot use a future source")
        if self.assessment == "fault" and (
            fault is None
            or not actual_fault(row)
            or fault.origin != "source"
            or fault.source_event_id != source.id
        ):
            raise ValueError("Input dependencies are not processing faults")
        if self.assessment in {"waiting", "continuing"} and (
            not normal_wait(row) or (self.assessment == "waiting") != (fault is None)
        ):
            raise ValueError("Waiting retains whether an actual fault exists")
        if with_result:
            ready = self.assessment.startswith("ready_")
            if (
                row.status != ("ready" if ready else "waiting")
                or (self.assessment.endswith("_verified") != (result.status == "verified"))
                or result.source_event_id not in {None, source.id}
            ):
                raise ValueError("The result belongs to this exact check and state")
            if result.status == "verified" and (
                result.outcome != ("check_ready" if ready else "check_progress")
                or result.checked_revision != source.head_revision
                or result.checked_revision != row.last_seen_revision
                or result.source_checked_at != row.last_checked_at
                or result.head_fingerprint != source.head_fingerprint
                or result.receipt.input_hash != row.last_input_hash
                or result.reference_change != reference_change(source)
                or row.reason_code is not None
                or fault is not None
                and (
                    result.source_checked_at < fault.occurred_at
                    or ready
                    and result.source_checked_at == fault.occurred_at
                    or any(
                        value is not None and result.checked_revision < value
                        for value in (fault.head_revision, fault.checked_revision)
                    )
                )
                or self.legacy_check is not None
                and (
                    result.source_checked_at
                    < (self.legacy_check.source_checked_at or self.legacy_check.reference_at)
                    or ready
                    and result.source_checked_at
                    == (self.legacy_check.source_checked_at or self.legacy_check.reference_at)
                    or self.legacy_check.checked_revision is not None
                    and result.checked_revision < self.legacy_check.checked_revision
                )
            ):
                raise ValueError("Verified anchors cannot move to another check or prefix")
        if (
            fault is not None
            and fault.source_event_id == source.id
            and (
                fault.status != row.status
                or fault.reason_code != row.reason_code
                or fault.occurred_at != row.last_checked_at
                or fault.head_revision != source.head_revision
                or fault.checked_revision != row.last_seen_revision
            )
        ):
            raise ValueError("A current fault retains the exact source fields")
        return self


def assessment_state(evidence):
    return {
        "waiting": "waiting",
        "fault": "open",
        "continuing": "waiting",
        "progress_verified": "waiting",
        "progress_unverified": "unverified",
        "ready_verified": "recovered" if evidence.fault is not None else "closed",
        "ready_unverified": "unverified",
        "source_unverified": "unverified",
    }[evidence.assessment]


def legacy_check_reference(snapshot, platform_event_id):
    check = getattr(snapshot, "corporate", None)
    if check is None:
        return None
    return CorporateLegacyCheckReference(
        platform_event_id=platform_event_id,
        **{
            key: getattr(check, key)
            for key in (
                "verification",
                "reason_code",
                "reference_kind",
                "reference_at",
                "record_fingerprint",
                "source_checked_at",
                "next_check_at",
                "checked_revision",
            )
        },
        receipt_id=check.receipt.receipt_id if check.receipt is not None else None,
    )


def sampled_fault(task, platform_event_id):
    if task.reason_code == "ACCOUNT_JOB_WAITING_INPUT" and task.severity == "info":
        return None
    if task.reason_code != "ACCOUNT_JOB_BLOCKED" or task.severity != "error":
        raise ValueError("A sampled action notice needs its exact closed reason")
    subject = task.account_job
    return CorporateFaultReference(
        origin="sample",
        source_event_id=None,
        platform_event_id=platform_event_id,
        status="sampled_notice",
        reason_code="ACCOUNT_JOB_BLOCKED",
        occurred_at=task.occurred_at,
        head_revision=subject.current_revision,
        checked_revision=subject.last_seen_revision,
    )


def validate_phase_progress(previous, snapshot):
    """Keep the last verified phase prefix across faults, unknowns and ACKs."""
    if previous is None:
        return
    prior, evidence = previous.corporate_transition, snapshot.corporate_transition
    old_result, new_result = prior.result, evidence.result
    if (
        old_result is None
        or new_result is None
        or old_result.status != "verified"
        or new_result.status != "verified"
    ):
        return
    old, source = prior.source_projection, evidence.source_projection
    counts = old_result.phase_counts.model_dump()
    current = new_result.phase_counts.model_dump()
    unchanged = current == counts
    if (
        source.identity != old.identity
        or source.subject_reference != old.subject_reference
        or source.head_revision < old.head_revision
        or source.head_revision == old.head_revision
        and (
            source.head_fingerprint != old.head_fingerprint
            or new_result.prefix_fingerprint != old_result.prefix_fingerprint
        )
        or any(current[phase] < counts[phase] for phase in counts)
        or source.head_revision == old.head_revision
        and not unchanged
        or unchanged
        and (
            new_result.latest_phase != old_result.latest_phase
            or new_result.phases_fingerprint != old_result.phases_fingerprint
        )
        or not unchanged
        and (
            new_result.latest_phase is None
            or new_result.latest_phase.revision <= old.head_revision
            or new_result.phases_fingerprint == old_result.phases_fingerprint
        )
    ):
        raise ValueError("Recorded phases cannot be rewritten or removed from a later prefix")


def validate_transition(previous, previous_event_id, snapshot):
    evidence = snapshot.corporate_transition
    source, fault = evidence.source_projection, evidence.fault
    if evidence.basis_event_id != previous_event_id:
        raise ValueError("Action transition advances the actual platform head")
    if previous is None:
        if (
            evidence.assessment
            not in {
                "waiting",
                "fault",
                "progress_verified",
                "progress_unverified",
                "source_unverified",
            }
            or evidence.legacy_check is not None
            or fault is not None
            and (fault.origin != "source" or fault.source_event_id != source.id)
        ):
            raise ValueError("A first notice cannot invent earlier recovery or fault")
        return
    if isinstance(previous, CorporateTransitionSnapshot):
        prior = previous.corporate_transition
        old = prior.source_projection
        if (
            source.id <= old.id
            or source.operation != "update"
            or source.before != old.after
            or source.identity != old.identity
            or source.subject_reference != old.subject_reference
            or source.captured_at < old.captured_at
            or source.head_revision < old.head_revision
            or source.head_revision == old.head_revision
            and source.head_fingerprint != old.head_fingerprint
            or evidence.capture_started_at != prior.capture_started_at
            or evidence.legacy_check != prior.legacy_check
            or prior.historical
            and not evidence.historical
            or prior.fault is not None
            and (fault is None or fault.occurred_at < prior.fault.occurred_at)
            or fault != prior.fault
            and (fault is None or fault.origin != "source" or fault.source_event_id != source.id)
        ):
            raise ValueError("Action history cannot change identity or erase an original reference")
        validate_phase_progress(previous, snapshot)
        return
    legacy = legacy_check_reference(previous, previous_event_id)
    if legacy is not None:
        check = previous.corporate
        if (
            (check.object_id, check.account_role, check.currency)
            != (source.identity.account_id, source.identity.account_role, source.identity.currency)
            or evidence.legacy_check != legacy
            or fault is not None
            and (
                fault.origin != "source"
                or fault.source_event_id != source.id
                or fault.occurred_at < (legacy.source_checked_at or legacy.reference_at)
            )
        ):
            raise ValueError("Legacy action check handoff preserves its exact public reference")
        return
    task = previous.task
    subject = task.account_job if task is not None else None
    if (
        task is None
        or task.kind != "corporate_action"
        or subject is None
        or (
            task.object_id,
            task.instrument_id,
            subject.account_id,
            subject.account_role,
            subject.currency,
        )
        != (
            source.identity.account_id,
            source.identity.instrument_id,
            source.identity.account_id,
            source.identity.account_role,
            source.identity.currency,
        )
        or evidence.legacy_check is not None
    ):
        raise ValueError("Action source cannot adopt another sampled notice")
    expected = sampled_fault(task, previous_event_id)
    current = fault is not None and fault.origin == "source" and fault.source_event_id == source.id
    if current:
        if expected is not None and fault.occurred_at < expected.occurred_at:
            raise ValueError("An older failure cannot replace the sampled fault")
    elif fault != expected:
        raise ValueError("Sampled waiting and faults retain their original semantics")


class CorporateTransitionSnapshot(CaptureModel):
    contract: Literal["platform-corporate-transition/v1"]
    corporate_transition: CorporateTransitionEvidence

    @property
    def task(self):
        return None

    @property
    def scan(self):
        return None

    @property
    def monitor(self):
        return None
