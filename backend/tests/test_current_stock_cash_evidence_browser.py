"""Synthetic offline browser-byte protocol checks, never live browser evidence."""

import hashlib
import json
import struct
from copy import deepcopy
from datetime import timedelta

import current_stock_cash_evidence_browser as browser
import current_stock_cash_evidence_pg as chain
import pytest
from test_moutai_cash_evidence_collection import NOW, bundle

from laicai.market.stock_cash_evidence_contract import (
    StockCashEvidenceRead,
    assemble,
    database_stamp,
    public_evidence,
)


def identity():
    return {
        "database": "laicai_test_process_" + "a" * 32,
        "oid": 16384,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-process-smoke-owner:" + "b" * 32,
        "system_identifier": "12345678901234567890",
    }


def stamp(seconds):
    return database_stamp(NOW + timedelta(seconds=seconds))


def write(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def evidence(tmp_path):
    batch = assemble(bundle())
    expected = StockCashEvidenceRead(
        instrument_id=batch.instrument_id,
        state="stored",
        checked_at=stamp(2),
        snapshot_id=batch.semantic_digest,
        receipt_id=batch.receipt_digest,
        receipt_ordinal=1,
        recorded_at=stamp(1),
        started_at=batch.bundle.started_at,
        completed_at=batch.bundle.completed_at,
        evidence=public_evidence(batch),
    ).model_dump(mode="json")
    index = b"<!doctype html><main>explicitly synthetic protocol fixture</main>"
    javascript = b"// explicitly synthetic protocol bytes, never rendered\n"
    manifest = {
        "contract": browser.CONTRACT,
        "origin": browser.ORIGIN,
        "page_url": chain.PAGE_URL,
        "endpoint": browser.ENDPOINT,
        "expected": expected,
        "source_identity": identity(),
        "assets": {
            "index.html": hashlib.sha256(index).hexdigest(),
            "assets/entry.js": hashlib.sha256(javascript).hexdigest(),
        },
        "created_at": stamp(3),
    }
    manifest_path = tmp_path / "browser-manifest.json"
    write(manifest_path, manifest)
    digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    output = tmp_path / "browser"
    output.mkdir()
    (output / "runner.log").write_bytes(b"actual closed synthetic runner log\n")
    execution = {
        "contract": browser.EXECUTION_CONTRACT,
        "manifest_sha256": digest,
        "started_at": stamp(4),
        "finished_at": stamp(30),
        "runner_exit_code": 0,
        "runner_exit_confirmed": True,
        "descendants_confirmed": True,
        "witness": "original_job_executor_result",
        "runner_log_sha256": hashlib.sha256((output / "runner.log").read_bytes()).hexdigest(),
    }
    write(output / "execution.json", execution)
    tests = []
    for project, (width, height) in browser.PROJECTS.items():
        directory = output / project
        directory.mkdir()
        requests = []
        for index_number in range(2):
            value = {**expected, "checked_at": stamp(8 + index_number)}
            body = json.dumps(value).encode()
            filename = project + f"/body-{index_number}.json"
            (output / filename).write_bytes(body)
            requests.append(
                {
                    "method": "GET",
                    "url": browser.ORIGIN + browser.ENDPOINT.replace(":", "%3A"),
                    "status": 200,
                    "started_at": stamp(7 + index_number),
                    "finished_at": stamp(10 + index_number),
                    "capture": "body_captured",
                    "body_file": filename,
                    "body_sha256": hashlib.sha256(body).hexdigest(),
                    "body_bytes": len(body),
                    "headers": {"content_type": "application/json", "cache_control": "no-store"},
                }
            )
        (directory / "index.html").write_bytes(index)
        requests.append(
            {
                "method": "GET",
                "url": chain.PAGE_URL.split("#", 1)[0],
                "status": 200,
                "started_at": stamp(6),
                "finished_at": stamp(7),
                "capture": "body_captured",
                "body_file": project + "/index.html",
                "body_sha256": hashlib.sha256(index).hexdigest(),
                "body_bytes": len(index),
                "headers": {"content_type": "text/html", "cache_control": None},
            }
        )
        (directory / "entry.js").write_bytes(javascript)
        requests.append(
            {
                "method": "GET",
                "url": browser.ORIGIN + "/assets/entry.js",
                "status": 200,
                "started_at": stamp(6),
                "finished_at": stamp(7),
                "capture": "body_captured",
                "body_file": project + "/entry.js",
                "body_sha256": hashlib.sha256(javascript).hexdigest(),
                "body_bytes": len(javascript),
                "headers": {"content_type": "text/javascript", "cache_control": None},
            }
        )
        screenshots = []
        # Header-only bytes test dimensions/hashes, not rendering or PDF authentication.
        png = (
            b"\x89PNG\r\n\x1a\n"
            + struct.pack(">I", 13)
            + b"IHDR"
            + struct.pack(">II", width, height)
        )
        for name in ("core", "expanded", "sources"):
            filename = project + "/" + name + ".png"
            (output / filename).write_bytes(png)
            screenshots.append(
                {
                    "file": filename,
                    "sha256": hashlib.sha256(png).hexdigest(),
                    "width": width,
                    "height": height,
                }
            )
        proof = {
            "contract": browser.PROOF_CONTRACT,
            "project": project,
            "viewport": {"width": width, "height": height},
            "client_width": width - 15,
            "manifest_sha256": digest,
            "started_at": stamp(5),
            "finished_at": stamp(29),
            "url": chain.PAGE_URL,
            "requests": requests,
            "screenshots": screenshots,
            "evidence_reads": 2,
            "unreplaced_api": True,
            "rejected": [],
            "errors": [],
            "completed": True,
            "geometry": {
                "client_width": width - 15,
                "scroll_width": width - 15,
                "min_control_height": 44,
                "text_inside": True,
                "controls_inside": True,
            },
        }
        write(directory / "proof.json", proof)
        tests.append(
            {
                "projectName": project,
                "expectedStatus": "passed",
                "status": "expected",
                "results": [{"status": "passed", "errors": [], "retry": 0, "startTime": stamp(5)}],
            }
        )
    results = {
        "stats": {"expected": 4, "unexpected": 0, "flaky": 0, "skipped": 0, "startTime": stamp(4)},
        "errors": [],
        "suites": [{"specs": [{"ok": True, "tests": tests}]}],
    }
    write(output / "results.json", results)
    return output, manifest_path


def test_reopens_four_complete_projects_actual_bodies_assets_and_pngs(evidence):
    result = browser.verify_saved(*evidence)
    assert set(result["projects"]) == set(browser.PROJECTS)
    assert result["runner_exit_code"] == 0 and result["descendants_confirmed"] is True


@pytest.mark.parametrize(
    "kind",
    ["unknown-api", "unknown-api-headers", "bad-alert-query", "missing-js", "missing-document"],
)
def test_python_replay_requires_closed_api_allowlist_and_actual_javascript(evidence, kind):
    output, path = evidence
    proof_path = output / "desktop/proof.json"
    proof = json.loads(proof_path.read_bytes())
    if kind in {"unknown-api", "unknown-api-headers", "bad-alert-query"}:
        request = deepcopy(proof["requests"][0])
        request["url"] = browser.ORIGIN + "/api/v1/unknown-private?force=1"
        if kind == "unknown-api-headers":
            request.update(
                status=503,
                capture="non_success_headers_only_not_collected",
                body_file=None,
                body_sha256=None,
                body_bytes=None,
            )
        elif kind == "bad-alert-query":
            request["url"] = (
                browser.ORIGIN + "/api/v1/system/alerts?scope=real&status=active&limit=20&limit=20"
            )
        proof["requests"].append(request)
    elif kind == "missing-document":
        proof["requests"] = [row for row in proof["requests"] if "/?" not in row["url"]]
    else:
        proof["requests"] = [row for row in proof["requests"] if not row["url"].endswith(".js")]
    write(proof_path, proof)
    with pytest.raises(ValueError):
        browser.verify_saved(output, path)


@pytest.mark.parametrize(
    "checked,allowed",
    [
        ("2026-10-24T01:00:10.0312500+00:00", True),
        ("2026-10-24T01:00:10.0312501+00:00", False),
        ("2026-10-24T01:00:06.9687500+00:00", True),
        ("2026-10-24T01:00:06.9687499+00:00", False),
    ],
)
def test_only_fixed_python_node_quantization_applies_to_actual_checked_clock(
    evidence, checked, allowed
):
    output, path = evidence
    proof_path = output / "desktop/proof.json"
    proof = json.loads(proof_path.read_bytes())
    request = proof["requests"][0]
    value = json.loads((output / request["body_file"]).read_bytes())
    value["checked_at"] = checked
    body = json.dumps(value).encode()
    (output / request["body_file"]).write_bytes(body)
    request.update(body_bytes=len(body), body_sha256=hashlib.sha256(body).hexdigest())
    write(proof_path, proof)
    if allowed:
        assert browser.verify_saved(output, path)["runner_exit_code"] == 0
    else:
        with pytest.raises(ValueError):
            browser.verify_saved(output, path)


@pytest.mark.parametrize(
    "kind",
    [
        "skip",
        "retry",
        "duplicate-project",
        "runner-failed",
        "descendants-unknown",
        "wrong-witness",
        "proof-incomplete",
        "proof-error",
        "wrong-client",
        "overflow",
        "clipped-text",
        "small-control",
        "missing-body",
        "wrong-body-hash",
        "planned-only",
        "duplicate-dto-key",
        "false-coverage",
        "wrong-time",
        "missing-second-read",
        "wrong-asset",
        "wrong-png-size",
        "wrong-png-hash",
        "body-outside-root",
        "fake-clock",
    ],
)
def test_saved_browser_proof_failures_cannot_be_relabelled_pass(evidence, kind):
    output, path = evidence
    if kind in {"skip", "retry", "duplicate-project"}:
        result = json.loads((output / "results.json").read_bytes())
        test = result["suites"][0]["specs"][0]["tests"][0]
        if kind == "skip":
            result["stats"].update(skipped=1, expected=3)
        elif kind == "retry":
            test["results"][0]["retry"] = 1
        else:
            result["suites"][0]["specs"][0]["tests"][1] = deepcopy(test)
        write(output / "results.json", result)
    elif kind in {"runner-failed", "descendants-unknown", "wrong-witness"}:
        execution = json.loads((output / "execution.json").read_bytes())
        execution.update(
            {"runner_exit_code": 1}
            if kind == "runner-failed"
            else {"descendants_confirmed": False}
            if kind == "descendants-unknown"
            else {"witness": "receipt_self_report"}
        )
        write(output / "execution.json", execution)
    else:
        proof_path = output / "desktop/proof.json"
        proof = json.loads(proof_path.read_bytes())
        request = proof["requests"][0]
        if kind == "proof-incomplete":
            proof["completed"] = False
        elif kind == "proof-error":
            proof["errors"].append("PRIVATE")
        elif kind == "wrong-client":
            proof["client_width"] = 305
        elif kind == "overflow":
            proof["geometry"]["scroll_width"] = 1441
        elif kind == "clipped-text":
            proof["geometry"]["text_inside"] = False
        elif kind == "small-control":
            proof["geometry"]["min_control_height"] = 43
        elif kind == "missing-body":
            (output / request["body_file"]).unlink()
        elif kind == "wrong-body-hash":
            request["body_sha256"] = "0" * 64
        elif kind == "planned-only":
            request["capture"] = "planned_body"
        elif kind in {"duplicate-dto-key", "false-coverage"}:
            body = (output / request["body_file"]).read_bytes()
            if kind == "duplicate-dto-key":
                body = body.replace(b'"state": "stored"', b'"state":"stored","state":"stored"')
            else:
                body = body.replace(
                    b'"economic_coverage": "unverified"', b'"economic_coverage":"complete"'
                )
            (output / request["body_file"]).write_bytes(body)
            request.update(body_bytes=len(body), body_sha256=hashlib.sha256(body).hexdigest())
        elif kind == "wrong-time":
            request["started_at"] = stamp(9)
        elif kind == "missing-second-read":
            proof["requests"].pop(1)
            proof["evidence_reads"] = 1
        elif kind == "wrong-asset":
            proof["requests"][-1]["body_sha256"] = "0" * 64
        elif kind == "wrong-png-size":
            proof["screenshots"][0]["width"] = 320
        elif kind == "wrong-png-hash":
            proof["screenshots"][0]["sha256"] = "0" * 64
        elif kind == "body-outside-root":
            request["body_file"] = "../private.txt"
        elif kind == "fake-clock":
            proof["finished_at"] = stamp(31)
        write(proof_path, proof)
    with pytest.raises((ValueError, OSError)):
        browser.verify_saved(output, path)


@pytest.mark.parametrize(
    "kind", ["unknown-field", "wrong-origin", "not-stored", "unsafe-id", "wrong-page"]
)
def test_browser_manifest_is_closed_and_binds_real_instrument(evidence, kind):
    _, path = evidence
    value = json.loads(path.read_bytes())
    if kind == "unknown-field":
        value["permission"] = True
    elif kind == "wrong-origin":
        value["origin"] = "http://127.0.0.1:8000"
    elif kind == "not-stored":
        value["expected"]["state"] = "not_collected"
    elif kind == "unsafe-id":
        value["source_identity"]["oid"] = True
    else:
        value["page_url"] = value["page_url"].replace("real", "fixture")
    with pytest.raises(ValueError):
        browser.validate_manifest(value)


@pytest.mark.parametrize("timeout", [0, 101, float("nan"), True])
def test_browser_does_not_launch_without_bounded_explicit_admission(monkeypatch, timeout):
    monkeypatch.setattr(browser.generic, "_execute", lambda *args: pytest.fail("launch"))
    for flag in browser.FLAGS:
        monkeypatch.setenv(flag, "1")
    with pytest.raises(ValueError):
        browser.run_browser("unused", "unused", timeout=timeout)
