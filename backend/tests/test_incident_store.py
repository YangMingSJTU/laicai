"""Canonical incident chains and fake sessions only; never contact PostgreSQL."""

import runpy
from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from test_alert_routes import alert
from test_decision_window_alert_contract import window_record
from test_extended_alert_contract import comparison_record, prediction_record

from laicai.market.models import Instrument
from laicai.platform import incident_contract as contract
from laicai.platform import incident_store as store
from laicai.platform.incident_models import PlatformIncident, PlatformIncidentEvent
from laicai.platform.incident_schemas import (
    AcknowledgeCommand,
    Finding,
    IncidentBinding,
    IncidentSnapshot,
    MonitorEvidence,
    ScanEvidence,
)
from laicai.platform.scan_schemas import ScanItem

NOW = datetime(2026, 10, 16, 9, tzinfo=UTC)


def finding(*, scope="real", task=None, state=None):
    task = alert(scope=scope) if task is None else task
    return Finding(
        binding=IncidentBinding(
            source_scope=scope,
            source_type="task",
            source_key=task["kind"],
            source_id=task["id"],
            instrument_id=task["instrument_id"],
        ),
        state=state
        or {"active": "open", "waiting": "waiting", "recovered": "recovered", "closed": "closed"}[
            task["state"]
        ],
        source_occurred_at=task["occurred_at"],
        snapshot=IncidentSnapshot(task=task, scan=None, monitor=None),
    )


def scan_finding(*, state="failed", key="market_research", mode="full", now=NOW):
    execution_scope = contract.COMPONENT_SCOPES[key]
    evidence = ScanEvidence(
        item=ScanItem(
            key=key,
            execution_scope=execution_scope,
            state=state,
            reason_code={
                "failed": "SCAN_RAISED",
                "fresh": "RECENT_SCAN",
                "pending": "SCAN_PENDING",
                "late": "SCAN_OVERDUE",
                "missing": "SCAN_NOT_RECORDED",
                "not_scheduled": "RESEARCH_ONLY_NOT_SCHEDULED",
            }[state],
            started_at=now - timedelta(seconds=10)
            if state in {"failed", "fresh", "late"}
            else None,
            last_scan=now - timedelta(seconds=1) if state in {"failed", "fresh"} else None,
            outcome="raised" if state == "failed" else "returned" if state == "fresh" else None,
        ),
        worker_mode=mode,
        configuration_match="matched" if mode else "unrecorded",
        cycle_started_at=now - timedelta(seconds=20) if mode else None,
    )
    return Finding(
        binding=IncidentBinding(
            source_scope=execution_scope,
            source_type="scan",
            source_key=key,
            source_id=contract.source_id("scan", key),
            instrument_id=None,
        ),
        state={
            "failed": "open",
            "fresh": "recovered",
            "pending": "waiting",
            "late": "open",
            "missing": "open",
            "not_scheduled": "unverified",
        }[state],
        source_occurred_at=evidence.item.last_scan or evidence.item.started_at,
        snapshot=IncidentSnapshot(task=None, scan=evidence, monitor=None),
    )


@pytest.mark.parametrize("key", sorted(contract.FINANCIAL))
@pytest.mark.parametrize("scope", ["fixture", "shared"])
@pytest.mark.parametrize("research_only", [False, True])
def test_financial_scan_history_keeps_its_exact_frozen_scope_without_relabelling(
    key, scope, research_only
):
    data = scan_finding(
        key=key,
        state="not_scheduled" if research_only else "fresh",
        mode="research_only" if research_only else "full",
    ).model_dump(mode="json")
    data["binding"]["source_scope"] = scope
    data["snapshot"]["scan"]["item"]["execution_scope"] = scope
    original = deepcopy(data)
    value = contract.validate_finding(data, detected_at=NOW)
    assert value.model_dump(mode="json") == original == data
    assert value.binding.source_scope == value.snapshot.scan.item.execution_scope == scope
    assert value.state == ("unverified" if research_only else "recovered")


@pytest.mark.parametrize("key", sorted(contract.FINANCIAL))
def test_scan_history_cannot_relabel_one_frozen_item_into_the_other_scope(key):
    data = scan_finding(key=key).model_dump()
    data["binding"]["source_scope"] = "fixture"
    with pytest.raises(contract.IncidentError):
        contract.validate_finding(data, detected_at=NOW)


def monitor_finding(scope="real"):
    return Finding(
        binding=IncidentBinding(
            source_scope=scope,
            source_type="monitor",
            source_key="source_snapshot",
            source_id=contract.source_id("monitor", "source_snapshot"),
            instrument_id=None,
        ),
        state="unverified",
        source_occurred_at=None,
        snapshot=IncidentSnapshot(
            task=None, scan=None, monitor=MonitorEvidence(reason_code="INCIDENT_SOURCE_UNAVAILABLE")
        ),
    )


class Session:
    def __init__(self, database="laicai_test_incidents"):
        self.database = database
        self.connected = database
        self.no_autoflush = nullcontext()
        self.bindings = {}
        self.events = []
        self.calls = []
        self.locked = False
        self.fail = False
        self.counter = 0

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def scalar(self, statement):
        sql = str(statement)
        self.calls.append(sql)
        if self.fail:
            raise RuntimeError("postgresql://private-user:SECRET@private-host/raw")
        if sql == "SELECT current_database()":
            return self.connected
        if "max(" in sql:
            return max((item.sequence for item in self.events), default=None)
        assert "request_id" in sql
        request = statement.compile().params["request_id_1"]
        return next((item for item in self.events if item.request_id == request), None)

    def execute(self, statement, params=None):
        self.calls.append(str(statement))
        if (
            getattr(statement, "column_descriptions", ())
            and statement.column_descriptions[0]["entity"] is Instrument
        ):
            return SimpleNamespace(
                mappings=lambda: [
                    {
                        "id": identifier,
                        "venue": identifier.split(":", 1)[0],
                        "currency": "CNY",
                        "verification_status": "fixture"
                        if identifier.startswith("TEST:")
                        else "verified",
                    }
                    for identifier in statement.compile().params["id_1"]
                ]
            )
        assert str(statement) == "SELECT pg_advisory_xact_lock(:class_id, :object_id)"
        assert params == {"class_id": 91817, "object_id": 20261016}
        self.locked = True

    def scalars(self, statement):
        self.calls.append(str(statement))
        params = statement.compile().params
        if statement.column_descriptions[0]["entity"] is PlatformIncident:
            return [
                item
                for item in self.bindings.values()
                if item.source_scope in params["source_scope_1"]
            ]
        if "incident_id_1" in params:
            return [item for item in self.events if item.incident_id == params["incident_id_1"]]
        scopes = params["source_scope_1"]
        return [
            item for item in self.events if self.bindings[item.incident_id].source_scope in scopes
        ]

    def get(self, model, identifier, **_):
        assert model is PlatformIncident
        self.calls.append("GET platform_incidents")
        return self.bindings.get(identifier)

    def add(self, obj):
        assert self.locked
        self.calls.append("ADD " + obj.__tablename__)
        if isinstance(obj, PlatformIncident):
            self.bindings[obj.id] = obj

    def flush(self, objects):
        assert self.locked and len(objects) == 1
        obj = objects[0]
        self.calls.append("FLUSH " + obj.__tablename__)
        if isinstance(obj, PlatformIncidentEvent):
            self.counter += 1
            obj.sequence = self.counter
            self.events.append(obj)


def append(session, value=None, *, at=NOW):
    return store.append_finding(
        session, finding() if value is None else value, detected_at=at, recorded_at=at
    )


def command(event, *, number=1, scope="real"):
    return AcknowledgeCommand(
        scope=scope, expected_event_id=event.id, request_id=str(UUID(int=number))
    )


def rows(session, *, scope="real", watermark=None, at=NOW + timedelta(minutes=5)):
    return store.read_rows(session, scope=scope, watermark=watermark, checked_at=at)


def test_binding_id_is_stable_and_all_binding_fields_are_bound():
    value = finding().binding
    assert len(contract.binding_id(value)) == 64
    assert contract.binding_id(value) == contract.binding_id(value.model_dump(mode="json"))
    other = finding(task=alert(2)).binding
    assert contract.binding_id(value) != contract.binding_id(other)


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_first_detection_is_actual_now_not_old_source_occurrence_and_no_business_writes(scope):
    session = Session()
    value = finding(scope=scope)
    event = append(session, value)
    watermark, result = rows(session, scope=scope)
    row = result[0]
    assert watermark == 1 and row.version == 1 and row.event_id == event.id
    assert row.first_detected_at == row.detected_at == row.recorded_at == NOW
    assert row.source_occurred_at < row.first_detected_at
    assert row.acknowledgement is None and row.state == "open"
    assert session.calls.index(
        "SELECT pg_advisory_xact_lock(:class_id, :object_id)"
    ) < session.calls.index("ADD platform_incidents")
    assert all(
        call.startswith(
            ("SELECT", "GET platform_incidents", "ADD platform_incident", "FLUSH platform_incident")
        )
        for call in session.calls
    )


def test_same_semantics_dedupes_even_after_ack_and_does_not_reset_review():
    session = Session()
    value = finding()
    event = append(session, value)
    receipt = store.acknowledge(
        session,
        incident_id=event.incident_id,
        command=command(event),
        now=NOW + timedelta(seconds=2),
    )
    assert append(session, value, at=NOW + timedelta(seconds=3)) is None
    row = rows(session)[1][0]
    assert len(session.events) == 2 and row.event_id == receipt.event_id
    assert row.acknowledgement.acknowledged_event_id == event.id and row.state == "open"
    assert session.events[-1].detected_at == event.detected_at
    assert session.events[-1].source_occurred_at == event.source_occurred_at
    assert session.events[-1].snapshot == event.snapshot


def test_equal_real_clocks_new_semantic_event_resets_only_its_own_ack():
    session = Session()
    first = append(session)
    store.acknowledge(session, incident_id=first.incident_id, command=command(first), now=NOW)
    value = finding(task={**alert(), "attempt": 2})
    event = append(session, value)
    assert event.ordinal == 3 and event.recorded_at == NOW
    row = rows(session)[1][0]
    assert row.acknowledgement is None and row.state == "open"
    pinned = rows(session, watermark=2, at=NOW)[1][0]
    assert pinned.version == 2 and pinned.acknowledgement is not None


def test_absence_is_once_unverified_and_never_recovery_even_after_ack():
    session = Session()
    value = scan_finding()
    first = append(session, value)
    missing = store.append_not_reported(
        session, first.incident_id, detected_at=NOW, recorded_at=NOW
    )
    assert missing.state == "unverified" and missing.snapshot == first.snapshot
    assert missing.source_occurred_at == first.source_occurred_at
    store.acknowledge(session, incident_id=first.incident_id, command=command(missing), now=NOW)
    assert (
        store.append_not_reported(session, first.incident_id, detected_at=NOW, recorded_at=NOW)
        is None
    )
    row = rows(session)[1][0]
    assert row.state == "unverified" and row.acknowledgement is not None
    observed = append(session, value)
    assert observed.state == "open" and rows(session)[1][0].acknowledgement is None


def test_ack_exact_retry_is_idempotent_even_after_later_observation():
    session = Session()
    first = append(session)
    cmd = command(first)
    receipt = store.acknowledge(session, incident_id=first.incident_id, command=cmd, now=NOW)
    append(session, finding(task={**alert(), "attempt": 2}))
    repeated = store.acknowledge(session, incident_id=first.incident_id, command=cmd, now=NOW)
    assert repeated == receipt and len(session.events) == 3


@pytest.mark.parametrize("change", ["incident", "target", "scope"])
def test_global_request_uuid_conflict_is_not_silently_reused(change):
    session = Session()
    first = append(session, scan_finding())
    cmd = command(first)
    store.acknowledge(session, incident_id=first.incident_id, command=cmd, now=NOW)
    target = first.incident_id
    data = cmd.model_dump()
    if change == "incident":
        target = "f" * 64
    elif change == "target":
        data["expected_event_id"] = "f" * 64
    else:
        data["scope"] = "fixture"
    with pytest.raises(store.IncidentError, match="^INCIDENT_REQUEST_CONFLICT$"):
        store.acknowledge(session, incident_id=target, command=data, now=NOW)
    assert len(session.events) == 2


def test_stale_head_and_different_request_duplicate_ack_reject_separately():
    session = Session()
    first = append(session)
    ack = store.acknowledge(session, incident_id=first.incident_id, command=command(first), now=NOW)
    with pytest.raises(store.IncidentError, match="^INCIDENT_HEAD_CHANGED$"):
        store.acknowledge(
            session, incident_id=first.incident_id, command=command(first, number=2), now=NOW
        )
    with pytest.raises(store.IncidentError, match="^INCIDENT_ALREADY_ACKNOWLEDGED$"):
        store.acknowledge(
            session,
            incident_id=first.incident_id,
            command=command(SimpleNamespace(id=ack.event_id), number=2),
            now=NOW,
        )


def test_shared_scan_is_one_stream_in_both_views_and_private_tasks_stay_separate():
    session = Session()
    append(session, finding())
    append(session, finding(scope="fixture"))
    shared = append(session, scan_finding())
    real, fixture = rows(session)[1], rows(session, scope="fixture")[1]
    assert len(session.bindings) == 3 and len(real) == len(fixture) == 2
    assert {row.incident_id for row in real} & {row.incident_id for row in fixture} == {
        shared.incident_id
    }


@pytest.mark.parametrize(
    "database,connected",
    [
        ("laicai_preview", "laicai_preview"),
        ("laicai_contest", "laicai_contest"),
        ("laicai_test_good", "other_test_database"),
    ],
)
def test_fixture_gate_rejects_before_ledger_reads_or_writes(database, connected):
    session = Session(database)
    session.connected = connected
    for call in [
        lambda: append(session, finding(scope="fixture")),
        lambda: rows(session, scope="fixture"),
    ]:
        with pytest.raises(store.IncidentError, match="^INCIDENTS_FIXTURE_ISOLATION_REQUIRED$"):
            call()
    assert not session.events and not session.bindings
    assert all(call == "SELECT current_database()" for call in session.calls)


def test_all_scopes_verify_actual_database_identity_and_never_echo_driver_text():
    session = Session()
    session.connected = "other"
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        append(session)
    session.fail = True
    with pytest.raises(store.IncidentError) as error:
        rows(session)
    assert str(error.value) == "INCIDENTS_STORAGE_UNAVAILABLE" and error.value.__suppress_context__
    assert "SECRET" not in str(error.value)


def test_cross_scope_ack_is_not_found_not_a_hidden_identity_leak():
    session = Session()
    first = append(session, finding(scope="fixture"))
    with pytest.raises(store.IncidentError, match="^INCIDENT_NOT_FOUND$"):
        store.acknowledge(session, incident_id=first.incident_id, command=command(first), now=NOW)


@pytest.mark.parametrize("source", ["comparison", "prediction", "window_missed", "window_gap"])
def test_controlled_subjects_round_trip_without_fake_recovery(source):
    task = (
        comparison_record()
        if source == "comparison"
        else prediction_record(state="recovered")
        if source == "prediction"
        else window_record(source="missed" if source == "window_missed" else "no_trade")
    )
    session = Session()
    append(session, finding(scope="fixture", task=task))
    row = rows(session, scope="fixture")[1][0]
    assert row.history_terminal is source.startswith("window_")
    assert (row.state == "recovered") is (source == "prediction")
    assert row.snapshot.task.model_dump(mode="json") == finding(
        scope="fixture", task=task
    ).snapshot.task.model_dump(mode="json")


def test_semantics_ignore_routine_check_clocks_and_retry_plans_but_bind_actual_heads():
    task = comparison_record()
    first = finding(scope="fixture", task=task)
    changed = deepcopy(task)
    changed["occurred_at"] += timedelta(minutes=1)
    changed["comparison_job"]["next_check_at"] += timedelta(minutes=1)
    changed["comparison_job"]["strategy"]["valuation_checked_at"] += timedelta(minutes=1)
    assert contract.semantic_signature(first) == contract.semantic_signature(
        finding(scope="fixture", task=changed)
    )
    changed["comparison_job"]["strategy"]["current_revision"] += 1
    assert contract.semantic_signature(first) != contract.semantic_signature(
        finding(scope="fixture", task=changed)
    )


def test_scan_semantics_ignore_all_call_times_and_cycle_start_but_bind_mode_state_outcome():
    first = scan_finding()
    later = scan_finding(now=NOW + timedelta(minutes=1))
    assert contract.semantic_signature(first) == contract.semantic_signature(later)
    assert contract.semantic_signature(first) != contract.semantic_signature(
        scan_finding(state="fresh")
    )


@pytest.mark.parametrize("state", ["failed", "late", "fresh"])
def test_scan_record_fingerprint_is_proof_not_a_new_semantic_incident(state):
    first = scan_finding(state=state).model_dump()
    second = deepcopy(first)
    first["snapshot"]["scan"]["record_fingerprint"] = "a" * 64
    second["snapshot"]["scan"]["record_fingerprint"] = "b" * 64
    assert Finding.model_validate(first).snapshot.scan.record_fingerprint == "a" * 64
    assert contract.semantic_signature(first) == contract.semantic_signature(second)


def test_different_invalid_scan_records_are_new_evidence_for_recovery_fencing():
    first = scan_finding().model_dump()
    first["snapshot"]["scan"]["item"].update(
        state="invalid",
        reason_code="SCAN_RECORD_INVALID",
        started_at=None,
        last_scan=None,
        outcome=None,
    )
    first["source_occurred_at"] = None
    second = deepcopy(first)
    first["snapshot"]["scan"]["record_fingerprint"] = "a" * 64
    second["snapshot"]["scan"]["record_fingerprint"] = "b" * 64
    assert contract.semantic_signature(first) != contract.semantic_signature(second)


@pytest.mark.parametrize(
    "change",
    [
        "no_profile_green",
        "precycle",
        "future",
        "overdue_green",
        "shared_skip",
        "shared_disabled",
        "shared_mismatch",
    ],
)
def test_single_scan_contract_cannot_invent_valid_profile_or_policy(change):
    data = scan_finding(state="fresh").model_dump()
    evidence = data["snapshot"]["scan"]
    if change == "no_profile_green":
        evidence.update(worker_mode=None, configuration_match="unrecorded", cycle_started_at=None)
    elif change == "precycle":
        evidence["item"]["started_at"] = NOW - timedelta(minutes=1)
    elif change == "future":
        evidence["item"]["last_scan"] = NOW + timedelta(seconds=1)
    elif change == "overdue_green":
        evidence["cycle_started_at"] = NOW - timedelta(minutes=5)
        evidence["item"].update(
            started_at=NOW - timedelta(minutes=4),
            last_scan=NOW - timedelta(minutes=3, microseconds=1),
        )
    elif change in {"shared_skip", "shared_disabled"}:
        evidence["item"].update(
            state="not_scheduled" if change == "shared_skip" else "disabled",
            reason_code="RESEARCH_ONLY_NOT_SCHEDULED"
            if change == "shared_skip"
            else "COMPONENT_DISABLED",
            started_at=None,
            last_scan=None,
            outcome=None,
        )
        data["state"] = "unverified"
    else:
        evidence["configuration_match"] = "mismatch"
    with pytest.raises(contract.IncidentError):
        contract.validate_finding(data, detected_at=NOW)


@pytest.mark.parametrize("change", ["occurrence", "mismatch_flag"])
def test_scan_occurrence_and_configuration_are_bound_to_the_observed_item(change):
    data = scan_finding(key="market_collection").model_dump()
    if change == "occurrence":
        data["source_occurred_at"] -= timedelta(seconds=1)
    else:
        data["snapshot"]["scan"]["configuration_match"] = "mismatch"
    with pytest.raises(contract.IncidentError):
        contract.validate_finding(data, detected_at=NOW)


@pytest.mark.parametrize(
    "change", ["scope", "source_id", "type", "key", "instrument", "state", "private_extra"]
)
def test_binding_snapshot_state_and_controlled_storage_are_closed(change):
    data = finding().model_dump()
    if change == "scope":
        data["binding"]["source_scope"] = "shared"
    elif change == "source_id":
        data["binding"]["source_id"] = "f" * 64
    elif change == "type":
        data["binding"]["source_type"] = "scan"
    elif change == "key":
        data["binding"]["source_key"] = "raw_private"
    elif change == "instrument":
        data["binding"]["instrument_id"] = "TEST:PRIVATE"
    elif change == "state":
        data["state"] = "recovered"
    else:
        data["snapshot"]["task"]["payload"] = "SECRET"
    with pytest.raises(contract.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$") as error:
        contract.validate_finding(data, detected_at=NOW)
    assert "SECRET" not in str(error.value)


@pytest.mark.parametrize(
    "time", [NOW.replace(tzinfo=None), NOW.astimezone(timezone(timedelta(hours=8)))]
)
def test_strict_utc_rejects_naive_and_offset_detection(time):
    with pytest.raises(store.IncidentError):
        append(Session(), at=time)


@pytest.mark.parametrize(
    "change",
    ["id", "signature", "ordinal", "previous", "sequence", "recorded", "source", "snapshot"],
)
def test_reads_recompute_hash_and_full_chain_not_just_latest_head(change):
    session = Session()
    first = append(session)
    append(session, finding(task={**alert(), "attempt": 2}))
    if change == "id":
        first.id = "f" * 64
    elif change == "signature":
        first.signature = "f" * 64
    elif change == "ordinal":
        first.ordinal = 2
    elif change == "previous":
        first.previous_event_id = "f" * 64
    elif change == "sequence":
        first.sequence = True
    elif change == "recorded":
        first.recorded_at = NOW + timedelta(hours=1)
    elif change == "source":
        first.source_occurred_at = NOW + timedelta(hours=1)
    else:
        first.snapshot["task"]["message"] = "SECRET tampered"
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$") as error:
        rows(session)
    assert "SECRET" not in str(error.value)


@pytest.mark.parametrize(
    "change", ["state", "snapshot", "signature", "target", "scope", "detected"]
)
def test_ack_semantic_forgery_rejected_even_with_recomputed_content_hash(change):
    session = Session()
    first = append(session)
    store.acknowledge(
        session,
        incident_id=first.incident_id,
        command=command(first),
        now=NOW + timedelta(seconds=1),
    )
    event = session.events[-1]
    if change == "state":
        event.state = "recovered"
    elif change == "snapshot":
        event.snapshot = monitor_finding().snapshot.model_dump(mode="json")
    elif change == "signature":
        event.signature = "f" * 64
    elif change == "target":
        event.acknowledged_event_id = "f" * 64
    elif change == "scope":
        event.request_scope = "fixture"
    else:
        event.detected_at += timedelta(microseconds=1)
    event.id = contract.event_id(event)
    with pytest.raises(store.IncidentError):
        rows(session)


def test_frozen_watermark_ignores_later_observation_and_new_stream_with_later_clock():
    session = Session()
    append(session)
    old = rows(session, watermark=1, at=NOW)[1]
    append(session, finding(task={**alert(), "attempt": 2}), at=NOW + timedelta(seconds=1))
    append(session, finding(task=alert(2)), at=NOW + timedelta(seconds=1))
    assert rows(session, watermark=1, at=NOW) == (1, old)
    assert rows(session)[0] == 3 and len(rows(session)[1]) == 2
    with pytest.raises(store.IncidentError, match="^INCIDENT_WATERMARK_INVALID$"):
        rows(session, watermark=4)


def test_monitor_snapshot_is_static_and_dedupes_without_claiming_recovery():
    session = Session()
    first = append(session, monitor_finding())
    assert append(session, monitor_finding()) is None
    assert rows(session)[1][0].state == "unverified"
    assert first.snapshot["monitor"] == {"reason_code": "INCIDENT_SOURCE_UNAVAILABLE"}


def test_all_persisted_missed_tasks_are_historical_and_sort_by_first_detection():
    session = Session()
    task = alert()
    task["source_status"] = "missed"
    first = append(session, finding(task=task))
    second = append(session, finding(task=alert(2)), at=NOW + timedelta(seconds=1))
    append(session, finding(task={**task, "attempt": 2}), at=NOW + timedelta(seconds=2))
    result = rows(session)[1]
    assert [row.incident_id for row in result] == [second.incident_id, first.incident_id]
    assert result[1].history_terminal is True


def db_timezone(session, offset):
    """Fake DBAPI presentation only: persisted timestamptz instants are unchanged."""
    zone = timezone(offset)
    for row in session.bindings.values():
        row.first_detected_at = row.first_detected_at.astimezone(zone)
    for row in session.events:
        for key in ("source_occurred_at", "detected_at", "recorded_at"):
            value = getattr(row, key)
            if value is not None:
                setattr(row, key, value.astimezone(zone))


def db_clocks(session):
    return (
        [row.first_detected_at for row in session.bindings.values()],
        [
            [getattr(row, key) for key in ("source_occurred_at", "detected_at", "recorded_at")]
            for row in session.events
        ],
    )


@pytest.mark.parametrize(
    "offset", [timedelta(hours=8), timedelta(hours=-5), timedelta(hours=5, minutes=45)]
)
def test_non_utc_database_presentation_reads_utc_copies_without_dirtying_rows_or_sql_writes(offset):
    session = Session()
    first = append(session)
    store.acknowledge(session, incident_id=first.incident_id, command=command(first), now=NOW)
    expected = rows(session)
    db_timezone(session, offset)
    original = db_clocks(session)
    calls = len(session.calls)
    result = rows(session)
    assert result == expected and db_clocks(session) == original
    assert all(call.startswith("SELECT") for call in session.calls[calls:])
    assert not any("SET " in call or "FLUSH" in call for call in session.calls[calls:])
    row = result[1][0]
    assert row.first_detected_at.utcoffset() == row.detected_at.utcoffset() == timedelta(0)
    assert (
        row.recorded_at.utcoffset()
        == row.acknowledgement.acknowledged_at.utcoffset()
        == timedelta(0)
    )
    assert session.bindings[first.incident_id].first_detected_at.utcoffset() == offset


def test_non_utc_db_existing_ack_retry_and_append_paths_do_not_reassign_old_orm_clocks():
    session = Session()
    value = scan_finding()
    first = append(session, value)
    cmd = command(first)
    receipt = store.acknowledge(session, incident_id=first.incident_id, command=cmd, now=NOW)
    db_timezone(session, timedelta(hours=8))
    original = db_clocks(session)
    assert (
        store.acknowledge(session, incident_id=first.incident_id, command=cmd, now=NOW) == receipt
    )
    assert append(session, value, at=NOW + timedelta(seconds=1)) is None
    assert db_clocks(session) == original
    changed = append(session, scan_finding(mode="research_only"), at=NOW + timedelta(seconds=1))
    assert changed.detected_at.utcoffset() == timedelta(0)
    assert db_clocks(session)[0] == original[0]
    assert db_clocks(session)[1][:2] == original[1]
    missing = store.append_not_reported(
        session,
        first.incident_id,
        detected_at=NOW + timedelta(seconds=2),
        recorded_at=NOW + timedelta(seconds=2),
    )
    assert missing.source_occurred_at.utcoffset() == timedelta(0)
    assert rows(session)[1][0].state == "unverified"
    assert db_clocks(session)[1][:2] == original[1]


@pytest.mark.parametrize(
    "field", ["first_detected_at", "source_occurred_at", "detected_at", "recorded_at"]
)
def test_naive_database_clock_is_never_assumed_to_be_utc(field):
    session = Session()
    event = append(session)
    row = session.bindings[event.incident_id] if field == "first_detected_at" else event
    setattr(row, field, getattr(row, field).replace(tzinfo=None))
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        rows(session)
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        append(session, at=NOW + timedelta(seconds=1))


def test_naive_existing_ack_receipt_clock_is_rejected_not_normalized():
    session = Session()
    first = append(session)
    cmd = command(first)
    store.acknowledge(session, incident_id=first.incident_id, command=cmd, now=NOW)
    session.events[-1].recorded_at = NOW.replace(tzinfo=None)
    with pytest.raises(store.IncidentError):
        store.acknowledge(session, incident_id=first.incident_id, command=cmd, now=NOW)


def test_db_normalization_does_not_relax_finding_input_utc_contract():
    data = finding().model_dump()
    offset = timezone(timedelta(hours=8))
    data["source_occurred_at"] = data["source_occurred_at"].astimezone(offset)
    data["snapshot"]["task"]["occurred_at"] = data["snapshot"]["task"]["occurred_at"].astimezone(
        offset
    )
    with pytest.raises(store.IncidentError):
        append(Session(), data)


def test_migration_is_additive_and_enforces_lock_head_immutable_history_without_extensions(
    monkeypatch,
):
    path = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0029_alert_ledger.py"
    statements = []
    module = runpy.run_path(str(path))
    monkeypatch.setattr(module["op"], "execute", statements.append)
    module["upgrade"]()
    sql = statements[0]
    assert module["down_revision"] == "0028_decision_receipts"
    assert sql.count("CREATE TABLE ") == 2 and sql.count("BEFORE UPDATE OR DELETE") == 2
    assert "pg_locks" in sql and "classid=91817 AND objid=20261016" in sql
    assert "previous.ordinal+1" in sql and "previous_event_id IS DISTINCT FROM previous.id" in sql
    assert "GENERATED ALWAYS AS IDENTITY" in sql and "request_scope" in sql
    assert "DEFERRABLE INITIALLY DEFERRED" in sql and "requires its first observation" in sql
    assert "DECLARE binding" not in sql and "DECLARE previous" not in sql
    assert "ALTER TABLE" not in sql and "CREATE EXTENSION" not in sql
    module["downgrade"]()
    assert "cannot discard immutable platform incident history" in statements[1]
