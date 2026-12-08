"""Confirmation-family adapter for the single atomic source delivery transaction."""

from hashlib import sha256

from laicai.platform.confirmation_source_contract import (
    ConfirmationAttemptState,
    ConfirmationSourceEvent,
    source_fingerprint,
)
from laicai.platform.confirmation_source_results import prove_confirmation_result
from laicai.platform.confirmation_transition_contract import (
    FAULT_STATUSES,
    ConfirmationFaultReference,
    ConfirmationResultProof,
    ConfirmationTransitionEvidence,
    ConfirmationTransitionSnapshot,
    assessment_state,
    project_source,
    projection_occurred_at,
)
from laicai.platform.incident_contract import IncidentError, binding_id, event_id
from laicai.platform.incident_models import PlatformIncidentEvent
from laicai.platform.incident_schemas import Finding, IncidentBinding

DELIVERY_CONTRACT = "platform-task-delivery/v2"
ERROR = "TASK_SOURCE_DELIVERY_UNAVAILABLE"
ORDER_ERROR = "TASK_SOURCE_DELIVERY_ORDER_INVALID"


def binding(source):
    return IncidentBinding(
        source_scope=source.context.data_mode,
        source_type="task",
        source_key="order_confirmation",
        source_id=sha256(f"alerts/v1:order_confirmation:{source.run_id}".encode()).hexdigest(),
        instrument_id=source.context.instrument_id,
    )


def row_key(source):
    return source.source_relation, (
        source.after.number if isinstance(source.after, ConfirmationAttemptState) else None
    )


def check_edge(prefix, source):
    if any(
        not isinstance(item, ConfirmationSourceEvent)
        or item.run_id != source.run_id
        or item.context != source.context
        or item.id >= source.id
        or item.captured_at > source.captured_at
        for item in prefix
    ):
        raise IncidentError(ORDER_ERROR)
    prior = next((item for item in reversed(prefix) if row_key(item) == row_key(source)), None)
    if prior is not None and (source.operation != "update" or source.before != prior.after):
        raise IncidentError(ORDER_ERROR)
    if source.before is not None:
        before = project_source(source).before
        after = project_source(source).after
        old = (
            before.finished_at or before.started_at or before.queued_at
            if (isinstance(source.after, ConfirmationAttemptState))
            else before.updated_at
        )
        new = (
            after.finished_at or after.started_at or after.queued_at
            if (isinstance(source.after, ConfirmationAttemptState))
            else after.updated_at
        )
        if new < old:
            raise IncidentError(ORDER_ERROR)


def _fault(source):
    row = source.after
    if row.status not in FAULT_STATUSES or (row.status == "retry_wait" and row.reason_code is None):
        return None
    return ConfirmationFaultReference(
        origin="source",
        source_event_id=source.id,
        platform_event_id=None,
        status=row.status,
        reason_code=row.reason_code,
        attempt=row.number if isinstance(row, ConfirmationAttemptState) else row.attempt,
        occurred_at=projection_occurred_at(project_source(source)),
    )


def _previous_fault(previous):
    if previous is None:
        return None
    snapshot = previous.snapshot
    if isinstance(snapshot, ConfirmationTransitionSnapshot):
        return snapshot.confirmation_transition.fault
    task = snapshot.task
    if task is None or task.kind != "order_confirmation":
        raise IncidentError(ORDER_ERROR)
    # This old information-only waiting notice never asserted a failure.
    if task.reason_code == "CONFIRMATION_WAITING_EVIDENCE" and task.severity == "info":
        return None
    return ConfirmationFaultReference(
        origin="sample",
        source_event_id=None,
        platform_event_id=previous.event_id,
        status="sampled_notice",
        reason_code=task.reason_code,
        attempt=task.attempt,
        occurred_at=task.occurred_at,
    )


def finding(session, source, prefix, previous, *, started, checked):
    projection = project_source(source)
    row = source.after
    prior_fault, current_fault = _previous_fault(previous), _fault(source)
    fault = current_fault or prior_fault
    result = None
    latest_run = next(
        (item for item in reversed(prefix) if item.source_relation == "confirmation_runs"), None
    )
    if (
        isinstance(row, ConfirmationAttemptState)
        and latest_run is not None
        and row.number < latest_run.after.attempt
    ):
        fault, assessment = prior_fault, "source_unverified"
    elif (
        prior_fault is not None
        and current_fault is not None
        and (current_fault.occurred_at < prior_fault.occurred_at)
    ):
        fault, assessment = prior_fault, "source_unverified"
    elif row.reason_code == "TASK_REASON_UNRECOGNIZED":
        assessment = "source_unverified"
    elif current_fault is not None:
        assessment = (
            "source_unverified" if row.reason_code == "TASK_REASON_UNRECOGNIZED" else "fault"
        )
    elif (
        fault is None
        and previous is None
        and row.status
        in {
            "waiting",
            "queued",
            "running",
            "succeeded",
        }
        and row.reason_code != "TASK_REASON_UNRECOGNIZED"
    ):
        return None  # Healthy baselines do not create an incident or a fictitious fault.
    elif fault is not None and projection_occurred_at(projection) < fault.occurred_at:
        assessment = "source_unverified"
    elif row.status == "succeeded":
        result = prove_confirmation_result(
            session,
            [*prefix, source],
            fault=fault,
            checked_at=checked,
        )
        number = row.number if isinstance(row, ConfirmationAttemptState) else row.attempt
        if result.status == "verified" and (
            source.id not in {result.run_source_event_id, result.attempt_source_event_id}
            or result.command_key != f"confirm:{source.run_id}:{number}"
            or row.reason_code is not None
        ):
            # A valid newer pair is not proof that this late older edge completed.
            result = ConfirmationResultProof(
                status="unverified",
                reason="ATTEMPT_UNCONFIRMED",
                outcome=None,
                run_source_event_id=result.run_source_event_id,
                attempt_source_event_id=result.attempt_source_event_id,
                command_key=None,
                response_revision=None,
                response_state_hash=None,
                prefix_fingerprint=None,
                confirmation_reference=None,
                verification="immutable_command_and_replayed_prefix",
            )
        assessment = "success_verified" if result.status == "verified" else "success_unverified"
    elif row.status in {"waiting", "queued", "running", "waiting_evidence", "retry_wait"}:
        assessment = "continuing" if fault is not None else "waiting"
    else:
        assessment = "source_unverified"
    evidence = ConfirmationTransitionEvidence(
        source_projection=projection,
        capture_started_at=started,
        source_fingerprint=source_fingerprint(source),
        basis_event_id=previous.event_id if previous is not None else None,
        assessment=assessment,
        fault=fault,
        historical=bool(previous is not None and previous.history_terminal),
        result=result,
    )
    return Finding(
        binding=binding(source),
        state=assessment_state(evidence),
        source_occurred_at=projection_occurred_at(projection),
        snapshot=ConfirmationTransitionSnapshot(
            contract="platform-confirmation-transition/v1",
            confirmation_transition=evidence,
        ),
    )


def validate_receipt(session, receipt, source, *, started, checked):
    from laicai.platform.incident_store import _event_copy

    if (
        receipt.contract != DELIVERY_CONTRACT
        or receipt.source_event_id != source.id
        or receipt.source_fingerprint != source_fingerprint(source)
        or not source.captured_at <= receipt.recorded_at <= checked
        or receipt.outcome not in {"ignored", "observed"}
    ):
        raise IncidentError(ERROR)
    if receipt.outcome == "ignored":
        if (
            receipt.incident_id is not None
            or receipt.event_id is not None
            or _fault(source) is not None
            or source.after.status not in {"waiting", "queued", "running", "succeeded"}
            or source.after.reason_code == "TASK_REASON_UNRECOGNIZED"
        ):
            raise IncidentError(ERROR)
        return
    row = session.get(PlatformIncidentEvent, receipt.event_id)
    if row is None or receipt.incident_id != binding_id(binding(source)):
        raise IncidentError(ERROR)
    row = _event_copy(row)
    # The shared store already verifies the complete stream/event hash. Keep a
    # direct exact source-to-public projection check for every receipt-backed row.
    snapshot = ConfirmationTransitionSnapshot.model_validate(row.snapshot)
    evidence = snapshot.confirmation_transition
    if (
        event_id(row) != row.id
        or row.id != receipt.event_id
        or row.incident_id != receipt.incident_id
        or row.event_type != "observed"
        or row.recorded_at > receipt.recorded_at
        or evidence.source_projection != project_source(source)
        or evidence.source_fingerprint != receipt.source_fingerprint
        or evidence.capture_started_at != started
    ):
        raise IncidentError(ERROR)
