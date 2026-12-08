"""Canonical, controlled incident content; never provider text or financial input."""

import hashlib
import json
from datetime import datetime, timedelta

from pydantic import ValidationError

from laicai.execution import subjects
from laicai.platform.alert_pages import COVERAGE as TASK_KEYS
from laicai.platform.alert_pages import _subject_clocks
from laicai.platform.incident_schemas import (
    ComparisonSnapshot,
    CorporateSnapshot,
    Finding,
    IncidentBinding,
    ValuationSnapshot,
    parse_snapshot,
)
from laicai.platform.scan_records import COMPONENT_SCOPES, FINANCIAL, MAX_SAFE
from laicai.platform.task_transition_contract import (
    TaskTransitionSnapshot,
    assessment_state,
    source_occurred_at,
    task_identity,
)

LOCK_KEY = (91817, 20261016)
FINANCIAL_KINDS = frozenset(
    {
        "order_confirmation",
        "corporate_action",
        "account_valuation",
        "account_comparison",
        "decision_window",
    }
)


class IncidentError(ValueError):
    def __init__(self, code="INCIDENTS_STORAGE_UNAVAILABLE", status=503):
        self.code, self.status = code, status
        super().__init__(code)


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def source_id(source_type, key):
    return hashlib.sha256(f"incident-source/v1:{source_type}:{key}".encode()).hexdigest()


def moment(value):
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise IncidentError()
    return value


def integer(value, *, positive=False):
    if type(value) is not int or not int(positive) <= value <= MAX_SAFE:
        raise IncidentError()
    return value


def _utc_tree(value):
    if isinstance(value, datetime):
        moment(value)
    elif isinstance(value, dict):
        for child in value.values():
            _utc_tree(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _utc_tree(child)


def binding_id(binding):
    try:
        value = IncidentBinding.model_validate(binding)
        if value.source_scope == "shared" and value.source_type != "scan":
            raise IncidentError()
        if value.source_type == "scan":
            if (
                value.source_key not in COMPONENT_SCOPES
                or (
                    value.source_scope != COMPONENT_SCOPES[value.source_key]
                    and not (value.source_key in FINANCIAL and value.source_scope == "fixture")
                )
                or value.source_id != source_id("scan", value.source_key)
                or value.instrument_id is not None
            ):
                raise IncidentError()
        elif value.source_type == "monitor":
            if (
                value.source_key != "source_snapshot"
                or value.source_id != source_id("monitor", "source_snapshot")
                or value.instrument_id is not None
            ):
                raise IncidentError()
        elif value.source_key not in TASK_KEYS:
            raise IncidentError()
        if value.instrument_id is not None and value.instrument_id.startswith("TEST:") != (
            value.source_scope == "fixture"
        ):
            raise IncidentError()
        return digest(
            {"contract": "platform-incident-binding/v1", "binding": value.model_dump(mode="json")}
        )
    except (ValidationError, TypeError, ValueError, OverflowError):
        raise IncidentError() from None


def financial_evidence(snapshot):
    """Closed variants, not arbitrary evidence dictionaries or source text."""
    if isinstance(snapshot, ValuationSnapshot):
        return "account_valuation", snapshot.valuation
    if isinstance(snapshot, CorporateSnapshot):
        return "corporate_action", snapshot.corporate
    if isinstance(snapshot, ComparisonSnapshot):
        return "account_comparison", snapshot.comparison
    return None


def financial_identity(binding):
    try:
        value = IncidentBinding.model_validate(binding)
        if value.source_type != "task" or value.source_key not in FINANCIAL_KINDS:
            raise IncidentError()
        subjects.require_mode(value.instrument_id, value.source_scope)
        return value.source_scope, value.instrument_id
    except (ValueError, TypeError):
        raise IncidentError() from None


def financial_context(previous, *, kind):
    """Original visible subject and recovery baseline, never mutable job facts."""
    try:
        if kind not in {"account_valuation", "corporate_action", "account_comparison"}:
            raise IncidentError()
        snapshot = parse_snapshot(previous.snapshot)
        controlled = financial_evidence(snapshot)
        if controlled is not None:
            actual_kind, evidence = controlled
            if actual_kind != kind:
                raise IncidentError()
            verified = evidence.verification == "verified"
            result = {
                "object_id": evidence.object_id,
                "currency": evidence.currency,
                "reference_kind": "source_check" if verified else evidence.reference_kind,
                "reference_at": evidence.source_checked_at if verified else evidence.reference_at,
                "record_fingerprint": evidence.record_fingerprint,
            }
            if kind == "account_comparison":
                for side in ("strategy", "benchmark"):
                    for field in ("revision", "valuation_sequence"):
                        result[f"minimum_{side}_{field}"] = getattr(
                            evidence, f"checked_{side}_{field}"
                        )
            else:
                result.update(
                    account_role=evidence.account_role, minimum_revision=evidence.checked_revision
                )
        else:
            task = snapshot.task
            if task is None or task.kind != kind or task.instrument_id is None:
                raise IncidentError()
            subjects.mode_for(task.instrument_id)
            subject = task.comparison_job if kind == "account_comparison" else task.account_job
            if subject is None:
                raise IncidentError()
            result = {
                "object_id": task.object_id,
                "currency": subject.currency,
                "reference_kind": "source_check",
                "reference_at": task.occurred_at,
                "record_fingerprint": None,
            }
            if kind == "account_comparison":
                for side in ("strategy", "benchmark"):
                    source = getattr(subject, side)
                    result[f"minimum_{side}_revision"] = source.current_revision
                    result[f"minimum_{side}_valuation_sequence"] = source.current_valuation_sequence
            else:
                result.update(
                    account_role=subject.account_role, minimum_revision=subject.current_revision
                )
        return result
    except (ValidationError, TypeError, ValueError, KeyError, AttributeError):
        raise IncidentError() from None


def valuation_context(previous):
    return financial_context(previous, kind="account_valuation")


def _valuation_finding(value, detected_at):
    financial_identity(value.binding)
    evidence = value.snapshot.valuation
    verified = evidence.verification == "verified"
    if (
        value.binding.source_type != "task"
        or value.binding.source_key != "account_valuation"
        or value.state != ("recovered" if verified else "unverified")
        or value.source_occurred_at != (evidence.source_checked_at if verified else None)
    ):
        raise IncidentError()
    if detected_at is not None:
        moment(detected_at)
        if (
            evidence.reference_at > detected_at
            or (verified and evidence.source_checked_at > detected_at)
            or (not verified and evidence.reference_at != detected_at)
        ):
            raise IncidentError()
    return value


def validate_finding(finding, *, detected_at=None):
    try:
        value = Finding.model_validate(finding)
        binding_id(value.binding)
        _utc_tree(value.model_dump())
        from laicai.platform.decision_transition_contract import DecisionTransitionSnapshot
        from laicai.platform.decision_transition_contract import assessment_state as decision_state

        if isinstance(value.snapshot, DecisionTransitionSnapshot):
            evidence = value.snapshot.decision_transition
            source = evidence.source_projection
            if (
                value.binding.source_type != "task"
                or value.binding.source_key != "decision_window"
                or value.binding.source_scope != source.identity.data_mode
                or value.binding.instrument_id != source.identity.instrument_id
                or value.binding.source_id != source.subject_reference
                or value.state != decision_state(evidence)
                or value.source_occurred_at != source.after.last_checked_at
            ):
                raise IncidentError()
            clocks = [evidence.capture_started_at, source.captured_at]
            clocks.extend(
                ref.occurred_at for ref in (evidence.fault, evidence.missed) if ref is not None
            )
            if evidence.legacy_notice is not None:
                clocks.append(evidence.legacy_notice.occurred_at)
                if evidence.legacy_notice.source_checked_at is not None:
                    clocks.append(evidence.legacy_notice.source_checked_at)
            if detected_at is not None and any(clock > moment(detected_at) for clock in clocks):
                raise IncidentError()
            return value
        from laicai.platform.comparison_transition_contract import ComparisonTransitionSnapshot
        from laicai.platform.comparison_transition_contract import (
            assessment_state as comparison_state,
        )

        if isinstance(value.snapshot, ComparisonTransitionSnapshot):
            evidence = value.snapshot.comparison_transition
            source = evidence.source_projection
            if (
                value.binding.source_type != "task"
                or value.binding.source_key != "account_comparison"
                or value.binding.source_scope != source.identity.data_mode
                or value.binding.instrument_id != source.identity.instrument_id
                or value.binding.source_id != source.subject_reference
                or value.state != comparison_state(evidence)
                or value.source_occurred_at != source.after.last_checked_at
            ):
                raise IncidentError()
            clocks = [evidence.capture_started_at, source.captured_at]
            if evidence.fault is not None:
                clocks.append(evidence.fault.occurred_at)
            if evidence.legacy_check is not None:
                clocks.append(evidence.legacy_check.reference_at)
                if evidence.legacy_check.source_checked_at is not None:
                    clocks.append(evidence.legacy_check.source_checked_at)
            if detected_at is not None and any(clock > moment(detected_at) for clock in clocks):
                raise IncidentError()
            return value
        from laicai.platform.corporate_transition_contract import CorporateTransitionSnapshot
        from laicai.platform.corporate_transition_contract import (
            assessment_state as corporate_state,
        )

        if isinstance(value.snapshot, CorporateTransitionSnapshot):
            evidence = value.snapshot.corporate_transition
            source = evidence.source_projection
            if (
                value.binding.source_type != "task"
                or value.binding.source_key != "corporate_action"
                or value.binding.source_scope != source.identity.data_mode
                or value.binding.instrument_id != source.identity.instrument_id
                or value.binding.source_id != source.subject_reference
                or value.state != corporate_state(evidence)
                or value.source_occurred_at != source.after.last_checked_at
            ):
                raise IncidentError()
            clocks = [evidence.capture_started_at, source.captured_at]
            if evidence.fault is not None:
                clocks.append(evidence.fault.occurred_at)
            if evidence.legacy_check is not None:
                clocks.append(evidence.legacy_check.reference_at)
            if detected_at is not None and any(clock > moment(detected_at) for clock in clocks):
                raise IncidentError()
            return value
        from laicai.platform.valuation_transition_contract import (
            ValuationTransitionSnapshot,
        )
        from laicai.platform.valuation_transition_contract import (
            assessment_state as valuation_state,
        )

        if isinstance(value.snapshot, ValuationTransitionSnapshot):
            evidence = value.snapshot.valuation_transition
            source = evidence.source_projection
            if (
                value.binding.source_type != "task"
                or value.binding.source_key != "account_valuation"
                or value.binding.source_scope != source.identity.data_mode
                or value.binding.instrument_id != source.identity.instrument_id
                or value.binding.source_id != source.subject_reference
                or value.state != valuation_state(evidence)
                or value.source_occurred_at != source.after.last_checked_at
            ):
                raise IncidentError()
            clocks = [evidence.capture_started_at, source.captured_at]
            if evidence.fault is not None:
                clocks.append(evidence.fault.occurred_at)
            if evidence.legacy_check is not None:
                clocks.append(evidence.legacy_check.reference_at)
            if detected_at is not None and any(clock > moment(detected_at) for clock in clocks):
                raise IncidentError()
            return value
        from laicai.platform.confirmation_transition_contract import (
            ConfirmationTransitionSnapshot,
            projection_occurred_at,
        )
        from laicai.platform.confirmation_transition_contract import (
            assessment_state as confirmation_state,
        )

        if isinstance(value.snapshot, ConfirmationTransitionSnapshot):
            evidence = value.snapshot.confirmation_transition
            source = evidence.source_projection
            identity = source.identity
            if (
                value.binding.source_type != "task"
                or value.binding.source_key != "order_confirmation"
                or value.binding.source_scope != identity.data_mode
                or value.binding.instrument_id != identity.instrument_id
                or value.binding.source_id
                != hashlib.sha256(
                    f"alerts/v1:order_confirmation:{source.run_id}".encode()
                ).hexdigest()
                or value.state != confirmation_state(evidence)
                or value.source_occurred_at != projection_occurred_at(source)
            ):
                raise IncidentError()
            clocks = [evidence.capture_started_at, source.captured_at, value.source_occurred_at]
            if evidence.fault is not None:
                clocks.append(evidence.fault.occurred_at)
            if detected_at is not None and any(clock > moment(detected_at) for clock in clocks):
                raise IncidentError()
            return value
        if isinstance(value.snapshot, TaskTransitionSnapshot):
            evidence = value.snapshot.task_transition
            source = evidence.source
            kind, scope, instrument = task_identity(source)
            if (
                value.binding.source_type != "task"
                or value.binding.source_key != kind
                or value.binding.source_scope != scope
                or value.binding.instrument_id != instrument
                or value.binding.source_id
                != hashlib.sha256(f"alerts/v1:{kind}:{source.run_id}".encode()).hexdigest()
                or value.state != assessment_state(evidence.assessment)
                or value.source_occurred_at != source_occurred_at(source)
            ):
                raise IncidentError()
            if detected_at is not None and any(
                clock > moment(detected_at)
                for clock in (
                    evidence.capture_started_at,
                    source.captured_at,
                    evidence.fault.occurred_at,
                    value.source_occurred_at,
                )
            ):
                raise IncidentError()
            return value
        if isinstance(value.snapshot, ValuationSnapshot):
            return _valuation_finding(value, detected_at)
        if isinstance(value.snapshot, (CorporateSnapshot, ComparisonSnapshot)):
            financial_identity(value.binding)
            kind, evidence = financial_evidence(value.snapshot)
            verified = evidence.verification == "verified"
            if (
                value.binding.source_type != "task"
                or value.binding.source_key != kind
                or value.state != ("recovered" if verified else "unverified")
                or value.source_occurred_at != (evidence.source_checked_at if verified else None)
            ):
                raise IncidentError()
            if detected_at is not None:
                moment(detected_at)
                if (
                    evidence.reference_at > detected_at
                    or (verified and evidence.source_checked_at > detected_at)
                    or (not verified and evidence.reference_at != detected_at)
                ):
                    raise IncidentError()
            return value
        task, scan, monitor = value.snapshot.task, value.snapshot.scan, value.snapshot.monitor
        if value.binding.source_type == "task":
            if value.binding.source_key in FINANCIAL_KINDS:
                financial_identity(value.binding)
            if (
                task is None
                or task.id != value.binding.source_id
                or task.kind != value.binding.source_key
                or task.instrument_id != value.binding.instrument_id
                or value.state
                != {
                    "active": "open",
                    "waiting": "waiting",
                    "recovered": "recovered",
                    "closed": "closed",
                }[task.state]
                or value.source_occurred_at != task.occurred_at
            ):
                raise IncidentError()
        elif value.binding.source_type == "scan":
            if scan is None or scan.item.key != value.binding.source_key:
                raise IncidentError()
            item, cycle = scan.item, scan.cycle_started_at
            if (
                item.execution_scope != value.binding.source_scope
                or value.source_occurred_at != (item.last_scan or item.started_at)
                or (
                    (scan.configuration_match == "mismatch")
                    != (item.reason_code == "SCAN_CONFIGURATION_MISMATCH")
                )
            ):
                raise IncidentError()
            if scan.worker_mode is None and item.state not in {"missing", "invalid"}:
                raise IncidentError()
            skipped = value.binding.source_key in FINANCIAL and scan.worker_mode == "research_only"
            if value.binding.source_scope == "shared" and (
                item.state == "disabled"
                or item.state == "not_scheduled"
                and not skipped
                or scan.configuration_match == "mismatch"
            ):
                raise IncidentError()
            if skipped != (item.state == "not_scheduled") or (
                skipped and item.reason_code != "RESEARCH_ONLY_NOT_SCHEDULED"
            ):
                raise IncidentError()
            for clock in (item.started_at, item.last_scan):
                if clock is not None and (cycle is None or clock < cycle):
                    raise IncidentError()
            # A returned scan can attest to scanner recovery, never job success.
            expected = (
                "recovered"
                if scan.item.state == "fresh" and scan.item.outcome == "returned"
                else "open"
                if scan.item.state in {"late", "missing", "invalid", "failed"}
                or scan.item.outcome == "dispatch_errors"
                else "waiting"
                if scan.item.state in {"pending", "running"}
                else "unverified"
            )
            if value.state != expected:
                raise IncidentError()
        elif monitor is None or value.state != "unverified" or value.source_occurred_at is not None:
            raise IncidentError()
        if detected_at is not None:
            moment(detected_at)
            if value.source_occurred_at is not None and value.source_occurred_at > detected_at:
                raise IncidentError()
            if task is not None and any(
                clock > detected_at
                for clock in [
                    task.occurred_at,
                    *_subject_clocks(task),
                    *([task.recovery.occurred_at] if task.recovery else []),
                ]
            ):
                raise IncidentError()
            if scan is not None and any(
                clock is not None and clock > detected_at
                for clock in (scan.cycle_started_at, scan.item.started_at, scan.item.last_scan)
            ):
                raise IncidentError()
            if scan is not None and scan.item.state in {"fresh", "late", "pending", "running"}:
                anchor = scan.item.last_scan or scan.item.started_at or scan.cycle_started_at
                if anchor is None or (
                    (detected_at - anchor <= timedelta(seconds=180)) != (scan.item.state != "late")
                ):
                    raise IncidentError()
        return value
    except (ValidationError, TypeError, ValueError, KeyError, OverflowError):
        raise IncidentError() from None


def semantic_signature(finding):
    value = validate_finding(finding)
    return _signature(value)


def _signature(value):
    from laicai.platform.comparison_transition_contract import ComparisonTransitionSnapshot
    from laicai.platform.confirmation_transition_contract import ConfirmationTransitionSnapshot
    from laicai.platform.corporate_transition_contract import CorporateTransitionSnapshot
    from laicai.platform.decision_transition_contract import DecisionTransitionSnapshot
    from laicai.platform.valuation_transition_contract import ValuationTransitionSnapshot

    if isinstance(value.snapshot, DecisionTransitionSnapshot):
        return digest(
            {
                "contract": "platform-incident-decision-transition-semantic/v1",
                "finding": value.model_dump(mode="json"),
            }
        )
    if isinstance(value.snapshot, ComparisonTransitionSnapshot):
        return digest(
            {
                "contract": "platform-incident-comparison-transition-semantic/v1",
                "finding": value.model_dump(mode="json"),
            }
        )
    if isinstance(value.snapshot, CorporateTransitionSnapshot):
        return digest(
            {
                "contract": "platform-incident-corporate-transition-semantic/v1",
                "finding": value.model_dump(mode="json"),
            }
        )
    if isinstance(value.snapshot, ValuationTransitionSnapshot):
        return digest(
            {
                "contract": "platform-incident-valuation-transition-semantic/v1",
                "finding": value.model_dump(mode="json"),
            }
        )

    if isinstance(value.snapshot, ConfirmationTransitionSnapshot):
        return digest(
            {
                "contract": "platform-incident-confirmation-transition-semantic/v1",
                "finding": value.model_dump(mode="json"),
            }
        )
    if isinstance(value.snapshot, TaskTransitionSnapshot):
        return digest(
            {
                "contract": "platform-incident-task-transition-semantic/v1",
                "finding": value.model_dump(mode="json"),
            }
        )
    if isinstance(value.snapshot, ValuationSnapshot):
        data = value.model_dump(mode="json")
        evidence = data["snapshot"]["valuation"]
        evidence.pop("basis_event_id")
        if evidence["verification"] == "unverified":
            evidence.pop("reference_at")
        return digest({"contract": "platform-incident-valuation-semantic/v1", "finding": data})
    if isinstance(value.snapshot, (CorporateSnapshot, ComparisonSnapshot)):
        data = value.model_dump(mode="json")
        field = "corporate" if isinstance(value.snapshot, CorporateSnapshot) else "comparison"
        evidence = data["snapshot"][field]
        evidence.pop("basis_event_id")
        if evidence["verification"] == "unverified":
            evidence.pop("reference_at")
        return digest(
            {"contract": "platform-incident-financial-check-semantic/v1", "finding": data}
        )
    data = value.model_dump(mode="json")
    data.pop("source_occurred_at")
    if data["snapshot"]["scan"] is not None:
        evidence = data["snapshot"]["scan"]
        evidence.pop("cycle_started_at")
        # Routine call generations are not new incidents. A different malformed
        # record is new evidence, however: persist its proof so natural clock
        # catch-up cannot later be mistaken for a genuine subsequent scan.
        if evidence["item"]["state"] != "invalid":
            evidence.pop("record_fingerprint", None)
        evidence["item"].pop("started_at")
        evidence["item"].pop("last_scan")
    if data["snapshot"]["task"] is not None:

        def strip(item):
            if isinstance(item, dict):
                return {
                    key: strip(child)
                    for key, child in item.items()
                    if key
                    not in {
                        "occurred_at",
                        "next_attempt_at",
                        "next_check_at",
                        "last_checked_at",
                        "valuation_checked_at",
                    }
                }
            return [strip(child) for child in item] if isinstance(item, list) else item

        data["snapshot"]["task"] = strip(data["snapshot"]["task"])
    return digest({"contract": "platform-incident-semantic/v1", "finding": data})


def not_reported_signature(binding, snapshot, source_occurred_at):
    value = Finding(
        binding=binding,
        state="unverified",
        snapshot=snapshot,
        source_occurred_at=source_occurred_at,
    )
    return digest({"contract": "platform-incident-not-reported/v1", "signature": _signature(value)})


def event_content(event):
    fields = (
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
    value = {key: getattr(event, key) for key in fields}
    snapshot = parse_snapshot(value["snapshot"])
    value["snapshot"] = snapshot.model_dump(mode="json")
    for key in ("source_occurred_at", "detected_at", "recorded_at"):
        clock = value[key]
        if clock is not None:
            moment(clock)
            value[key] = clock.isoformat().replace("+00:00", "Z")
    return {"contract": "platform-incident-event/v1", "event": value}


def event_id(event):
    return digest(event_content(event))
