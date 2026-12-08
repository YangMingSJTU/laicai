"""Reject incomplete Worker proof; these checks launch no Worker or database."""

import copy
import json
from contextlib import nullcontext
from datetime import UTC, datetime

import local_worker_control_live_pg as support
import pytest

from laicai.platform.scan_records import ScanRecord, encode_record, metadata_key

CHECK = "63b4191a-a98c-47f0-9c12-9115c4a4e7dd"


def snapshot():
    job = {
        "id": 1,
        "args": {"check_id": CHECK},
        "queue_name": "platform",
        "task_name": "platform.health_check",
        "status": "succeeded",
        "attempts": 1,
        "abort_requested": False,
        "worker_id": None,
    }
    values = {
        "procrastinate_jobs": [job],
        "procrastinate_events": [
            {"id": index, "job_id": 1, "type": kind, "at": "2026-10-24T00:00:00+00:00"}
            for index, kind in enumerate(("deferred", "started", "succeeded"), 1)
        ],
        "procrastinate_workers": [],
        "worker_checks": [{"id": CHECK}],
    }
    return {"operational": {key: [json.dumps(row) for row in rows] for key, rows in values.items()}}


def mutate_row(value, table, index, key, replacement):
    row = json.loads(value["operational"][table][index])
    row[key] = replacement
    value["operational"][table][index] = json.dumps(row)


def test_original_job_requires_original_arguments_and_one_unretried_execution():
    job, events, checks = support.original_job(snapshot(), 1, CHECK, status="succeeded")
    assert job["attempts"] == 1 and len(events) == 3 and len(checks) == 1


@pytest.mark.parametrize(
    ("table", "index", "key", "value"),
    [
        ("procrastinate_jobs", 0, "id", 2),
        ("procrastinate_jobs", 0, "args", {"check_id": CHECK, "other": True}),
        ("procrastinate_jobs", 0, "queue_name", "simulation"),
        ("procrastinate_jobs", 0, "task_name", "simulation.confirm"),
        ("procrastinate_jobs", 0, "status", "doing"),
        ("procrastinate_jobs", 0, "attempts", 2),
        ("procrastinate_jobs", 0, "abort_requested", True),
        ("procrastinate_events", 0, "job_id", 2),
        ("procrastinate_events", 1, "type", "deferred_for_retry"),
        ("procrastinate_events", 2, "type", "failed"),
        ("worker_checks", 0, "id", "3c3c7062-7639-45a5-b806-fbc7c43cf0d6"),
    ],
)
def test_changed_original_or_retry_cannot_be_reported_as_single_delivery(table, index, key, value):
    original = snapshot()
    mutate_row(original, table, index, key, value)
    with pytest.raises(AssertionError):
        support.original_job(original, 1, CHECK, status="succeeded")


@pytest.mark.parametrize("table", ["procrastinate_jobs", "procrastinate_events", "worker_checks"])
def test_duplicate_rows_do_not_prove_single_execution(table):
    original = snapshot()
    original["operational"][table].append(original["operational"][table][0])
    with pytest.raises(AssertionError):
        support.original_job(original, 1, CHECK, status="succeeded")


def test_live_registration_is_not_stopped_worker_evidence():
    original = snapshot()
    original["operational"]["procrastinate_workers"] = ['{"id":1}']
    with pytest.raises(AssertionError):
        support.original_job(original, 1, CHECK, status="succeeded")


def phase():
    return {
        "name": "job-drain",
        "children": [
            {"name": "job-drain-start", "exit_code": 0, "exit_confirmed": True},
            {"name": "job-drain-short-stop", "exit_code": 1, "exit_confirmed": True},
            {"name": "job-drain-wait-stop", "exit_code": 0, "exit_confirmed": True},
        ],
    }


def test_original_short_timeout_remains_its_original_failure():
    support.children_shape(phase())
    changed = phase()
    changed["children"][1]["exit_code"] = 0
    with pytest.raises(AssertionError):
        support.children_shape(changed)


@pytest.mark.parametrize("index", range(3))
@pytest.mark.parametrize("field", ["exit_confirmed", "exit_code", "name"])
def test_original_child_identity_and_terminal_outcome_are_required(index, field):
    changed = copy.deepcopy(phase())
    changed["children"][index][field] = None
    with pytest.raises(AssertionError):
        support.children_shape(changed)


def drain():
    value = phase()
    moment = "2026-10-24T00:00:00+00:00"
    value.update(
        started_at=moment,
        finished_at=moment,
        released_at=moment,
        ready={"consumer": {"worker_id": 2}},
        blocked={
            "checked_at": moment,
            "backend_pid": 101,
            "client_port": 42000,
            "query": "INSERT INTO worker_checks (id) VALUES ($1)",
            "job_id": 1,
            "worker_id": 2,
            "blocker_pid": 102,
            "blocking_pids": [102],
        },
        timeout_observation={
            "checked_at": moment,
            "both_original_processes_alive": True,
            "completed_absent": True,
            "presence_and_consumer_retained": True,
        },
    )
    for item in value["children"]:
        item.update(started_at=moment, finished_at=moment)
    return value


def test_drain_proof_keeps_original_task_lock_and_timeout_observations():
    support.drain_shape(drain(), {"job_id": 1})


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("blocked", "job_id", 9),
        ("blocked", "worker_id", 9),
        ("blocked", "blocking_pids", []),
        ("blocked", "query", "SELECT 1"),
        ("blocked", "backend_pid", 0),
        ("blocked", "client_port", 0),
        ("timeout_observation", "both_original_processes_alive", False),
        ("timeout_observation", "completed_absent", False),
        ("timeout_observation", "presence_and_consumer_retained", False),
    ],
)
def test_unrelated_job_or_missing_timeout_observation_rejects_drain(section, key, value):
    changed = drain()
    changed[section][key] = value
    with pytest.raises(AssertionError):
        support.drain_shape(changed, {"job_id": 1})


def test_release_before_timeout_does_not_prove_retained_inflight_job():
    changed = drain()
    changed["released_at"] = "2026-10-23T23:59:59+00:00"
    with pytest.raises(AssertionError):
        support.drain_shape(changed, {"job_id": 1})


def producer_values():
    moment = datetime(2026, 10, 24, tzinfo=UTC)
    return {
        **support.EMPTY_CURSOR_VALUES,
        "registered_observation_scan.real": moment.isoformat(),
        metadata_key("registered_observation"): encode_record(
            ScanRecord("a" * 32, 1, "returned", moment, moment)
        ),
    }


def test_empty_producer_outputs_remain_exact_strings_and_original_clock():
    support.empty_producer_metadata(producer_values())


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("registered_observation_cursor.real", "[]"),
        ("prediction:issuance_cursor", "[ ]"),
        ("prediction:maturity_cursor", []),
        ("registered_observation_scan.real", "2026-10-23T23:59:59+00:00"),
        ("registered_observation_scan.real", "2026-10-24T00:00:01+00:00"),
        ("registered_observation_scan.real", "2026-10-24T00:00:00Z"),
    ],
)
def test_other_cursor_or_relabelled_scan_clock_is_not_normal_empty_scan(key, value):
    changed = producer_values()
    changed[key] = value
    with pytest.raises(AssertionError):
        support.empty_producer_metadata(changed)


def test_pg_tuple_snapshot_is_json_native_before_saving_or_comparing(monkeypatch):
    class Connection:
        def scalars(self, _statement):
            return []

    class Engine:
        def connect(self):
            return nullcontext(Connection())

    monkeypatch.setattr(support, "fingerprint", lambda _engine: {"triggers": [("a", 1)]})
    result = support.capture(Engine())
    assert result == json.loads(json.dumps(result))
    assert result["fingerprint"]["triggers"] == [["a", 1]]
