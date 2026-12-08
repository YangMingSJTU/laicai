"""Pair-check adapter inside the shared atomic source delivery transaction."""

from laicai.platform.comparison_source_contract import (
    ComparisonSourceEvent,
    source_fingerprint,
    stable_context,
)
from laicai.platform.comparison_transition_contract import (
    SIDES,
    ComparisonFaultReference,
    ComparisonTransitionEvidence,
    ComparisonTransitionSnapshot,
    actual_fault,
    assessment_state,
    head_fingerprint,
    legacy_check_reference,
    normal_wait,
    project_source,
    sampled_fault,
    subject_reference,
    valuation_fingerprint,
)
from laicai.platform.incident_contract import IncidentError, binding_id, event_id
from laicai.platform.incident_models import PlatformIncidentEvent
from laicai.platform.incident_schemas import Finding, IncidentBinding

DELIVERY_CONTRACT = "platform-task-delivery/v5"
ERROR = "TASK_SOURCE_DELIVERY_UNAVAILABLE"
ORDER_ERROR = "TASK_SOURCE_DELIVERY_ORDER_INVALID"


def binding(source):
    return IncidentBinding(
        source_scope=source.context.data_mode,
        source_type="task",
        source_key="account_comparison",
        source_id=subject_reference(source),
        instrument_id=source.context.instrument_id,
    )


def check_edge(prefix, source):
    for item in prefix:
        if (
            not isinstance(item, ComparisonSourceEvent)
            or item.run_id != source.run_id
            or stable_context(item.context) != stable_context(source.context)
            or item.id >= source.id
            or item.captured_at > source.captured_at
        ):
            raise IncidentError(ORDER_ERROR)
        for side in SIDES:
            before, after = getattr(item.context, side), getattr(source.context, side)
            if (
                after.head_revision < before.head_revision
                or after.valuation_sequence < before.valuation_sequence
                or after.head_revision == before.head_revision
                and head_fingerprint(source, side) != head_fingerprint(item, side)
                or after.valuation_sequence == before.valuation_sequence
                and valuation_fingerprint(source, side) != valuation_fingerprint(item, side)
            ):
                raise IncidentError(ORDER_ERROR)
    if prefix and (source.operation != "update" or source.before != prefix[-1].after):
        raise IncidentError(ORDER_ERROR)


def fault_reference(source):
    if not actual_fault(source.after):
        return None
    return ComparisonFaultReference(
        origin="source",
        source_event_id=source.id,
        platform_event_id=None,
        status=source.after.status,
        reason_code=source.after.reason_code,
        occurred_at=source.after.last_checked_at,
        **{
            f"{side}_{field}": getattr(source.after, f"last_{side}_{field}")
            for side in SIDES
            for field in ("revision", "valuation_sequence")
        },
    )


def healthy_baseline(source):
    row = source.after
    return (row.status == "waiting" and row.last_checked_at is None) or (
        row.status == "ready"
        and row.reason_code is None
        and row.last_input_hash is not None
        and row.last_report_id is not None
    )


def _references(previous):
    if previous is None:
        return None, None
    snapshot = previous.snapshot
    if isinstance(snapshot, ComparisonTransitionSnapshot):
        old = snapshot.comparison_transition
        return old.fault, old.legacy_check
    legacy = legacy_check_reference(snapshot, previous.event_id)
    if legacy is not None:
        return None, legacy
    task = snapshot.task
    if task is None or task.kind != "account_comparison" or task.comparison_job is None:
        raise IncidentError(ORDER_ERROR)
    try:
        return sampled_fault(task, previous.event_id), None
    except (ValueError, TypeError, AttributeError):
        raise IncidentError(ORDER_ERROR) from None


def _withdraw(result):
    return result.model_validate(
        {
            **result.model_dump(),
            "status": "unverified",
            "reason": "CHECK_NOT_AFTER_REFERENCE",
            **{
                key: None
                for key in (
                    "outcome",
                    "source_checked_at",
                    "reference_change",
                    "strategy",
                    "benchmark",
                    "report",
                    "quality",
                )
            },
        }
    )


def finding(session, source, prefix, previous, *, started, checked):
    from laicai.platform.comparison_source_results import prove_comparison_result

    projection, row = project_source(source), source.after
    prior_fault, legacy = _references(previous)
    current_fault = fault_reference(source)
    fault, result = current_fault or prior_fault, None
    old_anchor = (
        prior_fault.occurred_at
        if prior_fault is not None
        else (legacy.source_checked_at or legacy.reference_at)
        if legacy is not None
        else None
    )
    older_progress = legacy is not None and any(
        (minimum := getattr(legacy, f"checked_{side}_{field}")) is not None
        and getattr(
            getattr(source.context, side),
            "head_revision" if field == "revision" else "valuation_sequence",
        )
        < minimum
        for side in SIDES
        for field in ("revision", "valuation_sequence")
    )
    if (
        old_anchor is not None
        and (row.last_checked_at is None or row.last_checked_at < old_anchor)
        or older_progress
    ):
        fault, assessment = prior_fault, "source_unverified"
    elif current_fault is not None:
        assessment = "fault"
    elif previous is None and healthy_baseline(source):
        return None
    elif row.status in {"ready", "incomplete"}:
        result = prove_comparison_result(
            session, [*prefix, source], fault=fault, checked_at=checked
        )
        if (
            result.status == "verified"
            and legacy is not None
            and (
                result.source_checked_at < (legacy.source_checked_at or legacy.reference_at)
                or row.status == "ready"
                and result.source_checked_at == (legacy.source_checked_at or legacy.reference_at)
            )
        ):
            result = _withdraw(result)
        assessment = ("ready_" if row.status == "ready" else "incomplete_") + (
            "verified" if result.status == "verified" else "unverified"
        )
    elif normal_wait(row):
        assessment = "continuing" if fault is not None else "waiting"
    else:
        assessment = "source_unverified"
    evidence = ComparisonTransitionEvidence(
        source_projection=projection,
        capture_started_at=started,
        source_fingerprint=source_fingerprint(source),
        basis_event_id=(previous.event_id if previous is not None else None),
        assessment=assessment,
        fault=fault,
        legacy_check=legacy,
        historical=bool(previous is not None and previous.history_terminal),
        result=result,
    )
    return Finding(
        binding=binding(source),
        state=assessment_state(evidence),
        source_occurred_at=row.last_checked_at,
        snapshot=ComparisonTransitionSnapshot(
            contract="platform-comparison-transition/v1", comparison_transition=evidence
        ),
    )


def validate_receipt(session, receipt, source, *, started, checked):
    from laicai.platform.incident_store import _db_clock, _event_copy

    if (
        receipt.contract != DELIVERY_CONTRACT
        or receipt.source_event_id != source.id
        or receipt.source_fingerprint != source_fingerprint(source)
        or not source.captured_at <= _db_clock(receipt.recorded_at) <= checked
        or receipt.outcome not in {"ignored", "observed"}
    ):
        raise IncidentError(ERROR)
    if receipt.outcome == "ignored":
        if (
            receipt.incident_id is not None
            or receipt.event_id is not None
            or not healthy_baseline(source)
        ):
            raise IncidentError(ERROR)
        return
    row = session.get(PlatformIncidentEvent, receipt.event_id)
    if row is None or receipt.incident_id != binding_id(binding(source)):
        raise IncidentError(ERROR)
    row = _event_copy(row)
    snapshot = ComparisonTransitionSnapshot.model_validate(row.snapshot)
    evidence = snapshot.comparison_transition
    if (
        event_id(row) != row.id
        or row.id != receipt.event_id
        or row.incident_id != receipt.incident_id
        or row.event_type != "observed"
        or row.recorded_at > _db_clock(receipt.recorded_at)
        or evidence.source_projection != project_source(source)
        or evidence.source_fingerprint != receipt.source_fingerprint
        or evidence.capture_started_at != started
    ):
        raise IncidentError(ERROR)
