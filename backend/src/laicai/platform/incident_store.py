"""Caller-owned transactions; platform events never mutate business facts."""

import re
from collections import defaultdict
from copy import deepcopy
from datetime import UTC, datetime
from functools import wraps
from types import SimpleNamespace

from sqlalchemy import func, select, text

from laicai.execution import subjects
from laicai.platform.comparison_transition_contract import (
    ComparisonTransitionSnapshot,
    validate_report_reuse,
    validate_result_progress,
)
from laicai.platform.comparison_transition_contract import (
    validate_transition as validate_comparison_transition,
)
from laicai.platform.confirmation_transition_contract import (
    ConfirmationTransitionSnapshot,
)
from laicai.platform.confirmation_transition_contract import (
    validate_transition as validate_confirmation_transition,
)
from laicai.platform.corporate_transition_contract import (
    CorporateTransitionSnapshot,
    validate_phase_progress,
)
from laicai.platform.corporate_transition_contract import (
    validate_transition as validate_corporate_transition,
)
from laicai.platform.decision_transition_contract import DecisionTransitionSnapshot
from laicai.platform.decision_transition_contract import (
    validate_result_progress as validate_decision_progress,
)
from laicai.platform.decision_transition_contract import (
    validate_transition as validate_decision_transition,
)
from laicai.platform.financial_alert_subjects import read_catalog
from laicai.platform.incident_contract import (
    FINANCIAL_KINDS,
    LOCK_KEY,
    IncidentError,
    binding_id,
    event_id,
    financial_context,
    financial_evidence,
    financial_identity,
    integer,
    moment,
    not_reported_signature,
    semantic_signature,
    validate_finding,
)
from laicai.platform.incident_models import PlatformIncident, PlatformIncidentEvent
from laicai.platform.incident_schemas import (
    AcknowledgeCommand,
    Acknowledgement,
    AcknowledgeReceipt,
    Finding,
    IncidentBinding,
    IncidentRow,
    parse_snapshot,
)
from laicai.platform.incident_timeline_schemas import TimelineEntry
from laicai.platform.source_delivery_kinds import DURABLE_SOURCE_KINDS
from laicai.platform.task_transition_contract import (
    TaskTransitionSnapshot,
    captured_identity,
)
from laicai.platform.valuation_transition_contract import (
    ValuationTransitionSnapshot,
)
from laicai.platform.valuation_transition_contract import (
    validate_transition as validate_valuation_transition,
)

_DURABLE_SNAPSHOTS = (
    DecisionTransitionSnapshot,
    ComparisonTransitionSnapshot,
    TaskTransitionSnapshot,
    ConfirmationTransitionSnapshot,
    ValuationTransitionSnapshot,
    CorporateTransitionSnapshot,
)

_HASH = re.compile(r"[0-9a-f]{64}\Z")
_BINDING_COLUMNS = (
    "id",
    "source_scope",
    "source_type",
    "source_key",
    "source_id",
    "instrument_id",
    "first_detected_at",
)
_EVENT_COLUMNS = (
    "id",
    "sequence",
    "incident_id",
    "ordinal",
    "previous_event_id",
    "event_type",
    "state",
    "snapshot",
    "source_occurred_at",
    "detected_at",
    "recorded_at",
    "signature",
    "request_id",
    "request_scope",
    "acknowledged_event_id",
)


def _db_clock(value):
    # timestamptz is an instant; PostgreSQL formats it in its session TimeZone.
    # Normalize a detached value, never mutate or dirty an immutable ORM row.
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise IncidentError()
    return value.astimezone(UTC)


def _binding_copy(row):
    if row is None:
        return None
    values = {key: getattr(row, key) for key in _BINDING_COLUMNS}
    values["first_detected_at"] = _db_clock(values["first_detected_at"])
    return SimpleNamespace(**values)


def _event_copy(row):
    if row is None:
        return None
    values = {key: getattr(row, key) for key in _EVENT_COLUMNS}
    for key in ("source_occurred_at", "detected_at", "recorded_at"):
        if values[key] is not None:
            values[key] = _db_clock(values[key])
    values["snapshot"] = deepcopy(values["snapshot"])
    return SimpleNamespace(**values)


def _safe(function):
    @wraps(function)
    def call(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except IncidentError:
            raise
        except Exception:
            raise IncidentError() from None

    return call


def _gate(session, scope):
    if scope not in {"real", "fixture", "shared"}:
        raise IncidentError()
    try:
        subjects.require_database(session, "real" if scope == "shared" else scope)
    except subjects.SubjectRejected:
        if scope == "fixture":
            raise IncidentError("INCIDENTS_FIXTURE_ISOLATION_REQUIRED", 403) from None
        raise IncidentError() from None


def _financial_catalog(session, values):
    expected = defaultdict(dict)
    for binding, snapshot in values:
        if binding.source_type != "task" or binding.source_key not in FINANCIAL_KINDS:
            continue
        scope, identifier = financial_identity(binding)
        currency = None
        controlled = financial_evidence(snapshot)
        if controlled is not None:
            currency = controlled[1].currency
        elif isinstance(
            snapshot,
            (
                DecisionTransitionSnapshot,
                ComparisonTransitionSnapshot,
                ConfirmationTransitionSnapshot,
                ValuationTransitionSnapshot,
                CorporateTransitionSnapshot,
            ),
        ):
            transition = getattr(
                snapshot,
                next(
                    name
                    for name in (
                        "decision_transition",
                        "comparison_transition",
                        "confirmation_transition",
                        "valuation_transition",
                        "corporate_transition",
                    )
                    if hasattr(snapshot, name)
                ),
            )
            currency = transition.source_projection.identity.currency
        else:
            task = getattr(snapshot, "task", None)
            if task is not None:
                detail = (
                    task.comparison_job if task.kind == "account_comparison" else task.account_job
                )
                currency = detail.currency if detail is not None else None
        previous = expected[scope].get(identifier)
        if previous is not None and currency is not None and previous != currency:
            raise IncidentError()
        expected[scope][identifier] = currency if currency is not None else previous
    for scope, identities in expected.items():
        metadata = read_catalog(session, scope, identities)
        if any(
            currency is not None and metadata[identifier]["currency"] != currency
            for identifier, currency in identities.items()
        ):
            raise IncidentError()


def _lock(session):
    session.execute(
        text("SELECT pg_advisory_xact_lock(:class_id, :object_id)"),
        {"class_id": LOCK_KEY[0], "object_id": LOCK_KEY[1]},
    )


def _binding(row):
    value = IncidentBinding(
        source_scope=row.source_scope,
        source_type=row.source_type,
        source_key=row.source_key,
        source_id=row.source_id,
        instrument_id=row.instrument_id,
    )
    if binding_id(value) != row.id:
        raise IncidentError()
    moment(row.first_detected_at)
    return value


def _events(session, incident_id):
    return list(
        _event_copy(row)
        for row in session.scalars(
            select(PlatformIncidentEvent)
            .where(PlatformIncidentEvent.incident_id == incident_id)
            .order_by(PlatformIncidentEvent.sequence)
            .execution_options(populate_existing=True)
        )
    )


def _historical(snapshot):
    if isinstance(snapshot, DecisionTransitionSnapshot):
        return snapshot.decision_transition.historical
    if isinstance(snapshot, ComparisonTransitionSnapshot):
        return snapshot.comparison_transition.historical
    if isinstance(snapshot, CorporateTransitionSnapshot):
        return snapshot.corporate_transition.historical
    if isinstance(snapshot, ValuationTransitionSnapshot):
        return snapshot.valuation_transition.historical
    if isinstance(snapshot, ConfirmationTransitionSnapshot):
        return snapshot.confirmation_transition.historical
    if isinstance(snapshot, TaskTransitionSnapshot):
        return snapshot.task_transition.historical
    task = snapshot.task
    return bool(
        task is not None
        and (
            task.source_status == "missed"
            or (task.decision_window is not None and task.decision_window.successor_missing)
        )
    )


def _task_transition(previous, snapshot):
    """An observed delivery advances its exact platform head, not ACK's source ID."""
    evidence = snapshot.task_transition
    if evidence.basis_event_id != (previous.id if previous else None):
        raise IncidentError()
    if previous is None:
        if (
            evidence.assessment not in {"fault", "source_unverified"}
            or evidence.fault.origin != "source"
            or evidence.fault.source_event_id != evidence.source.id
        ):
            raise IncidentError()
        return
    prior = parse_snapshot(previous.snapshot)
    if _historical(prior) and not evidence.historical:
        raise IncidentError()
    if isinstance(prior, TaskTransitionSnapshot):
        old = prior.task_transition
        if (
            evidence.source.id <= old.source.id
            or evidence.source.run_id != old.source.run_id
            or evidence.capture_started_at != old.capture_started_at
            or captured_identity(evidence.source) != captured_identity(old.source)
            or (
                evidence.fault != old.fault and evidence.fault.source_event_id != evidence.source.id
            )
        ):
            raise IncidentError()
    elif prior.task is None or prior.task.object_id != evidence.source.run_id:
        raise IncidentError()


def _confirmation_transition(previous, snapshot):
    try:
        validate_confirmation_transition(
            parse_snapshot(previous.snapshot) if previous is not None else None,
            previous.id if previous is not None else None,
            snapshot,
        )
    except (TypeError, ValueError, AttributeError, KeyError):
        raise IncidentError() from None


def _valuation_transition(previous, snapshot):
    try:
        validate_valuation_transition(
            parse_snapshot(previous.snapshot) if previous is not None else None,
            previous.id if previous is not None else None,
            snapshot,
        )
    except (TypeError, ValueError, AttributeError, KeyError):
        raise IncidentError() from None


def _comparison_transition(previous, snapshot):
    try:
        validate_comparison_transition(
            parse_snapshot(previous.snapshot) if previous is not None else None,
            previous.id if previous is not None else None,
            snapshot,
        )
    except (TypeError, ValueError, AttributeError, KeyError):
        raise IncidentError() from None


def _decision_transition(previous, snapshot):
    try:
        validate_decision_transition(
            parse_snapshot(previous.snapshot) if previous is not None else None,
            previous.id if previous is not None else None,
            snapshot,
        )
    except (TypeError, ValueError, AttributeError, KeyError):
        raise IncidentError() from None


def _verified_decision(snapshot):
    return (
        isinstance(snapshot, DecisionTransitionSnapshot)
        and snapshot.decision_transition.result is not None
        and snapshot.decision_transition.result.status == "verified"
    )


def _decision_progress(previous, snapshot):
    if not _verified_decision(snapshot):
        return previous
    try:
        validate_decision_progress(previous, snapshot)
        return snapshot
    except (TypeError, ValueError, AttributeError, KeyError):
        raise IncidentError() from None


def _verified_comparison(snapshot):
    return (
        isinstance(snapshot, ComparisonTransitionSnapshot)
        and snapshot.comparison_transition.result is not None
        and snapshot.comparison_transition.result.status == "verified"
    )


def _comparison_progress(previous, snapshot, reports):
    if not _verified_comparison(snapshot):
        return previous
    try:
        validate_result_progress(previous, snapshot)
        identifier = snapshot.comparison_transition.result.report.report_id
        prior_report = reports.get(identifier)
        if prior_report is not None:
            validate_report_reuse(prior_report, snapshot)
        reports[identifier] = snapshot
        return snapshot
    except (TypeError, ValueError, AttributeError, KeyError):
        raise IncidentError() from None


def _corporate_transition(previous, snapshot):
    try:
        validate_corporate_transition(
            parse_snapshot(previous.snapshot) if previous is not None else None,
            previous.id if previous is not None else None,
            snapshot,
        )
    except (TypeError, ValueError, AttributeError, KeyError):
        raise IncidentError() from None


def _corporate_phase_progress(previous, snapshot):
    try:
        validate_phase_progress(previous, snapshot)
    except (TypeError, ValueError, AttributeError, KeyError):
        raise IncidentError() from None


def _verified_corporate(snapshot):
    return (
        isinstance(snapshot, CorporateTransitionSnapshot)
        and snapshot.corporate_transition.result is not None
        and snapshot.corporate_transition.result.status == "verified"
    )


def _record_at(binding_row, binding, event, snapshot, acknowledgement):
    return IncidentRow(
        incident_id=binding_row.id,
        binding=binding,
        first_detected_at=binding_row.first_detected_at,
        version=event.ordinal,
        event_id=event.id,
        state=event.state,
        snapshot=snapshot,
        source_occurred_at=event.source_occurred_at,
        detected_at=event.detected_at,
        recorded_at=event.recorded_at,
        acknowledgement=acknowledgement,
        history_terminal=_historical(snapshot),
    )


def _financial_transition(previous, snapshot, *, writing=False):
    """Bind a new observation to the exact preserved incident, not a newer job."""
    if previous is None:
        raise IncidentError()
    kind, evidence = financial_evidence(snapshot)
    if evidence.basis_event_id != previous.id:
        if writing:
            raise IncidentError("INCIDENT_HEAD_CHANGED", 409)
        raise IncidentError()
    context = financial_context(previous, kind=kind)
    if any(
        getattr(evidence, key) != context[key]
        for key in (
            "object_id",
            "currency",
            *(["account_role"] if kind != "account_comparison" else []),
        )
    ):
        raise IncidentError()
    prior_snapshot = parse_snapshot(previous.snapshot)
    prior_controlled = financial_evidence(prior_snapshot)
    if (
        evidence.verification == "unverified"
        and prior_controlled is not None
        and prior_controlled[1].verification == "unverified"
        and evidence.record_fingerprint == context["record_fingerprint"]
    ):
        # not_reported changes the semantic namespace, but it and ACK cannot
        # slide the first rejection reference for the exact same source record.
        if writing:
            return False
        raise IncidentError()
    if evidence.verification == "verified":
        if previous.state == "recovered":
            if writing:
                return False
            raise IncidentError()
        if (
            evidence.reference_kind != context["reference_kind"]
            or evidence.reference_at != context["reference_at"]
            or any(
                minimum is not None
                and getattr(evidence, key.replace("minimum_", "checked_", 1)) < minimum
                for key, minimum in context.items()
                if key.startswith("minimum_")
            )
            or (
                prior_controlled is not None
                and evidence.record_fingerprint == context["record_fingerprint"]
            )
        ):
            raise IncidentError()
    return True


def _admit_stream(binding_row, events, *, checked_at, records=None):
    """Verify every event, including progress anchors outside a requested page."""
    binding = _binding(binding_row)
    if not events:
        raise IncidentError()
    previous = None
    corporate_phase_anchor = None
    comparison_anchor, comparison_reports = None, {}
    decision_anchor = None
    acknowledgement = None
    requests = set()
    for event in events:
        integer(event.sequence, positive=True)
        integer(event.ordinal, positive=True)
        if (
            event.incident_id != binding_row.id
            or event.ordinal != (previous.ordinal + 1 if previous else 1)
            or event.previous_event_id != (previous.id if previous else None)
            or (previous is not None and event.sequence <= previous.sequence)
            or event.previous_event_id == event.id
            or event.event_type not in {"observed", "not_reported", "acknowledged"}
            or type(event.id) is not str
            or _HASH.fullmatch(event.id) is None
            or type(event.signature) is not str
            or _HASH.fullmatch(event.signature) is None
        ):
            raise IncidentError()
        detected, recorded = moment(event.detected_at), moment(event.recorded_at)
        if not binding_row.first_detected_at <= detected <= recorded <= checked_at:
            raise IncidentError()
        if previous is None and detected != binding_row.first_detected_at:
            raise IncidentError()
        if previous is not None and (
            detected < previous.detected_at or recorded < previous.recorded_at
        ):
            raise IncidentError()
        if event.source_occurred_at is not None and moment(event.source_occurred_at) > detected:
            raise IncidentError()
        snapshot = parse_snapshot(event.snapshot)
        if snapshot.model_dump(mode="json") != event.snapshot or event_id(event) != event.id:
            raise IncidentError()
        if event.event_type == "observed":
            finding = validate_finding(
                Finding(
                    binding=binding,
                    state=event.state,
                    source_occurred_at=event.source_occurred_at,
                    snapshot=snapshot,
                ),
                detected_at=detected,
            )
            if financial_evidence(snapshot) is not None:
                _financial_transition(previous, snapshot)
            if isinstance(snapshot, DecisionTransitionSnapshot):
                _decision_transition(previous, snapshot)
                decision_anchor = _decision_progress(decision_anchor, snapshot)
            elif isinstance(snapshot, ComparisonTransitionSnapshot):
                _comparison_transition(previous, snapshot)
                comparison_anchor = _comparison_progress(
                    comparison_anchor, snapshot, comparison_reports
                )
            elif isinstance(snapshot, CorporateTransitionSnapshot):
                _corporate_transition(previous, snapshot)
                _corporate_phase_progress(corporate_phase_anchor, snapshot)
                if _verified_corporate(snapshot):
                    corporate_phase_anchor = snapshot
            elif isinstance(snapshot, ValuationTransitionSnapshot):
                _valuation_transition(previous, snapshot)
            elif isinstance(snapshot, ConfirmationTransitionSnapshot):
                _confirmation_transition(previous, snapshot)
            elif isinstance(snapshot, TaskTransitionSnapshot):
                _task_transition(previous, snapshot)
            elif previous is not None and isinstance(
                parse_snapshot(previous.snapshot),
                _DURABLE_SNAPSHOTS,
            ):
                raise IncidentError()
            if (
                event.signature != semantic_signature(finding)
                or event.request_id is not None
                or event.acknowledged_event_id is not None
                or event.request_scope is not None
                or (previous is not None and event.signature == previous.signature)
            ):
                raise IncidentError()
            acknowledgement = None
        elif event.event_type == "not_reported":
            if (
                isinstance(snapshot, _DURABLE_SNAPSHOTS)
                or previous is None
                or event.state != "unverified"
                or event.snapshot != previous.snapshot
                or event.source_occurred_at != previous.source_occurred_at
                or event.request_id is not None
                or event.acknowledged_event_id is not None
                or event.request_scope is not None
                or event.signature
                != not_reported_signature(binding, snapshot, event.source_occurred_at)
                or event.signature == previous.signature
            ):
                raise IncidentError()
            acknowledgement = None
        else:
            if (
                previous is None
                or previous.event_type == "acknowledged"
                or event.acknowledged_event_id != previous.id
                or event.state != previous.state
                or event.snapshot != previous.snapshot
                or event.signature != previous.signature
                or event.source_occurred_at != previous.source_occurred_at
                or event.detected_at != previous.detected_at
                or event.request_id in requests
                or event.request_scope not in {"real", "fixture"}
                or binding.source_scope not in {event.request_scope, "shared"}
            ):
                raise IncidentError()
            command = AcknowledgeCommand(
                scope=event.request_scope,
                expected_event_id=previous.id,
                request_id=event.request_id,
            )
            requests.add(command.request_id)
            acknowledgement = Acknowledgement(
                event_id=event.id,
                request_id=event.request_id,
                acknowledged_event_id=previous.id,
                acknowledged_at=recorded,
            )
        previous = event
        if records is not None:
            records.append(_record_at(binding_row, binding, event, snapshot, acknowledgement))
    return binding, previous, snapshot, acknowledgement


def _validate_stream(binding_row, events, *, checked_at, records=None):
    binding, previous, snapshot, acknowledgement = _admit_stream(
        binding_row, events, checked_at=checked_at, records=records
    )
    if records is not None:
        return records[-1]
    return _record_at(binding_row, binding, previous, snapshot, acknowledgement)


def _append(
    session,
    binding_row,
    previous,
    *,
    event_type,
    state,
    snapshot,
    source_occurred_at,
    detected_at,
    recorded_at,
    signature,
    request_id=None,
    request_scope=None,
    acknowledged_event_id=None,
):
    event = PlatformIncidentEvent(
        incident_id=binding_row.id,
        ordinal=previous.ordinal + 1 if previous else 1,
        previous_event_id=previous.id if previous else None,
        event_type=event_type,
        state=state,
        snapshot=snapshot,
        source_occurred_at=source_occurred_at,
        detected_at=detected_at,
        recorded_at=recorded_at,
        signature=signature,
        request_id=request_id,
        request_scope=request_scope,
        acknowledged_event_id=acknowledged_event_id,
    )
    event.id = event_id(event)
    session.add(event)
    session.flush([event])
    integer(event.sequence, positive=True)
    return event


@_safe
def append_finding(session, finding, *, detected_at, recorded_at):
    detected_at, recorded_at = moment(detected_at), moment(recorded_at)
    if recorded_at < detected_at:
        raise IncidentError()
    value = validate_finding(finding, detected_at=detected_at)
    identifier, signature = binding_id(value.binding), semantic_signature(value)
    with session.no_autoflush:
        _gate(session, value.binding.source_scope)
        _financial_catalog(session, [(value.binding, value.snapshot)])
        _lock(session)
        binding_row = _binding_copy(
            session.get(PlatformIncident, identifier, populate_existing=True)
        )
        previous = None
        if binding_row is None:
            if financial_evidence(value.snapshot) is not None:
                raise IncidentError()
            binding_row = PlatformIncident(
                id=identifier, **value.binding.model_dump(), first_detected_at=detected_at
            )
            session.add(binding_row)
            session.flush([binding_row])
        else:
            history = _events(session, identifier)
            _validate_stream(binding_row, history, checked_at=recorded_at)
            previous = history[-1]
            if detected_at < previous.detected_at:
                raise IncidentError()
            if financial_evidence(value.snapshot) is not None and not _financial_transition(
                previous, value.snapshot, writing=True
            ):
                return None
            if previous.signature == signature:
                return None
        if isinstance(value.snapshot, DecisionTransitionSnapshot):
            _decision_transition(previous, value.snapshot)
            decision_anchor = None
            if previous is not None:
                for prior_event in reversed(history):
                    prior_snapshot = parse_snapshot(prior_event.snapshot)
                    if _verified_decision(prior_snapshot):
                        decision_anchor = prior_snapshot
                        break
            _decision_progress(decision_anchor, value.snapshot)
        elif isinstance(value.snapshot, ComparisonTransitionSnapshot):
            _comparison_transition(previous, value.snapshot)
            comparison_anchor, comparison_reports = None, {}
            if previous is not None:
                for prior_event in history:
                    prior_snapshot = parse_snapshot(prior_event.snapshot)
                    if _verified_comparison(prior_snapshot):
                        comparison_anchor = prior_snapshot
                        comparison_reports[
                            prior_snapshot.comparison_transition.result.report.report_id
                        ] = prior_snapshot
            _comparison_progress(comparison_anchor, value.snapshot, comparison_reports)
        elif isinstance(value.snapshot, CorporateTransitionSnapshot):
            _corporate_transition(previous, value.snapshot)
            if previous is not None:
                for prior_event in reversed(history):
                    prior_snapshot = parse_snapshot(prior_event.snapshot)
                    if _verified_corporate(prior_snapshot):
                        _corporate_phase_progress(prior_snapshot, value.snapshot)
                        break
        elif isinstance(value.snapshot, ValuationTransitionSnapshot):
            _valuation_transition(previous, value.snapshot)
        elif isinstance(value.snapshot, ConfirmationTransitionSnapshot):
            _confirmation_transition(previous, value.snapshot)
        elif isinstance(value.snapshot, TaskTransitionSnapshot):
            _task_transition(previous, value.snapshot)
        elif previous is not None and isinstance(
            parse_snapshot(previous.snapshot),
            _DURABLE_SNAPSHOTS,
        ):
            raise IncidentError()
        return _append(
            session,
            binding_row,
            previous,
            event_type="observed",
            state=value.state,
            snapshot=value.snapshot.model_dump(mode="json"),
            source_occurred_at=value.source_occurred_at,
            detected_at=detected_at,
            recorded_at=recorded_at,
            signature=signature,
        )


@_safe
def append_not_reported(session, incident_id, *, detected_at, recorded_at):
    if type(incident_id) is not str or _HASH.fullmatch(incident_id) is None:
        raise IncidentError()
    detected_at, recorded_at = moment(detected_at), moment(recorded_at)
    if recorded_at < detected_at:
        raise IncidentError()
    with session.no_autoflush:
        # The caller's complete, gated observation batch owns scope selection.
        _gate(session, "real")
        _lock(session)
        binding_row = _binding_copy(
            session.get(PlatformIncident, incident_id, populate_existing=True)
        )
        if binding_row is None:
            raise IncidentError("INCIDENT_NOT_FOUND", 404)
        if binding_row.source_type == "task" and binding_row.source_key in DURABLE_SOURCE_KINDS:
            raise IncidentError()
        _gate(session, binding_row.source_scope)
        history = _events(session, incident_id)
        record = _validate_stream(binding_row, history, checked_at=recorded_at)
        _financial_catalog(session, [(record.binding, record.snapshot)])
        previous = history[-1]
        if detected_at < previous.detected_at:
            raise IncidentError()
        signature = not_reported_signature(
            _binding(binding_row),
            parse_snapshot(previous.snapshot),
            previous.source_occurred_at,
        )
        if previous.signature == signature:
            return None
        return _append(
            session,
            binding_row,
            previous,
            event_type="not_reported",
            state="unverified",
            snapshot=previous.snapshot,
            source_occurred_at=previous.source_occurred_at,
            detected_at=detected_at,
            recorded_at=recorded_at,
            signature=signature,
        )


def _receipt(binding_row, event, scope):
    return AcknowledgeReceipt(
        scope=scope,
        incident_id=binding_row.id,
        source_scope=binding_row.source_scope,
        version=event.ordinal,
        event_id=event.id,
        acknowledged_event_id=event.acknowledged_event_id,
        request_id=event.request_id,
        acknowledged_at=event.recorded_at,
    )


@_safe
def acknowledge(session, *, incident_id, command, now):
    command = AcknowledgeCommand.model_validate(command)
    now = moment(now)
    if type(incident_id) is not str or _HASH.fullmatch(incident_id) is None:
        raise IncidentError()
    with session.no_autoflush:
        _gate(session, command.scope)
        _lock(session)
        existing = _event_copy(
            session.scalar(
                select(PlatformIncidentEvent).where(
                    PlatformIncidentEvent.request_id == command.request_id
                )
            )
        )
        if existing is not None:
            if (
                existing.incident_id != incident_id
                or existing.acknowledged_event_id != command.expected_event_id
                or existing.request_scope != command.scope
            ):
                raise IncidentError("INCIDENT_REQUEST_CONFLICT", 409)
        binding_row = _binding_copy(
            session.get(PlatformIncident, incident_id, populate_existing=True)
        )
        if binding_row is None or binding_row.source_scope not in {command.scope, "shared"}:
            raise IncidentError("INCIDENT_NOT_FOUND", 404)
        history = _events(session, incident_id)
        record = _validate_stream(binding_row, history, checked_at=now)
        _financial_catalog(session, [(record.binding, record.snapshot)])
        previous = history[-1]
        if existing is not None:
            return _receipt(binding_row, existing, command.scope)
        if command.expected_event_id != previous.id:
            raise IncidentError("INCIDENT_HEAD_CHANGED", 409)
        if previous.event_type == "acknowledged":
            raise IncidentError("INCIDENT_ALREADY_ACKNOWLEDGED", 409)
        event = _append(
            session,
            binding_row,
            previous,
            event_type="acknowledged",
            state=previous.state,
            snapshot=previous.snapshot,
            source_occurred_at=previous.source_occurred_at,
            detected_at=previous.detected_at,
            recorded_at=now,
            signature=previous.signature,
            request_id=command.request_id,
            request_scope=command.scope,
            acknowledged_event_id=previous.id,
        )
        return _receipt(binding_row, event, command.scope)


@_safe
def read_rows(session, *, scope, watermark=None, checked_at):
    if scope not in {"real", "fixture"}:
        raise IncidentError()
    checked_at = moment(checked_at)
    with session.no_autoflush:
        _gate(session, scope)
        maximum = session.scalar(select(func.max(PlatformIncidentEvent.sequence))) or 0
        integer(maximum)
        if watermark is None:
            watermark = maximum
        integer(watermark)
        if watermark > maximum:
            raise IncidentError("INCIDENT_WATERMARK_INVALID", 409)
        bindings = list(
            _binding_copy(row)
            for row in session.scalars(
                select(PlatformIncident).where(PlatformIncident.source_scope.in_((scope, "shared")))
            )
        )
        events = list(
            _event_copy(row)
            for row in session.scalars(
                select(PlatformIncidentEvent)
                .join(PlatformIncident, PlatformIncident.id == PlatformIncidentEvent.incident_id)
                .where(PlatformIncident.source_scope.in_((scope, "shared")))
                .order_by(PlatformIncidentEvent.sequence)
            )
        )
    by_id = {row.id: row for row in bindings}
    if len(by_id) != len(bindings):
        raise IncidentError()
    grouped = defaultdict(list)
    seen, requests = set(), set()
    for event in events:
        if event.incident_id not in by_id or event.sequence in seen:
            raise IncidentError()
        seen.add(event.sequence)
        if event.sequence <= watermark:
            if event.request_id is not None:
                if event.request_id in requests:
                    raise IncidentError()
                requests.add(event.request_id)
            grouped[event.incident_id].append(event)
    rows = []
    for binding_row in bindings:
        if binding_row.source_scope not in {scope, "shared"}:
            raise IncidentError()
        _binding(binding_row)
        history = grouped[binding_row.id]
        if history:
            rows.append(_validate_stream(binding_row, history, checked_at=checked_at))
        elif not any(event.incident_id == binding_row.id for event in events):
            raise IncidentError()
    rows.sort(key=lambda row: (row.first_detected_at, row.incident_id), reverse=True)
    with session.no_autoflush:
        _financial_catalog(session, [(row.binding, row.snapshot) for row in rows])
    return watermark, rows


def _timeline_prefix(session, *, scope, incident_id, watermark, expected_event_id, checked_at):
    if (
        scope not in {"real", "fixture"}
        or type(incident_id) is not str
        or _HASH.fullmatch(incident_id) is None
        or type(expected_event_id) is not str
        or _HASH.fullmatch(expected_event_id) is None
    ):
        raise IncidentError()
    watermark = integer(watermark, positive=True)
    checked_at = moment(checked_at)
    with session.no_autoflush:
        _gate(session, scope)
        maximum = session.scalar(select(func.max(PlatformIncidentEvent.sequence)))
        maximum = integer(0 if maximum is None else maximum)
        if watermark > maximum:
            raise IncidentError("INCIDENT_WATERMARK_INVALID", 409)
        bindings = list(
            session.scalars(
                select(PlatformIncident).where(
                    PlatformIncident.id == incident_id,
                    PlatformIncident.source_scope.in_((scope, "shared")),
                )
            )
        )
        if not bindings:
            raise IncidentError("INCIDENT_NOT_FOUND", 404)
        if len(bindings) != 1:
            raise IncidentError()
        binding_row = _binding_copy(bindings[0])
        if binding_row.id != incident_id or binding_row.source_scope not in {scope, "shared"}:
            raise IncidentError()
        events = list(
            _event_copy(event)
            for event in session.scalars(
                select(PlatformIncidentEvent)
                .where(
                    PlatformIncidentEvent.incident_id == incident_id,
                    PlatformIncidentEvent.sequence <= watermark,
                )
                .order_by(PlatformIncidentEvent.sequence)
            )
        )
    if not events:
        raise IncidentError("INCIDENT_NOT_FOUND", 404)
    # SQL selects the persisted prefix, but an identity-map instance may carry
    # a stale/local sequence. Check every detached value, not just this page.
    for event in events:
        if integer(event.sequence, positive=True) > watermark:
            raise IncidentError()
    return binding_row, events


@_safe
def read_timeline(session, *, scope, incident_id, watermark, expected_event_id, checked_at):
    """Validate one complete fixed prefix for current internal history readers."""
    binding_row, events = _timeline_prefix(
        session,
        scope=scope,
        incident_id=incident_id,
        watermark=watermark,
        expected_event_id=expected_event_id,
        checked_at=checked_at,
    )
    records = []
    head = _validate_stream(binding_row, events, checked_at=checked_at, records=records)
    if head.event_id != expected_event_id:
        raise IncidentError("INCIDENT_HEAD_CHANGED", 409)
    with session.no_autoflush:
        _financial_catalog(session, [(head.binding, head.snapshot)])
    return [
        TimelineEntry(
            sequence=event.sequence,
            event_type=event.event_type,
            previous_event_id=event.previous_event_id,
            record=record,
        )
        for event, record in reversed(list(zip(events, records, strict=True)))
    ]


@_safe
def read_timeline_page(
    session, *, scope, incident_id, watermark, expected_event_id, limit, now, database, cursor
):
    """Admit the complete detached prefix before projecting just this page.

    This remains an O(history) verification, not a SQL LIMIT or a trust cache.
    The selected DTOs cannot escape before all hashes and progress anchors pass.
    """
    from laicai.platform.incident_timeline_pages import _assemble_page

    if type(limit) is not int or not 1 <= limit <= 20:
        raise IncidentError()
    now = moment(now)
    checked_at = cursor.checked_at if cursor is not None else now
    binding_row, events = _timeline_prefix(
        session,
        scope=scope,
        incident_id=incident_id,
        watermark=watermark,
        expected_event_id=expected_event_id,
        checked_at=checked_at,
    )
    binding, head, snapshot, _ = _admit_stream(binding_row, events, checked_at=checked_at)
    if head.id != expected_event_id:
        raise IncidentError("INCIDENT_HEAD_CHANGED", 409)
    with session.no_autoflush:
        _financial_catalog(session, [(binding, snapshot)])
    total = len(events)
    offset = cursor.offset if cursor is not None else 0
    if type(offset) is not int or not 0 <= offset < total or offset % limit:
        raise IncidentError()
    selected = []
    for event in reversed(events[max(0, total - offset - limit) : total - offset]):
        snapshot = parse_snapshot(event.snapshot)
        acknowledgement = (
            Acknowledgement(
                event_id=event.id,
                request_id=event.request_id,
                acknowledged_event_id=event.acknowledged_event_id,
                acknowledged_at=event.recorded_at,
            )
            if event.event_type == "acknowledged"
            else None
        )
        selected.append(
            TimelineEntry(
                sequence=event.sequence,
                event_type=event.event_type,
                previous_event_id=event.previous_event_id,
                record=_record_at(binding_row, binding, event, snapshot, acknowledgement),
            )
        )
    return _assemble_page(
        selected,
        total=total,
        scope=scope,
        incident_id=incident_id,
        head_event_id=expected_event_id,
        watermark=watermark,
        limit=limit,
        now=now,
        database=database,
        cursor=cursor,
    )
