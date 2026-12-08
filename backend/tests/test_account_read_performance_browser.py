"""Synthetic saved-file oracle checks; never PG, API, Node or browser evidence."""

import copy
import hashlib
import importlib
import json
import struct
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode
from xml.etree import ElementTree

import account_read_performance_browser as subject
import pytest

BASE = datetime(2026, 10, 25, 6, tzinfo=UTC)
ACCOUNT = "11111111-1111-4111-8111-111111111111"
RELEASE = "22222222-2222-4222-8222-222222222222"
PHASES = ("initial", "performance-refresh", "benchmark-refresh", "account-refresh")
SPEC = "account-read-performance-live.spec.ts"
CASE = "one owned benchmark read per current admission and explicit refresh at each width"


def clock(seconds):
    return (BASE + timedelta(seconds=seconds)).isoformat()


def sha(body):
    return hashlib.sha256(body).hexdigest()


def save(path, value):
    path.write_bytes(json.dumps(value, ensure_ascii=False, allow_nan=False).encode())


def read(path):
    return json.loads(path.read_bytes())


def png(width):
    def chunk(kind, payload):
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, 2, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress((b"\0" + b"\0\0\0" * width) * 2))
        + chunk(b"IEND", b"")
    )


@pytest.fixture
def evidence(tmp_path):
    """Independent tiny transport metadata, deliberately not a financial fixture."""
    output = tmp_path / "saved-browser"
    output.mkdir()
    ui = output / "ui"
    ui.mkdir()
    index = b"<!doctype html><p>synthetic saved protocol fixture</p>"
    javascript, css = b"// synthetic asset\n", b"/* synthetic asset */\n"
    assets = {
        "index.html": sha(index),
        "assets/main.js": sha(javascript),
        "assets/main.css": sha(css),
    }
    account = {
        "id": ACCOUNT,
        "instrument_id": "TEST:READ_ORACLE",
        "strategy_release": {"id": RELEASE},
        "checked_at": clock(-1),
        "revision": 66,
        "cash": "999999999999.99",
        "state_hash": "a" * 64,
    }
    benchmark = {
        "contract": "account-benchmark/v1",
        "strategy_account_id": ACCOUNT,
        "instrument_id": account["instrument_id"],
        "current_revision": 66,
        "current_state_hash": "a" * 64,
        "checked_at": clock(-1),
        "status": "linked",
        "pair": {"id": "33333333-3333-4333-8333-333333333333", "cash": "12345.67"},
    }
    manifest = {
        "contract": "account-read-performance-browser/v1",
        "schema_revision": "0046_forward_simulation",
        "origin": subject.ORIGIN,
        "created_at": clock(-1),
        "identity": {
            "database": "laicai_test_process_" + "a" * 32,
            "oid": 16384,
            "owner": "laicai",
            "owner_oid": 10,
            "marker": "laicai-process-smoke-owner:" + "b" * 32,
            "system_identifier": "1234567890123456789",
        },
        "account": account,
        "benchmark": benchmark,
        "assets": assets,
    }
    manifest_path = output / "manifest.json"
    save(manifest_path, manifest)
    (output / "browser.log").write_bytes(b"synthetic original executor log\n")
    save(
        output / "browser-execution.json",
        {
            "started_at": clock(0),
            "finished_at": clock(90),
            "exit_code": 0,
            "descendants_confirmed": True,
            "log": {"file": "browser.log", **subject.file_record(output / "browser.log")},
        },
    )
    cases = []
    xml = ElementTree.Element("testsuites", tests="4", failures="0", errors="0", skipped="0")
    document = "/?" + urlencode(
        {
            "page": "simulation",
            "account": ACCOUNT,
            "simulation_scope": "fixture",
            "account_release": RELEASE,
            "account_instrument": account["instrument_id"],
            "account_from": "market",
        }
    )
    for project, width in subject.PROJECTS.items():
        directory = ui / project
        directory.mkdir()
        requests = []

        def request(
            url,
            body,
            *,
            phase="initial",
            resource="fetch",
            second=5,
            project=project,
            requests=requests,
        ):
            number = len(requests) + 1
            name = f"{project}/http-{number:04}.bin"
            (ui / name).write_bytes(body)
            requests.append(
                {
                    "id": number,
                    "phase": phase,
                    "method": "GET",
                    "url": subject.ORIGIN + url,
                    "resource_type": resource,
                    "started_at": clock(second),
                    "finished_at": clock(second + 1),
                    "status": 200,
                    "headers": {"cache-control": "no-store"},
                    "capture": "actual_bytes",
                    "body_file": name,
                    "body_bytes": len(body),
                    "body_sha256": sha(body),
                }
            )

        request(document, index, resource="document")
        request("/assets/main.js", javascript, resource="script")
        request("/assets/main.css", css, resource="stylesheet")
        base = "/api/v1/simulations/accounts/" + ACCOUNT
        for route in (
            "/api/v1/system/alerts?scope=fixture&status=active&limit=20",
            "/api/v1/system/scans?scope=fixture",
            "/api/v1/system/incident-monitor?scope=fixture",
            "/api/v1/simulations/accounts?scope=fixture&include_archived=false&limit=50",
            base + "/valuation-reports?scope=fixture&limit=20",
            base + "/comparison-reports?scope=fixture&limit=20",
            base + "/corporate-actions?scope=fixture",
            base + "/decisions?scope=fixture&limit=10",
        ):
            request(route, b'{"synthetic":true}')
        for index_number, phase in enumerate(PHASES):
            second = 10 + index_number * 10
            if index_number in (0, 3):
                value = {**account, "checked_at": clock(second + 0.5)}
                request(
                    base + "?scope=fixture", json.dumps(value).encode(), phase=phase, second=second
                )
            value = {**benchmark, "checked_at": clock(second + 0.5)}
            request(
                base + "/benchmark?scope=fixture",
                json.dumps(value).encode(),
                phase=phase,
                second=second,
            )
        shot = directory / "expanded.png"
        shot.write_bytes(png(width))
        measurement = {
            "width": width,
            "overflow": False,
            "controls": [{"height": 44, "left": 10, "right": width - 10}],
            "text": [{"left": 12, "right": width - 12}],
        }
        save(
            directory / "proof.json",
            {
                "contract": "account-read-performance-browser-proof/v1",
                "project": project,
                "manifest_sha256": sha(manifest_path.read_bytes()),
                "started_at": clock(1),
                "finished_at": clock(80),
                "viewport": {"width": width, "height": 900},
                "completed": True,
                "context_closed": True,
                "request_guard": "original-fetch-parameter-guard/v1",
                "guard_rejections": [],
                "requests": requests,
                "checkpoints": [
                    {
                        "phase": phase,
                        "benchmark_reads": count,
                        "account_reads": 1 if count < 4 else 2,
                    }
                    for count, phase in enumerate(PHASES, 1)
                ],
                "measurements": [measurement, copy.deepcopy(measurement)],
                "screenshots": [{"file": project + "/expanded.png", **subject.file_record(shot)}],
                "errors": [],
                "rejected": [],
            },
        )
        cases.append(
            {
                "projectName": project,
                "status": "expected",
                "results": [{"status": "passed", "errors": []}],
            }
        )
        suite = ElementTree.SubElement(
            xml,
            "testsuite",
            name=SPEC,
            hostname=project,
            tests="1",
            failures="0",
            errors="0",
            skipped="0",
        )
        ElementTree.SubElement(suite, "testcase", classname=SPEC, name=CASE)
    save(
        ui / "results.json",
        {
            "errors": [],
            "stats": {"expected": 4, "unexpected": 0, "flaky": 0, "skipped": 0},
            "suites": [{"specs": [{"ok": True, "tests": cases}]}],
        },
    )
    (ui / "junit.xml").write_bytes(ElementTree.tostring(xml))
    return SimpleNamespace(output=output, ui=ui, manifest=manifest_path, document=document)


def proof_path(evidence, project="desktop"):
    return evidence.ui / project / "proof.json"


def actual_rows(proof, kind):
    suffix = "/benchmark?scope=fixture" if kind == "benchmark" else ACCOUNT + "?scope=fixture"
    return [row for row in proof["requests"] if row["url"].endswith(suffix)]


def replace_body(evidence, row, value):
    """Rehash deliberately modified originals, so semantic checks must reject."""
    body = json.dumps(value).encode()
    (evidence.ui / row["body_file"]).write_bytes(body)
    row.update(body_bytes=len(body), body_sha256=sha(body))


def verify(evidence):
    return subject.verify(evidence.output, evidence.manifest)


def test_four_saved_projects_bind_six_independent_clocks_and_actual_body_bytes(evidence):
    result = verify(evidence)
    assert result["cases"] == result["screenshots"] == len(result["proofs"]) == 4
    assert result["captured_bodies"] == 68
    assert result["captured_bytes"] == sum(
        row["body_bytes"]
        for project in subject.PROJECTS
        for row in read(proof_path(evidence, project))["requests"]
    )
    assert result["manifest_sha256"] == sha(evidence.manifest.read_bytes())
    for project in subject.PROJECTS:
        proof = read(proof_path(evidence, project))
        assert len(actual_rows(proof, "account")) == 2
        assert len(actual_rows(proof, "benchmark")) == 4
        assert (
            len(
                {
                    read(evidence.ui / row["body_file"])["checked_at"]
                    for row in actual_rows(proof, "benchmark")
                }
            )
            == 4
        )


@pytest.mark.parametrize("kind", ["account", "benchmark"])
@pytest.mark.parametrize("offset", [-0.03125, 1.03125])
def test_only_original_cross_clock_quantization_bound_is_accepted(evidence, kind, offset):
    proof = read(proof_path(evidence))
    row = actual_rows(proof, kind)[0]
    value = read(evidence.ui / row["body_file"])
    value["checked_at"] = clock(10 + offset)
    replace_body(evidence, row, value)
    save(proof_path(evidence), proof)
    verify(evidence)


@pytest.mark.parametrize("kind", ["account", "benchmark"])
@pytest.mark.parametrize("offset", [-0.031251, 1.031251, None])
def test_rehashed_body_bad_or_outside_clock_is_rejected(evidence, kind, offset):
    proof = read(proof_path(evidence))
    row = actual_rows(proof, kind)[0]
    value = read(evidence.ui / row["body_file"])
    value["checked_at"] = "not-a-clock" if offset is None else clock(10 + offset)
    replace_body(evidence, row, value)
    save(proof_path(evidence), proof)
    with pytest.raises((AssertionError, ValueError)):
        verify(evidence)


@pytest.mark.parametrize(
    "fault",
    [
        "missing-account",
        "extra-account",
        "missing-benchmark",
        "extra-benchmark",
        "wrong-phase",
        "self-reported-count",
    ],
)
def test_actual_counts_and_phases_cannot_be_replaced_by_checkpoints(evidence, fault):
    proof = read(proof_path(evidence))
    kind = "account" if "account" in fault else "benchmark"
    row = actual_rows(proof, kind)[-1]
    if fault.startswith("missing"):
        proof["requests"].remove(row)
    elif fault.startswith("extra"):
        proof["requests"].append(copy.deepcopy(row))
    elif fault == "wrong-phase":
        row["phase"] = "initial"
    else:
        proof["checkpoints"][-1]["account_reads"] = 1
    for number, item in enumerate(proof["requests"], 1):
        item["id"] = number
    save(proof_path(evidence), proof)
    with pytest.raises(AssertionError):
        verify(evidence)


@pytest.mark.parametrize(
    "suffix",
    [
        "/api/v1/unknown?scope=fixture",
        "/api/v1/system/scans?scope=real",
        "/api/v1/system/scans?scope=fixture&scope=fixture",
        "/api/v1/system/scans?scope=fixture&extra=1",
        "/assets/main.js?fresh=1",
        "/index.html",
        "/?page=simulation",
        "/api/v1/system/scans?scope=fixture#unowned",
    ],
)
def test_unknown_api_duplicate_or_extra_query_and_document_are_rejected(evidence, suffix):
    proof = read(proof_path(evidence))
    proof["requests"][3]["url"] = subject.ORIGIN + suffix
    save(proof_path(evidence), proof)
    with pytest.raises(AssertionError):
        verify(evidence)


@pytest.mark.parametrize(
    "fault",
    [
        "method",
        "status",
        "capture",
        "hash",
        "size",
        "missing-body",
        "fact",
        "no-store",
        "late-error",
        "guard",
        "unknown-request",
        "not-closed",
        "geometry",
        "overflow",
        "infinite-geometry",
        "screenshot",
    ],
)
def test_saved_originals_and_render_failures_fail_closed(evidence, fault):
    proof = read(proof_path(evidence))
    row = actual_rows(proof, "account")[0]
    if fault in {"method", "status", "capture", "hash", "size"}:
        key, value = {
            "method": ("method", "POST"),
            "status": ("status", 503),
            "capture": ("capture", "headers_only"),
            "hash": ("body_sha256", "f" * 64),
            "size": ("body_bytes", row["body_bytes"] + 1),
        }[fault]
        row[key] = value
    elif fault == "missing-body":
        (evidence.ui / row["body_file"]).unlink()
    elif fault == "fact":
        value = read(evidence.ui / row["body_file"])
        value["cash"] = "0"
        replace_body(evidence, row, value)
    elif fault == "no-store":
        row["headers"]["cache-control"] = "public"
    elif fault == "late-error":
        proof["errors"].append("response_capture_or_validation_failed")
    elif fault == "guard":
        proof["guard_rejections"].append("request_rejected")
    elif fault == "unknown-request":
        proof["rejected"].append("unknown_request")
    elif fault == "not-closed":
        proof["context_closed"] = False
    elif fault == "geometry":
        proof["measurements"][0]["controls"][0]["height"] = 43.99
    elif fault == "overflow":
        proof["measurements"][1]["overflow"] = True
    elif fault == "infinite-geometry":
        proof["measurements"][1]["text"][0]["right"] = "Infinity"
    else:
        proof["screenshots"][0]["sha256"] = "f" * 64
    save(proof_path(evidence), proof)
    with pytest.raises((AssertionError, FileNotFoundError)):
        verify(evidence)


@pytest.mark.parametrize(
    "fault",
    [
        "exit",
        "bool-exit",
        "descendants",
        "runner-error",
        "missing-project",
        "duplicate-project",
        "retry",
        "failed-result",
        "xml-failure",
        "xml-skip",
        "xml-missing",
        "xml-duplicate-project",
        "xml-other-case",
    ],
)
def test_original_runner_results_and_junit_are_required(evidence, fault):
    if fault in {"exit", "bool-exit", "descendants"}:
        path = evidence.output / "browser-execution.json"
        value = read(path)
        value["exit_code" if fault in {"exit", "bool-exit"} else "descendants_confirmed"] = (
            1 if fault == "exit" else False
        )
        save(path, value)
    elif fault.startswith("xml"):
        path = evidence.ui / "junit.xml"
        xml = ElementTree.fromstring(path.read_bytes())
        if fault == "xml-missing":
            xml.remove(xml[0])
        elif fault == "xml-duplicate-project":
            xml[-1].set("hostname", "desktop")
        elif fault == "xml-other-case":
            xml[0][0].set("name", "old unrelated acceptance case")
        else:
            ElementTree.SubElement(xml[0][0], "failure" if fault == "xml-failure" else "skipped")
        path.write_bytes(ElementTree.tostring(xml))
    else:
        path = evidence.ui / "results.json"
        value = read(path)
        cases = value["suites"][0]["specs"][0]["tests"]
        if fault == "runner-error":
            value["errors"] = [{"message": "synthetic late runner failure"}]
        elif fault == "missing-project":
            cases.pop()
        elif fault == "duplicate-project":
            cases[-1]["projectName"] = "desktop"
        elif fault == "retry":
            cases[0]["results"].append(copy.deepcopy(cases[0]["results"][0]))
        else:
            cases[0]["results"][0]["status"] = "failed"
        save(path, value)
    with pytest.raises(AssertionError):
        verify(evidence)


def test_import_does_not_read_files_or_launch_executor(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("IMPORT_MUST_NOT_ALLOCATE")

    with monkeypatch.context() as patch:
        patch.setattr(subject.native, "_execute", forbidden)
        patch.setattr(Path, "read_bytes", forbidden)
        patch.setattr(Path, "mkdir", forbidden)
        importlib.reload(subject)


def test_unknown_original_executor_is_preserved_without_kill_or_verification(tmp_path, monkeypatch):
    output = tmp_path / "new-attempt"
    output.mkdir()
    manifest = output / "manifest.json"
    save(manifest, {"synthetic": True})
    primary = TimeoutError("ORIGINAL_EXECUTOR_UNKNOWN")
    calls = []
    monkeypatch.setenv("DATABASE_URL", "must-not-be-inherited")
    monkeypatch.setenv("SECRET_SYNTHETIC", "must-not-be-inherited")

    def execute(command, environment, logfile, timeout):
        calls.append(command)
        assert timeout == 100
        assert "DATABASE_URL" not in environment and "SECRET_SYNTHETIC" not in environment
        assert environment["LAICAI_E2E_DATABASE_ISOLATED"] == "1"
        assert environment["LAICAI_ACCOUNT_READ_PERFORMANCE_LIVE_E2E"] == "1"
        assert "--workers=1" in command and "--retries=0" in command
        logfile.write_bytes(b"synthetic original executor failed before terminal confirmation\n")
        raise primary

    def forbidden(*_args, **_kwargs):
        raise AssertionError("UNKNOWN_MUST_NOT_BE_VERIFIED")

    monkeypatch.setattr(subject.native, "_execute", execute)
    monkeypatch.setattr(subject, "verify", forbidden)
    monkeypatch.setattr(subject.time, "monotonic", lambda: 100)
    with pytest.raises(TimeoutError) as caught:
        subject.run(output, manifest, 205)
    assert caught.value is primary and len(calls) == 1
    receipt = read(output / "browser-execution.json")
    assert receipt["exit_code"] is None and receipt["descendants_confirmed"] is False
    assert receipt["log"] == {"file": "browser.log", **subject.file_record(output / "browser.log")}
    assert (output / "ui").is_dir() and manifest.is_file()
    # Re-entry rejects the already-owned output before any second executor.
    with pytest.raises(AssertionError):
        subject.run(output, manifest, 205)
    assert len(calls) == 1
