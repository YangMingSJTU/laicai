"""Detached normal-monitor evidence only; never open a DB, process or HTTP client."""

import hashlib
import json
import re
from datetime import date, timedelta
from types import SimpleNamespace

import current_api_monitor_checks as checks
import current_api_monitor_fixture as fixture

from laicai.execution import replay
from laicai.platform import incident_contract, incident_store, task_source_delivery
from laicai.platform.incident_models import PlatformIncident, PlatformIncidentEvent
from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus
from laicai.platform.models import ResearchRun
from laicai.platform.research_jobs import WindowSpec
from laicai.platform.task_source_contract import TaskSourceCapture, validate_source_event
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery
from laicai.platform.task_source_models import PlatformTaskSourceEvent
from laicai.platform.task_transition_contract import TaskTransitionSnapshot, source_fingerprint

CONTRACT = "local-monitor-drain-delivery/v1"
CODE = "LOCAL_MONITOR_DRAIN_EVIDENCE_INVALID"
MODELS = {
    model.__tablename__: model
    for model in (
        ResearchRun,
        PlatformTaskSourceEvent,
        PlatformTaskSourceDelivery,
        PlatformIncident,
        PlatformIncidentEvent,
    )
}
MAX_TOTAL_BYTES = checks.MAX_TOTAL_BYTES
CAPTURE_TABLE = "platform_task_source_capture"
CREATION_FIELDS = {
    "contract",
    "run_id",
    "run",
    "source",
    "first_confirmed_at",
    "create_started_at",
    "precommit_at",
    "commit_confirmed_at",
}


class MonitorDrainRejected(ValueError):
    def __init__(self):
        self.code = CODE
        super().__init__(CODE)


def require(value):
    if not value:
        raise MonitorDrainRejected()


def _tables(snapshot):
    require(type(snapshot) is dict and set(snapshot) == {"tables", "fingerprint"})
    tables, fingerprint = snapshot["tables"], snapshot["fingerprint"]
    require(type(tables) is dict and type(fingerprint) is dict)
    require(
        len(tables) == 69
        and len(fingerprint) == 72
        and set(MODELS) | {CAPTURE_TABLE} <= set(tables)
    )
    require(set(fingerprint) - {"triggers", "sequence_definition", "sequence_state"} == set(tables))
    budget = 0
    for name, rows in tables.items():
        require(type(name) is str and re.fullmatch(r"[a-z_][a-z0-9_]*", name) is not None)
        require(type(rows) is list and len(rows) <= checks.MAX_ROWS)
        require(all(type(raw) is str for raw in rows) and rows == sorted(rows))
        require(
            type(fingerprint[name]) is str
            and re.fullmatch(r"[0-9a-f]{64}", fingerprint[name]) is not None
        )
        for raw in rows:
            budget += len(raw.encode("utf-8"))
            require(budget <= MAX_TOTAL_BYTES)
            checks.decode(
                raw
            )  # Strict duplicate/nonfinite/object admission, including nested JSON.
        if name in MODELS or name == CAPTURE_TABLE:
            # Match the existing fingerprint formula without reserializing a SQL row.
            digest = hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()
            require(fingerprint[name] == digest)
    return {
        name: checks._indexed(
            tables[name],
            model,
            key="source_event_id" if model is PlatformTaskSourceDelivery else "id",
        )
        for name, model in MODELS.items()
    }


def _clocks(creation, first_status, running_status, released_at, finished_at):
    require(type(first_status) is dict and type(running_status) is dict)
    first = IncidentMonitorStatus.model_validate(first_status)
    checks.first_cycle(first_status, api_started_at=first.process_started_at)
    running = IncidentMonitorStatus.model_validate(running_status)
    require(
        running.scope == "fixture"
        and running.enabled is True
        and running.state == "running"
        and running.attempt is not None
        and running.attempt.cycle == 2
        and running.attempt.outcome == "running"
        and running.attempt.started_at is not None
        and running.attempt.finished_at is None
        and running.observer_context == first.observer_context
        and running.process_started_at == first.process_started_at
        and running.last_commit == first.last_commit
    )
    require(running.attempt.queued_at >= first.attempt.finished_at + checks.CYCLE_LOWER_BOUND)
    confirmed = checks.clock(creation["commit_confirmed_at"])
    released, finished = checks.clock(released_at), checks.clock(finished_at)
    require(
        first.checked_at
        <= checks.clock(creation["first_confirmed_at"])
        < checks.clock(creation["create_started_at"])
        <= checks.clock(creation["source"]["captured_at"])
        <= checks.clock(creation["precommit_at"])
        <= confirmed
        < running.attempt.started_at
        <= running.checked_at
        <= released
        <= finished
        <= confirmed + timedelta(seconds=300)
    )
    return first, running, confirmed, released, finished


def _source(creation, indexed):
    require(type(creation) is dict and set(creation) == CREATION_FIELDS)
    require(creation["contract"] == fixture.CREATION_CONTRACT)
    source = validate_source_event(creation["source"])
    require(
        source.id == 1
        and source.source_relation == "research_runs"
        and source.operation == "insert"
        and source.before is None
        and source.context is None
        and source.run_id == creation["run_id"]
        and source.after.status == "blocked"
        and source.after.reason_code == "SOURCE_NOT_VERIFIED"
        and source.after.data_mode == "fixture"
        and source.after.kind == "backfill"
        and source.after.instrument_id.startswith("TEST:")
    )
    sources = indexed["platform_task_source_events"]
    runs = indexed["research_runs"]
    require(len(sources) == len(runs) == 1 and source.id in sources and source.run_id in runs)
    require(validate_source_event(sources[source.id][1]) == source)
    run = checks.typed(creation["run"], ResearchRun)
    require(run == runs[source.run_id][1] and run["id"] == source.run_id)
    require(
        run["status"] == "blocked"
        and run["reason_code"] == "PROVIDER_NOT_REGISTERED"
        and run["attempt"] == 0
        and run["attempt_token"] is None
        and run["observation_id"] is None
        and run["snapshot_id"] is None
    )
    spec = WindowSpec.model_validate(run["request"])
    require(spec.data_mode == "fixture" and spec.kind == "backfill")
    require(run["idempotency_key"] == spec.identity() and run["source_id"] == spec.source_id)
    for key, value in source.after.model_dump().items():
        if key not in run or key == "reason_code":
            continue
        actual = date.fromisoformat(run[key]) if key == "decision_date" else run[key]
        require(actual == value)
    for key in ("instrument_id", "data_mode", "kind", "window_start", "window_end"):
        require(run[key] == getattr(spec, key))
    require(date.fromisoformat(run["decision_date"]) == spec.decision_date)
    return source


def validate_delivery(snapshot, creation, first_status, running_status, released_at, finished_at):
    """Validate one exact TEST fault delivered by the cycle held during shutdown.

    Recorded clocks are the original pre-INSERT sample, not the later commit.
    Complete global prefixes, unchanged business facts and actual resource
    ownership remain the enclosing acceptance's independent responsibilities.
    """
    try:
        indexed = _tables(snapshot)
        source = _source(creation, indexed)
        markers = snapshot["tables"][CAPTURE_TABLE]
        require(len(markers) == 1)
        marker = TaskSourceCapture.model_validate(checks.decode(markers[0]))
        first, running, confirmed, released, finished = _clocks(
            creation, first_status, running_status, released_at, finished_at
        )
        deliveries = indexed["platform_task_source_deliveries"]
        require(len(deliveries) == 1 and source.id in deliveries)
        receipt = deliveries[source.id][1]
        binding = task_source_delivery._binding(source)
        incident_id = incident_contract.binding_id(binding)
        incidents = indexed["platform_incidents"]
        require(incident_id in incidents)
        incident = incidents[incident_id][1]
        events = [
            row
            for _, row in indexed["platform_incident_events"].values()
            if row["incident_id"] == incident_id
        ]
        require(len(events) == 1)
        event = events[0]
        require(
            receipt["contract"] == "platform-task-delivery/v1"
            and receipt["outcome"] == "observed"
            and receipt["source_fingerprint"] == source_fingerprint(source)
            and receipt["incident_id"] == incident_id
            and receipt["event_id"] == event["id"]
            and event["event_type"] == "observed"
            and event["state"] == "open"
            and running.attempt.started_at
            <= event["detected_at"]
            == event["recorded_at"]
            == receipt["recorded_at"]
            <= running.checked_at
            and event["detected_at"] > confirmed
        )
        record = incident_store._validate_stream(
            SimpleNamespace(**incident), [SimpleNamespace(**event)], checked_at=finished
        )
        transition = TaskTransitionSnapshot.model_validate(event["snapshot"]).task_transition
        expected = task_source_delivery._finding(
            None, source, [], None, started=marker.started_at, checked=event["detected_at"]
        )
        require(
            expected is not None
            and expected.snapshot == TaskTransitionSnapshot.model_validate(event["snapshot"])
            and expected.source_occurred_at == event["source_occurred_at"]
            and transition.source == source
            and transition.source_fingerprint == source_fingerprint(source)
            and transition.assessment == "fault"
            and transition.historical is False
            and transition.basis_event_id is None
            and transition.fault.origin == "source"
            and transition.fault.source_event_id == source.id
            and transition.fault.platform_event_id is None
            and transition.fault.reason_code == "SOURCE_NOT_VERIFIED"
        )
        return {
            "contract": CONTRACT,
            "source_event_id": source.id,
            "source_fingerprint": source_fingerprint(source),
            "run_id": source.run_id,
            "incident_id": incident_id,
            "event_id": event["id"],
            "event_sequence": event["sequence"],
            "observer_context": running.observer_context,
            "first_cycle": first.attempt.cycle,
            "running_cycle": running.attempt.cycle,
            "source_commit_confirmed_at": replay.encode(confirmed),
            "delivery_recorded_at": replay.encode(receipt["recorded_at"]),
            "released_at": replay.encode(released),
            "finished_at": replay.encode(finished),
            "incident": record.model_dump(mode="json"),
        }
    except MonitorDrainRejected:
        raise
    except Exception:
        raise MonitorDrainRejected() from None
