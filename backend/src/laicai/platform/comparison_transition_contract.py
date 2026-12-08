"""Public captured pair checks, not private pairs, returns or trading permission."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from laicai.execution import subjects
from laicai.platform.comparison_source_contract import (
    COMPARISON_ERROR_CODES,
    COMPARISON_WAIT_CODES,
    Clock,
    ComparisonReason,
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

CONTRACT = "platform-comparison-transition/v1"
PROJECTION_CONTRACT = "platform-comparison-projection/v1"
SIDES = ("strategy", "benchmark")
Assessment = Literal[
    "waiting",
    "fault",
    "continuing",
    "incomplete_verified",
    "incomplete_unverified",
    "ready_verified",
    "ready_unverified",
    "source_unverified",
]


def _digest(value):
    def clock(item):
        if not isinstance(item, datetime) or item.utcoffset() is None:
            raise ValueError("Public commitments require canonical aware clocks")
        return item.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")

    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
            default=clock,
        ).encode()
    ).hexdigest()


class ComparisonPublicIdentity(CaptureModel):
    account_id: RunId  # Visible strategy owner, never hidden benchmark or pair.
    instrument_id: InstrumentId
    currency: Annotated[str, Field(strict=True, pattern=r"^[A-Z]{3,8}$")]
    data_mode: Literal["fixture", "real"]
    binding_fingerprint: Hash

    @model_validator(mode="after")
    def isolated(self):
        subjects.require_mode(self.instrument_id, self.data_mode)
        return self


class ComparisonPublicSide(CaptureModel):
    head_revision: Counter
    head_fingerprint: Hash
    valuation_sequence: Counter
    valuation_fingerprint: Hash | None

    @model_validator(mode="after")
    def watermark(self):
        if (self.valuation_sequence == 0) != (self.valuation_fingerprint is None):
            raise ValueError("A nonzero watermark needs its own immutable report witness")
        return self


class ComparisonPublicJob(CaptureModel):
    status: JobStatus
    reason_code: ComparisonReason | None
    last_strategy_revision: Counter | None
    last_benchmark_revision: Counter | None
    last_strategy_valuation_sequence: Counter | None
    last_benchmark_valuation_sequence: Counter | None
    last_input_hash: Hash | None
    last_report_id: Hash | None
    last_checked_at: Clock | None
    next_check_at: Clock

    @model_validator(mode="after")
    def original_check(self):
        progress = [
            getattr(self, f"last_{side}_{field}")
            for side in SIDES
            for field in ("revision", "valuation_sequence")
        ]
        if self.last_checked_at is None:
            if self.status != "waiting" or any(
                value is not None
                for value in (
                    *progress,
                    self.reason_code,
                    self.last_input_hash,
                    self.last_report_id,
                )
            ):
                raise ValueError("An initial wait has no invented check")
        elif any(value is None for value in progress) or self.last_checked_at >= self.next_check_at:
            raise ValueError("A check retains four progress anchors and a future plan")
        if self.status in {"ready", "incomplete"} and (
            self.last_input_hash is None
            or self.last_report_id is None
            or self.status == "ready"
            and self.reason_code is not None
        ):
            raise ValueError("A report-producing check needs exact references and quality")
        return self


class ComparisonSourceProjection(CaptureModel):
    contract: Literal["platform-comparison-projection/v1"]
    id: Positive
    source_relation: Literal["comparison_jobs"]
    subject_reference: Hash
    captured_at: Clock
    operation: Literal["insert", "update"]
    identity: ComparisonPublicIdentity
    strategy: ComparisonPublicSide
    benchmark: ComparisonPublicSide
    before: ComparisonPublicJob | None
    after: ComparisonPublicJob

    @model_validator(mode="after")
    def original_edge(self):
        if (self.before is None) != (self.operation == "insert") or self.before == self.after:
            raise ValueError("Comparison projection preserves the actual row edge")
        for row in (self.before, self.after):
            if row is None:
                continue
            if row.last_checked_at is not None and row.last_checked_at > self.captured_at:
                raise ValueError("A check cannot be from after capture")
            for side in SIDES:
                witness = getattr(self, side)
                for field, ceiling in (
                    ("revision", witness.head_revision),
                    ("valuation_sequence", witness.valuation_sequence),
                ):
                    seen = getattr(row, f"last_{side}_{field}")
                    if seen is not None and (
                        seen > ceiling or row is self.after and seen != ceiling
                    ):
                        raise ValueError("A checked side uses its captured head and watermark")
        if self.before is not None and self.before.last_checked_at is not None:
            if (
                self.after.last_checked_at is None
                or self.after.last_checked_at < self.before.last_checked_at
            ):
                raise ValueError("A check cannot erase its original progress")
            for side in SIDES:
                for field in ("revision", "valuation_sequence"):
                    if getattr(self.after, f"last_{side}_{field}") < getattr(
                        self.before, f"last_{side}_{field}"
                    ):
                        raise ValueError("Comparison progress cannot regress")
        return self


def subject_reference(source):
    return hashlib.sha256(f"alerts/v1:account_comparison:{source.run_id}".encode()).hexdigest()


def head_fingerprint(source, side):
    witness = getattr(source.context, side)
    return _digest(
        {
            "contract": "comparison-captured-head/v1",
            "side": side,
            "identity": stable_context(source.context),
            "revision": witness.head_revision,
            "state_hash": witness.head_state_hash,
            "fact_id": witness.head_fact_id,
        }
    )


def valuation_fingerprint(source, side):
    witness = getattr(source.context, side)
    if witness.valuation_sequence == 0:
        return None
    return _digest(
        {
            "contract": "comparison-captured-watermark/v1",
            "side": side,
            "identity": stable_context(source.context),
            "report": {
                key: value
                for key, value in witness.model_dump(mode="python").items()
                if key.startswith("valuation_") and key != "valuation_block"
            },
        }
    )


def project_source(source):
    context = source.context
    return ComparisonSourceProjection(
        contract=PROJECTION_CONTRACT,
        id=source.id,
        source_relation=source.source_relation,
        subject_reference=subject_reference(source),
        captured_at=source.captured_at,
        operation=source.operation,
        identity=ComparisonPublicIdentity(
            account_id=context.strategy_account_id,
            instrument_id=context.instrument_id,
            currency=context.currency,
            data_mode=context.data_mode,
            binding_fingerprint=_digest(
                {"contract": "comparison-public-binding/v1", "identity": stable_context(context)}
            ),
        ),
        **{
            side: ComparisonPublicSide(
                head_revision=getattr(context, side).head_revision,
                head_fingerprint=head_fingerprint(source, side),
                valuation_sequence=getattr(context, side).valuation_sequence,
                valuation_fingerprint=valuation_fingerprint(source, side),
            )
            for side in SIDES
        },
        **{
            name: None
            if (row := getattr(source, name)) is None
            else ComparisonPublicJob.model_validate(
                {key: getattr(row, key) for key in ComparisonPublicJob.model_fields}
            )
            for name in ("before", "after")
        },
    )


def normal_wait(row):
    return (row.status == "waiting" and row.reason_code is None) or (
        row.status == "blocked" and row.reason_code in COMPARISON_WAIT_CODES
    )


def actual_fault(row):
    return row.status == "blocked" and row.reason_code in COMPARISON_ERROR_CODES


class ComparisonFaultReference(CaptureModel):
    origin: Literal["source", "sample"]
    source_event_id: Positive | None
    platform_event_id: Hash | None
    status: Literal["blocked", "incomplete", "sampled_notice"]
    reason_code: ComparisonReason | Literal["COMPARISON_CHECK_BLOCKED"]
    occurred_at: Clock
    strategy_revision: Counter | None
    benchmark_revision: Counter | None
    strategy_valuation_sequence: Counter | None
    benchmark_valuation_sequence: Counter | None

    @model_validator(mode="after")
    def original_fault(self):
        if (
            (self.origin == "source") != (self.source_event_id is not None)
            or (self.origin == "sample") != (self.platform_event_id is not None)
            or (self.origin == "sample") != (self.status == "sampled_notice")
            or (self.origin == "sample") != (self.reason_code == "COMPARISON_CHECK_BLOCKED")
            or self.origin == "source"
            and (
                self.status != "blocked"
                or self.reason_code in COMPARISON_WAIT_CODES
                or self.reason_code in {"COMPARISON_INCOMPLETE", "COMPARISON_REASON_UNRECOGNIZED"}
                or any(
                    getattr(self, f"{side}_{field}") is None
                    for side in SIDES
                    for field in ("revision", "valuation_sequence")
                )
            )
        ):
            raise ValueError("A fault retains its exact captured or sampled notice")
        return self


class ComparisonLegacyCheckReference(CaptureModel):
    platform_event_id: Hash
    verification: Literal["verified", "unverified"]
    reason_code: Literal["COMPARISON_REFERENCE_VERIFIED", "COMPARISON_RECOVERY_UNVERIFIED"]
    reference_kind: Literal["source_check", "platform_observation"]
    reference_at: Clock
    record_fingerprint: Hash
    source_checked_at: Clock | None
    next_check_at: Clock | None
    checked_strategy_revision: Counter | None
    checked_benchmark_revision: Counter | None
    checked_strategy_valuation_sequence: Counter | None
    checked_benchmark_valuation_sequence: Counter | None
    report_id: Hash | None

    @model_validator(mode="after")
    def exact_legacy(self):
        anchors = [
            self.source_checked_at,
            self.next_check_at,
            self.report_id,
            *[
                getattr(self, f"checked_{side}_{field}")
                for side in SIDES
                for field in ("revision", "valuation_sequence")
            ],
        ]
        if self.verification == "verified":
            if (
                self.reason_code != "COMPARISON_REFERENCE_VERIFIED"
                or any(value is None for value in anchors)
                or not self.reference_at < self.source_checked_at < self.next_check_at
            ):
                raise ValueError("Legacy checks retain their original checked anchors")
        elif (
            self.reason_code != "COMPARISON_RECOVERY_UNVERIFIED"
            or self.reference_kind != "platform_observation"
            or any(value is not None for value in anchors)
        ):
            raise ValueError("An unverified legacy check established no report")
        return self


class ComparisonPublicReportReference(CaptureModel):
    report_id: Hash
    sequence: Positive
    status: Literal["complete", "incomplete"]
    strategy_revision: Counter
    benchmark_revision: Counter
    strategy_valuation_sequence: Counter
    benchmark_valuation_sequence: Counter
    input_hash: Hash
    manifest_hash: Hash
    payload_hash: Hash
    start_at: Clock
    end_at: Clock
    known_at: Clock
    recorded_at: Clock

    @model_validator(mode="after")
    def original_times(self):
        if not self.start_at < self.end_at <= self.known_at <= self.recorded_at:
            raise ValueError("An interval retains original report clocks")
        return self


class ComparisonPointCounts(CaptureModel):
    complete: Counter
    missing: Counter
    incomplete: Counter
    invalid: Counter


class ComparisonQualitySummary(CaptureModel):
    point_count: Annotated[Positive, Field(ge=2)]  # Includes the explicit inception point.
    comparable_points: Positive
    strategy: ComparisonPointCounts
    benchmark: ComparisonPointCounts
    price_mismatch_points: Counter

    @model_validator(mode="after")
    def bounded_counts(self):
        if (
            self.comparable_points > self.point_count
            or self.price_mismatch_points > self.point_count - self.comparable_points
            or self.comparable_points + self.price_mismatch_points
            < self.strategy.complete + self.benchmark.complete - self.point_count
            or any(
                sum(getattr(self, side).model_dump().values()) != self.point_count
                or getattr(self, side).complete < self.comparable_points
                for side in SIDES
            )
        ):
            raise ValueError("Quality counts describe all original points without filling gaps")
        return self


class ComparisonVerifiedSide(ComparisonPublicSide):
    prefix_fingerprint: Hash


class ComparisonResultProof(CaptureModel):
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
    outcome: Literal["complete_report", "incomplete_report"] | None
    source_checked_at: Clock | None
    reference_change: Literal["first", "changed", "unchanged"] | None
    strategy: ComparisonVerifiedSide | None
    benchmark: ComparisonVerifiedSide | None
    report: ComparisonPublicReportReference | None
    quality: ComparisonQualitySummary | None
    verification: Literal["captured_check_reproduced_comparison_and_valuations"]

    @model_validator(mode="after")
    def exact_result(self):
        anchors = (
            self.outcome,
            self.source_checked_at,
            self.reference_change,
            self.strategy,
            self.benchmark,
            self.report,
            self.quality,
        )
        if (self.status == "verified") != (self.reason == "VERIFIED"):
            raise ValueError("Proof status and reason must agree")
        if self.status == "unverified":
            if any(value is not None for value in anchors):
                raise ValueError("Unverified results withdraw every financial anchor")
            return self
        if self.source_event_id is None or any(value is None for value in anchors):
            raise ValueError("A verified check needs all original anchors")
        complete = self.report.status == "complete"
        if (
            (self.outcome == "complete_report") != complete
            or (self.quality.comparable_points == self.quality.point_count) != complete
            or self.report.recorded_at > self.source_checked_at
            or any(
                getattr(self.report, f"{side}_revision") != getattr(self, side).head_revision
                or getattr(self.report, f"{side}_valuation_sequence")
                != getattr(self, side).valuation_sequence
                for side in SIDES
            )
        ):
            raise ValueError("Report quality and four checked anchors must be exact")
        return self


def reference_change(source):
    old = source.before.last_report_id if source.before is not None else None
    return (
        "first" if old is None else "unchanged" if old == source.after.last_report_id else "changed"
    )


class ComparisonTransitionEvidence(CaptureModel):
    source_projection: ComparisonSourceProjection
    capture_started_at: Clock
    source_fingerprint: Hash
    basis_event_id: Hash | None
    assessment: Assessment
    fault: ComparisonFaultReference | None
    legacy_check: ComparisonLegacyCheckReference | None
    historical: StrictBool
    result: ComparisonResultProof | None

    @model_validator(mode="after")
    def controlled_check(self):
        source, fault, result = self.source_projection, self.fault, self.result
        row = source.after
        with_result = self.assessment.startswith(("ready_", "incomplete_"))
        complete = self.assessment.startswith("ready_")
        if (
            source.captured_at < self.capture_started_at
            or (result is not None) != with_result
            or fault is not None
            and fault.source_event_id is not None
            and fault.source_event_id > source.id
        ):
            raise ValueError("Capture and original reference boundaries must be preserved")
        if self.assessment == "fault" and (
            fault is None
            or not actual_fault(row)
            or fault.origin != "source"
            or fault.source_event_id != source.id
        ):
            raise ValueError("Normal waiting and incomplete quality are not new execution faults")
        if self.assessment in {"waiting", "continuing"} and (
            not normal_wait(row) or (self.assessment == "waiting") != (fault is None)
        ):
            raise ValueError("Waiting retains the original fault if one exists")
        if with_result and (
            row.status != ("ready" if complete else "incomplete")
            or (result.status == "verified") != self.assessment.endswith("_verified")
        ):
            raise ValueError("Captured result state is not itself verification")
        if result is not None and result.source_event_id not in {None, source.id}:
            raise ValueError("Proof belongs to this exact source check")
        if result is not None and result.status == "verified":
            if (
                result.source_checked_at != row.last_checked_at
                or result.report.report_id != row.last_report_id
                or result.report.input_hash != row.last_input_hash
                or result.reference_change != reference_change(source)
                or (result.report.status == "complete") != complete
                or row.reason_code != (None if complete else "COMPARISON_INCOMPLETE")
            ):
                raise ValueError("A verified result binds the exact check and report")
            for side in SIDES:
                view, proof = getattr(source, side), getattr(result, side)
                if any(
                    getattr(view, key) != getattr(proof, key)
                    for key in ComparisonPublicSide.model_fields
                ):
                    raise ValueError("The proof uses captured, not current, heads and watermarks")
                for field, value in (
                    ("revision", proof.head_revision),
                    ("valuation_sequence", proof.valuation_sequence),
                ):
                    if (
                        fault is not None
                        and (minimum := getattr(fault, f"{side}_{field}")) is not None
                        and value < minimum
                    ):
                        raise ValueError("A proof cannot precede the original fault's progress")
                    if (
                        self.legacy_check is not None
                        and (minimum := getattr(self.legacy_check, f"checked_{side}_{field}"))
                        is not None
                        and value < minimum
                    ):
                        raise ValueError("A proof cannot precede the legacy check's progress")
            for at in ([fault.occurred_at] if fault is not None else []) + (
                [self.legacy_check.source_checked_at or self.legacy_check.reference_at]
                if self.legacy_check is not None
                else []
            ):
                if result.source_checked_at < at or complete and result.source_checked_at == at:
                    raise ValueError("Only a strictly later complete check can restore a fault")
        if fault is not None and fault.source_event_id == source.id:
            if (
                fault.status != row.status
                or fault.reason_code != row.reason_code
                or fault.occurred_at != row.last_checked_at
                or any(
                    getattr(fault, f"{side}_{field}") != getattr(row, f"last_{side}_{field}")
                    for side in SIDES
                    for field in ("revision", "valuation_sequence")
                )
            ):
                raise ValueError("Current faults preserve the original source fields")
        return self


def assessment_state(evidence):
    return {
        "waiting": "waiting",
        "fault": "open",
        "continuing": "waiting",
        "incomplete_verified": "waiting",
        "incomplete_unverified": "unverified",
        "ready_verified": "recovered" if evidence.fault is not None else "closed",
        "ready_unverified": "unverified",
        "source_unverified": "unverified",
    }[evidence.assessment]


def legacy_check_reference(snapshot, platform_event_id):
    check = getattr(snapshot, "comparison", None)
    if check is None:
        return None
    return ComparisonLegacyCheckReference(
        platform_event_id=platform_event_id,
        **{
            key: getattr(check, key)
            for key in ComparisonLegacyCheckReference.model_fields
            if key not in {"platform_event_id", "report_id"}
        },
        report_id=check.report.report_id if check.report is not None else None,
    )


def sampled_fault(task, platform_event_id):
    if task.reason_code == "COMPARISON_WAITING_INPUT" and task.severity == "info":
        return None
    if task.reason_code != "COMPARISON_CHECK_BLOCKED" or task.severity != "error":
        raise ValueError("A sampled notice needs its exact original closed reason")
    subject = task.comparison_job
    return ComparisonFaultReference(
        origin="sample",
        source_event_id=None,
        platform_event_id=platform_event_id,
        status="sampled_notice",
        reason_code=task.reason_code,
        occurred_at=task.occurred_at,
        **{
            f"{side}_{field}": getattr(
                getattr(subject, side),
                "current_revision" if field == "revision" else "current_valuation_sequence",
            )
            for side in SIDES
            for field in ("revision", "valuation_sequence")
        },
    )


def validate_result_progress(previous, snapshot):
    """Keep verified financial prefixes across nonverified records and ACKs."""
    if previous is None:
        return
    old, new = previous.comparison_transition.result, snapshot.comparison_transition.result
    if old is None or new is None or old.status != "verified" or new.status != "verified":
        return
    for side in SIDES:
        before, after = getattr(old, side), getattr(new, side)
        if (
            after.head_revision < before.head_revision
            or after.valuation_sequence < before.valuation_sequence
            or after.head_revision == before.head_revision
            and (
                after.head_fingerprint != before.head_fingerprint
                or after.prefix_fingerprint != before.prefix_fingerprint
            )
            or after.valuation_sequence == before.valuation_sequence
            and after.valuation_fingerprint != before.valuation_fingerprint
        ):
            raise ValueError("Verified prefixes and watermark witnesses cannot fork")


def validate_report_reuse(previous, snapshot):
    old, new = previous.comparison_transition.result, snapshot.comparison_transition.result
    if (
        old is not None
        and new is not None
        and old.status == new.status == "verified"
        and old.report.report_id == new.report.report_id
        and (old.report != new.report or old.quality != new.quality)
    ):
        raise ValueError("Reusing an immutable report cannot change its clocks or quality")


def validate_transition(previous, previous_event_id, snapshot):
    evidence = snapshot.comparison_transition
    source, fault = evidence.source_projection, evidence.fault
    if evidence.basis_event_id != previous_event_id:
        raise ValueError("A comparison edge advances the actual platform head")
    if previous is None:
        if (
            evidence.assessment
            not in {
                "waiting",
                "fault",
                "incomplete_verified",
                "incomplete_unverified",
                "source_unverified",
            }
            or evidence.legacy_check is not None
            or fault is not None
            and (fault.origin != "source" or fault.source_event_id != source.id)
        ):
            raise ValueError("A first notice cannot invent earlier recovery or failure")
        return
    if isinstance(previous, ComparisonTransitionSnapshot):
        prior = previous.comparison_transition
        old = prior.source_projection
        if (
            source.id <= old.id
            or source.operation != "update"
            or source.before != old.after
            or source.identity != old.identity
            or source.subject_reference != old.subject_reference
            or source.captured_at < old.captured_at
            or evidence.capture_started_at != prior.capture_started_at
            or evidence.legacy_check != prior.legacy_check
            or prior.historical
            and not evidence.historical
            or prior.fault is not None
            and (fault is None or fault.occurred_at < prior.fault.occurred_at)
            or fault != prior.fault
            and (fault is None or fault.origin != "source" or fault.source_event_id != source.id)
        ):
            raise ValueError("Comparison history cannot erase identity or original references")
        for side in SIDES:
            before, after = getattr(old, side), getattr(source, side)
            if (
                after.head_revision < before.head_revision
                or after.valuation_sequence < before.valuation_sequence
                or after.head_revision == before.head_revision
                and after.head_fingerprint != before.head_fingerprint
                or after.valuation_sequence == before.valuation_sequence
                and after.valuation_fingerprint != before.valuation_fingerprint
            ):
                raise ValueError("Captured side progress cannot regress or fork")
        validate_result_progress(previous, snapshot)
        validate_report_reuse(previous, snapshot)
        return
    legacy = legacy_check_reference(previous, previous_event_id)
    if legacy is not None:
        check = previous.comparison
        if (
            (check.object_id, check.currency)
            != (source.identity.account_id, source.identity.currency)
            or evidence.legacy_check != legacy
            or fault is not None
            and (
                fault.origin != "source"
                or fault.source_event_id != source.id
                or fault.occurred_at < (legacy.source_checked_at or legacy.reference_at)
            )
        ):
            raise ValueError("Legacy checks retain their exact public reference")
        return
    task = previous.task
    subject = task.comparison_job if task is not None else None
    if (
        task is None
        or task.kind != "account_comparison"
        or subject is None
        or (task.object_id, task.instrument_id, subject.account_id, subject.currency)
        != (
            source.identity.account_id,
            source.identity.instrument_id,
            source.identity.account_id,
            source.identity.currency,
        )
        or evidence.legacy_check is not None
    ):
        raise ValueError("A comparison source cannot adopt an unrelated sampled notice")
    expected = sampled_fault(task, previous_event_id)
    if fault is not None and fault.origin == "source" and fault.source_event_id == source.id:
        if expected is not None and fault.occurred_at < expected.occurred_at:
            raise ValueError("An older fault cannot replace the sampled fault")
    elif fault != expected:
        raise ValueError("A sampled fault or wait retains its original semantics")


class ComparisonTransitionSnapshot(CaptureModel):
    contract: Literal["platform-comparison-transition/v1"]
    comparison_transition: ComparisonTransitionEvidence

    @property
    def task(self):
        return None

    @property
    def scan(self):
        return None

    @property
    def monitor(self):
        return None
