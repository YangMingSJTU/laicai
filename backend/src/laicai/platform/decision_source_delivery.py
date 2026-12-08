"""Per-window adapter in the existing atomic platform source transaction."""

from laicai.platform.decision_source_contract import (
    TERMINAL,
    DecisionSourceEvent,
    source_fingerprint,
    stable_context,
)
from laicai.platform.decision_transition_contract import (
    DecisionFaultReference,
    DecisionMissedReference,
    DecisionTransitionEvidence,
    DecisionTransitionSnapshot,
    actual_fault,
    assessment_state,
    legacy_notice,
    normal_wait,
    project_source,
    sampled_fault,
    sampled_missed,
    state_fingerprint,
    subject_reference,
)
from laicai.platform.incident_contract import IncidentError, binding_id, event_id
from laicai.platform.incident_models import PlatformIncidentEvent
from laicai.platform.incident_schemas import Finding, IncidentBinding

DELIVERY_CONTRACT = "platform-task-delivery/v6"
ERROR = "TASK_SOURCE_DELIVERY_UNAVAILABLE"
ORDER_ERROR = "TASK_SOURCE_DELIVERY_ORDER_INVALID"


def binding(source):
    return IncidentBinding(
        source_scope=source.context.data_mode,
        source_type="task",
        source_key="decision_window",
        source_id=subject_reference(source),
        instrument_id=source.context.instrument_id,
    )


def check_edge(prefix, source):
    for item in prefix:
        if (
            not isinstance(item, DecisionSourceEvent)
            or item.run_id != source.run_id
            or stable_context(item.context) != stable_context(source.context)
            or item.id >= source.id
            or item.captured_at > source.captured_at
            or item.context.prefix_revision > source.context.prefix_revision
            or item.context.prefix_revision == source.context.prefix_revision
            and state_fingerprint(item) != state_fingerprint(source)
            or item.context.no_trade is not None
            and item.context.no_trade != source.context.no_trade
        ):
            raise IncidentError(ORDER_ERROR)
    if prefix and (source.operation != "update" or source.before != prefix[-1].after):
        raise IncidentError(ORDER_ERROR)


def healthy_baseline(source):
    row = source.after
    return row.status == "waiting" and row.reason_code is None and row.last_checked_at is None


def _references(previous):
    if previous is None:
        return None, None, None
    snapshot = previous.snapshot
    if isinstance(snapshot, DecisionTransitionSnapshot):
        old = snapshot.decision_transition
        return old.fault, old.missed, old.legacy_notice
    notice = legacy_notice(snapshot, previous.event_id)
    return (
        sampled_fault(snapshot.task, previous.event_id),
        sampled_missed(snapshot.task, previous.event_id),
        notice,
    )


def _withdraw(result):
    return type(result).model_validate(
        {
            **result.model_dump(),
            "status": "unverified",
            "reason": "CHECK_NOT_AFTER_REFERENCE",
            **{
                key: None
                for key in (
                    "outcome",
                    "source_checked_at",
                    "verification",
                    "prefix",
                    "reference",
                )
            },
        }
    )


def finding(session, source, prefix, previous, *, started, checked):
    from laicai.platform.decision_source_results import prove_decision_result

    projection, row = project_source(source), source.after
    prior_fault, prior_missed, legacy = _references(previous)
    fault, missed, result = prior_fault, prior_missed, None
    original_times = [ref.occurred_at for ref in (prior_fault, prior_missed) if ref is not None]
    if legacy is not None:
        original_times.append(
            max(legacy.occurred_at, legacy.source_checked_at or legacy.occurred_at)
        )
    older = any(
        row.last_checked_at is None or row.last_checked_at < value for value in original_times
    )
    if (
        older
        or prior_missed is not None
        and row.status != "missed"
        or (
            legacy is not None
            and legacy.source_status in TERMINAL
            and row.status != legacy.source_status
        )
    ):
        assessment = "source_unverified"
    elif actual_fault(row):
        fault = DecisionFaultReference(
            origin="source",
            source_event_id=source.id,
            platform_event_id=None,
            reason_code=row.reason_code,
            occurred_at=row.last_checked_at,
        )
        assessment = "fault"
    elif previous is None and healthy_baseline(source):
        return None
    elif row.status in TERMINAL:
        if row.status == "missed" and missed is None:
            missed = DecisionMissedReference(
                origin="source",
                source_event_id=source.id,
                platform_event_id=None,
                reason_code=row.reason_code,
                occurred_at=row.last_checked_at,
            )
        result = prove_decision_result(session, [*prefix, source], checked_at=checked)
        if (
            result.status == "verified"
            and row.status in {"submitted", "no_trade"}
            and (fault is not None and result.source_checked_at <= fault.occurred_at)
        ):
            result = _withdraw(result)
        assessment = "terminal_" + ("verified" if result.status == "verified" else "unverified")
    elif normal_wait(row):
        assessment = "continuing" if fault is not None else "waiting"
    else:
        assessment = "source_unverified"
    evidence = DecisionTransitionEvidence(
        source_projection=projection,
        capture_started_at=started,
        source_fingerprint=source_fingerprint(source),
        basis_event_id=previous.event_id if previous is not None else None,
        assessment=assessment,
        fault=fault,
        missed=missed,
        legacy_notice=legacy,
        historical=missed is not None
        or row.successor_reason_code is not None
        or bool(previous is not None and previous.history_terminal),
        result=result,
    )
    return Finding(
        binding=binding(source),
        state=assessment_state(evidence),
        source_occurred_at=row.last_checked_at,
        snapshot=DecisionTransitionSnapshot(
            contract="platform-decision-transition/v1",
            decision_transition=evidence,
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
    snapshot = DecisionTransitionSnapshot.model_validate(row.snapshot)
    evidence = snapshot.decision_transition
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
