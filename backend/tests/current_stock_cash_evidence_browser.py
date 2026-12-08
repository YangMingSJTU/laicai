"""One finite native WinJob browser runner; no resource work at import.

The caller owns normal8044. Saved proofs always reopen actual response bodies,
downloaded assets and PNGs; planned data never replaces missing bytes.
"""

import hashlib
import math
import os
import stat
import struct
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import current_api_monitor_browser as generic
import current_api_monitor_process as files
import current_worker_partial_process as native
from process_database_support import RedactedEnvironment

from laicai.market.stock_cash_evidence_contract import StockCashEvidenceRead, received_ticks

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ROOT / "artifacts"
CONTRACT = "stock-cash-evidence-browser/v1"
PROOF_CONTRACT = "stock-cash-evidence-browser-proof/v1"
EXECUTION_CONTRACT = "stock-cash-evidence-browser-execution/v1"
ORIGIN = "http://127.0.0.1:8044"
ENDPOINT = "/api/v1/instruments/XSHG:600519/stock-cash-evidence"
MANIFEST_ENV = "LAICAI_STOCK_CASH_EVIDENCE_BROWSER_MANIFEST"
OUTPUT_ENV = "LAICAI_STOCK_CASH_EVIDENCE_BROWSER_OUTPUT"
FLAGS = ("LAICAI_STOCK_CASH_EVIDENCE_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
CONFIG = ROOT / "frontend/playwright.stock-cash-evidence-live.config.ts"
PROJECTS = {
    "desktop": (1440, 900),
    "tablet": (1024, 768),
    "mobile": (390, 844),
    "narrow320": (320, 844),
}
MAX_SECONDS = 100
MAX_JSON, MAX_BYTES = 4 * 1024 * 1024, 8 * 1024 * 1024
# Fixed TEST-only Windows Python/Node sampling quantization, never a source
# admission grace period, shortened production interval or service SLA.
NODE_CLOCK_QUANTIZATION_TICKS = 312_500


class Rejected(ValueError):
    code = "STOCK_CASH_EVIDENCE_BROWSER_UNCONFIRMED"


def require(condition):
    if not condition:
        raise Rejected(Rejected.code)


def _read(path, cap=MAX_JSON):
    raw = files.read_bounded(files.local_path(path), cap)
    return files.strict_json(raw), hashlib.sha256(raw).hexdigest()


def _log_bytes(path):
    path = files.local_path(path)
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and 0 <= info.st_size <= generic.MAX_LOG
        )
        body = stream.read(generic.MAX_LOG + 1)
        require(len(body) == info.st_size)
    return body


def _under(path, root):
    path = files.local_path(path)
    require(path.is_relative_to(root) and path != root)
    return path


def _leaf(output, name):
    require(
        type(name) is str
        and name
        and not Path(name).is_absolute()
        and ".." not in Path(name).parts
        and "\\" not in name
    )
    return _under(output / name, output)


def validate_manifest(value):
    require(
        type(value) is dict
        and set(value)
        == {
            "contract",
            "origin",
            "page_url",
            "endpoint",
            "expected",
            "source_identity",
            "assets",
            "created_at",
        }
    )
    require(
        value["contract"] == CONTRACT
        and value["origin"] == ORIGIN
        and value["endpoint"] == ENDPOINT
    )
    require(
        value["page_url"]
        == ORIGIN
        + "/?page=market&market_experiment_scope=real"
        + "&market_experiment_instrument=XSHG%3A600519#stock-distributions"
    )
    try:
        native.validate_identity(value["source_identity"], target=False)
    except native.WorkerProcessError:
        raise Rejected(Rejected.code) from None
    expected = StockCashEvidenceRead.model_validate(value["expected"]).model_dump(mode="json")
    require(
        expected == value["expected"]
        and expected["state"] == "stored"
        and received_ticks(expected["checked_at"]) <= received_ticks(value["created_at"])
    )
    assets = value["assets"]
    require(type(assets) is dict and 1 <= len(assets) <= 128 and "index.html" in assets)
    require(
        all(
            type(name) is str
            and name
            and not name.startswith("/")
            and ".." not in Path(name).parts
            and "\\" not in name
            and files.is_hash(digest)
            for name, digest in assets.items()
        )
    )
    return value


def _png(output, item):
    require(type(item) is dict and set(item) == {"file", "sha256", "width", "height"})
    body = files.read_bounded(_leaf(output, item["file"]), MAX_BYTES)
    require(body[:8] == b"\x89PNG\r\n\x1a\n" and body[12:16] == b"IHDR" and len(body) >= 24)
    dimensions = struct.unpack(">II", body[16:24])
    require(
        all(type(item[key]) is int and item[key] > 0 for key in ("width", "height"))
        and dimensions == (item["width"], item["height"])
        and item["sha256"] == hashlib.sha256(body).hexdigest()
    )


def _api_url(parsed):
    """Mirror the normal browser's closed GET-only URL/query contract."""
    pathname = unquote(parsed.path)
    base = "/api/v1/instruments/XSHG:600519"
    plain = {
        "/api/v1/market-categories",
        "/api/v1/instruments",
        "/api/v1/watchlist",
        *(
            base + suffix
            for suffix in (
                "/overview",
                "/stock-profile",
                "/stock-profile-refresh",
                "/stock-daily",
                "/stock-daily-refresh",
                "/stock-cash-evidence",
            )
        ),
    }
    if pathname in plain:
        expected = []
    elif pathname in {"/api/v1/system/scans", "/api/v1/system/incident-monitor"}:
        expected = [("scope", "real")]
    elif pathname == "/api/v1/system/alerts":
        expected = [("scope", "real"), ("status", "active"), ("limit", "20")]
    else:
        return False
    return sorted(parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)) == sorted(
        expected
    )


def _request(output, request, manifest, lower, upper):
    require(
        type(request) is dict
        and set(request)
        == {
            "method",
            "url",
            "status",
            "started_at",
            "finished_at",
            "capture",
            "body_file",
            "body_sha256",
            "body_bytes",
            "headers",
        }
    )
    require(request["method"] == "GET" and type(request["url"]) is str)
    parsed = urlsplit(request["url"])
    require(
        parsed.scheme == "http"
        and parsed.netloc == "127.0.0.1:8044"
        and not parsed.fragment
        and not parsed.username
        and not parsed.password
    )
    require(
        lower
        <= received_ticks(request["started_at"])
        <= received_ticks(request["finished_at"])
        <= upper
    )
    require(type(request["status"]) is int and 100 <= request["status"] <= 599)
    headers = request["headers"]
    require(
        type(headers) is dict
        and set(headers) == {"content_type", "cache_control"}
        and all(value is None or type(value) is str for value in headers.values())
    )
    pathname = unquote(parsed.path)
    if pathname.startswith("/api/"):
        require(_api_url(parsed))
    if request["capture"] == "non_success_headers_only_not_collected":
        require(
            request["status"] >= 400
            and all(request[k] is None for k in ("body_file", "body_sha256", "body_bytes"))
        )
        require(pathname != ENDPOINT)
        return False
    require(request["capture"] == "body_captured" and type(request["body_bytes"]) is int)
    body = files.read_bounded(_leaf(output, request["body_file"]), MAX_BYTES)
    require(
        len(body) == request["body_bytes"]
        and hashlib.sha256(body).hexdigest() == request["body_sha256"]
    )
    require(200 <= request["status"] < 300)
    if pathname == ENDPOINT:
        require(
            not parsed.query
            and headers["cache_control"] == "no-store"
            and type(headers["content_type"]) is str
            and headers["content_type"].startswith("application/json")
        )
        dto = files.strict_json(body)
        require(StockCashEvidenceRead.model_validate(dto).model_dump(mode="json") == dto)
        require(
            {k: v for k, v in dto.items() if k != "checked_at"}
            == {k: v for k, v in manifest["expected"].items() if k != "checked_at"}
        )
        require(
            received_ticks(request["started_at"]) - NODE_CLOCK_QUANTIZATION_TICKS
            <= received_ticks(dto["checked_at"])
            <= received_ticks(request["finished_at"]) + NODE_CLOCK_QUANTIZATION_TICKS
        )
        return True
    if not pathname.startswith("/api/"):
        asset = "index.html" if parsed.path == "/" else parsed.path.lstrip("/")
        if parsed.path == "/":
            require(
                sorted(parse_qsl(parsed.query))
                == sorted(parse_qsl(urlsplit(manifest["page_url"]).query))
            )
        else:
            require(not parsed.query)
        require(
            asset in manifest["assets"]
            and hashlib.sha256(body).hexdigest() == manifest["assets"][asset]
        )
    return False


def verify_saved(output, manifest_path):
    output, manifest_path = Path(output), Path(manifest_path)
    manifest, digest = _read(manifest_path)
    validate_manifest(manifest)
    execution, execution_hash = _read(output / "execution.json")
    require(
        type(execution) is dict
        and set(execution)
        == {
            "contract",
            "manifest_sha256",
            "started_at",
            "finished_at",
            "runner_exit_code",
            "runner_exit_confirmed",
            "descendants_confirmed",
            "witness",
            "runner_log_sha256",
        }
    )
    require(
        execution["contract"] == EXECUTION_CONTRACT
        and execution["manifest_sha256"] == digest
        and type(execution["runner_exit_code"]) is int
        and execution["runner_exit_code"] == 0
        and execution["runner_exit_confirmed"] is True
        and execution["descendants_confirmed"] is True
        and execution["witness"] == "original_job_executor_result"
    )
    lower, upper = (received_ticks(execution[k]) for k in ("started_at", "finished_at"))
    require(
        received_ticks(manifest["created_at"]) <= lower <= upper
        and upper - lower <= MAX_SECONDS * 10_000_000
    )
    log = _log_bytes(output / "runner.log")
    require(
        len(log) <= generic.MAX_LOG
        and hashlib.sha256(log).hexdigest() == execution["runner_log_sha256"]
    )
    results, results_hash = _read(output / "results.json")
    stats = results.get("stats", {})
    require(
        type(stats) is dict
        and all(type(stats.get(k)) is int for k in ("expected", "unexpected", "flaky", "skipped"))
        and [stats[k] for k in ("expected", "unexpected", "flaky", "skipped")] == [4, 0, 0, 0]
        and results.get("errors") == []
        and lower <= received_ticks(stats["startTime"]) <= upper
    )
    tests, names = generic._tests(results.get("suites", [])), set()
    require(len(tests) == 4)
    for test in tests:
        require(
            test.get("projectName") in PROJECTS
            and test["projectName"] not in names
            and test.get("expectedStatus") == "passed"
            and test.get("status") == "expected"
            and type(test.get("results")) is list
            and len(test["results"]) == 1
        )
        result = test["results"][0]
        require(
            result.get("status") == "passed"
            and result.get("errors") == []
            and type(result.get("retry")) is int
            and result["retry"] == 0
            and lower <= received_ticks(result["startTime"]) <= upper
        )
        names.add(test["projectName"])
    require(names == set(PROJECTS))
    proofs = {}
    for project, viewport in PROJECTS.items():
        value, proof_hash = _read(output / project / "proof.json")
        require(
            type(value) is dict
            and set(value)
            == {
                "contract",
                "project",
                "viewport",
                "client_width",
                "manifest_sha256",
                "started_at",
                "finished_at",
                "url",
                "requests",
                "screenshots",
                "evidence_reads",
                "unreplaced_api",
                "rejected",
                "errors",
                "geometry",
                "completed",
            }
        )
        require(
            value["contract"] == PROOF_CONTRACT
            and value["project"] == project
            and value["manifest_sha256"] == digest
            and value["url"] == manifest["page_url"]
            and value["viewport"] == {"width": viewport[0], "height": viewport[1]}
            and type(value["client_width"]) is int
            and viewport[0] - 20 <= value["client_width"] <= viewport[0]
            and value["unreplaced_api"] is True
            and value["rejected"] == []
            and value["errors"] == []
            and value["completed"] is True
        )
        plower, pupper = (received_ticks(value[k]) for k in ("started_at", "finished_at"))
        require(lower <= plower <= pupper <= upper)
        geometry = value["geometry"]
        require(
            type(geometry) is dict
            and set(geometry)
            == {
                "client_width",
                "scroll_width",
                "min_control_height",
                "text_inside",
                "controls_inside",
            }
        )
        require(
            geometry["client_width"] == value["client_width"]
            and type(geometry["scroll_width"]) is int
            and geometry["scroll_width"] <= value["client_width"]
            and type(geometry["min_control_height"]) in (int, float)
            and math.isfinite(geometry["min_control_height"])
            and geometry["min_control_height"] >= 44
            and geometry["text_inside"] is True
            and geometry["controls_inside"] is True
        )
        require(type(value["requests"]) is list and 2 <= len(value["requests"]) <= 128)
        evidence_reads = sum(
            _request(output, item, manifest, plower, pupper) for item in value["requests"]
        )
        captured = [
            item
            for item in value["requests"]
            if item["capture"] == "body_captured" and 200 <= item["status"] < 300
        ]
        require(
            any(urlsplit(item["url"]).path == "/" for item in captured)
            and any(
                urlsplit(item["url"]).path.startswith("/assets/")
                and urlsplit(item["url"]).path.endswith(".js")
                for item in captured
            )
        )
        require(
            type(value["evidence_reads"]) is int and evidence_reads == value["evidence_reads"] >= 2
        )
        require(type(value["screenshots"]) is list and len(value["screenshots"]) == 3)
        require(
            {item["file"] for item in value["screenshots"]}
            == {project + "/" + name + ".png" for name in ("core", "expanded", "sources")}
        )
        for item in value["screenshots"]:
            _png(output, item)
            require(item["width"] == viewport[0])
        proofs[project] = {
            "sha256": proof_hash,
            "evidence_reads": evidence_reads,
            "client_width": value["client_width"],
        }
    return {
        "contract": "stock-cash-evidence-browser-result/v1",
        "projects": proofs,
        "results_sha256": results_hash,
        "execution_sha256": execution_hash,
        "runner_exit_code": 0,
        "runner_exit_confirmed": True,
        "descendants_confirmed": True,
        "witness": "original_job_executor_result",
    }


def run_browser(output, manifest_path, *, timeout=MAX_SECONDS):
    require(all(os.environ.get(flag) == "1" for flag in FLAGS))
    require(
        type(timeout) in (int, float) and math.isfinite(timeout) and 20 <= timeout <= MAX_SECONDS
    )
    output, path = Path(output), Path(manifest_path)
    _under(path, ARTIFACTS)
    _under(output, ARTIFACTS)
    require(not output.exists() and output.parent == path.parent)
    manifest, digest = _read(path)
    validate_manifest(manifest)
    require(
        generic.asset_manifest() == manifest["assets"]
        and CONFIG.is_file()
        and sys.platform == "win32"
        and generic.NODE.is_file()
        and generic.CLI.is_file()
    )
    output.mkdir()
    allowed = {
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "LOCALAPPDATA",
        "APPDATA",
        "USERPROFILE",
        "PATH",
    }
    environment = RedactedEnvironment({k: v for k, v in os.environ.items() if k.upper() in allowed})
    environment.update(dict.fromkeys(FLAGS, "1"))
    environment.update(
        {
            MANIFEST_ENV: str(path),
            OUTPUT_ENV: str(output),
            "PLAYWRIGHT_JSON_OUTPUT_FILE": str(output / "results.json"),
        }
    )
    started = datetime.now(UTC).isoformat()
    code = generic._execute(
        [
            str(generic.NODE),
            str(generic.CLI),
            "test",
            "--config",
            str(CONFIG),
            "--workers=1",
            "--retries=0",
            "--reporter=json",
            f"--global-timeout={int((timeout - 10) * 1000)}",
        ],
        environment,
        output / "runner.log",
        timeout,
    )
    finished = datetime.now(UTC).isoformat()
    require(code == 0 and generic.asset_manifest() == manifest["assets"])
    logfile = _log_bytes(output / "runner.log")
    require(len(logfile) <= generic.MAX_LOG)
    files.write_new(
        output / "execution.json",
        {
            "contract": EXECUTION_CONTRACT,
            "manifest_sha256": digest,
            "started_at": started,
            "finished_at": finished,
            "runner_exit_code": code,
            "runner_exit_confirmed": True,
            "descendants_confirmed": True,
            "witness": "original_job_executor_result",
            "runner_log_sha256": hashlib.sha256(logfile).hexdigest(),
        },
        cap=MAX_JSON,
    )
    return verify_saved(output, path)
