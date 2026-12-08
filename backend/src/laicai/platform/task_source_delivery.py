"""Finite READ COMMITTED journal delivery; no mutable task-row reads or locks."""

from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace

from sqlalchemy import exists, select, text
from sqlalchemy.orm import Session

from laicai.platform import comparison_source_delivery as comparison
from laicai.platform import confirmation_source_delivery as confirmation
from laicai.platform import corporate_source_delivery as corporate
from laicai.platform import decision_source_delivery as decision
from laicai.platform import incident_store as store
from laicai.platform import valuation_source_delivery as valuation
from laicai.platform.comparison_source_contract import (
    ComparisonSourceEvent,
    validate_comparison_source_event,
)
from laicai.platform.comparison_source_models import PlatformComparisonSourceCapture
from laicai.platform.confirmation_source_contract import (
    ConfirmationSourceEvent,
    validate_confirmation_source_event,
)
from laicai.platform.confirmation_source_models import PlatformConfirmationSourceCapture
from laicai.platform.corporate_source_contract import (
    CorporateSourceEvent,
    validate_corporate_source_event,
)
from laicai.platform.corporate_source_models import PlatformCorporateSourceCapture
from laicai.platform.decision_source_contract import (
    DecisionSourceEvent,
    validate_decision_source_event,
)
from laicai.platform.decision_source_models import PlatformDecisionSourceCapture
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.incident_contract import IncidentError, binding_id, event_id
from laicai.platform.incident_models import PlatformIncidentEvent
from laicai.platform.incident_schemas import Finding, IncidentBinding, parse_snapshot
from laicai.platform.task_source_contract import AttemptState, validate_source_event
from laicai.platform.task_source_delivery_models import CONTRACT as DELIVERY_CONTRACT
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery as Delivery
from laicai.platform.task_source_models import PlatformTaskSourceCapture, PlatformTaskSourceEvent
from laicai.platform.task_source_results import prove_result
from laicai.platform.task_transition_contract import (
    FAULT_STATUSES,
    TaskFaultReference,
    TaskTransitionEvidence,
    TaskTransitionSnapshot,
    assessment_state,
    captured_identity,
    source_fingerprint,
    source_occurred_at,
    task_identity,
)
from laicai.platform.valuation_source_contract import (
    ValuationSourceEvent,
    validate_valuation_source_event,
)
from laicai.platform.valuation_source_models import PlatformValuationSourceCapture

ERROR = "TASK_SOURCE_DELIVERY_UNAVAILABLE"
ORDER_ERROR = "TASK_SOURCE_DELIVERY_ORDER_INVALID"
_SOURCE_FIELDS = (
    "id",
    "contract",
    "source_relation",
    "run_id",
    "captured_at",
    "operation",
    "before",
    "after",
    "context",
)


def utc_now():
    return datetime.now(UTC)


def _clock(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise IncidentError(ERROR)
    return value.astimezone(UTC)


def _source(row, started):
    if row.contract == "platform-decision-source/v1":
        return validate_decision_source_event(
            {key: getattr(row, key) for key in _SOURCE_FIELDS},
            capture_started_at=_capture_date(started, family="decision"),
        )
    if row.contract == "platform-comparison-source/v1":
        return validate_comparison_source_event(
            {key: getattr(row, key) for key in _SOURCE_FIELDS},
            capture_started_at=_capture_date(started, family="comparison"),
        )
    if row.contract == "platform-corporate-source/v1":
        return validate_corporate_source_event(
            {key: getattr(row, key) for key in _SOURCE_FIELDS},
            capture_started_at=_capture_date(started, family="corporate"),
        )
    if row.contract == "platform-valuation-source/v1":
        boundary = _capture_date(started, family="valuation")
        return validate_valuation_source_event(
            {key: getattr(row, key) for key in _SOURCE_FIELDS},
            capture_started_at=boundary,
        )
    if row.contract == "platform-confirmation-source/v1":
        boundary = _capture_date(started, confirmation=True)
        return validate_confirmation_source_event(
            {key: getattr(row, key) for key in _SOURCE_FIELDS},
            capture_started_at=boundary,
        )
    started = _capture_date(started)
    value = validate_source_event(
        {key: getattr(row, key) for key in _SOURCE_FIELDS}, capture_started_at=started
    )
    task_identity(value)
    if value.before is not None and not isinstance(value.after, AttemptState):
        if captured_identity(value) != {
            key: getattr(value.before, key) for key in captured_identity(value)
        }:
            raise IncidentError(ORDER_ERROR)
    return value


def _capture_date(started, *, confirmation=False, family=None):
    if type(started) is not dict:
        if confirmation or family is not None:
            raise IncidentError(ERROR)
        return started
    key = family or ("confirmation" if confirmation else "task")
    value = started[key]
    if callable(value):
        value = value()
        started[key] = value
    return value


def _binding(source):
    if isinstance(source, DecisionSourceEvent):
        return decision.binding(source)
    if isinstance(source, ComparisonSourceEvent):
        return comparison.binding(source)
    if isinstance(source, CorporateSourceEvent):
        return corporate.binding(source)
    if isinstance(source, ValuationSourceEvent):
        return valuation.binding(source)
    if isinstance(source, ConfirmationSourceEvent):
        return confirmation.binding(source)
    kind, scope, instrument = task_identity(source)
    return IncidentBinding(
        source_scope=scope,
        source_type="task",
        source_key=kind,
        source_id=sha256(f"alerts/v1:{kind}:{source.run_id}".encode()).hexdigest(),
        instrument_id=instrument,
    )


def _row_key(source):
    row = source.after
    return source.source_relation, row.number if isinstance(row, AttemptState) else None


def _check_edge(prefix, source):
    """An unseen low ID is safe globally, never safe behind this same run's receipt."""
    if isinstance(source, DecisionSourceEvent):
        return decision.check_edge(prefix, source)
    if isinstance(source, ComparisonSourceEvent):
        return comparison.check_edge(prefix, source)
    if isinstance(source, CorporateSourceEvent):
        return corporate.check_edge(prefix, source)
    if isinstance(source, ValuationSourceEvent):
        return valuation.check_edge(prefix, source)
    if isinstance(source, ConfirmationSourceEvent):
        return confirmation.check_edge(prefix, source)
    if any(
        item.run_id != source.run_id
        or item.id >= source.id
        or task_identity(item) != task_identity(source)
        or captured_identity(item) != captured_identity(source)
        for item in prefix
    ):
        raise IncidentError(ORDER_ERROR)
    prior = next((item for item in reversed(prefix) if _row_key(item) == _row_key(source)), None)
    if prior is not None and (source.operation != "update" or source.before != prior.after):
        raise IncidentError(ORDER_ERROR)


def _fault(source):
    row = source.after
    if row.status not in FAULT_STATUSES or (row.status == "retry_wait" and row.reason_code is None):
        return None
    return TaskFaultReference(
        origin="source",
        source_event_id=source.id,
        platform_event_id=None,
        status=row.status,
        reason_code=row.reason_code,
        attempt=row.number if isinstance(row, AttemptState) else row.attempt,
        occurred_at=source_occurred_at(source),
    )


def _sample_fault(snapshot, event_id):
    if isinstance(snapshot, TaskTransitionSnapshot):
        return snapshot.task_transition.fault
    task = snapshot.task
    if (
        task is None
        or task.source_status not in FAULT_STATUSES
        or type(task.attempt) is not int
        or task.attempt < 0
    ):
        return None
    return TaskFaultReference(
        origin="sample",
        source_event_id=None,
        platform_event_id=event_id,
        status=task.source_status,
        reason_code=task.reason_code,
        attempt=task.attempt,
        occurred_at=task.occurred_at,
    )


def _previous_fault(session, previous):
    if previous is None:
        return None
    fault = _sample_fault(previous.snapshot, previous.event_id)
    if fault is not None:
        return fault
    # Only the already validated immutable incident chain, never current task rows.
    rows = session.execute(
        select(PlatformIncidentEvent.id, PlatformIncidentEvent.snapshot)
        .where(PlatformIncidentEvent.incident_id == previous.incident_id)
        .order_by(PlatformIncidentEvent.ordinal.desc())
    )
    for identifier, snapshot in rows:
        fault = _sample_fault(parse_snapshot(snapshot), identifier)
        if fault is not None:
            return fault
    raise IncidentError(ERROR)


def _validate_receipt(session, receipt, source, *, checked):
    if isinstance(source, DecisionSourceEvent):
        marker = session.get(PlatformDecisionSourceCapture, True)
        if marker is None or marker.contract != "platform-decision-source/v1":
            raise IncidentError(ERROR)
        return decision.validate_receipt(
            session,
            receipt,
            source,
            started=_clock(marker.started_at),
            checked=checked,
        )
    if isinstance(source, ComparisonSourceEvent):
        marker = session.get(PlatformComparisonSourceCapture, True)
        if marker is None or marker.contract != "platform-comparison-source/v1":
            raise IncidentError(ERROR)
        return comparison.validate_receipt(
            session, receipt, source, started=_clock(marker.started_at), checked=checked
        )
    if isinstance(source, CorporateSourceEvent):
        marker = session.get(PlatformCorporateSourceCapture, True)
        if marker is None or marker.contract != "platform-corporate-source/v1":
            raise IncidentError(ERROR)
        return corporate.validate_receipt(
            session, receipt, source, started=_clock(marker.started_at), checked=checked
        )
    if isinstance(source, ValuationSourceEvent):
        marker = session.get(PlatformValuationSourceCapture, True)
        if marker is None or marker.contract != "platform-valuation-source/v1":
            raise IncidentError(ERROR)
        return valuation.validate_receipt(
            session, receipt, source, started=_clock(marker.started_at), checked=checked
        )
    if isinstance(source, ConfirmationSourceEvent):
        # Its marker was already checked while parsing the private source.
        marker = session.get(PlatformConfirmationSourceCapture, True)
        if marker is None or marker.contract != "platform-confirmation-source/v1":
            raise IncidentError(ERROR)
        return confirmation.validate_receipt(
            session,
            receipt,
            source,
            started=_clock(marker.started_at),
            checked=checked,
        )
    if (
        receipt.contract != DELIVERY_CONTRACT
        or receipt.source_event_id != source.id
        or receipt.source_fingerprint != source_fingerprint(source)
        or not source.captured_at <= _clock(receipt.recorded_at) <= checked
        or receipt.outcome not in {"ignored", "observed"}
    ):
        raise IncidentError(ERROR)
    if receipt.outcome == "ignored":
        if (
            receipt.incident_id is not None
            or receipt.event_id is not None
            or not _healthy_baseline(source)
        ):
            raise IncidentError(ERROR)
        return
    row = session.get(PlatformIncidentEvent, receipt.event_id)
    if row is None or receipt.incident_id != binding_id(_binding(source)):
        raise IncidentError(ERROR)
    event = store._event_copy(row)
    snapshot = TaskTransitionSnapshot.model_validate(event.snapshot)
    if (
        event.id != receipt.event_id
        or event_id(event) != event.id
        or event.incident_id != receipt.incident_id
        or event.event_type != "observed"
        or _clock(event.recorded_at) > _clock(receipt.recorded_at)
        or snapshot.task_transition.source != source
        or snapshot.task_transition.source_fingerprint != receipt.source_fingerprint
    ):
        raise IncidentError(ERROR)


def _family_key(source):
    return source.source_relation.split("_", 1)[0], source.run_id


def _delivered_sources(session, *, started, checked):
    """Read only receipt-backed sources, once, including during an empty batch."""
    rows = session.execute(
        select(Delivery, PlatformTaskSourceEvent)
        .join(PlatformTaskSourceEvent, PlatformTaskSourceEvent.id == Delivery.source_event_id)
        .order_by(PlatformTaskSourceEvent.id)
    )
    prefixes = {}
    for receipt, row in rows:
        item = _source(row, started)
        prefix = prefixes.setdefault(_family_key(item), [])
        _check_edge(prefix, item)
        _validate_receipt(session, receipt, item, checked=checked)
        prefix.append(item)
    return prefixes


def _append_finding(session, finding, *, detected_at, recorded_at):
    return store.append_finding(session, finding, detected_at=detected_at, recorded_at=recorded_at)


def _record_delivery(session, source, *, outcome, incident_id, event_id, recorded_at):
    adapter = next(
        (
            module
            for model, module in (
                (DecisionSourceEvent, decision),
                (ComparisonSourceEvent, comparison),
                (CorporateSourceEvent, corporate),
                (ValuationSourceEvent, valuation),
                (ConfirmationSourceEvent, confirmation),
            )
            if isinstance(source, model)
        ),
        None,
    )
    receipt = Delivery(
        contract=adapter.DELIVERY_CONTRACT if adapter is not None else DELIVERY_CONTRACT,
        source_event_id=source.id,
        source_fingerprint=(
            adapter.source_fingerprint(source)
            if adapter is not None
            else source_fingerprint(source)
        ),
        outcome=outcome,
        incident_id=incident_id,
        event_id=event_id,
        recorded_at=recorded_at,
    )
    session.add(receipt)
    session.flush([receipt])


def _healthy_baseline(source):
    return (
        _fault(source) is None
        and source.after.status in {"queued", "running", "retry_wait", "succeeded", "cancelled"}
        and source.after.reason_code != "TASK_REASON_UNRECOGNIZED"
    )


def _finding(session, source, prefix, previous, *, started, checked=None):
    if isinstance(source, DecisionSourceEvent):
        return decision.finding(
            session,
            source,
            prefix,
            previous,
            started=_capture_date(started, family="decision"),
            checked=checked,
        )
    if isinstance(source, ComparisonSourceEvent):
        return comparison.finding(
            session,
            source,
            prefix,
            previous,
            started=_capture_date(started, family="comparison"),
            checked=checked,
        )
    if isinstance(source, CorporateSourceEvent):
        return corporate.finding(
            session,
            source,
            prefix,
            previous,
            started=_capture_date(started, family="corporate"),
            checked=checked,
        )
    if isinstance(source, ValuationSourceEvent):
        return valuation.finding(
            session,
            source,
            prefix,
            previous,
            started=_capture_date(started, family="valuation"),
            checked=checked,
        )
    if isinstance(source, ConfirmationSourceEvent):
        return confirmation.finding(
            session,
            source,
            prefix,
            previous,
            started=_capture_date(started, confirmation=True),
            checked=checked,
        )
    started = _capture_date(started)
    fault = _fault(source)
    if fault is None and previous is not None:
        fault = _previous_fault(session, previous)
    if fault is None:
        # Ignored healthy baselines do not create incidents or fabricate a prior fault.
        if not _healthy_baseline(source):
            raise IncidentError(ERROR)
        return None
    row = source.after
    result = None
    if _fault(source) is not None:
        assessment = (
            "source_unverified" if row.reason_code == "TASK_REASON_UNRECOGNIZED" else "fault"
        )
    elif (
        fault.origin == "sample"
        and source_occurred_at(source) < fault.occurred_at
        and row.status in {"queued", "running", "retry_wait", "cancelled"}
    ):
        # The journal can predate a legacy sampled fault. Replaying that queue
        # edge now does not make it a subsequent wait or cancellation.
        assessment = "source_unverified"
    elif row.status == "succeeded":
        result = prove_result(session, [*prefix, source], fault=fault)
        assessment = "success_verified" if result.status == "verified" else "success_unverified"
    elif row.status == "cancelled":
        assessment = "cancelled"
    elif row.status in {"queued", "running", "retry_wait"}:
        assessment = "continuing"
    else:
        assessment = "source_unverified"
    historical = (
        bool(previous is not None and previous.history_terminal) or fault.status == "missed"
    )
    snapshot = TaskTransitionSnapshot(
        contract="platform-task-transition/v1",
        task_transition=TaskTransitionEvidence(
            source=source,
            capture_started_at=started,
            source_fingerprint=source_fingerprint(source),
            basis_event_id=previous.event_id if previous is not None else None,
            assessment=assessment,
            fault=fault,
            historical=historical,
            result=result,
        ),
    )
    return Finding(
        binding=_binding(source),
        state=assessment_state(assessment),
        source_occurred_at=source_occurred_at(source),
        snapshot=snapshot,
    )


def _undelivered():
    return select(PlatformTaskSourceEvent).where(
        ~exists().where(Delivery.source_event_id == PlatformTaskSourceEvent.id)
    )


def consume_once(engine, settings, *, clock=utc_now, limit=100):
    """Receipt and incident append commit together; a retry sees the committed receipt."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise IncidentError(ERROR)
    try:
        with engine.connect().execution_options(isolation_level="READ COMMITTED") as connection:
            with connection.begin(), Session(connection, autoflush=False) as session:
                connection.execute(text("SET LOCAL statement_timeout = '10s'"))
                connection.execute(text("SET LOCAL search_path = public"))
                if (
                    connection.scalar(text("SELECT pg_try_advisory_xact_lock(91817,20261016)"))
                    is not True
                ):
                    return dict(
                        status="busy", consumed=0, observations=0, ignored=0, has_more=False
                    )
                actual = session.scalar(text("SELECT current_database()"))
                if type(actual) is not str or not actual or actual != engine.url.database:
                    raise IncidentError(ERROR)
                revisions = list(session.scalars(text("SELECT version_num FROM alembic_version")))
                if revisions != [SCHEMA_REVISION]:
                    raise IncidentError(ERROR)
                marker = session.get(PlatformTaskSourceCapture, True)
                if marker is None or marker.contract != "platform-task-source/v1":
                    raise IncidentError(ERROR)
                started, checked = _clock(marker.started_at), _clock(clock())
                if checked < started:
                    raise IncidentError(ERROR)

                def confirmation_start():
                    marker = session.get(PlatformConfirmationSourceCapture, True)
                    if marker is None or marker.contract != "platform-confirmation-source/v1":
                        raise IncidentError(ERROR)
                    value = _clock(marker.started_at)
                    if checked < value:
                        raise IncidentError(ERROR)
                    return value

                def valuation_start():
                    marker = session.get(PlatformValuationSourceCapture, True)
                    if marker is None or marker.contract != "platform-valuation-source/v1":
                        raise IncidentError(ERROR)
                    value = _clock(marker.started_at)
                    if checked < value:
                        raise IncidentError(ERROR)
                    return value

                def corporate_start():
                    marker = session.get(PlatformCorporateSourceCapture, True)
                    if marker is None or marker.contract != "platform-corporate-source/v1":
                        raise IncidentError(ERROR)
                    value = _clock(marker.started_at)
                    if checked < value:
                        raise IncidentError(ERROR)
                    return value

                def comparison_start():
                    marker = session.get(PlatformComparisonSourceCapture, True)
                    if marker is None or marker.contract != "platform-comparison-source/v1":
                        raise IncidentError(ERROR)
                    value = _clock(marker.started_at)
                    if checked < value:
                        raise IncidentError(ERROR)
                    return value

                def decision_start():
                    marker = session.get(PlatformDecisionSourceCapture, True)
                    if marker is None or marker.contract != "platform-decision-source/v1":
                        raise IncidentError(ERROR)
                    value = _clock(marker.started_at)
                    if checked < value:
                        raise IncidentError(ERROR)
                    return value

                starts = {
                    "task": started,
                    "confirmation": confirmation_start,
                    "valuation": valuation_start,
                    "corporate": corporate_start,
                    "comparison": comparison_start,
                    "decision": decision_start,
                }
                scopes = ["real", "fixture"] if "test" in actual.lower().split("_") else ["real"]
                previous = {}
                for scope in scopes:
                    _, rows = store.read_rows(session, scope=scope, checked_at=checked)
                    previous.update({row.incident_id: row for row in rows})
                prefixes = _delivered_sources(session, started=starts, checked=checked)
                candidates = list(
                    session.scalars(
                        _undelivered().order_by(PlatformTaskSourceEvent.id).limit(limit)
                    )
                )
                observations = ignored = 0
                for row in candidates:
                    source = _source(row, starts)
                    occurred = (
                        source.after.last_checked_at
                        if isinstance(
                            source,
                            (
                                ValuationSourceEvent,
                                CorporateSourceEvent,
                                ComparisonSourceEvent,
                                DecisionSourceEvent,
                            ),
                        )
                        else confirmation.projection_occurred_at(
                            confirmation.project_source(source)
                        )
                        if isinstance(source, ConfirmationSourceEvent)
                        else source_occurred_at(source)
                    )
                    if source.captured_at > checked or occurred is not None and occurred > checked:
                        raise IncidentError(ERROR)
                    binding = _binding(source)
                    if binding.source_scope not in scopes:
                        raise IncidentError(ERROR)
                    identity = binding_id(binding)
                    prefix = prefixes.setdefault(_family_key(source), [])
                    _check_edge(prefix, source)
                    old = previous.get(identity)
                    finding = _finding(
                        session, source, prefix, old, started=starts, checked=checked
                    )
                    event = None
                    if finding is not None:
                        event = _append_finding(
                            session, finding, detected_at=checked, recorded_at=checked
                        )
                        if event is None:
                            raise IncidentError(ERROR)
                        observations += 1
                        previous[identity] = SimpleNamespace(
                            incident_id=identity,
                            event_id=event.id,
                            snapshot=finding.snapshot,
                            history_terminal=(
                                finding.snapshot.decision_transition.historical
                                if isinstance(source, DecisionSourceEvent)
                                else finding.snapshot.comparison_transition.historical
                                if isinstance(source, ComparisonSourceEvent)
                                else finding.snapshot.corporate_transition.historical
                                if isinstance(source, CorporateSourceEvent)
                                else finding.snapshot.valuation_transition.historical
                                if isinstance(source, ValuationSourceEvent)
                                else finding.snapshot.confirmation_transition.historical
                                if isinstance(source, ConfirmationSourceEvent)
                                else finding.snapshot.task_transition.historical
                            ),
                        )
                    else:
                        ignored += 1
                    _record_delivery(
                        session,
                        source,
                        outcome="observed" if event is not None else "ignored",
                        incident_id=identity if event is not None else None,
                        event_id=event.id if event is not None else None,
                        recorded_at=checked,
                    )
                    prefix.append(source)
                has_more = session.scalar(select(exists(_undelivered())))
                result = dict(
                    status="recorded",
                    consumed=len(candidates),
                    observations=observations,
                    ignored=ignored,
                    has_more=bool(has_more),
                )
        return result
    except IncidentError:
        raise
    except Exception:
        raise IncidentError(ERROR) from None
