"""Public per-window history, not a promise of fills, causality or permission."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from laicai.execution import subjects
from laicai.platform.decision_source_contract import (
    ACTIVE,
    DECISION_ERROR_CODES,
    DECISION_WAIT_CODES,
    NO_TRADE_REASONS,
    TERMINAL,
    Clock,
    DecisionReason,
    JobStatus,
    stable_context,
)
from laicai.platform.task_source_contract import (
    CaptureModel,
    Hash,
    InstrumentId,
    Positive,
    RunId,
)

CONTRACT = "platform-decision-transition/v1"
PROJECTION_CONTRACT = "platform-decision-projection/v1"
Assessment = Literal[
    "waiting",
    "continuing",
    "fault",
    "terminal_verified",
    "terminal_unverified",
    "source_unverified",
]
NoticeCode = Literal[
    "DECISION_WAITING_INPUT",
    "DECISION_CHECK_BLOCKED",
    "DECISION_WINDOW_OVERDUE",
    "DECISION_WINDOW_MISSED",
    "DECISION_NEXT_COVERAGE_MISSING",
]


def _digest(value):
    def clock(item):
        if not isinstance(item, datetime) or item.utcoffset() is None:
            raise ValueError("Public commitments require aware clocks")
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


def subject_reference(source):
    return hashlib.sha256(f"alerts/v1:decision_window:{source.run_id}".encode()).hexdigest()


def state_fingerprint(source, *, revision=None, state_hash=None, fact_id=None):
    context = source.context
    return _digest(
        {
            "contract": "platform-decision-prefix-state/v1",
            "binding": stable_context(context),
            "revision": context.prefix_revision if revision is None else revision,
            "state_hash": context.prefix_state_hash if state_hash is None else state_hash,
            "fact_id": context.prefix_fact_id if fact_id is None else fact_id,
        }
    )


def order_fingerprint(source, order_id):
    if order_id is None:
        return None
    return _digest(
        {
            "contract": "platform-decision-order-reference/v1",
            "binding": stable_context(source.context),
            "order_id": order_id,
        }
    )


def submit_fingerprint(source, fact_id):
    return _digest(
        {
            "contract": "platform-decision-submit-reference/v1",
            "binding": stable_context(source.context),
            "fact_id": fact_id,
        }
    )


def no_trade_fingerprint(source):
    anchor = source.context.no_trade
    if anchor is None:
        return None
    return _digest(
        {
            "contract": "platform-decision-no-trade-reference/v1",
            "binding": stable_context(source.context),
            "anchor": anchor.model_dump(mode="python"),
        }
    )


class DecisionPublicIdentity(CaptureModel):
    account_id: RunId
    release_id: RunId
    instrument_id: InstrumentId
    currency: Annotated[str, Field(strict=True, pattern=r"^[A-Z]{3,8}$")]
    data_mode: Literal["fixture", "real"]
    binding_fingerprint: Hash
    window_fingerprint: Hash
    resume_fingerprint: Hash
    resume_revision: Positive
    resume_processed_at: Clock
    created_at: Clock
    decision_close: Clock
    window_start: Clock
    window_end: Clock
    opens_at: Clock
    execution_closes_at: Clock

    @model_validator(mode="after")
    def original_opportunity(self):
        subjects.require_mode(self.instrument_id, self.data_mode)
        if not (
            self.resume_processed_at
            <= self.created_at
            < self.decision_close
            <= self.window_start
            < self.window_end
            <= self.opens_at
            < self.execution_closes_at
        ):
            raise ValueError("A window retains its original isolated opportunity")
        return self


class DecisionPublicPrefix(CaptureModel):
    revision: Positive
    state_fingerprint: Hash


class DecisionVerifiedPrefix(DecisionPublicPrefix):
    prefix_fingerprint: Hash


class DecisionPublicNoTrade(CaptureModel):
    reference_fingerprint: Hash
    sequence: Positive
    account_revision: Positive
    consumed_at: Clock


class DecisionPublicWindow(CaptureModel):
    status: JobStatus
    reason_code: DecisionReason | None
    successor_reason_code: Literal["NEXT_COVERAGE_MISSING"] | None
    last_checked_at: Clock | None
    next_check_at: Clock | None
    order_fingerprint: Hash | None

    @model_validator(mode="after")
    def recorded_state(self):
        if (self.status == "submitted") != (self.order_fingerprint is not None):
            raise ValueError("Only recorded submissions carry an order commitment")
        if self.status in TERMINAL and (
            self.last_checked_at is None or self.next_check_at is not None
        ):
            raise ValueError("Terminal checks cannot schedule a retry of the old opportunity")
        if self.status in ACTIVE and (
            self.next_check_at is None
            or self.last_checked_at is not None
            and self.next_check_at <= self.last_checked_at
            or self.last_checked_at is None
            and (self.status != "waiting" or self.reason_code is not None)
        ):
            raise ValueError("Active checks preserve their recorded retry")
        if (
            self.status == "submitted"
            and self.reason_code is not None
            or (self.status == "no_trade" and self.reason_code not in NO_TRADE_REASONS)
        ):
            raise ValueError("A consumed opportunity is not a diagnostic failure")
        if self.successor_reason_code is not None and self.status not in {
            "submitted",
            "no_trade",
            "missed",
        }:
            raise ValueError("Successor gaps do not replace an original outcome")
        return self


class DecisionSourceProjection(CaptureModel):
    contract: Literal["platform-decision-projection/v1"]
    id: Positive
    source_relation: Literal["decision_windows"]
    subject_reference: Hash
    captured_at: Clock
    operation: Literal["insert", "update"]
    identity: DecisionPublicIdentity
    prefix: DecisionPublicPrefix
    no_trade: DecisionPublicNoTrade | None
    before: DecisionPublicWindow | None
    after: DecisionPublicWindow

    @model_validator(mode="after")
    def original_edge(self):
        identity = self.identity
        if (
            (self.before is None) != (self.operation == "insert")
            or self.before == self.after
            or identity.created_at > self.captured_at
            or self.prefix.revision < identity.resume_revision
            or (self.after.status == "no_trade") != (self.no_trade is not None)
        ):
            raise ValueError("A public edge preserves its source and registered prefix")
        for row in (self.before, self.after):
            if row is None:
                continue
            checked, planned = row.last_checked_at, row.next_check_at
            if checked is not None and not identity.created_at <= checked <= self.captured_at:
                raise ValueError("Checks retain their own source clock")
            if row.status in ACTIVE and (
                not identity.window_start <= planned <= identity.window_end
                or checked is None
                and planned != identity.window_start
                or checked is not None
                and checked >= identity.window_end
            ):
                raise ValueError("An active retry cannot extend the original opportunity")
            if row.status in {"submitted", "no_trade", "missed"} and (
                checked < identity.window_start
            ):
                raise ValueError("A consumption or missed check cannot precede the start")
            if (
                row.status == "missed"
                and row.reason_code in {"WINDOW_EXPIRED", "DECISION_WINDOW_EXPIRED"}
                and checked < identity.window_end
            ):
                raise ValueError("Deadline expiry cannot predate the original end")
        if self.no_trade is not None and (
            not identity.resume_revision <= self.no_trade.account_revision <= self.prefix.revision
            or not identity.window_start <= self.no_trade.consumed_at < identity.window_end
            or self.no_trade.consumed_at > self.after.last_checked_at
        ):
            raise ValueError("A receipt retains its original, not recheck, consumption time")
        if self.before is not None:
            old, new = self.before, self.after
            if old.last_checked_at is not None and (
                new.last_checked_at is None or new.last_checked_at < old.last_checked_at
            ):
                raise ValueError("Checks cannot regress")
            if old.status in TERMINAL and (
                new.status != old.status
                or new.reason_code != old.reason_code
                or new.order_fingerprint != old.order_fingerprint
                or new.last_checked_at != old.last_checked_at
                or old.successor_reason_code is not None
                and new.successor_reason_code != old.successor_reason_code
            ):
                raise ValueError("A terminal outcome cannot be rewritten")
        return self


def project_source(source):
    context = source.context
    binding = stable_context(context)
    identity = DecisionPublicIdentity(
        **{
            key: getattr(context, key)
            for key in (
                "account_id",
                "release_id",
                "instrument_id",
                "currency",
                "data_mode",
                "resume_revision",
                "resume_processed_at",
                "created_at",
                "decision_close",
                "window_start",
                "window_end",
                "opens_at",
                "execution_closes_at",
            )
        },
        binding_fingerprint=_digest(
            {
                "contract": "platform-decision-account-binding/v1",
                "account_id": context.account_id,
                "binding_hash": context.binding_hash,
            }
        ),
        window_fingerprint=_digest({"contract": "platform-decision-window-binding/v1", **binding}),
        resume_fingerprint=_digest(
            {
                "contract": "platform-decision-epoch/v1",
                "account_id": context.account_id,
                "resume_fact_id": context.resume_fact_id,
            }
        ),
    )
    return DecisionSourceProjection(
        contract=PROJECTION_CONTRACT,
        id=source.id,
        source_relation="decision_windows",
        subject_reference=subject_reference(source),
        captured_at=source.captured_at,
        operation=source.operation,
        identity=identity,
        prefix=DecisionPublicPrefix(
            revision=context.prefix_revision,
            state_fingerprint=state_fingerprint(source),
        ),
        no_trade=None
        if context.no_trade is None
        else DecisionPublicNoTrade(
            reference_fingerprint=no_trade_fingerprint(source),
            sequence=context.no_trade.sequence,
            account_revision=context.no_trade.account_revision,
            consumed_at=context.no_trade.consumed_at,
        ),
        **{
            name: None
            if (row := getattr(source, name)) is None
            else DecisionPublicWindow(
                **{
                    key: getattr(row, key)
                    for key in DecisionPublicWindow.model_fields
                    if key != "order_fingerprint"
                },
                order_fingerprint=order_fingerprint(source, row.order_id),
            )
            for name in ("before", "after")
        },
    )


def normal_wait(row):
    return (
        row.status == "waiting"
        and row.reason_code is None
        or (
            row.status == "waiting_input"
            and row.reason_code == "REGISTERED_FORMAL_OBSERVATION_REQUIRED"
        )
        or row.status == "blocked"
        and row.reason_code in DECISION_WAIT_CODES - {"REGISTERED_FORMAL_OBSERVATION_REQUIRED"}
    )


def actual_fault(row):
    return row.status == "blocked" and row.reason_code in DECISION_ERROR_CODES


class DecisionFaultReference(CaptureModel):
    origin: Literal["source", "sample"]
    source_event_id: Positive | None
    platform_event_id: Hash | None
    reason_code: DecisionReason | Literal["DECISION_CHECK_BLOCKED"]
    occurred_at: Clock

    @model_validator(mode="after")
    def recorded_fault(self):
        if (
            (self.origin == "source") != (self.source_event_id is not None)
            or (self.origin == "sample") != (self.platform_event_id is not None)
            or self.origin == "source"
            and self.reason_code not in DECISION_ERROR_CODES
            or self.origin == "sample"
            and self.reason_code != "DECISION_CHECK_BLOCKED"
        ):
            raise ValueError("Only a recorded fault, never derived overdue, is a fault")
        return self


class DecisionMissedReference(CaptureModel):
    origin: Literal["source", "sample"]
    source_event_id: Positive | None
    platform_event_id: Hash | None
    reason_code: DecisionReason | Literal["DECISION_WINDOW_MISSED"] | None
    occurred_at: Clock

    @model_validator(mode="after")
    def recorded_missed(self):
        if (
            (self.origin == "source") != (self.source_event_id is not None)
            or (self.origin == "sample") != (self.platform_event_id is not None)
            or self.origin == "sample"
            and self.reason_code != "DECISION_WINDOW_MISSED"
        ):
            raise ValueError("Historical missed retains its exact recorded reference")
        return self


class DecisionLegacyNotice(CaptureModel):
    platform_event_id: Hash
    reason_code: NoticeCode
    source_status: Literal["waiting", "waiting_input", "blocked", "missed", "submitted", "no_trade"]
    occurred_at: Clock
    source_checked_at: Clock | None
    record_fingerprint: Hash


class DecisionFinancialReference(CaptureModel):
    kind: Literal["submit_fact", "no_trade_receipt"]
    reference_fingerprint: Hash
    original_revision: Positive
    original_processed_at: Clock
    receipt_sequence: Positive | None
    order_fingerprint: Hash | None

    @model_validator(mode="after")
    def distinct_consumption(self):
        if (self.kind == "no_trade_receipt") != (self.receipt_sequence is not None) or (
            self.kind == "submit_fact"
        ) != (self.order_fingerprint is not None):
            raise ValueError("Receipt and submission references are distinct")
        return self


class DecisionResultProof(CaptureModel):
    status: Literal["verified", "unverified"]
    reason: Literal[
        "VERIFIED",
        "MISSING_REFERENCE",
        "IDENTITY_MISMATCH",
        "HASH_MISMATCH",
        "SOURCE_UNRECOGNIZED",
        "PREFIX_UNAVAILABLE",
        "INPUT_UNVERIFIED",
        "RUNTIME_UNAVAILABLE",
        "CHECK_NOT_AFTER_REFERENCE",
    ]
    source_event_id: Positive | None
    outcome: Literal["submitted", "no_trade", "missed", "superseded"] | None
    source_checked_at: Clock | None
    verification: (
        Literal[
            "submit_fact_and_command",
            "no_trade_receipt_and_command",
            "captured_terminal_and_binding",
        ]
        | None
    )
    prefix: DecisionVerifiedPrefix | None
    reference: DecisionFinancialReference | None

    @model_validator(mode="after")
    def exact_scope(self):
        if (self.status == "verified") != (self.reason == "VERIFIED"):
            raise ValueError("Verification and reason must agree")
        anchors = (self.outcome, self.source_checked_at, self.verification, self.prefix)
        if self.status == "unverified":
            if any(value is not None for value in (*anchors, self.reference)):
                raise ValueError("Unverified checks withdraw all result anchors")
            return self
        if self.source_event_id is None or any(value is None for value in anchors):
            raise ValueError("A verified outcome needs its exact source and prefix")
        expected = {
            "submitted": "submit_fact_and_command",
            "no_trade": "no_trade_receipt_and_command",
            "missed": "captured_terminal_and_binding",
            "superseded": "captured_terminal_and_binding",
        }[self.outcome]
        if self.verification != expected or (self.reference is not None) != (
            self.outcome in {"submitted", "no_trade"}
        ):
            raise ValueError("Captured diagnosis must not claim financial consumption proof")
        if self.reference is not None and (
            self.reference.kind
            != ("submit_fact" if self.outcome == "submitted" else "no_trade_receipt")
            or self.reference.original_revision > self.prefix.revision
            or self.reference.original_processed_at > self.source_checked_at
        ):
            raise ValueError("A result retains its own original financial reference")
        return self


class DecisionTransitionEvidence(CaptureModel):
    source_projection: DecisionSourceProjection
    capture_started_at: Clock
    source_fingerprint: Hash
    basis_event_id: Hash | None
    assessment: Assessment
    fault: DecisionFaultReference | None
    missed: DecisionMissedReference | None
    legacy_notice: DecisionLegacyNotice | None
    historical: StrictBool
    result: DecisionResultProof | None

    @model_validator(mode="after")
    def recorded_window(self):
        source, result = self.source_projection, self.result
        row, identity = source.after, source.identity
        terminal = self.assessment.startswith("terminal_")
        if source.captured_at < self.capture_started_at or (result is not None) != terminal:
            raise ValueError("Window proof belongs to the installed source capture")
        if (
            self.legacy_notice is not None
            and self.assessment != "source_unverified"
            and (
                row.last_checked_at is None
                or row.last_checked_at
                < max(
                    self.legacy_notice.occurred_at,
                    self.legacy_notice.source_checked_at or self.legacy_notice.occurred_at,
                )
            )
        ):
            raise ValueError("An older captured edge cannot supersede a later sampled notice")
        if (
            self.legacy_notice is not None
            and self.assessment != "source_unverified"
            and (
                self.legacy_notice.source_status in TERMINAL
                and row.status != self.legacy_notice.source_status
            )
        ):
            raise ValueError("A sampled terminal cannot be undone by an earlier active edge")
        for reference in (self.fault, self.missed):
            if reference is not None and (
                reference.source_event_id is not None
                and reference.source_event_id > source.id
                or reference.occurred_at > source.captured_at
            ):
                raise ValueError("A later source cannot become an earlier original reference")
        if self.missed is not None and not self.historical:
            raise ValueError("Historical missed cannot be cleared by ACK or a new window")
        if row.successor_reason_code is not None and not self.historical:
            raise ValueError("An original terminal successor gap remains historical")
        if (
            self.missed is not None
            and self.assessment != "source_unverified"
            and (row.status != "missed" or self.missed.occurred_at != row.last_checked_at)
        ):
            raise ValueError("Another terminal outcome cannot recover recorded missed history")
        if (
            self.missed is not None
            and self.missed.origin == "source"
            and (self.missed.source_event_id == source.id)
            and (
                row.status != "missed"
                or self.missed.reason_code != row.reason_code
                or self.missed.occurred_at != row.last_checked_at
            )
        ):
            raise ValueError("A new missed marker binds this exact captured diagnosis")
        if (
            row.status == "missed"
            and self.assessment != "source_unverified"
            and self.missed is None
        ):
            raise ValueError("A recorded missed outcome retains its history marker")
        if self.assessment == "fault" and (
            not actual_fault(row)
            or self.fault is None
            or self.fault.origin != "source"
            or self.fault.source_event_id != source.id
            or self.fault.occurred_at != row.last_checked_at
            or self.fault.reason_code != row.reason_code
        ):
            raise ValueError("Only the exact captured fault is a new fault")
        if (
            self.fault is not None
            and self.fault.origin == "source"
            and (self.fault.source_event_id == source.id)
            and (
                not actual_fault(row)
                or self.fault.reason_code != row.reason_code
                or self.fault.occurred_at != row.last_checked_at
            )
        ):
            raise ValueError("A terminal edge cannot invent its own earlier original fault")
        if self.assessment in {"waiting", "continuing"} and (
            not normal_wait(row) or (self.assessment == "waiting") != (self.fault is None)
        ):
            raise ValueError("Normal waiting never invents recovery")
        if terminal and (
            row.status not in TERMINAL
            or (result.status == "verified") != (self.assessment == "terminal_verified")
            or result.source_event_id not in {None, source.id}
        ):
            raise ValueError("Terminal status is not itself result verification")
        if result is not None and result.status == "verified":
            if (
                result.outcome != row.status
                or result.source_checked_at != row.last_checked_at
                or any(
                    getattr(result.prefix, key) != getattr(source.prefix, key)
                    for key in DecisionPublicPrefix.model_fields
                )
            ):
                raise ValueError("Proof must use the captured registered prefix and check")
            reference = result.reference
            if reference is not None and not (
                identity.window_start <= reference.original_processed_at < identity.window_end
            ):
                raise ValueError("Original consumption, not a later repair, must be in-window")
            if row.status == "submitted" and reference.order_fingerprint != row.order_fingerprint:
                raise ValueError("Submission proof must retain the original order commitment")
            if row.status == "no_trade" and (
                reference.reference_fingerprint != source.no_trade.reference_fingerprint
                or reference.receipt_sequence != source.no_trade.sequence
                or reference.original_revision != source.no_trade.account_revision
                or reference.original_processed_at != source.no_trade.consumed_at
            ):
                raise ValueError("No-trade proof cannot borrow a different or later receipt")
            if (
                row.status in {"submitted", "no_trade"}
                and self.fault is not None
                and (result.source_checked_at <= self.fault.occurred_at)
            ):
                raise ValueError("A consumed result must be checked after the original fault")
        return self


class DecisionTransitionSnapshot(CaptureModel):
    contract: Literal["platform-decision-transition/v1"]
    decision_transition: DecisionTransitionEvidence

    @property
    def task(self):
        return None

    @property
    def scan(self):
        return None

    @property
    def monitor(self):
        return None


def assessment_state(evidence):
    if evidence.assessment == "source_unverified" or evidence.assessment == "terminal_unverified":
        return "unverified"
    if evidence.assessment == "fault":
        return "open"
    if evidence.assessment in {"waiting", "continuing"}:
        return "waiting"
    row = evidence.source_projection.after
    if (
        evidence.missed is not None
        or row.status == "missed"
        or row.successor_reason_code is not None
        or evidence.legacy_notice is not None
        and evidence.legacy_notice.reason_code == "DECISION_NEXT_COVERAGE_MISSING"
    ):
        return "open"
    if row.status == "superseded":
        return "closed"
    return "recovered" if evidence.fault is not None else "closed"


def validate_link(previous, current):
    old, new = previous.source_projection, current.source_projection
    if (
        old.identity != new.identity
        or old.subject_reference != new.subject_reference
        or old.id >= new.id
        or old.captured_at > new.captured_at
        or new.operation != "update"
        or new.before != old.after
        or new.prefix.revision < old.prefix.revision
        or new.prefix.revision == old.prefix.revision
        and new.prefix.state_fingerprint != old.prefix.state_fingerprint
        or previous.capture_started_at != current.capture_started_at
        or previous.historical
        and not current.historical
        or previous.missed is not None
        and previous.missed != current.missed
        or previous.missed is None
        and current.missed is not None
        and (current.missed.origin != "source" or current.missed.source_event_id != new.id)
        or current.historical
        and not previous.historical
        and current.missed is None
        and new.after.successor_reason_code is None
        or previous.fault is not None
        and current.fault is not None
        and current.fault.occurred_at < previous.fault.occurred_at
    ):
        raise ValueError("Window history must retain its exact original stream")
    if current.assessment != "fault" and previous.fault != current.fault:
        raise ValueError("Waiting or terminal checks cannot erase the original fault")
    if previous.legacy_notice is not None and previous.legacy_notice != current.legacy_notice:
        raise ValueError("A captured source cannot relabel an older sampled notice")


def validate_result_progress(previous, current):
    if previous is None:
        return
    previous, current = previous.decision_transition, current.decision_transition
    before, after = previous.result, current.result
    if before is None or after is None or before.status != "verified" or after.status != "verified":
        return
    if (
        after.prefix.revision < before.prefix.revision
        or after.prefix.revision == before.prefix.revision
        and after.prefix != before.prefix
        or before.reference is not None
        and before.reference != after.reference
    ):
        raise ValueError("Verified prefixes and the old window's consumed result are immutable")


def legacy_notice(snapshot, platform_event_id):
    task = getattr(snapshot, "task", None)
    if task is None or task.kind != "decision_window" or task.decision_window is None:
        raise ValueError("A sampled window notice requires its original subject")
    return DecisionLegacyNotice(
        platform_event_id=platform_event_id,
        reason_code=task.reason_code,
        source_status=task.source_status,
        occurred_at=task.occurred_at,
        source_checked_at=task.decision_window.last_checked_at,
        record_fingerprint=_digest(task.model_dump(mode="json")),
    )


def sampled_fault(task, platform_event_id):
    if task.reason_code != "DECISION_CHECK_BLOCKED":
        return None
    return DecisionFaultReference(
        origin="sample",
        source_event_id=None,
        platform_event_id=platform_event_id,
        reason_code="DECISION_CHECK_BLOCKED",
        occurred_at=task.occurred_at,
    )


def sampled_missed(task, platform_event_id):
    if task.reason_code != "DECISION_WINDOW_MISSED":
        return None
    return DecisionMissedReference(
        origin="sample",
        source_event_id=None,
        platform_event_id=platform_event_id,
        reason_code="DECISION_WINDOW_MISSED",
        occurred_at=task.occurred_at,
    )


def validate_transition(previous, previous_event_id, snapshot):
    current = snapshot.decision_transition
    source = current.source_projection
    if current.basis_event_id != previous_event_id:
        raise ValueError("A source edge advances the actual platform head")
    if previous is None:
        if current.legacy_notice is not None or any(
            ref is not None and (ref.origin != "source" or ref.source_event_id != source.id)
            for ref in (current.fault, current.missed)
        ):
            raise ValueError("A first source cannot invent an earlier fault or missed notice")
        if current.historical != (
            current.missed is not None or source.after.successor_reason_code is not None
        ):
            raise ValueError("A first source cannot invent an unrecorded historical marker")
        return
    if isinstance(previous, DecisionTransitionSnapshot):
        validate_link(previous.decision_transition, current)
        validate_result_progress(previous, snapshot)
        return
    task = getattr(previous, "task", None)
    notice = legacy_notice(previous, previous_event_id)
    subject, identity = task.decision_window, source.identity
    if (
        task.id != source.subject_reference
        or task.object_id != identity.account_id
        or task.instrument_id != identity.instrument_id
        or subject.account_id != identity.account_id
        or subject.release_id != identity.release_id
        or _digest(
            {
                "contract": "platform-decision-epoch/v1",
                "account_id": subject.account_id,
                "resume_fact_id": subject.resume_fact_id,
            }
        )
        != identity.resume_fingerprint
        or any(
            getattr(subject, key) != getattr(identity, key)
            for key in (
                "decision_close",
                "window_start",
                "window_end",
                "opens_at",
                "execution_closes_at",
            )
        )
        or current.legacy_notice != notice
        or (subject.successor_missing or task.source_status == "missed")
        and not current.historical
        or current.historical
        and not (
            subject.successor_missing
            or task.source_status == "missed"
            or current.missed is not None
            or source.after.successor_reason_code is not None
        )
    ):
        raise ValueError("A window source cannot adopt an unrelated sampled notice")
    expected_fault, expected_missed = (
        sampled_fault(task, previous_event_id),
        sampled_missed(task, previous_event_id),
    )
    if current.fault != expected_fault and (
        current.fault is None
        or current.fault.origin != "source"
        or current.fault.source_event_id != source.id
        or expected_fault is not None
        and current.fault.occurred_at < expected_fault.occurred_at
    ):
        raise ValueError("Original sampled faults cannot be erased or slid backwards")
    if current.missed != expected_missed and (
        expected_missed is not None
        or current.missed is None
        or current.missed.origin != "source"
        or current.missed.source_event_id != source.id
    ):
        raise ValueError("Original sampled missed history cannot be erased")
