"""Pure synthetic SQL-shaped originals; not actual monitoring or shutdown proof."""

import copy
import hashlib
import json
from unittest.mock import Mock

import local_monitor_drain_oracle as oracle
import pytest
from test_current_api_monitor_checks import monitor
from test_current_api_monitor_fixture import moment, run_row, source_row
from test_incident_store import Session

from laicai.platform import incident_store, task_source_delivery
from laicai.platform.incident_schemas import Finding
from laicai.platform.task_transition_contract import TaskTransitionSnapshot, source_fingerprint


def raw(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def rehash(case):
    for name, rows in case["snapshot"]["tables"].items():
        rows.sort()
        case["snapshot"]["fingerprint"][name] = hashlib.sha256(
            json.dumps(rows, ensure_ascii=False).encode()
        ).hexdigest()


def evidence():
    source = source_row()
    creation = {
        "contract": oracle.fixture.CREATION_CONTRACT,
        "run_id": source.run_id,
        "run": oracle.fixture.columns(run_row()),
        "source": source.model_dump(mode="json"),
        "first_confirmed_at": moment(6).isoformat(),
        "create_started_at": moment(7).isoformat(),
        "precommit_at": moment(9).isoformat(),
        "commit_confirmed_at": moment(10).isoformat(),
    }
    finding = task_source_delivery._finding(
        None, source, [], None, started=moment(-60), checked=moment(66)
    )
    session = Session()
    incident_store.append_finding(session, finding, detected_at=moment(66), recorded_at=moment(66))
    incident, event = next(iter(session.bindings.values())), session.events[0]
    receipt = {
        "source_event_id": source.id,
        "contract": "platform-task-delivery/v1",
        "source_fingerprint": source_fingerprint(source),
        "outcome": "observed",
        "incident_id": incident.id,
        "event_id": event.id,
        "recorded_at": moment(66).isoformat(),
    }
    tables = {
        "research_runs": [raw(creation["run"])],
        "platform_task_source_events": [raw(creation["source"])],
        "platform_task_source_deliveries": [raw(receipt)],
        "platform_incidents": [raw(oracle.fixture.columns(incident))],
        "platform_incident_events": [raw(oracle.fixture.columns(event))],
        "platform_task_source_capture": [
            raw(
                {
                    "singleton": True,
                    "contract": "platform-task-source/v1",
                    "started_at": moment(-60).isoformat(),
                }
            )
        ],
        **{f"unrelated_{index:02d}": [] for index in range(63)},
    }
    first = monitor()
    running = monitor(2, checked=66.5)
    running.update(state="running", last_commit=copy.deepcopy(first["last_commit"]))
    running["attempt"].update(outcome="running", finished_at=None)
    case = {
        "snapshot": {
            "tables": tables,
            "fingerprint": {"triggers": [], "sequence_definition": [], "sequence_state": []},
        },
        "creation": creation,
        "first_status": first,
        "running_status": running,
        "released_at": moment(67).isoformat(),
        "finished_at": moment(70).isoformat(),
    }
    rehash(case)
    return case


def row(case, table):
    return json.loads(case["snapshot"]["tables"][table][0])


def update_row(case, table, key, value, *, refresh=True):
    item = row(case, table)
    item[key] = value
    case["snapshot"]["tables"][table][0] = raw(item)
    if refresh:
        rehash(case)


def test_exact_fault_preserves_the_pre_insert_sample_clock_and_original_inputs():
    case = evidence()
    original = copy.deepcopy(case)
    proof = oracle.validate_delivery(**case)
    assert case == original
    assert proof["contract"] == oracle.CONTRACT
    assert (
        proof["source_event_id"] == 1 and proof["first_cycle"] == 1 and proof["running_cycle"] == 2
    )
    assert proof["incident"]["state"] == "open"
    assert oracle.checks.clock(proof["delivery_recorded_at"]) < oracle.checks.clock(
        proof["released_at"]
    )


@pytest.mark.parametrize(
    ("table", "key", "value"),
    [
        ("platform_task_source_deliveries", "contract", "platform-task-delivery/v2"),
        ("platform_task_source_deliveries", "outcome", "ignored"),
        ("platform_task_source_deliveries", "source_event_id", 2),
        ("platform_task_source_deliveries", "source_fingerprint", "e" * 64),
        ("platform_task_source_deliveries", "incident_id", "e" * 64),
        ("platform_task_source_deliveries", "event_id", "e" * 64),
        ("platform_task_source_deliveries", "recorded_at", moment(68).isoformat()),
        ("platform_incident_events", "state", "recovered"),
        ("platform_incident_events", "ordinal", 2),
        ("platform_incident_events", "id", "e" * 64),
        ("platform_incident_events", "sequence", True),
        ("platform_incident_events", "recorded_at", moment(67).isoformat()),
        ("platform_incidents", "instrument_id", "TEST:OTHER"),
        ("platform_task_source_events", "id", 2),
        ("platform_task_source_events", "run_id", "22222222-2222-4222-8222-222222222222"),
        ("research_runs", "reason_code", "SOURCE_NOT_VERIFIED"),
        ("research_runs", "attempt", 1),
        ("research_runs", "instrument_id", "TEST:OTHER"),
    ],
)
def test_rehashed_rows_cannot_change_the_original_source_fault_or_delivery(table, key, value):
    case = evidence()
    update_row(case, table, key, value)
    with pytest.raises(oracle.MonitorDrainRejected, match=oracle.CODE):
        oracle.validate_delivery(**case)


@pytest.mark.parametrize(
    "kind", ["historical-relabel", "source-unverified-relabel", "capture-relabel"]
)
def test_validly_resealed_event_cannot_relabel_the_original_fault(kind):
    case = evidence()
    source = source_row()
    original = task_source_delivery._finding(
        None, source, [], None, started=moment(-60), checked=moment(66)
    )
    values = original.model_dump(mode="json")
    transition = values["snapshot"]["task_transition"]
    if kind == "historical-relabel":
        transition["historical"] = True
    elif kind == "capture-relabel":
        transition["capture_started_at"] = moment(-61).isoformat()
    else:
        transition["assessment"] = "source_unverified"
        values["state"] = "unverified"
    # Both are legal general transition/stream shapes. Rebuild every semantic
    # signature/event ID through the real pure writer, rather than relying on a
    # stale hash to reject the altered claim.
    TaskTransitionSnapshot.model_validate(values["snapshot"])
    session = Session()
    incident_store.append_finding(
        session, Finding.model_validate(values), detected_at=moment(66), recorded_at=moment(66)
    )
    binding, event = next(iter(session.bindings.values())), session.events[0]
    incident_store._validate_stream(binding, [event], checked_at=moment(70))
    case["snapshot"]["tables"]["platform_incidents"] = [raw(oracle.fixture.columns(binding))]
    case["snapshot"]["tables"]["platform_incident_events"] = [raw(oracle.fixture.columns(event))]
    receipt = row(case, "platform_task_source_deliveries")
    receipt["event_id"] = event.id
    case["snapshot"]["tables"]["platform_task_source_deliveries"] = [raw(receipt)]
    rehash(case)
    with pytest.raises(oracle.MonitorDrainRejected):
        oracle.validate_delivery(**case)


@pytest.mark.parametrize("table", list(oracle.MODELS))
def test_missing_duplicate_and_unlinked_sql_rows_are_rejected(table):
    for kind in ("missing", "duplicate", "unlinked-hash"):
        case = evidence()
        if kind == "missing":
            case["snapshot"]["tables"][table] = []
        elif kind == "duplicate":
            case["snapshot"]["tables"][table] *= 2
        else:
            case["snapshot"]["fingerprint"][table] = "e" * 64
        if kind != "unlinked-hash":
            rehash(case)
        with pytest.raises(oracle.MonitorDrainRejected):
            oracle.validate_delivery(**case)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("running_status", "state"), "queued"),
        (("running_status", "observer_context"), "e" * 64),
        (("running_status", "attempt", "cycle"), 3),
        (("running_status", "attempt", "outcome"), "recorded"),
        (("running_status", "attempt", "finished_at"), moment(66).isoformat()),
        (("running_status", "attempt", "queued_at"), moment(63).isoformat()),
        (("running_status", "last_commit", "cycle"), 2),
        (("running_status", "last_commit", "source_outcome"), "sampled"),
        (("first_status", "enabled"), False),
        (("first_status", "last_commit"), None),
        (("first_status", "attempt", "cycle"), 2),
        (("creation", "commit_confirmed_at"), moment(65).isoformat()),
        (("creation", "first_confirmed_at"), moment(4).isoformat()),
        (("creation", "contract"), "relabeled/v1"),
        (("released_at",), moment(66).isoformat()),
        (("finished_at",), moment(66).isoformat()),
        (("finished_at",), moment(311).isoformat()),
    ],
)
def test_unconfirmed_cycles_relabelled_creation_or_reversed_clocks_are_rejected(path, value):
    case = evidence()
    cursor = case
    for key in path[:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = value
    with pytest.raises(oracle.MonitorDrainRejected):
        oracle.validate_delivery(**case)


@pytest.mark.parametrize(
    "bad",
    [
        '{"id":1,"id":2}',
        '{"snapshot":{"secret":1,"secret":2}}',
        '{"value":NaN}',
        "[]",
    ],
)
def test_raw_sql_json_is_not_replaced_by_duplicate_nonfinite_or_nonobject_data(bad):
    case = evidence()
    case["snapshot"]["tables"]["platform_incident_events"] = [bad]
    rehash(case)
    with pytest.raises(oracle.MonitorDrainRejected):
        oracle.validate_delivery(**case)


def test_extra_creation_fields_and_non_utc_sql_timestamp_are_rejected():
    case = evidence()
    case["creation"]["private"] = "PRIVATE_DIAGNOSTIC"
    with pytest.raises(oracle.MonitorDrainRejected):
        oracle.validate_delivery(**case)
    case = evidence()
    update_row(
        case, "platform_task_source_deliveries", "recorded_at", "2026-10-21T16:01:06.123456+08:00"
    )
    with pytest.raises(oracle.MonitorDrainRejected):
        oracle.validate_delivery(**case)


def test_full_snapshot_and_raw_budget_are_bounded_without_claiming_other_table_semantics(
    monkeypatch,
):
    case = evidence()
    del case["snapshot"]["tables"]["unrelated_00"]
    with pytest.raises(oracle.MonitorDrainRejected):
        oracle.validate_delivery(**case)
    case = evidence()
    monkeypatch.setattr(oracle, "MAX_TOTAL_BYTES", 1)
    with pytest.raises(oracle.MonitorDrainRejected):
        oracle.validate_delivery(**case)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("singleton", 1),
        ("contract", "other/v1"),
        ("started_at", moment(-61).isoformat()),
        ("started_at", moment(9).isoformat()),
    ],
)
def test_original_capture_marker_cannot_be_relabelled_behind_a_new_hash(key, value):
    case = evidence()
    update_row(case, "platform_task_source_capture", key, value)
    with pytest.raises(oracle.MonitorDrainRejected):
        oracle.validate_delivery(**case)


def test_validation_is_passive_and_preserves_original_interrupts(monkeypatch):
    from laicai.platform import database

    case = evidence()
    forbidden = Mock(side_effect=AssertionError("NO_RESOURCE_UNIT"))
    monkeypatch.setattr(database, "create_database_engine", forbidden)
    monkeypatch.setattr(oracle.fixture, "create_blocked", forbidden)
    oracle.validate_delivery(**case)
    forbidden.assert_not_called()
    interruption = KeyboardInterrupt("PRIVATE_DIAGNOSTIC")
    monkeypatch.setattr(oracle.checks, "typed", Mock(side_effect=interruption))
    with pytest.raises(KeyboardInterrupt) as raised:
        oracle.validate_delivery(**case)
    assert raised.value is interruption


def test_invalid_diagnostic_never_leaks_original_payload_or_exception_text(monkeypatch):
    case = evidence()
    monkeypatch.setattr(oracle.checks, "typed", Mock(side_effect=ValueError("PRIVATE_DIAGNOSTIC")))
    with pytest.raises(oracle.MonitorDrainRejected) as raised:
        oracle.validate_delivery(**case)
    assert raised.value.code == oracle.CODE and str(raised.value) == oracle.CODE
    assert raised.value.__suppress_context__ is True
