"""Pure original-row causal proof for the finite Worker-alert recovery case.

No Session, provider, filesystem or process participates. Financial arithmetic
is supplied by the separate normal replay oracle; this closes its immutable
command/prefix references against every delivered source edge and public row.
"""

import hashlib
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

from laicai.execution import accounts, replay
from laicai.platform import confirmation_source_delivery as delivery
from laicai.platform import incident_contract, incident_store
from laicai.platform.confirmation_source_contract import (
    ConfirmationAttemptState,
    ConfirmationRunState,
    source_fingerprint,
    validate_confirmation_source_event,
)
from laicai.platform.confirmation_transition_contract import (
    ConfirmationResultProof,
    ConfirmationTransitionSnapshot,
)
from laicai.platform.incident_models import PlatformIncident, PlatformIncidentEvent
from laicai.platform.incident_schemas import IncidentRow
from laicai.platform.incident_timeline_schemas import TimelinePage
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery

CONTRACT = "worker-alert-recovery-evidence/v1"
ERROR = "WORKER_ALERT_CAUSAL_EVIDENCE_INVALID"
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
SPEC_KEYS = {
    "run_id",
    "account_id",
    "order_id",
    "submit_fact_id",
    "evidence_id",
    "input_hash",
    "instrument_id",
    "opens_at",
    "due_at",
}


class EvidenceRejected(ValueError):
    code = ERROR

    def __init__(self):
        super().__init__(ERROR)


def require(condition):
    if not condition:
        raise EvidenceRejected() from None


def clock(value):
    value = datetime.fromisoformat(value) if type(value) is str else value
    require(type(value) is datetime and value.utcoffset() == timedelta(0))
    return value.astimezone(UTC)


def _uuid(value):
    require(type(value) is str and str(UUID(value)) == value)


def _hash(value):
    require(type(value) is str and _HASH.fullmatch(value) is not None)


def _row(model, value, times):
    require(type(value) is dict and set(value) == {c.name for c in model.__table__.columns})
    return SimpleNamespace(
        **{
            key: clock(item) if key in times and item is not None else item
            for key, item in value.items()
        }
    )


def _fault(spec, witness, run, attempts, started, checked):
    require(type(spec) is dict and set(spec) == SPEC_KEYS)
    for key in ("run_id", "account_id"):
        _uuid(spec[key])
    for key in ("order_id", "submit_fact_id", "evidence_id", "input_hash"):
        _hash(spec[key])
    require(type(spec["instrument_id"]) is str and spec["instrument_id"].startswith("TEST:"))
    require(clock(spec["opens_at"]) < clock(spec["due_at"]) <= checked and started <= checked)
    require(type(run) is dict and type(attempts) is list and len(attempts) == 2)
    require(
        run["id"] == spec["run_id"]
        and run["account_id"] == spec["account_id"]
        and run["order_id"] == spec["order_id"]
        and run["submit_fact_id"] == spec["submit_fact_id"]
        and clock(run["due_at"]) == clock(spec["due_at"])
        and run["status"] == "succeeded"
        and type(run["attempt"]) is int
        and run["attempt"] == 2
        and run["reason_code"] is None
        and run["lease_until"] is None
        and run["next_attempt_at"] is None
        and run["last_evidence_id"] == spec["evidence_id"]
    )
    previous, tokens = started, set()
    for index, attempt in enumerate(attempts, 1):
        require(
            type(attempt) is dict
            and attempt["run_id"] == spec["run_id"]
            and type(attempt["number"]) is int
            and attempt["number"] == index
        )
        _uuid(attempt["token"])
        require(attempt["token"] not in tokens)
        tokens.add(attempt["token"])
        require(
            attempt["status"] == ("failed" if index == 1 else "succeeded")
            and attempt["reason_code"] == ("CONFIRMATION_TRANSIENT_FAILURE" if index == 1 else None)
            and attempt["evidence_id"] == (None if index == 1 else spec["evidence_id"])
            and previous
            <= clock(attempt["queued_at"])
            <= clock(attempt["started_at"])
            <= clock(attempt["finished_at"])
            <= checked
            and clock(spec["due_at"]) <= clock(attempt["queued_at"])
        )
        previous = clock(attempt["finished_at"])
    require(
        clock(attempts[1]["queued_at"]) >= clock(attempts[0]["finished_at"]) + timedelta(seconds=60)
        and run["token"] == attempts[1]["token"]
        and clock(run["updated_at"]) == clock(attempts[1]["finished_at"])
    )
    require(
        type(witness) is dict
        and set(witness)
        == {
            "contract",
            "actor",
            "target",
            "attempt",
            "token_sha256",
            "reader_now",
            "read_returned_at",
            "fault",
            "original_receipt_validated",
        }
    )
    require(
        witness["contract"] == "current-worker-alert-reader-fault/v1"
        and witness["target"] == spec
        and type(witness["attempt"]) is int
        and witness["attempt"] == 1
        and witness["original_receipt_validated"] is True
        and witness["fault"] == "TEST_POST_READ_DELIVERY_TIMEOUT"
        and witness["token_sha256"] == hashlib.sha256(attempts[0]["token"].encode()).hexdigest()
        and clock(attempts[0]["started_at"])
        <= clock(witness["reader_now"])
        <= clock(witness["read_returned_at"])
        <= clock(attempts[0]["finished_at"])
    )
    actor = witness["actor"]
    require(
        type(actor) is dict
        and set(actor) == {"worker_id", "manifest_sha256", "pid", "process_identity"}
    )
    require(
        type(actor["worker_id"]) is str
        and re.fullmatch(r"[0-9a-f]{32}", actor["worker_id"]) is not None
    )
    _hash(actor["manifest_sha256"])
    birth = actor["process_identity"]
    require(
        type(actor["pid"]) is int
        and 0 < actor["pid"] < 2**32
        and type(birth) is dict
        and set(birth) == {"pid", "created_at_ticks", "witness"}
        and type(birth["pid"]) is int
        and birth["pid"] == actor["pid"]
        and birth["witness"] == "original_windows_process_handle"
        and type(birth["created_at_ticks"]) is str
        and re.fullmatch(r"[1-9][0-9]{0,19}", birth["created_at_ticks"]) is not None
        and int(birth["created_at_ticks"]) < 2**64
    )


def _financial(state, spec, run, attempts, sources, checked):
    require(state["contract"] == "worker-alert-recovery-checks/v1")
    financial = state["financial"]["strategy"]
    account, facts = financial["account"], financial["facts"]
    require(
        financial["run"] == run
        and financial["attempts"] == attempts
        and account["id"] == spec["account_id"]
    )
    confirmations = [c for c in financial["commands"] if c["operation"] == "confirm"]
    require(len(confirmations) == 1)
    command = confirmations[0]
    key = f"confirm:{spec['run_id']}:2"
    require(
        command["key"] == key
        and command["account_id"] == spec["account_id"]
        and command["response"]["id"] == spec["account_id"]
        and command["request_hash"]
        == replay.digest(
            {
                "operation": "confirm",
                "request": {
                    "account_id": spec["account_id"],
                    "expected_revision": None,
                    "test_scope": True,
                    "order_id": spec["order_id"],
                    "evidence_id": spec["evidence_id"],
                },
            }
        )
    )
    response = command["response"]
    require(type(response["revision"]) is int and response["revision"] > 0)
    revision = response["revision"]
    _hash(response["state_hash"])
    created = clock(command["created_at"])
    require(
        clock(attempts[1]["started_at"]) <= created <= clock(attempts[1]["finished_at"]) <= checked
    )
    prefix = [fact for fact in facts if fact["sequence"] <= revision]
    require([f["sequence"] for f in prefix] == list(range(1, revision + 1)))
    encoded = []
    previous = None
    for fact in prefix:
        require(
            type(fact["sequence"]) is int
            and fact["account_id"] == spec["account_id"]
            and fact["payload_hash"] == replay.digest(fact["payload"])
            and clock(fact["processed_at"]) <= created
            and (previous is None or fact["previous_hash"] == previous["result_hash"])
        )
        detached = SimpleNamespace(**{**fact, "processed_at": clock(fact["processed_at"])})
        fields = accounts.fact_dict(detached)
        require(fact["id"] == replay.digest({"account_id": spec["account_id"], **fields}))
        encoded.append({"id": fact["id"], "command_key": fact["command_key"], **fields})
        previous = fact
    submits = [f for f in prefix if f["id"] == spec["submit_fact_id"]]
    confirms = [f for f in facts if f["operation"] == "confirm"]
    require(
        len(submits) == len(confirms) == 1
        and submits[0]["operation"] == "submit"
        and submits[0]["payload"]["request"]["order_id"] == spec["order_id"]
        and confirms[0] == prefix[-1]
        and confirms[0]["command_key"] == key
        and confirms[0]["payload"]["order_id"] == spec["order_id"]
        and confirms[0]["payload"]["receipt"]["id"] == spec["evidence_id"]
        and clock(confirms[0]["processed_at"]) == created
        and confirms[0]["result_hash"] == response["state_hash"]
    )
    proof = ConfirmationResultProof.model_validate(sources["verified_result"])
    require(
        proof.status == "verified"
        and proof.reason == "VERIFIED"
        and proof.outcome == "new_confirmation"
        and proof.command_key == key
        and proof.response_revision == revision
        and proof.response_state_hash == response["state_hash"]
        and proof.confirmation_reference
        == replay.digest(
            {
                "contract": "confirmation-result-reference/v1",
                "account_id": spec["account_id"],
                "command_key": key,
                "fact_id": confirms[0]["id"],
            }
        )
        and proof.prefix_fingerprint
        == replay.digest(
            {
                "contract": "confirmation-financial-prefix/v1",
                "account_id": spec["account_id"],
                "binding_hash": account["binding_hash"],
                "facts": encoded,
            }
        )
    )
    return proof, prefix


def _verify(
    source_rows,
    financial_state,
    spec,
    fault_witness,
    public_incident,
    public_timeline,
    worker_started_at,
    checked_at,
):
    started, checked = clock(worker_started_at), clock(checked_at)
    require(
        type(source_rows) is dict
        and set(source_rows)
        == {
            "sources",
            "deliveries",
            "events",
            "run",
            "attempts",
            "verified_result",
            "incident",
        }
    )
    run, attempts = source_rows["run"], source_rows["attempts"]
    _fault(spec, fault_witness, run, attempts, started, checked)
    require(type(source_rows["sources"]) is list and 1 <= len(source_rows["sources"]) <= 64)
    sources, prior = [], []
    for raw in source_rows["sources"]:
        source = validate_confirmation_source_event(raw)
        require(
            source.run_id == spec["run_id"]
            and source.context.account_id == spec["account_id"]
            and source.context.visible_account_id == spec["account_id"]
            and source.context.account_role == "strategy"
            and source.context.pair_id is None
            and source.context.order_id == spec["order_id"]
            and source.context.submit_fact_id == spec["submit_fact_id"]
            and source.context.instrument_id == spec["instrument_id"]
            and clock(source.context.due_at) == clock(spec["due_at"])
            and source.captured_at <= checked
        )
        delivery.check_edge(prior, source)
        sources.append(source)
        prior.append(source)
    latest_run = next(s for s in reversed(sources) if s.source_relation == "confirmation_runs")
    require(
        latest_run.after
        == ConfirmationRunState.model_validate(
            {key: run[key] for key in ConfirmationRunState.model_fields}
        )
    )
    for raw in attempts:
        latest = next(
            s
            for s in reversed(sources)
            if isinstance(s.after, ConfirmationAttemptState) and s.after.number == raw["number"]
        )
        normalized = {key: raw[key] for key in ConfirmationAttemptState.model_fields}
        if raw["number"] == 1:
            normalized["reason_code"] = "SOURCE_TEMPORARILY_UNAVAILABLE"
        require(latest.after == ConfirmationAttemptState.model_validate(normalized))
    retries = [
        s
        for s in sources
        if isinstance(s.after, ConfirmationRunState)
        and s.after.status == "retry_wait"
        and s.after.attempt == 1
    ]
    require(
        retries
        and all(
            s.after.reason_code == "SOURCE_TEMPORARILY_UNAVAILABLE"
            and clock(s.after.next_attempt_at)
            == clock(attempts[0]["finished_at"]) + timedelta(seconds=60)
            and clock(s.after.updated_at) == clock(attempts[0]["finished_at"])
            for s in retries
        )
    )
    proof, prefix = _financial(financial_state, spec, run, attempts, source_rows, checked)
    require(
        all(
            s.context.binding_hash
            == financial_state["financial"]["strategy"]["account"]["binding_hash"]
            for s in sources
        )
    )
    by_source = {s.id: s for s in sources}
    paired = [by_source[proof.run_source_event_id], by_source[proof.attempt_source_event_id]]
    require(
        paired[0].source_relation == "confirmation_runs"
        and paired[1].source_relation == "confirmation_attempts"
        and paired[0].after.status == paired[1].after.status == "succeeded"
        and paired[0].after.attempt == paired[1].after.number == 2
    )
    require(all(clock(f["recorded_at"]) <= min(s.captured_at for s in paired) for f in prefix))
    incident = _row(PlatformIncident, source_rows["incident"], {"first_detected_at"})
    events = [
        _row(PlatformIncidentEvent, value, {"source_occurred_at", "detected_at", "recorded_at"})
        for value in source_rows["events"]
    ]
    require(1 <= len(events) <= 20 and len({e.id for e in events}) == len(events))
    require([e.ordinal for e in events] == list(range(1, len(events) + 1)))
    records = []
    head = incident_store._validate_stream(incident, events, checked_at=checked, records=records)
    require(head.incident_id == incident_contract.binding_id(delivery.binding(sources[0])))
    deliveries = [
        _row(PlatformTaskSourceDelivery, value, {"recorded_at"})
        for value in source_rows["deliveries"]
    ]
    require([d.source_event_id for d in deliveries] == [s.id for s in sources])
    event_map = {e.id: e for e in events}
    session = SimpleNamespace(
        get=lambda model, key: event_map.get(key) if model is PlatformIncidentEvent else None
    )
    capture = ConfirmationTransitionSnapshot.model_validate(
        events[0].snapshot
    ).confirmation_transition.capture_started_at
    for source, receipt in zip(sources, deliveries, strict=True):
        require(source.captured_at >= capture)
        delivery.validate_receipt(session, receipt, source, started=capture, checked=checked)
        require(receipt.source_fingerprint == source_fingerprint(source))
    observed = [d for d in deliveries if d.outcome == "observed"]
    require(
        [d.event_id for d in observed] == [e.id for e in events]
        and all(d.incident_id == incident.id for d in observed)
    )
    evidence = [
        ConfirmationTransitionSnapshot.model_validate(e.snapshot).confirmation_transition
        for e in events
    ]
    faults = [i for i, e in enumerate(evidence) if e.assessment == "fault"]
    continuing = [i for i, e in enumerate(evidence) if e.assessment == "continuing"]
    require(faults and continuing and faults[0] < continuing[0] < len(events) - 1)
    require(
        all(
            e.assessment in {"fault", "continuing", "success_unverified", "success_verified"}
            for e in evidence
        )
        and evidence[-1].assessment == "success_verified"
        and events[-1].state == "recovered"
        and evidence[-1].result == proof
    )
    for value in evidence:
        require(
            value.fault is not None
            and value.fault.origin == "source"
            and value.fault.reason_code == "SOURCE_TEMPORARILY_UNAVAILABLE"
            and value.fault.attempt == 1
            and clock(value.fault.occurred_at) == clock(attempts[0]["finished_at"])
        )
    public = IncidentRow.model_validate(public_incident)
    timeline = TimelinePage.model_validate(public_timeline)
    require(
        public == head
        and public.state == "recovered"
        and timeline.scope == "fixture"
        and timeline.incident_id == incident.id
        and timeline.head_event_id == head.event_id
        and timeline.total_events == len(events)
        and timeline.next_cursor is None
        and clock(timeline.checked_at) <= checked
        and len(timeline.items) == len(events)
    )
    for entry, event, record in zip(
        timeline.items, reversed(events), reversed(records), strict=True
    ):
        require(
            entry.record == record
            and entry.sequence == event.sequence
            and entry.event_type == event.event_type
            and entry.previous_event_id == event.previous_event_id
        )
    return {
        "contract": CONTRACT,
        "run_id": spec["run_id"],
        "incident_id": incident.id,
        "source_count": len(sources),
        "observed_deliveries": len(observed),
        "ignored_deliveries": len(deliveries) - len(observed),
        "fault_source_event_id": evidence[faults[0]].source_projection.id,
        "fault_event_id": events[faults[0]].id,
        "continuing_event_id": events[continuing[0]].id,
        "recovery_event_id": events[-1].id,
        "confirmation_command_key": proof.command_key,
        "confirmation_reference": proof.confirmation_reference,
        "original_failure_finished_at": clock(attempts[0]["finished_at"]).isoformat(),
        "first_platform_detected_at": events[faults[0]].detected_at.isoformat(),
        "recovered_at": events[-1].detected_at.isoformat(),
    }


def verify(
    source_rows,
    financial_state,
    spec,
    fault_witness,
    public_incident,
    public_timeline,
    worker_started_at,
    checked_at,
):
    """Recheck detached originals; checked_at bounds evidence, never enters receipt."""
    try:
        return _verify(
            source_rows,
            financial_state,
            spec,
            fault_witness,
            public_incident,
            public_timeline,
            worker_started_at,
            checked_at,
        )
    except EvidenceRejected:
        raise
    except Exception:
        raise EvidenceRejected() from None
