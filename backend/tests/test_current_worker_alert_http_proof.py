"""Saved actual-byte protocol boundaries only; no live financial or browser claim."""

import hashlib
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_alert_acceptance as acceptance
import current_worker_alert_process as worker_process
import pytest
import test_current_worker_alert_acceptance as protocol
import test_current_worker_alert_evidence as detached

from laicai.platform import database
from laicai.platform.incident_pages import build_page
from laicai.platform.incident_schemas import IncidentRow

PROJECTS = ("desktop", "tablet", "mobile", "engineering-305")
NOW = datetime(2026, 10, 24, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    for module, name in (
        (database, "create_database_engine"),
        (acceptance, "isolated_process_database"),
        (acceptance.api_process, "owned_api"),
        (worker_process, "owned_worker"),
        (worker_process.subprocess, "Popen"),
    ):
        monkeypatch.setattr(module, name, Mock(side_effect=AssertionError("resource forbidden")))


def write(path, value):
    raw = acceptance.api_process.json_bytes(value)
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def read(path):
    return acceptance.api_process.strict_json(path.read_bytes())


@pytest.fixture
def http_case(tmp_path):
    # This is the existing detached normal replay/store fixture, not an actual
    # network response or a fresh financial acceptance.
    case = detached.case.__wrapped__()
    page = build_page(
        [IncidentRow.model_validate(case.public)],
        scope="fixture",
        status="all",
        limit=20,
        now=detached.at(80),
        watermark=case.timeline["watermark"],
        database="a" * 64,
        cursor=None,
    ).model_dump(mode="json")
    public = {
        "contract": "worker-alert-service-recovery/v1",
        "run_id": case.spec["run_id"],
        "incident": deepcopy(case.public),
        "timeline": deepcopy(case.timeline),
    }
    manifest, digest, diagnostic = protocol.api_proof()
    first = acceptance.first_monitor(protocol.monitor(), started_at=protocol.stamp(-1))
    receipt = {"api_started_at": protocol.stamp(-1), "first_monitor": first}
    timeline_path = (
        f"/api/v1/system/incidents/{case.public['incident_id']}/events?scope=fixture"
        f"&head_event_id={case.public['event_id']}&watermark={page['watermark']}&limit=20"
    )
    bodies = {
        "recovery-incidents": ("/api/v1/system/incidents?scope=fixture&status=all&limit=20", page),
        "recovery-timeline": (timeline_path, case.timeline),
        "ready-1": ("/__acceptance/current-api-monitor", diagnostic),
        "final-diagnostic": ("/__acceptance/current-api-monitor", diagnostic),
        "monitor-1": ("/api/v1/system/incident-monitor?scope=fixture", first),
    }
    for name, (route, body) in bodies.items():
        body_path = tmp_path / (name + ".body")
        body_hash = write(body_path, body)
        write(
            tmp_path / (name + ".http.json"),
            {
                "path": route,
                "started_at": protocol.stamp(0),
                "received_at": protocol.stamp(10),
                "status": 200,
                "cache_control": "no-store",
                "body_collected": True,
                "bytes": body_path.stat().st_size,
                "sha256": body_hash,
                "body_file": body_path.name,
            },
        )
    return SimpleNamespace(
        output=tmp_path, receipt=receipt, public=public, manifest=manifest, digest=digest
    )


def bind(case):
    return acceptance.http_bindings(
        case.output, case.receipt, case.public, case.manifest, case.digest
    )


def test_actual_body_files_bind_service_copies_routes_diagnostics_and_first_cycle(http_case):
    assert bind(http_case) is None
    acceptance._http_documents(http_case.output, protocol.NOW, protocol.NOW + timedelta(seconds=20))


@pytest.mark.parametrize(
    "change",
    [
        "service_incident",
        "service_timeline",
        "route_watermark",
        "list_route",
        "missing_ready",
        "foreign_diagnostic",
        "missing_first_body",
        "cycle2",
    ],
)
def test_service_copies_and_original_http_identity_cannot_be_substituted(http_case, change):
    case = http_case
    if change == "service_incident":
        case.public["incident"]["instrument_id"] = "TEST:FOREIGN"
    elif change == "service_timeline":
        case.public["timeline"]["watermark"] += 1
    elif change == "route_watermark":
        path = case.output / "recovery-timeline.http.json"
        value = read(path)
        value["path"] = value["path"].replace("watermark=", "watermark=9")
        write(path, value)
    elif change == "list_route":
        path = case.output / "recovery-incidents.http.json"
        value = read(path)
        value["path"] = "/api/v1/system/incidents?scope=real&status=all&limit=20"
        write(path, value)
    elif change == "missing_ready":
        (case.output / "ready-1.body").unlink()
    elif change == "foreign_diagnostic":
        path = case.output / "final-diagnostic.body"
        value = read(path)
        value["oid"] += 1
        write(path, value)
    elif change == "missing_first_body":
        (case.output / "monitor-1.body").unlink()
    else:
        case.receipt["first_monitor"] = protocol.monitor(cycle=2)
    with pytest.raises((acceptance.OutcomeUnconfirmed, ValueError)):
        bind(case)


@pytest.mark.parametrize("change", ["hash", "bytes", "body_uncollected", "status"])
def test_original_http_body_completeness_and_hash_are_independent_requirements(http_case, change):
    path = http_case.output / "recovery-timeline.http.json"
    value = read(path)
    if change == "hash":
        value["sha256"] = "0" * 64
    elif change == "bytes":
        value["bytes"] += 1
    elif change == "body_uncollected":
        value["body_collected"] = False
    else:
        value["status"] = 503
    write(path, value)
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance._http_documents(
            http_case.output, protocol.NOW, protocol.NOW + timedelta(seconds=20)
        )


def stamp(seconds):
    return (NOW + timedelta(seconds=seconds)).isoformat()


@pytest.fixture
def latency_case(tmp_path):
    receipt = {
        "source_proof": {
            "original_failure_finished_at": stamp(0),
            "first_platform_detected_at": stamp(20),
            "recovered_at": stamp(80),
        },
        "ui": {"proofs": []},
    }
    for index, project in enumerate(PROJECTS):
        path = tmp_path / f"{project}.json"
        proof = {
            "completed": True,
            "project": project,
            "fault": {"at": stamp(30 + index)},
            "recovery": {"at": stamp(90 + index)},
        }
        receipt["ui"]["proofs"].append(
            {"project": project, "path": str(path), "sha256": write(path, proof)}
        )
    return receipt


def change_proof(receipt, callback):
    item = receipt["ui"]["proofs"][0]
    path = acceptance.api_process.local_path(item["path"])
    proof = read(path)
    callback(proof)
    item["sha256"] = write(path, proof)


def test_four_projects_keep_failure_elapsed_and_signed_platform_offsets_separate(latency_case):
    value = acceptance.latencies(latency_case)
    assert [item["project"] for item in value] == sorted(PROJECTS)
    desktop = next(item for item in value if item["project"] == "desktop")
    assert desktop["fault_from_failure_seconds"] == 30
    assert desktop["fault_from_platform_seconds"] == desktop["recovery_from_platform_seconds"] == 10


@pytest.mark.parametrize("delay", [0, 1, 300])
def test_failure_to_dom_interval_includes_both_original_0_and_300_bounds(latency_case, delay):
    change_proof(
        latency_case,
        lambda proof: proof.update(fault={"at": stamp(delay)}, recovery={"at": stamp(delay + 1)}),
    )
    value = acceptance.latencies(latency_case)
    row = next(item for item in value if item["project"] == "desktop")
    assert row["fault_from_failure_seconds"] == delay


def test_signed_offsets_may_precede_later_platform_history_delivery(latency_case):
    change_proof(
        latency_case,
        lambda proof: proof.update(fault={"at": stamp(10)}, recovery={"at": stamp(70)}),
    )
    row = next(item for item in acceptance.latencies(latency_case) if item["project"] == "desktop")
    assert row["fault_from_platform_seconds"] == -10
    assert row["recovery_from_platform_seconds"] == -10
    assert row["fault_from_failure_seconds"] == 10


@pytest.mark.parametrize(
    "change",
    [
        "hash",
        "duplicate",
        "missing",
        "foreign_project",
        "completed_false",
        "completed_int",
        "negative_elapsed",
        "over_300",
        "equal_dom",
        "reverse_dom",
        "project_mismatch",
    ],
)
def test_latency_unknown_or_incomplete_proofs_never_claim_four_project_pass(latency_case, change):
    receipt = latency_case
    if change == "hash":
        receipt["ui"]["proofs"][0]["sha256"] = "0" * 64
    elif change == "duplicate":
        receipt["ui"]["proofs"].append(deepcopy(receipt["ui"]["proofs"][0]))
    elif change == "missing":
        receipt["ui"]["proofs"].pop()
    elif change == "foreign_project":
        receipt["ui"]["proofs"][0]["project"] = "foreign"
        change_proof(receipt, lambda proof: proof.update(project="foreign"))
    elif change == "completed_false":
        change_proof(receipt, lambda proof: proof.update(completed=False))
    elif change == "completed_int":
        change_proof(receipt, lambda proof: proof.update(completed=1))
    elif change == "negative_elapsed":
        change_proof(receipt, lambda proof: proof.update(fault={"at": stamp(-0.001)}))
    elif change == "over_300":
        change_proof(
            receipt,
            lambda proof: proof.update(fault={"at": stamp(300.001)}, recovery={"at": stamp(301)}),
        )
    elif change == "equal_dom":
        change_proof(receipt, lambda proof: proof.update(recovery={"at": stamp(30)}))
    elif change == "reverse_dom":
        change_proof(receipt, lambda proof: proof.update(recovery={"at": stamp(29)}))
    else:
        change_proof(receipt, lambda proof: proof.update(project="mobile"))
    with pytest.raises(acceptance.OutcomeUnconfirmed):
        acceptance.latencies(receipt)
