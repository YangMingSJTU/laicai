"""Owned Node/Chromium runner and stopped-original browser evidence oracle.

Import does no IO. This owns only its fresh output and fixed browser job, never
the API, database, credentials or a daily browser. Actual API ownership belongs
to the parent integration case.
"""

import hashlib
import json
import math
import os
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from xml.etree import ElementTree

import current_api_monitor_browser as native
import local_api_control_live_pg as base

ROOT = base.ROOT
ORIGIN = "http://127.0.0.1:8056"
PROJECTS = {"desktop": 1440, "tablet": 1024, "mobile": 390, "narrow320": 320}
SPEC = "account-read-performance-live.spec.ts"
CASE = "one owned benchmark read per current admission and explicit refresh at each width"


def load(path):
    path = Path(path)
    assert path.is_file() and not path.is_symlink() and not path.is_junction()
    assert path.stat().st_nlink == 1 and path.stat().st_size <= 8 * 1024 * 1024
    body = path.read_bytes()
    assert len(body) <= 8 * 1024 * 1024

    def pairs(items):
        result = {}
        for key, value in items:
            assert key not in result
            result[key] = value
        return result

    def invalid(_value):
        raise AssertionError("NONFINITE_BROWSER_EVIDENCE")

    return json.loads(body, object_pairs_hook=pairs, parse_constant=invalid)


def file_record(path):
    body = Path(path).read_bytes()
    assert len(body) <= 8 * 1024 * 1024
    return {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}


def run(output, manifest_path, deadline):
    assert deadline - time.monotonic() >= 105
    output, manifest_path = Path(output), Path(manifest_path)
    directory = output / "ui"
    assert not directory.exists()
    directory.mkdir()
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL", "TZ"}
    }
    environment.update(
        LAICAI_ACCOUNT_READ_PERFORMANCE_LIVE_E2E="1",
        LAICAI_E2E_DATABASE_ISOLATED="1",
        LAICAI_ACCOUNT_READ_PERFORMANCE_BROWSER_MANIFEST=str(manifest_path.resolve()),
        LAICAI_ACCOUNT_READ_PERFORMANCE_BROWSER_OUTPUT=str(directory.resolve()),
    )
    execution = {"started_at": base.now(), "exit_code": None, "descendants_confirmed": False}
    try:
        execution["exit_code"] = native._execute(
            [
                str(native.NODE),
                str(ROOT / "frontend/node_modules/@playwright/test/cli.js"),
                "test",
                "--config",
                str(ROOT / "frontend/playwright.account-read-performance-live.config.ts"),
                "--workers=1",
                "--retries=0",
                "--global-timeout=90000",
            ],
            environment,
            output / "browser.log",
            100,
        )
        execution["descendants_confirmed"] = True
    finally:
        execution["finished_at"] = base.now()
        if (output / "browser.log").is_file():
            execution["log"] = {"file": "browser.log", **file_record(output / "browser.log")}
        base.save(output, "browser-execution.json", execution)
    assert type(execution["exit_code"]) is int and execution["exit_code"] == 0
    return verify(output, manifest_path)


def verify(output, manifest_path):
    output, manifest_path = Path(output), Path(manifest_path)
    directory = output / "ui"
    manifest, execution = load(manifest_path), load(output / "browser-execution.json")
    digest = file_record(manifest_path)["sha256"]
    assert set(manifest) == {
        "contract",
        "schema_revision",
        "origin",
        "created_at",
        "identity",
        "account",
        "benchmark",
        "assets",
    }
    assert manifest["contract"] == "account-read-performance-browser/v1"
    assert manifest["schema_revision"] == "0046_forward_simulation" and manifest["origin"] == ORIGIN
    assert type(execution["exit_code"]) is int and execution["exit_code"] == 0
    assert execution["descendants_confirmed"] is True
    assert base.reopen(output, execution["log"])
    start, end = (
        base.control.clock(execution["started_at"]),
        base.control.clock(execution["finished_at"]),
    )
    assert base.control.clock(manifest["created_at"]) <= start <= end
    results = load(directory / "results.json")
    assert results["errors"] == [] and results["stats"]["expected"] == 4
    assert all(results["stats"][name] == 0 for name in ("unexpected", "flaky", "skipped"))
    terminals = []

    def walk(suites):
        for suite in suites:
            for spec in suite.get("specs", []):
                assert spec["ok"] is True
                for case in spec["tests"]:
                    assert case["status"] == "expected" and len(case["results"]) == 1
                    result = case["results"][0]
                    assert (
                        result["status"] == "passed"
                        and result["errors"] == []
                        and result.get("error") is None
                    )
                    terminals.append(case["projectName"])
            walk(suite.get("suites", []))

    walk(results["suites"])
    assert sorted(terminals) == sorted(PROJECTS)
    xml = ElementTree.fromstring((directory / "junit.xml").read_bytes())
    assert xml.tag == "testsuites" and all(
        xml.get(key) == value
        for key, value in {"tests": "4", "failures": "0", "errors": "0", "skipped": "0"}.items()
    )
    suites = list(xml.findall("testsuite"))
    assert len(suites) == 4 and sorted(suite.get("hostname") for suite in suites) == sorted(
        PROJECTS
    )
    for suite in suites:
        assert suite.get("name") == SPEC and all(
            suite.get(key) == value
            for key, value in {"tests": "1", "failures": "0", "errors": "0", "skipped": "0"}.items()
        )
        cases = suite.findall("testcase")
        assert (
            len(cases) == 1 and cases[0].get("classname") == SPEC and cases[0].get("name") == CASE
        )
    assert len(list(xml.iter("testcase"))) == 4
    assert not any(list(xml.iter(name)) for name in ("failure", "error", "skipped"))
    references, body_count, body_bytes = [], 0, 0
    benchmark_path = f"/api/v1/simulations/accounts/{manifest['account']['id']}/benchmark"
    account_path = f"/api/v1/simulations/accounts/{manifest['account']['id']}"
    allowed_api = {
        ("/api/v1/system/alerts", (("limit", "20"), ("scope", "fixture"), ("status", "active"))),
        ("/api/v1/system/scans", (("scope", "fixture"),)),
        ("/api/v1/system/incident-monitor", (("scope", "fixture"),)),
        (
            "/api/v1/simulations/accounts",
            (("include_archived", "false"), ("limit", "50"), ("scope", "fixture")),
        ),
        (account_path, (("scope", "fixture"),)),
        (benchmark_path, (("scope", "fixture"),)),
        (account_path + "/valuation-reports", (("limit", "20"), ("scope", "fixture"))),
        (account_path + "/comparison-reports", (("limit", "20"), ("scope", "fixture"))),
        (account_path + "/corporate-actions", (("scope", "fixture"),)),
        (account_path + "/decisions", (("limit", "10"), ("scope", "fixture"))),
    }
    document_query = tuple(
        sorted(
            {
                "page": "simulation",
                "account": manifest["account"]["id"],
                "simulation_scope": "fixture",
                "account_release": manifest["account"]["strategy_release"]["id"],
                "account_instrument": manifest["account"]["instrument_id"],
                "account_from": "market",
            }.items()
        )
    )

    def reopen(relative, expected):
        assert type(relative) is str and not Path(relative).is_absolute()
        path = (directory / relative).resolve(strict=True)
        assert path.is_relative_to(directory.resolve())
        assert file_record(path) == expected
        return path.read_bytes()

    for project, width in PROJECTS.items():
        proof_path = directory / project / "proof.json"
        proof = load(proof_path)
        assert set(proof) == {
            "contract",
            "project",
            "manifest_sha256",
            "started_at",
            "finished_at",
            "viewport",
            "completed",
            "context_closed",
            "request_guard",
            "guard_rejections",
            "requests",
            "checkpoints",
            "measurements",
            "screenshots",
            "errors",
            "rejected",
        }
        assert (
            proof["contract"] == "account-read-performance-browser-proof/v1"
            and proof["project"] == project
        )
        assert proof["manifest_sha256"] == digest and proof["viewport"]["width"] == width
        assert proof["completed"] is proof["context_closed"] is True
        assert proof["errors"] == proof["rejected"] == []
        assert proof["guard_rejections"] == []
        assert proof["request_guard"] == "original-fetch-parameter-guard/v1"
        assert (
            start
            <= base.control.clock(proof["started_at"])
            <= base.control.clock(proof["finished_at"])
            <= end
        )
        assert proof["checkpoints"] == [
            {"phase": name, "benchmark_reads": count, "account_reads": 1 if count < 4 else 2}
            for count, name in enumerate(
                ("initial", "performance-refresh", "benchmark-refresh", "account-refresh"), 1
            )
        ]
        benchmark_rows, document_rows, account_rows = [], [], []
        for expected_id, row in enumerate(proof["requests"], 1):
            assert (
                type(row["id"]) is int
                and type(row["status"]) is int
                and type(row["body_bytes"]) is int
                and row["body_bytes"] > 0
                and row["id"] == expected_id
                and row["method"] == "GET"
                and row["status"] == 200
                and row["capture"] == "actual_bytes"
            )
            assert row["url"].startswith(ORIGIN + "/")
            body = reopen(
                row["body_file"], {"bytes": row["body_bytes"], "sha256": row["body_sha256"]}
            )
            body_count += 1
            body_bytes += len(body)
            assert (
                start
                <= base.control.clock(row["started_at"])
                <= base.control.clock(row["finished_at"])
                <= end
            )
            url = urlsplit(row["url"])
            assert (url.scheme, url.netloc, url.fragment) == ("http", "127.0.0.1:8056", "")
            query = tuple(sorted(parse_qsl(url.query, keep_blank_values=True)))
            if url.path.startswith("/api/"):
                assert (url.path, query) in allowed_api
            elif url.path == "/":
                assert query == document_query
            else:
                assert (
                    not query and url.path[1:] in manifest["assets"] and url.path != "/index.html"
                )
            if row["resource_type"] == "document":
                document_rows.append(row)
            if url.path in {benchmark_path, account_path}:
                (benchmark_rows if url.path == benchmark_path else account_rows).append(row)
                assert row["headers"]["cache-control"] == "no-store"
                payload = json.loads(body)
                expected = manifest["benchmark" if url.path == benchmark_path else "account"]
                checked = base.control.clock(payload["checked_at"])
                assert (
                    base.control.clock(row["started_at"]) - timedelta(microseconds=31250)
                    <= checked
                    <= base.control.clock(row["finished_at"]) + timedelta(microseconds=31250)
                )
                assert {key: value for key, value in payload.items() if key != "checked_at"} == {
                    key: value for key, value in expected.items() if key != "checked_at"
                }
            elif not url.path.startswith("/api/"):
                assert (
                    hashlib.sha256(body).hexdigest()
                    == manifest["assets"]["index.html" if url.path == "/" else url.path[1:]]
                )
        assert len(document_rows) == 1
        assert len(account_rows) == 2 and [row["phase"] for row in account_rows] == [
            "initial",
            "account-refresh",
        ]
        assert len(benchmark_rows) == 4
        assert [row["phase"] for row in benchmark_rows] == [
            "initial",
            "performance-refresh",
            "benchmark-refresh",
            "account-refresh",
        ]
        assert len(proof["measurements"]) == 2
        for measure in proof["measurements"]:
            assert measure["overflow"] is False and 0 < measure["width"] <= width
            assert measure["controls"] and measure["text"]
            for item in measure["controls"]:
                assert all(
                    type(item[key]) in (int, float) and math.isfinite(item[key])
                    for key in ("height", "left", "right")
                )
                assert (
                    item["height"] >= 44
                    and item["left"] >= -0.5
                    and item["right"] <= measure["width"] + 0.5
                )
            for item in measure["text"]:
                assert all(
                    type(item[key]) in (int, float) and math.isfinite(item[key])
                    for key in ("left", "right")
                )
                assert item["left"] >= -0.5 and item["right"] <= measure["width"] + 0.5
        assert len(proof["screenshots"]) == 1
        shot = proof["screenshots"][0]
        png = reopen(shot["file"], {"bytes": shot["bytes"], "sha256": shot["sha256"]})
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and int.from_bytes(png[16:20], "big") == width
        references.append({"project": project, **file_record(proof_path)})
    return {
        "contract": "account-read-performance-browser-verified/v1",
        "cases": 4,
        "captured_bodies": body_count,
        "captured_bytes": body_bytes,
        "screenshots": 4,
        "manifest_sha256": digest,
        "proofs": references,
    }
