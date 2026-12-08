"""Read original browser receipts and bodies; importing starts no services."""

import hashlib
import json
import math
import re
import struct
from datetime import timedelta
from decimal import Decimal
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qsl, urlsplit
from xml.etree import ElementTree

from laicai.research.backtests.dataset_preparation_schemas import (
    Preparation,
    Registration,
    utc_clock,
    uuid_string,
)

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ROOT / "artifacts"
ORIGIN = "http://127.0.0.1:8053"
PROJECTS = {
    "desktop": (1440, 900),
    "tablet": (1024, 768),
    "mobile": (390, 844),
    "narrow-320": (320, 844),
}
LIMIT = 8 * 1024 * 1024


def sha(value):
    return hashlib.sha256(value).hexdigest()


def read_bytes(path, limit=LIMIT):
    path = Path(path)
    assert path.is_file() and not path.is_symlink() and not path.is_junction()
    value = path.read_bytes()
    assert 0 < len(value) <= limit
    return value


def decode(value):
    def pairs(items):
        result = {}
        for key, item in items:
            assert key not in result
            result[key] = item
        return result

    def invalid(_value):
        raise AssertionError("Nonfinite browser evidence")

    return json.loads(value, object_pairs_hook=pairs, parse_constant=invalid)


def read(path):
    return decode(read_bytes(path))


def guarded(path):
    path = Path(path)
    assert path.is_absolute() and path.resolve() == path
    assert path.is_relative_to(ARTIFACTS) and path != ARTIFACTS
    for candidate in (path, *path.parents):
        assert not candidate.is_symlink() and not candidate.is_junction()
        if candidate == ARTIFACTS:
            break
    return path


def body(output, item):
    assert item["capture"] == "actual_bytes" and item["failure"] is None
    relative = PurePosixPath(item["body_file"])
    assert (
        not relative.is_absolute()
        and relative.as_posix() == item["body_file"]
        and all(p not in {"", ".", ".."} and ":" not in p and "\\" not in p for p in relative.parts)
    )
    value = read_bytes(guarded(output / relative))
    assert type(item["body_bytes"]) is int and len(value) == item["body_bytes"]
    assert sha(value) == item["body_sha256"]
    assert item["body_representation"] == "protocol_body"
    return value


def geometry(item, viewport):
    scalar = {k: v for k, v in item.items() if k not in {"text_rects", "hit"}}
    assert all(type(v) in {int, float} and math.isfinite(v) for v in scalar.values())
    width, height = viewport
    client = item["client_width"]
    assert type(client) is int and 0 <= width - client <= 17
    assert item["viewport_height"] == height
    assert item["hit"] is True
    assert 0 <= item["header_bottom"] <= item["y"] < item["bottom"] <= height
    assert 0 <= item["x"] < item["right"] <= client
    assert item["height"] >= 44 and item["width"] > 0
    assert abs(item["right"] - item["x"] - item["width"]) <= 0.01
    assert abs(item["bottom"] - item["y"] - item["height"]) <= 0.01
    assert item["text_rects"] and all(
        all(type(v) in {int, float} and math.isfinite(v) for v in text.values())
        and 0 <= text["x"] <= text["right"] <= client
        for text in item["text_rects"]
    )


def admitted_read(url, release, report_id, phase, assets, *, run_id=None):
    plain = {
        "/api/v1/auth/session",
        "/api/v1/runtime",
        "/api/v1/market-categories",
        "/api/v1/instruments",
        "/api/v1/watchlist",
        "/api/v1/strategies/templates",
        "/api/v1/strategies/drafts",
        f"/api/v1/strategies/drafts/{release['draft_id']}",
        f"/api/v1/strategies/releases/{release['id']}/runtime",
        f"/api/v1/backtests/reports/{report_id}",
    }
    queries = {
        "/api/v1/strategies/releases": {
            "draft_id": release["draft_id"],
            "include_archived": "true",
        },
        "/api/v1/strategies/overview": {
            "scope": "real",
            "include_archived": "false",
            "sort": "published",
        },
        f"/api/v1/strategies/releases/{release['id']}/observations": {"limit": "20"},
        f"/api/v1/predictions/releases/{release['id']}": {"scope": "formal", "limit": "20"},
        "/api/v1/backtests/datasets": {"instrument_id": "XSHG:510300"},
        "/api/v1/backtests/dataset-preparation": {"release_id": release["id"]},
        "/api/v1/backtests/runs": {"release_id": release["id"], "limit": "20"},
        "/api/v1/system/scans": {"scope": "real"},
        "/api/v1/system/incident-monitor": {"scope": "real"},
        "/api/v1/system/alerts": {"scope": "real", "status": "active", "limit": "20"},
    }
    thin_path = f"/api/v1/strategies/releases/{release['id']}/backtests/{run_id}"
    if run_id is not None:
        uuid_string(run_id)
        queries[thin_path] = {
            "scope": "real",
            "instrument_id": "XSHG:510300",
            "report_id": report_id,
        }
    if url.path in {thin_path, f"/api/v1/backtests/reports/{report_id}"}:
        assert phase == "report"
    if url.path.endswith("/dataset-preparation"):
        assert phase == "preview"
    expected = {} if url.path in plain else queries.get(url.path)
    if expected is None and url.path in assets:
        expected = {"page": "strategies"} if url.path == "/" else {}
    assert expected is not None
    pairs = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True)
    assert len(pairs) == len(expected) and dict(pairs) == expected


def bound_reference(value, release, completed):
    """Bind the actual thin response to the same complete, immutable completed run."""
    assert type(value) is dict and set(value) == {
        "contract",
        "release_id",
        "instrument_id",
        "scope",
        "config_hash",
        "code_hash",
        "checked_at",
        "item",
    }
    assert value["contract"] == "strategy-release-backtest/v1"
    assert value["release_id"] == release["id"] == completed["release_id"]
    assert release["config"]["instrument_ids"] == ["XSHG:510300"]
    assert value["instrument_id"] == completed["instrument_id"] == "XSHG:510300"
    assert value["scope"] == completed["data_mode"] == "real"
    assert value["config_hash"] == release["config_hash"]
    assert value["code_hash"] == release["code_hash"]
    uuid_string(completed["id"])
    assert type(completed["report_id"]) is str
    assert re.fullmatch(r"[0-9a-f]{64}", completed["report_id"])
    assert completed["status"] == "succeeded"
    assert type(value["item"]) is dict
    # JSON comparison retains number/boolean distinctions that Python equality loses.
    assert json.dumps(value["item"], sort_keys=True, allow_nan=False) == json.dumps(
        completed, sort_keys=True, allow_nan=False
    )
    checked = utc_clock(value["checked_at"])
    assert (
        max(
            utc_clock(release["published_at"]),
            utc_clock(completed["created_at"]),
            utc_clock(completed["updated_at"]),
        )
        <= checked
    )
    return checked


def reference_headers(headers):
    """Existing shared target GET promises JSON/no-store, not source-family headers."""
    assert headers["cache-control"] == "no-store"
    assert headers["content-type"].split(";", 1)[0].strip().lower() == "application/json"


def bound_report_reads(http, release, completed, reference):
    """Check original request/header order, not the observer's later file-save order."""
    thin_path = f"/api/v1/strategies/releases/{release['id']}/backtests/{completed['id']}"
    report_path = f"/api/v1/backtests/reports/{completed['report_id']}"
    thin = [item for item in http if urlsplit(item["url"]).path == thin_path]
    reports = [item for item in http if urlsplit(item["url"]).path == report_path]
    assert len(thin) == len(reports) == 1
    before, after = thin[0], reports[0]
    assert before["method"] == after["method"] == "GET"
    assert before["phase"] == after["phase"] == "report"
    assert type(before["id"]) is type(after["id"]) is int
    assert before["id"] < after["id"]
    assert utc_clock(before["received_at"]) <= utc_clock(after["requested_at"])
    checked = bound_reference(reference, release, completed)
    # Fixed Windows Node/Python clock quantization only; not a production interval/SLA.
    quantum = timedelta(microseconds=31250)
    assert utc_clock(before["requested_at"]) - quantum <= checked
    assert checked <= utc_clock(before["received_at"]) + quantum


def bound_report(run, completed, report, release, dataset):
    for value in (run, completed):
        assert value["instrument_id"] == "XSHG:510300" and value["currency"] == "CNY"
        assert value["start_at"] == dataset["start_at"] and value["end_at"] == dataset["end_at"]
        assert type(value["initial_cash"]) is str and Decimal(value["initial_cash"]) == 100000
    assert report["strategy_config"] == release["config"]
    frozen = report["result"]["manifest"]["input"]
    assert frozen["instrument_id"] == run["instrument_id"] and frozen["currency"] == run["currency"]
    assert frozen["start_at"] == run["start_at"] and frozen["end_at"] == run["end_at"]
    assert Decimal(frozen["initial_cash"]) == 100000
    assert frozen["decision_delay_minutes"] == release["config"]["timing"]["delay_minutes"]
    strategy, config = frozen["strategy"], release["config"]
    assert strategy["release_id"] == release["id"] and strategy["code_hash"] == release["code_hash"]
    assert strategy["algorithm_id"] == config["algorithm_id"]
    assert strategy["minimum_history"] == config["minimum_history"]
    for key in ("max_position_weight", "min_cash_weight"):
        assert Decimal(strategy[key]) == Decimal(config["risk"][key])
    parameters = strategy["parameters"]
    assert len(parameters) == len(config["parameters"]) and dict(parameters) == config["parameters"]


def runner(output):
    execution = read(output.parent / "browser-execution.json")
    assert type(execution["exit_code"]) is int and execution["exit_code"] == 0
    assert execution["descendants_confirmed"] is True
    begin, end = utc_clock(execution["started_at"]), utc_clock(execution["finished_at"])
    assert begin <= end
    result = read(output / "results.json")
    assert result["errors"] == []
    assert result["stats"]["expected"] == 4
    assert all(result["stats"][k] == 0 for k in ("unexpected", "flaky", "skipped"))
    projects = []

    def walk(suites):
        for suite in suites:
            for spec in suite.get("specs", []):
                assert spec["ok"] is True
                for test in spec["tests"]:
                    assert test["status"] == "expected" and test["expectedStatus"] == "passed"
                    assert len(test["results"]) == 1
                    terminal = test["results"][0]
                    assert terminal["status"] == "passed" and terminal["errors"] == []
                    assert terminal.get("error") is None and terminal["retry"] == 0
                    projects.append(test["projectName"])
            walk(suite.get("suites", []))

    walk(result["suites"])
    assert sorted(projects) == sorted(PROJECTS)
    xml_bytes = read_bytes(output / "junit.xml", 1024 * 1024)
    assert b"<!DOCTYPE" not in xml_bytes and b"<!ENTITY" not in xml_bytes
    xml = ElementTree.fromstring(xml_bytes)
    assert xml.tag == "testsuites" and xml.get("tests") == "4"
    assert all(xml.get(k) == "0" for k in ("failures", "errors", "skipped"))
    assert not any(list(xml.iter(tag)) for tag in ("failure", "error", "skipped"))
    assert len(list(xml.iter("testcase"))) == 4
    return begin, end


def verify_browser(output, manifest_path):
    """Validate original runner terminals, four projects, exact writes and actual bodies."""
    output, manifest_path = guarded(output), guarded(manifest_path)
    assert output.is_dir() and output.parent == manifest_path.parent
    manifest_bytes = read_bytes(manifest_path, 256 * 1024)
    manifest = decode(manifest_bytes)
    assert manifest["contract"] == "reviewed-dataset-preparation-live-browser/v1"
    assert manifest["schema_revision"] == "0046_forward_simulation"
    assert manifest["origin"] == ORIGIN
    initial = Preparation.model_validate(manifest["preview"]).model_dump()
    assert initial["state"] == "ready" and initial["candidate"]["basis"]["bar_count"] == 116
    release = manifest["release"]
    assert release["id"] == initial["release_id"]
    assert release["config"]["instrument_ids"] == ["XSHG:510300"]
    assert release["config"]["timing"]["delay_minutes"] == 180
    assert release["instance"]["desired_state"] == "disabled"
    begin, end = runner(output)
    proofs = list(output.rglob("proof.json"))
    assert len(proofs) == 4
    project_names, run_ids, report_ids, summaries = set(), set(), set(), []
    first_created_at = None
    for path in sorted(proofs):
        proof_bytes = read_bytes(guarded(path))
        proof = decode(proof_bytes)
        assert proof["contract"] == "reviewed-dataset-preparation-browser-proof/v1"
        assert proof["request_guard"] == "native-fetch-parameter-guard/v1"
        assert proof["guard_rejections"] == []
        assert proof["response_copy_observer"] == "two-native-summary-copies/v1"
        assert proof["status"] == "passed" and proof["context_closed"] is True
        project = proof["project"]
        assert project in PROJECTS and project not in project_names
        project_names.add(project)
        assert proof["manifest_sha256"] == sha(manifest_bytes)
        assert proof["viewport"] == dict(zip(("width", "height"), PROJECTS[project], strict=True))
        assert 0 <= PROJECTS[project][0] - proof["actual_client_width"] <= 17
        assert begin <= utc_clock(proof["started_at"]) <= utc_clock(proof["finished_at"]) <= end
        assert proof["rejected"] == proof["errors"] == proof["runner_errors_at_seal"] == []
        assert proof["runner_status_at_seal"] == "passed"
        preview = Preparation.model_validate(proof["preview"]).model_dump()
        assert preview["state"] in {"ready", "registered"}
        assert utc_clock(initial["checked_at"]) <= utc_clock(preview["checked_at"])
        assert {k: v for k, v in preview.items() if k not in {"state", "checked_at"}} == {
            k: v for k, v in initial.items() if k not in {"state", "checked_at"}
        }
        registration = Registration.model_validate(proof["registration"]).model_dump()
        dataset = registration["dataset"]
        assert registration["release_id"] == release["id"]
        assert registration["view_context_id"] == initial["view_context_id"]
        assert dataset["id"] == proof["dataset_id"] == initial["dataset_id"]
        if first_created_at is None:
            first_created_at = dataset["created_at"]
        assert dataset["created_at"] == first_created_at
        run, completed, report = proof["run"], proof["completed_run"], proof["report"]
        assert run["id"] == completed["id"] == report["run_id"] == proof["run_id"]
        assert report["id"] == completed["report_id"] == proof["report_id"]
        assert run["id"] not in run_ids and report["id"] not in report_ids
        run_ids.add(run["id"])
        report_ids.add(report["id"])
        assert completed["status"] == "succeeded" and completed["attempt"] == 1
        for value in (run, completed, report):
            assert value["release_id"] == release["id"] and value["dataset_id"] == dataset["id"]
            assert value["data_mode"] == "real"
        assert report["result"]["status"] == "completed"
        assert report["result"]["research_quality"] == "limited"
        assert report["result"]["series"]
        reference = proof["reference"]
        bound_reference(reference, release, completed)
        bound_report(run, completed, report, release, dataset)
        assert len(proof["geometry"]) == 3
        for item in proof["geometry"]:
            geometry(item, PROJECTS[project])
        pixels = proof["chart_pixels"]
        assert all(type(v) is int and v > 0 for v in pixels.values())
        assert pixels["blue"] > 50 and pixels["painted"] >= pixels["blue"]
        assert len(proof["screenshots"]) == 5
        for screenshot in proof["screenshots"]:
            value = read_bytes(guarded(output / screenshot["file"]))
            assert sha(value) == screenshot["sha256"]
            assert value[:8] == b"\x89PNG\r\n\x1a\n"
            assert struct.unpack(">II", value[16:24]) == PROJECTS[project]
        writes, previews, references, reports, completed_seen = [], [], [], [], False
        assert 10 <= len(proof["http"]) <= 300
        seen_bodies = set()
        for ordinal, item in enumerate(proof["http"], 1):
            assert item["id"] == ordinal and item["status"] == 200
            assert utc_clock(proof["started_at"]) <= utc_clock(item["requested_at"])
            assert (
                utc_clock(item["requested_at"])
                <= utc_clock(item["received_at"])
                <= utc_clock(item["finished_at"])
            )
            assert utc_clock(item["finished_at"]) <= utc_clock(proof["finished_at"])
            url = urlsplit(item["url"])
            assert f"{url.scheme}://{url.netloc}" == ORIGIN and not url.fragment
            value = body(output, item)
            assert item["body_representation"] == "protocol_body"
            assert item["body_file"] not in seen_bodies
            seen_bodies.add(item["body_file"])
            if item["method"] == "GET":
                admitted_read(
                    url, release, report["id"], item["phase"], proof["assets"], run_id=run["id"]
                )
            else:
                assert item["method"] == "POST" and not url.query
            if url.path.startswith("/api/"):
                headers = {h["name"].lower(): h["value"] for h in item["headers"]}
                assert headers["cache-control"] == "no-store"
                payload = decode(value)
                if item["method"] == "POST":
                    writes.append((url.path, item["request_body"], payload))
                if url.path.endswith("/dataset-preparation"):
                    assert item["method"] == "GET" and item["phase"] == "preview"
                    assert headers["x-content-type-options"] == "nosniff"
                    previews.append(payload)
                if url.path == "/api/v1/backtests/runs" and item["method"] == "GET":
                    completed_seen |= completed in payload["items"]
                if url.path == f"/api/v1/backtests/reports/{report['id']}":
                    reports.append(payload)
                if url.path == f"/api/v1/strategies/releases/{release['id']}/backtests/{run['id']}":
                    reference_headers(headers)
                    references.append(payload)
            else:
                assert item["method"] == "GET" and sha(value) == proof["assets"][url.path]
                asset = (
                    ROOT / "frontend" / "dist" / ("index.html" if url.path == "/" else url.path[1:])
                )
                assert value == read_bytes(asset)
        assert previews == [preview] and references == [reference] and reports == [report]
        assert completed_seen
        bound_report_reads(proof["http"], release, completed, reference)
        assert len(proof["response_copies"]) == 2
        for copy in proof["response_copies"]:
            matching = [item for item in proof["http"] if item["url"] == copy["url"]]
            assert len(matching) == 1 and copy["error"] is None
            assert type(copy["bytes"]) is int and 0 < copy["bytes"] <= 65536
            assert copy["bytes"] == matching[0]["body_bytes"]
            assert copy["sha256"] == matching[0]["body_sha256"]
        assert len(writes) == 2
        assert writes == [
            (
                "/api/v1/backtests/datasets/reviewed-registration",
                {
                    "release_id": release["id"],
                    "view_context_id": preview["view_context_id"],
                    "review_hash": preview["review_hash"],
                    "expected_dataset_id": preview["dataset_id"],
                },
                registration,
            ),
            (
                "/api/v1/backtests/runs",
                {
                    "release_id": release["id"],
                    "dataset_id": dataset["id"],
                    "initial_cash": "100000",
                    "idempotency_key": writes[1][1]["idempotency_key"],
                },
                run,
            ),
        ]
        summaries.append(
            {
                "project": project,
                "proof_sha256": sha(proof_bytes),
                "run_id": run["id"],
                "report_id": report["id"],
            }
        )
    assert project_names == set(PROJECTS)
    return {
        "projects": sorted(summaries, key=lambda p: p["project"]),
        "dataset_id": initial["dataset_id"],
        "run_ids": sorted(run_ids),
        "report_ids": sorted(report_ids),
    }
