"""Write-time public valuation projections, never private account snapshots."""

import hashlib
import json
from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from laicai.execution import subjects
from laicai.platform.task_source_contract import (
    CaptureModel,
    Counter,
    Hash,
    InstrumentId,
    Positive,
    RunId,
)
from laicai.platform.valuation_source_contract import (
    VALUATION_WAIT_CODES,
    Clock,
    JobStatus,
    ValuationReason,
    stable_context,
)

CONTRACT = "platform-valuation-transition/v1"
PROJECTION_CONTRACT = "platform-valuation-projection/v1"
Assessment = Literal[
    "waiting", "fault", "continuing", "ready_verified", "ready_unverified", "source_unverified"
]


def _digest(value):
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


class ValuationPublicIdentity(CaptureModel):
    account_id: RunId  # Visible strategy owner only, including the benchmark side.
    account_role: Literal["strategy", "benchmark"]
    instrument_id: InstrumentId
    currency: Annotated[str, Field(strict=True, pattern=r"^[A-Z]{3,8}$")]
    data_mode: Literal["fixture", "real"]
    binding_fingerprint: Hash

    @model_validator(mode="after")
    def isolated(self):
        subjects.require_mode(self.instrument_id, self.data_mode)
        return self


class ValuationPublicJob(CaptureModel):
    status: JobStatus
    reason_code: ValuationReason | None
    last_seen_revision: Counter | None
    last_input_hash: Hash | None
    last_report_id: Hash | None
    last_checked_at: Clock | None
    next_check_at: Clock

    @model_validator(mode="after")
    def chronology(self):
        if self.last_checked_at is None:
            if self.status != "waiting" or any(
                value is not None
                for value in (
                    self.reason_code,
                    self.last_seen_revision,
                    self.last_input_hash,
                    self.last_report_id,
                )
            ):
                raise ValueError("An initial wait has no invented business occurrence")
        elif self.last_seen_revision is None or self.last_checked_at >= self.next_check_at:
            raise ValueError("A check and its future plan are separate clocks")
        if self.status in {"ready", "incomplete"} and (
            self.last_input_hash is None
            or self.last_report_id is None
            or (self.status == "ready" and self.reason_code is not None)
        ):
            raise ValueError("A report-producing check needs its original references")
        return self


class ValuationSourceProjection(CaptureModel):
    contract: Literal["platform-valuation-projection/v1"]
    id: Positive
    source_relation: Literal["valuation_jobs"]
    # The private run_id is an actual hidden account UUID. Do not copy it here.
    subject_reference: Hash
    captured_at: Clock
    operation: Literal["insert", "update"]
    identity: ValuationPublicIdentity
    head_revision: Counter
    head_fingerprint: Hash
    before: ValuationPublicJob | None
    after: ValuationPublicJob

    @model_validator(mode="after")
    def original_edge(self):
        if (self.before is None) != (self.operation == "insert") or self.before == self.after:
            raise ValueError("Valuation projection must preserve its actual edge")
        for row in (self.before, self.after):
            if row is not None and (
                row.last_seen_revision is not None
                and row.last_seen_revision > self.head_revision
                or row.last_checked_at is not None
                and row.last_checked_at > self.captured_at
            ):
                raise ValueError("A source cannot adopt a future check or head")
        if self.after.last_checked_at is not None and (
            self.after.last_seen_revision != self.head_revision
        ):
            raise ValueError("Check revision must match the captured head, not the current head")
        if (
            self.before is not None
            and self.before.last_checked_at is not None
            and (
                self.after.last_checked_at is None
                or self.after.last_checked_at < self.before.last_checked_at
                or self.after.last_seen_revision < self.before.last_seen_revision
            )
        ):
            raise ValueError("A valuation check cannot erase its progress")
        return self


def subject_reference(source):
    return hashlib.sha256(f"alerts/v1:account_valuation:{source.run_id}".encode()).hexdigest()


def head_fingerprint(source):
    return _digest(
        {
            "contract": "valuation-captured-head/v1",
            "identity": stable_context(source.context),
            "revision": source.context.head_revision,
            "state_hash": source.context.head_state_hash,
            "fact_id": source.context.head_fact_id,
        }
    )


def project_source(source):
    context = source.context
    identity = ValuationPublicIdentity(
        account_id=context.visible_account_id,
        account_role=context.account_role,
        instrument_id=context.instrument_id,
        currency=context.currency,
        data_mode=context.data_mode,
        binding_fingerprint=_digest(
            {"contract": "valuation-public-binding/v1", "identity": stable_context(context)}
        ),
    )

    def row(value):
        return (
            None
            if value is None
            else ValuationPublicJob.model_validate(
                {key: getattr(value, key) for key in ValuationPublicJob.model_fields}
            )
        )

    return ValuationSourceProjection(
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
        row.status in {"blocked", "incomplete"} and row.reason_code in VALUATION_WAIT_CODES
    )


def actual_fault(row):
    return (
        row.status in {"blocked", "incomplete"}
        and row.reason_code is not None
        and (
            row.reason_code not in VALUATION_WAIT_CODES
            and row.reason_code != "VALUATION_REASON_UNRECOGNIZED"
        )
    )


class ValuationFaultReference(CaptureModel):
    origin: Literal["source", "sample"]
    source_event_id: Positive | None
    platform_event_id: Hash | None
    status: Literal["blocked", "incomplete", "sampled_notice"]
    reason_code: ValuationReason | Literal["ACCOUNT_JOB_BLOCKED"]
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
            or (
                self.origin == "source"
                and (
                    self.head_revision is None
                    or self.checked_revision is None
                    or self.head_revision != self.checked_revision
                    or self.reason_code in VALUATION_WAIT_CODES
                    or self.reason_code == "VALUATION_REASON_UNRECOGNIZED"
                )
            )
        ):
            raise ValueError("Faults require their exact captured or sampled notice")
        return self


class ValuationLegacyCheckReference(CaptureModel):
    """Preserve an old check without inventing its missing original failure."""

    platform_event_id: Hash
    verification: Literal["verified", "unverified"]
    reason_code: Literal["VALUATION_REPORT_VERIFIED", "VALUATION_RECOVERY_UNVERIFIED"]
    reference_kind: Literal["source_check", "platform_observation"]
    reference_at: Clock
    record_fingerprint: Hash
    source_checked_at: Clock | None
    next_check_at: Clock | None
    checked_revision: Counter | None
    report_id: Hash | None

    @model_validator(mode="after")
    def exact_check(self):
        anchors = (
            self.source_checked_at,
            self.next_check_at,
            self.checked_revision,
            self.report_id,
        )
        if self.verification == "verified":
            if (
                self.reason_code != "VALUATION_REPORT_VERIFIED"
                or any(v is None for v in anchors)
                or (not self.reference_at < self.source_checked_at < self.next_check_at)
            ):
                raise ValueError("Legacy checks retain their original anchors")
        elif self.reason_code != "VALUATION_RECOVERY_UNVERIFIED" or (
            self.reference_kind != "platform_observation" or any(v is not None for v in anchors)
        ):
            raise ValueError("An old unverified check did not establish a financial result")
        return self


class ValuationPublicReportReference(CaptureModel):
    report_id: Hash
    sequence: Positive
    account_revision: Counter
    state_hash: Hash
    input_hash: Hash
    manifest_hash: Hash
    payload_hash: Hash
    as_of: Clock
    known_at: Clock
    recorded_at: Clock

    @model_validator(mode="after")
    def original_times(self):
        if not self.as_of <= self.known_at <= self.recorded_at:
            raise ValueError("Original report times must never be refreshed")
        return self


class ValuationResultProof(CaptureModel):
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
    outcome: Literal["ready_report"] | None
    source_checked_at: Clock | None
    checked_revision: Counter | None
    reference_change: Literal["first", "changed", "unchanged"] | None
    report: ValuationPublicReportReference | None
    head_fingerprint: Hash | None
    prefix_fingerprint: Hash | None
    verification: Literal["captured_check_and_reproduced_report"]

    @model_validator(mode="after")
    def exact_result(self):
        anchors = (
            self.outcome,
            self.source_checked_at,
            self.checked_revision,
            self.reference_change,
            self.report,
            self.head_fingerprint,
            self.prefix_fingerprint,
        )
        if (self.status == "verified") != (self.reason == "VERIFIED"):
            raise ValueError("Result status and reason disagree")
        if self.status == "verified":
            if (
                self.source_event_id is None
                or any(v is None for v in anchors)
                or (
                    self.report.account_revision > self.checked_revision
                    or self.report.recorded_at > self.source_checked_at
                )
            ):
                raise ValueError("A verified report needs its exact captured-check anchors")
        elif any(v is not None for v in anchors):
            raise ValueError("An unverified result must withdraw financial anchors")
        return self


def reference_change(source):
    old = source.before.last_report_id if source.before is not None else None
    return (
        "first" if old is None else "unchanged" if old == source.after.last_report_id else "changed"
    )


class ValuationTransitionEvidence(CaptureModel):
    source_projection: ValuationSourceProjection
    capture_started_at: Clock
    source_fingerprint: Hash
    basis_event_id: Hash | None
    assessment: Assessment
    fault: ValuationFaultReference | None
    legacy_check: ValuationLegacyCheckReference | None
    historical: StrictBool
    result: ValuationResultProof | None

    @model_validator(mode="after")
    def controlled_transition(self):
        source, fault, result = self.source_projection, self.fault, self.result
        row = source.after
        ready = self.assessment in {"ready_verified", "ready_unverified"}
        if source.captured_at < self.capture_started_at or (result is not None) != ready:
            raise ValueError("Capture installation and result boundaries must be preserved")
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
            raise ValueError("Normal dependencies are not processing faults")
        if self.assessment in {"waiting", "continuing"} and (
            not normal_wait(row) or (self.assessment == "waiting") != (fault is None)
        ):
            raise ValueError("Waiting retains whether an actual prior fault exists")
        if ready and (
            row.status != "ready"
            or ((result.status == "verified") != (self.assessment == "ready_verified"))
        ):
            raise ValueError("Ready is not itself proof of a report")
        if result is not None and result.source_event_id not in {None, source.id}:
            raise ValueError("The result belongs to this exact captured check")
        if (
            result is not None
            and result.status == "verified"
            and (
                result.checked_revision != source.head_revision
                or result.checked_revision != row.last_seen_revision
                or result.source_checked_at != row.last_checked_at
                or result.head_fingerprint != source.head_fingerprint
                or result.report.report_id != row.last_report_id
                or result.report.input_hash != row.last_input_hash
                or result.reference_change != reference_change(source)
                or row.reason_code is not None
                or fault is not None
                and result.source_checked_at <= fault.occurred_at
                or fault is not None
                and any(
                    value is not None and result.checked_revision < value
                    for value in (fault.head_revision, fault.checked_revision)
                )
                or self.legacy_check is not None
                and (
                    result.source_checked_at
                    <= (self.legacy_check.source_checked_at or self.legacy_check.reference_at)
                    or self.legacy_check.checked_revision is not None
                    and result.checked_revision < self.legacy_check.checked_revision
                )
            )
        ):
            raise ValueError("Verified anchors cannot move to another check or report")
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
            raise ValueError("A current fault retains the actual source fields")
        return self


def assessment_state(evidence):
    return {
        "waiting": "waiting",
        "fault": "open",
        "continuing": "waiting",
        "ready_verified": "recovered" if evidence.fault is not None else "closed",
        "ready_unverified": "unverified",
        "source_unverified": "unverified",
    }[evidence.assessment]


def legacy_check_reference(snapshot, platform_event_id):
    check = getattr(snapshot, "valuation", None)
    if check is None:
        return None
    return ValuationLegacyCheckReference(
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
        report_id=check.report.report_id if check.report is not None else None,
    )


def sampled_fault(task, platform_event_id):
    if task.reason_code == "ACCOUNT_JOB_WAITING_INPUT" and task.severity == "info":
        return None
    if task.reason_code != "ACCOUNT_JOB_BLOCKED" or task.severity != "error":
        raise ValueError("A legacy valuation notice needs its exact closed reason")
    subject = task.account_job
    return ValuationFaultReference(
        origin="sample",
        source_event_id=None,
        platform_event_id=platform_event_id,
        status="sampled_notice",
        reason_code="ACCOUNT_JOB_BLOCKED",
        occurred_at=task.occurred_at,
        head_revision=subject.current_revision,
        checked_revision=subject.last_seen_revision,
    )


def validate_transition(previous, previous_event_id, snapshot):
    """Advance one visible subject without rewriting its fault or legacy check."""
    evidence = snapshot.valuation_transition
    source, fault = evidence.source_projection, evidence.fault
    if evidence.basis_event_id != previous_event_id:
        raise ValueError("Valuation transition must advance the actual platform head")
    if previous is None:
        if (
            evidence.assessment not in {"waiting", "fault", "source_unverified"}
            or evidence.legacy_check is not None
            or fault is not None
            and (fault.origin != "source" or fault.source_event_id != source.id)
        ):
            raise ValueError("A first notice cannot invent recovery or earlier history")
        return
    if isinstance(previous, ValuationTransitionSnapshot):
        prior = previous.valuation_transition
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
            raise ValueError("Valuation history cannot change identity or erase a prior reference")
        return
    legacy = legacy_check_reference(previous, previous_event_id)
    if legacy is not None:
        check = previous.valuation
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
            raise ValueError("Legacy check handoff must retain its exact public reference")
        return
    task = previous.task
    subject = task.account_job if task is not None else None
    if (
        task is None
        or task.kind != "account_valuation"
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
        raise ValueError("A valuation source cannot adopt an unrelated sampled notice")
    expected = sampled_fault(task, previous_event_id)
    current = fault is not None and fault.origin == "source" and fault.source_event_id == source.id
    if current:
        if expected is not None and fault.occurred_at < expected.occurred_at:
            raise ValueError("An older fault cannot replace the original sampled notice")
    elif fault != expected:
        raise ValueError("A sampled wait or fault must retain its exact original semantics")


class ValuationTransitionSnapshot(CaptureModel):
    contract: Literal["platform-valuation-transition/v1"]
    valuation_transition: ValuationTransitionEvidence

    @property
    def task(self):
        return None

    @property
    def scan(self):
        return None

    @property
    def monitor(self):
        return None
