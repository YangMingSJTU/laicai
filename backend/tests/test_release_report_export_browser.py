"""Synthetic saved-file boundaries only; never starts PG, API, browser or a process."""

import copy
import csv
import hashlib
import io
import json
import struct
import zlib
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from xml.etree import ElementTree

import pytest
import release_report_export_browser as subject

from laicai.research.strategies import service

BASE = datetime(2026, 10, 24, 12, tzinfo=UTC)
RELEASE = "11111111-1111-4111-8111-111111111111"
INSTRUMENT = "TEST:EXPORT_BROWSER"


def time(seconds):
    return (BASE + timedelta(seconds=seconds)).isoformat()


def raw(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw(value))


def sha(value):
    return hashlib.sha256(value).hexdigest()


def target(release, index):
    config = release["config"]
    cash = "100000" if index == 1 else "999999999999.99"
    rid = str(index) * 64
    run_id = f"22222222-2222-4222-8222-{index:012d}"
    run = {
        "id": run_id,
        "release_id": RELEASE,
        "dataset_id": "d" * 64,
        "kind": "historical_backtest",
        "data_mode": "fixture",
        "status": "succeeded",
        "reason_code": None,
        "attempt": 1,
        "created_at": time(-10),
        "updated_at": time(-5),
        "report_id": rid,
        "instrument_id": INSTRUMENT,
        "currency": "CNY",
        "start_at": time(-100),
        "end_at": time(-20),
        "initial_cash": cash,
    }
    reference = {
        "contract": "strategy-release-backtest/v1",
        "release_id": RELEASE,
        "instrument_id": INSTRUMENT,
        "scope": "fixture",
        "config_hash": release["config_hash"],
        "code_hash": release["code_hash"],
        "checked_at": time(-1),
        "item": run,
    }
    spec = {
        "dataset_id": "d" * 64,
        "data_mode": "fixture",
        "instrument_id": INSTRUMENT,
        "currency": "CNY",
        "start_at": run["start_at"],
        "end_at": run["end_at"],
        "initial_cash": cash,
        "calendar": {"seal": "synthetic-summary-only"},
        "strategy": {
            "release_id": RELEASE,
            "code_hash": release["code_hash"],
            "algorithm_id": config["algorithm_id"],
            "parameters": list(config["parameters"].items()),
            "minimum_history": config["minimum_history"],
            "max_position_weight": config["risk"]["max_position_weight"],
            "min_cash_weight": config["risk"]["min_cash_weight"],
        },
        "decision_delay_minutes": config["timing"]["delay_minutes"],
    }
    report = {
        "id": rid,
        "run_id": run_id,
        "release_id": RELEASE,
        "dataset_id": "d" * 64,
        "created_at": time(-5),
        "kind": "historical_backtest",
        "data_mode": "fixture",
        "strategy_config": copy.deepcopy(config),
        "result": {
            "report_type": "historical_backtest",
            "data_mode": "fixture",
            "research_quality": "historical",
            "manifest": {"input": spec},
            "series": [
                {
                    "as_of": time(-20),
                    "known_at": time(-19),
                    "strategy": {"nav": "1.0100", "equity": cash},
                    "benchmark": {"nav": "1.0000", "equity": cash},
                    "strategy_daily_return": None,
                    "benchmark_daily_return": "0.0000",
                }
            ],
        },
    }
    return {"target": {"runId": run_id, "reportId": rid}, "reference": reference, "report": report}


def csv_bytes(report):
    """Fixed16-column fixture wire; no calls to the verifier or production exporter."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "report_id",
            "kind",
            "data_mode",
            "quality",
            "release_id",
            "instrument_id",
            "currency",
            "unit",
            "as_of",
            "known_at",
            "strategy_nav",
            "benchmark_nav",
            "strategy_equity",
            "benchmark_equity",
            "strategy_return",
            "benchmark_return",
        ]
    )
    point = report["result"]["series"][0]
    cash = report["result"]["manifest"]["input"]["initial_cash"]
    writer.writerow(
        [
            report["id"],
            "historical_backtest",
            "fixture",
            "historical",
            RELEASE,
            INSTRUMENT,
            "CNY",
            "nav=ratio;equity=currency",
            point["as_of"],
            point["known_at"],
            "1.0100",
            "1.0000",
            cash,
            cash,
            "",
            "0.0000",
        ]
    )
    return ("\ufeff" + output.getvalue()).encode()


def png(width, height):
    def chunk(kind, body):
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    pixels = (b"\0" + b"\0\0\0" * width) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


def geometry(width, height, y=100, h=44):
    return {
        "x": 20,
        "y": y,
        "right": width - 20,
        "bottom": y + h,
        "width": width - 40,
        "height": h,
        "client_width": width,
        "viewport_height": height,
        "header_bottom": 72,
        "texts": [
            {
                "x": 24,
                "y": y + 2,
                "right": width - 24,
                "bottom": y + 20,
                "width": width - 48,
                "height": 18,
            }
        ],
    }


@pytest.fixture
def case(tmp_path, monkeypatch):
    artifacts = tmp_path / "artifacts"
    normal = artifacts / "normal"
    output = normal / "ui"
    output.mkdir(parents=True)
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    assets = {
        "index.html": b"<!doctype html><title>synthetic saved file boundary</title>",
        "assets/main.js": b"export {};",
        "assets/main.css": b"body{margin:0}",
    }
    for name, body in assets.items():
        (dist / name).write_bytes(body)
    monkeypatch.setattr(subject, "ARTIFACTS", artifacts)
    monkeypatch.setattr(subject, "DIST", dist)
    config = copy.deepcopy(service.templates()[0]["default_config"])
    config["instrument_ids"] = [INSTRUMENT]
    release = {
        "id": RELEASE,
        "config": config,
        "config_hash": service.digest(config),
        "code_hash": "b" * 64,
        "published_at": time(-200),
        "archived": True,
    }
    targets = [target(release, index) for index in (1, 2)]
    directories = {
        kind: {
            "contract": f"strategy-release-{kind}/v1",
            "checked_at": time(-1),
            "release_id": RELEASE,
            "items": [],
            "next_cursor": None,
        }
        for kind in ("accounts", "backtests")
    }
    manifest = {
        "contract": "release-report-export-live-browser/v1",
        "schema_revision": "0046_forward_simulation",
        "origin": subject.ORIGIN,
        "api_origin": subject.API,
        "created_at": time(-0.5),
        "release": release,
        **directories,
        "targets": targets,
    }
    manifest_path = normal / "browser-manifest.json"
    save(manifest_path, manifest)
    for index, selected in enumerate(targets):
        body = csv_bytes(selected["report"])
        name = f"http-{index:03d}.bin"
        (normal / name).write_bytes(body)
        save(
            normal / f"http-{index:03d}-receipt.json",
            {
                "url": subject.API
                + f"/api/v1/backtests/reports/{selected['report']['id']}/export?format=csv",
                "status": 200,
                "file": name,
                "bytes": len(body),
                "sha256": sha(body),
                "started_at": time(-2),
                "finished_at": time(-1.5),
                "headers": [
                    ["cache-control", "no-store"],
                    ["x-content-type-options", "nosniff"],
                    ["content-type", "text/csv; charset=utf-8"],
                    ["content-length", str(len(body))],
                    [
                        "content-disposition",
                        f'attachment; filename="backtest-{selected["report"]["id"]}.csv"',
                    ],
                ],
            },
        )
    save(normal / "asset-before.json", {name: sha(body) for name, body in assets.items()})
    save(
        normal / "browser-execution.json",
        {
            "started_at": time(0),
            "finished_at": time(6),
            "exit_code": 0,
            "descendants_confirmed": True,
        },
    )
    specs, proof_paths = [], {}
    xml = ElementTree.Element("testsuites", tests="8", failures="0", errors="0", skipped="0")
    for project, viewport in subject.PROJECTS.items():
        suite = ElementTree.SubElement(
            xml, "testsuite", hostname=project, tests="2", failures="0", errors="0", skipped="0"
        )
        for format in ("json", "csv"):
            selected = targets[0 if format == "json" else 1]
            report = selected["report"]
            directory = output / "browser" / f"{format}-{project}"
            directory.mkdir(parents=True)

            def relative(name, directory=directory):
                return (directory / name).relative_to(output).as_posix()

            title = (
                f"normal {format} export downloads exact admitted report "
                "and preserves source labels"
            )
            identifier = f"saved-proof-{format}-{project}"
            specs.append(
                {
                    "id": identifier,
                    "title": title,
                    "ok": True,
                    "tests": [
                        {
                            "projectName": project,
                            "status": "expected",
                            "expectedStatus": "passed",
                            "results": [{"status": "passed", "retry": 0, "errors": []}],
                        }
                    ],
                }
            )
            ElementTree.SubElement(
                suite, "testcase", classname="release-report-export-live.spec.ts", name=title
            )
            query = {
                "page": "strategies",
                "strategy_from": "strategies",
                "release": RELEASE,
                "release_scope": "fixture",
                "release_instrument": INSTRUMENT,
                "release_run": selected["target"]["runId"],
                "release_report": report["id"],
            }
            href = subject.ORIGIN + "/?" + urlencode(query)
            rows = []

            def capture(
                path,
                body,
                *,
                resource="fetch",
                query=None,
                start=None,
                phase="initial",
                headers=None,
                directory=directory,
                rows=rows,
                relative=relative,
            ):
                ordinal = len(rows) + 1
                seconds = start if start is not None else 2 + ordinal / 100
                name = f"http-{ordinal:04d}.bin"
                (directory / name).write_bytes(body)
                row = {
                    "id": ordinal,
                    "phase": phase,
                    "resource_type": resource,
                    "method": "GET",
                    "url": subject.ORIGIN + path + ("?" + urlencode(query) if query else ""),
                    "requested_at": time(seconds),
                    "received_at": time(seconds + 0.001),
                    "finished_at": time(seconds + 0.003),
                    "status": 200,
                    "headers": headers
                    if headers is not None
                    else [
                        {"name": "cache-control", "value": "no-store"},
                        {"name": "content-type", "value": "application/json"},
                    ],
                    "failure": None,
                    "capture": "actual_bytes",
                    "body_file": relative(name),
                    "body_sha256": sha(body),
                    "body_bytes": len(body),
                    "body_representation": "protocol_body",
                }
                rows.append(row)
                return row

            capture("/", assets["index.html"], resource="document", query=query)
            capture("/assets/main.js", assets["assets/main.js"], resource="script")
            capture("/assets/main.css", assets["assets/main.css"], resource="stylesheet")
            prefix = f"/api/v1/strategies/releases/{RELEASE}"
            capture(prefix, raw(release))
            for kind in ("accounts", "backtests"):
                value = {**directories[kind], "checked_at": time(2 + (len(rows) + 1) / 100)}
                capture(
                    prefix + "/" + kind,
                    raw(value),
                    query={
                        "scope": "fixture",
                        "instrument_id": INSTRUMENT,
                        "limit": "20",
                        **({"include_archived": "true"} if kind == "accounts" else {}),
                    },
                )
            reference = {**selected["reference"], "checked_at": time(2.07)}
            capture(
                prefix + "/backtests/" + selected["target"]["runId"],
                raw(reference),
                query={"scope": "fixture", "instrument_id": INSTRUMENT, "report_id": report["id"]},
            )
            capture(f"/api/v1/backtests/reports/{report['id']}", raw(report))
            downloads = []
            body = raw(report) if format == "json" else csv_bytes(report)
            for ordinal in range(1, 3 if format == "json" else 2):
                response = capture(
                    f"/api/v1/backtests/reports/{report['id']}/export",
                    body if format == "json" else body[3:],
                    query={"format": format},
                    phase=f"export-{ordinal}",
                    start=2 + ordinal + 0.001,
                    headers=[
                        {"name": "cache-control", "value": "no-store"},
                        {"name": "x-content-type-options", "value": "nosniff"},
                        {
                            "name": "content-type",
                            "value": "application/json"
                            if format == "json"
                            else "text/csv; charset=utf-8",
                        },
                        {
                            "name": "content-disposition",
                            "value": f'attachment; filename="backtest-{report["id"]}.{format}"',
                        },
                    ],
                )
                if format == "csv":
                    response["body_representation"] = "decoded_utf8_text_bom_removed"
                name = f"download-{ordinal}.{format}"
                (directory / name).write_bytes(body)
                downloads.append(
                    {
                        "ordinal": ordinal,
                        "requested_at": time(2 + ordinal),
                        "finished_at": time(2 + ordinal + 0.005),
                        "file": relative(name),
                        "filename": f"backtest-{report['id']}.{format}",
                        "bytes": len(body),
                        "sha256": sha(body),
                        "response_request_id": response["id"],
                    }
                )
            observations = {
                "no_export_before_click": True,
                "document_id": f"33333333-3333-4333-8333-{len(specs):012d}",
                "entry_url": href,
                "control_geometry": [geometry(*viewport), geometry(*viewport, y=160)],
            }
            observations["same_document"] = observations["document_id"]
            if format == "csv":
                observations.update(
                    large_cash_text="初始资金\n999,999,999,999.99 CNY",
                    large_cash_geometry=geometry(*viewport, y=100, h=48),
                )
            screenshots = []
            names = ["export-controls.png", "download-ready.png"]
            if format == "csv":
                names.append("full-cash-before-export.png")
            image = png(*viewport)
            for name in names:
                (directory / name).write_bytes(image)
                screenshots.append(
                    {
                        "file": relative(name),
                        "sha256": sha(image),
                        "width": viewport[0],
                        "height": viewport[1],
                    }
                )
            proof = {
                "contract": "release-report-export-browser-proof/v2",
                "scenario": format,
                "project": project,
                "title": title,
                "test_id": identifier,
                "started_at": time(1),
                "finished_at": time(5),
                "origin": subject.ORIGIN,
                "api_origin": subject.API,
                "manifest_sha256": sha(manifest_path.read_bytes()),
                "assets": {
                    "/" if k == "index.html" else "/" + k: sha(v) for k, v in assets.items()
                },
                "viewport": dict(zip(("width", "height"), viewport, strict=True)),
                "browser_version": "synthetic-file-only",
                "received_http": rows,
                "screenshots": screenshots,
                "downloads": downloads,
                "observations": observations,
                "rejected": [],
                "page_errors": [],
                "body_assertions_completed": True,
                "original_body_error": False,
                "owned_context_closed": True,
                "runner_status_at_seal": "passed",
                "runner_errors_at_seal": [],
                "scope": {
                    "normal_tcp": True,
                    "actual_download_files": True,
                    "fixture_only": True,
                    "live_policy_403": False,
                    "worker": False,
                },
            }
            path = directory / "proof.json"
            save(path, proof)
            proof_paths[(project, format)] = path
    save(
        output / "results.json",
        {
            "stats": {"expected": 8, "unexpected": 0, "flaky": 0, "skipped": 0},
            "errors": [],
            "suites": [{"specs": specs}],
        },
    )
    (output / "junit.xml").write_bytes(ElementTree.tostring(xml))
    return {"output": output, "manifest": manifest_path, "proofs": proof_paths, "dist": dist}


def proof(case, format="json", project="desktop"):
    path = case["proofs"][(project, format)]
    return path, json.loads(path.read_bytes())


def run(case):
    return subject.verify_browser(case["output"], case["manifest"])


def replace_export(case, format, change):
    path, value = proof(case, format)
    row = next(row for row in value["received_http"] if row["phase"] == "export-1")
    download = value["downloads"][0]
    body = change((case["output"] / download["file"]).read_bytes())
    protocol = (
        body[3:]
        if row["body_representation"] == "decoded_utf8_text_bom_removed"
        and body.startswith(b"\xef\xbb\xbf")
        else body
    )
    (case["output"] / row["body_file"]).write_bytes(protocol)
    row.update(body_bytes=len(protocol), body_sha256=sha(protocol))
    (case["output"] / download["file"]).write_bytes(body)
    download.update(bytes=len(body), sha256=sha(body))
    save(path, value)


def test_reopens_all_original_files_and_returns_only_a_summary(case):
    result = run(case)
    assert result["cases"] == result["documents"] == 8
    assert result["captured_bodies"] == 76
    assert len(result["downloads"]) == 12 and len(result["screenshots"]) == 20
    assert set(result["assets"]) == {"/", "/assets/main.js", "/assets/main.css"}


@pytest.mark.parametrize(
    "field,value", [("exit_code", 1), ("exit_code", False), ("descendants_confirmed", False)]
)
def test_original_execution_failure_is_never_overruled_by_a_passed_proof(case, field, value):
    path = case["output"].parent / "browser-execution.json"
    data = json.loads(path.read_bytes())
    data[field] = value
    save(path, data)
    with pytest.raises(AssertionError):
        run(case)


@pytest.mark.parametrize("field", ["unexpected", "flaky", "skipped"])
def test_original_json_terminal_failure_rejects(case, field):
    path = case["output"] / "results.json"
    value = json.loads(path.read_bytes())
    value["stats"][field] = 1
    save(path, value)
    with pytest.raises(AssertionError):
        run(case)


def test_original_junit_failure_rejects_even_when_json_and_proofs_claim_passed(case):
    path = case["output"] / "junit.xml"
    value = ElementTree.fromstring(path.read_bytes())
    value.set("failures", "1")
    path.write_bytes(ElementTree.tostring(value))
    with pytest.raises(AssertionError):
        run(case)


def test_junit_cannot_add_an_empty_claimed_suite_to_the_eight_original_cases(case):
    path = case["output"] / "junit.xml"
    value = ElementTree.fromstring(path.read_bytes())
    ElementTree.SubElement(
        value, "testsuite", hostname="desktop", tests="2", failures="0", errors="0", skipped="0"
    )
    path.write_bytes(ElementTree.tostring(value))
    with pytest.raises(AssertionError):
        run(case)


@pytest.mark.parametrize(
    "field,value",
    [
        ("owned_context_closed", False),
        ("original_body_error", True),
        ("rejected", ["websocket"]),
        ("page_errors", ["page_error"]),
        ("runner_errors_at_seal", [{}]),
    ],
)
def test_closed_original_outcomes_and_errors_are_required(case, field, value):
    path, item = proof(case)
    item[field] = value
    save(path, item)
    with pytest.raises(AssertionError):
        run(case)


@pytest.mark.parametrize("kind", ["changed", "numeric-type", "private-field", "duplicate"])
def test_json_tampering_is_rejected_after_all_body_and_download_hashes_are_resealed(case, kind):
    def change(body):
        value = json.loads(body)
        if kind == "changed":
            value["result"]["series"][0]["strategy"]["equity"] = "999999"
        elif kind == "numeric-type":
            value["result"]["series"][0]["strategy"]["nav"] = 1.01
        elif kind == "private-field":
            value["private_source"] = {"raw_rows": [1, 2]}
        else:
            return body.replace(
                b'"kind": "historical_backtest"',
                b'"kind": "private", "kind": "historical_backtest"',
                1,
            )
        return raw(value)

    replace_export(case, "json", change)
    with pytest.raises(AssertionError):
        run(case)


@pytest.mark.parametrize("kind", ["decimal", "bom", "newline", "column", "large-cash"])
def test_csv_wire_tampering_rejects_after_hash_resealing_without_float_or_bom_normalization(
    case, kind
):
    def change(body):
        if kind == "decimal":
            return body.replace(b"1.0100", b"1.01")
        if kind == "bom":
            return body[3:]
        if kind == "newline":
            return body.replace(b"\r\n", b"\n")
        if kind == "column":
            return body.replace(b"known_at", b"known_time")
        return body.replace(b"999999999999.99", b"100000")

    replace_export(case, "csv", change)
    with pytest.raises(AssertionError):
        run(case)


@pytest.mark.parametrize(
    "kind",
    ["escape", "alias", "uncollected", "post", "unknown", "cursor", "preclick", "download-id"],
)
def test_paths_actual_capture_queries_and_original_response_links_are_closed(case, kind):
    path, item = proof(case)
    row = item["received_http"][-1]
    if kind == "escape":
        row["body_file"] = "../outside.bin"
    elif kind == "alias":
        row["body_file"] = item["received_http"][0]["body_file"]
    elif kind == "uncollected":
        row["capture"] = "pending"
    elif kind == "post":
        row["method"] = "POST"
    elif kind == "unknown":
        row["url"] = subject.ORIGIN + "/api/v1/backtests/runs"
    elif kind == "cursor":
        item["received_http"][5]["url"] += "&cursor=old-page"
    elif kind == "preclick":
        row["phase"] = "initial"
    else:
        item["downloads"][0]["response_request_id"] = 1
    save(path, item)
    with pytest.raises((AssertionError, FileNotFoundError)):
        run(case)


def test_dist_is_reopened_independently_of_both_manifest_asset_hashes_and_proof_claims(case):
    (case["dist"] / "assets/main.js").write_bytes(b"changed actual bundle")
    with pytest.raises(AssertionError):
        run(case)


def test_download_file_must_equal_its_actual_http_body_not_only_its_planned_hash(case):
    _, item = proof(case)
    path = case["output"] / item["downloads"][0]["file"]
    path.write_bytes(b"a different local download")
    with pytest.raises(AssertionError):
        run(case)


@pytest.mark.parametrize("kind", ["document-id", "button-height", "text-clip", "cash", "png"])
def test_document_identity_actual_geometry_full_cash_and_png_dimensions_are_bound(case, kind):
    path, item = proof(case, "csv")
    if kind == "document-id":
        _, other = proof(case)
        item["observations"]["document_id"] = other["observations"]["document_id"]
        item["observations"]["same_document"] = other["observations"]["document_id"]
    elif kind == "button-height":
        box = item["observations"]["control_geometry"][0]
        box.update(height=43, bottom=box["y"] + 43)
    elif kind == "text-clip":
        item["observations"]["control_geometry"][0]["texts"][0]["right"] = 9999
    elif kind == "cash":
        item["observations"]["large_cash_text"] = "初始资金 100,000.00 CNY"
    else:
        shot = item["screenshots"][0]
        image = png(320, 844)
        (case["output"] / shot["file"]).write_bytes(image)
        shot["sha256"] = sha(image)
    save(path, item)
    with pytest.raises(AssertionError):
        run(case)


@pytest.mark.parametrize("offset,accepted", [(31_250, True), (31_251, False)])
def test_only_cross_runtime_checked_at_uses_the_fixed31250us_quantization_bound(
    case, offset, accepted
):
    path, item = proof(case)
    row = item["received_http"][6]
    body_path = case["output"] / row["body_file"]
    value = json.loads(body_path.read_bytes())
    value["checked_at"] = (
        datetime.fromisoformat(row["requested_at"]) - timedelta(microseconds=offset)
    ).isoformat()
    body = raw(value)
    body_path.write_bytes(body)
    row.update(body_bytes=len(body), body_sha256=sha(body))
    save(path, item)
    if accepted:
        assert run(case)["cases"] == 8
    else:
        with pytest.raises(AssertionError):
            run(case)


def test_thin_capture_file_completion_can_follow_the_report_request_without_reordering_transport(
    case,
):
    path, item = proof(case)
    item["received_http"][6]["finished_at"] = time(2.09)
    save(path, item)
    assert run(case)["cases"] == 8


def test_protocol_body_csv_with_its_original_bom_is_also_valid_without_any_normalization(case):
    path, item = proof(case, "csv")
    row = next(row for row in item["received_http"] if row["phase"] == "export-1")
    body = (case["output"] / item["downloads"][0]["file"]).read_bytes()
    (case["output"] / row["body_file"]).write_bytes(body)
    row.update(body_representation="protocol_body", body_bytes=len(body), body_sha256=sha(body))
    save(path, item)
    assert run(case)["cases"] == 8


@pytest.mark.parametrize("kind", ["value", "crlf", "extra-byte", "incorrect-label"])
def test_decoded_protocol_body_must_equal_only_the_actual_bom_free_download_tail(case, kind):
    path, item = proof(case, "csv")
    row = next(row for row in item["received_http"] if row["phase"] == "export-1")
    body_path = case["output"] / row["body_file"]
    body = body_path.read_bytes()
    if kind == "value":
        body = body.replace(b"1.0100", b"1.0101")
    elif kind == "crlf":
        body = body.replace(b"\r\n", b"\n")
    elif kind == "extra-byte":
        body += b"\n"
    else:
        row["body_representation"] = "protocol_body"
    body_path.write_bytes(body)
    row.update(body_bytes=len(body), body_sha256=sha(body))
    save(path, item)
    with pytest.raises(AssertionError):
        run(case)


def test_json_can_never_claim_the_csv_only_decoded_representation(case):
    path, item = proof(case)
    item["received_http"][-1]["body_representation"] = "decoded_utf8_text_bom_removed"
    save(path, item)
    with pytest.raises(AssertionError):
        run(case)


@pytest.mark.parametrize(
    "kind", ["missing-bom", "changed-decimal", "content-length", "missing-original"]
)
def test_normal_tcp_bom_originals_are_independently_reopened_not_assumed_from_protocol_or_download(
    case, kind
):
    normal = case["output"].parent
    receipt_path = normal / "http-001-receipt.json"
    record = json.loads(receipt_path.read_bytes())
    body_path = normal / record["file"]
    if kind == "missing-original":
        receipt_path.unlink()
    else:
        body = body_path.read_bytes()
        if kind == "missing-bom":
            body = body[3:]
        elif kind == "changed-decimal":
            body = body.replace(b"1.0100", b"1.01")
        body_path.write_bytes(body)
        record.update(bytes=len(body), sha256=sha(body))
        for header in record["headers"]:
            if header[0] == "content-length":
                header[1] = str(len(body) - (3 if kind == "content-length" else 0))
        save(receipt_path, record)
    with pytest.raises(AssertionError):
        run(case)


def test_legacy_v1_proof_cannot_be_relabelled_as_the_corrected_capture_contract(case):
    path, item = proof(case)
    item["contract"] = "release-report-export-browser-proof/v1"
    save(path, item)
    with pytest.raises(AssertionError):
        run(case)
