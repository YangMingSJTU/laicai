"""Finite owned four-page observer; public saved-byte oracle, never a DB client.

Only the explicit context manager launches anything. Its background thread uses
the unchanged original Windows-job executor and preserves that executor's errors.
"""

import hashlib
import json
import math
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import current_api_monitor_browser as executor

from laicai.platform.alert_schemas import AlertItem, AlertPage
from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus
from laicai.platform.incident_schemas import IncidentPage, IncidentRow
from laicai.platform.incident_timeline_schemas import TimelinePage
from laicai.platform.scan_schemas import ScanStatus

ROOT, FRONTEND, ARTIFACTS = executor.ROOT, executor.FRONTEND, executor.ARTIFACTS
NODE, CLI = executor.NODE, executor.CLI
CONFIG = FRONTEND / "playwright.worker-alert-live.config.ts"
ORIGIN, HEAD = executor.ORIGIN, "0048_stock_share_evidence"
CONTRACT = "worker-alert-browser/v1"
PROOF_CONTRACT = "worker-alert-browser-proof/v1"
RECEIPT_CONTRACT = "worker-alert-browser-receipt/v1"
FLAGS = ("LAICAI_WORKER_ALERT_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
MANIFEST_ENV = "LAICAI_WORKER_ALERT_BROWSER_MANIFEST"
HASH_ENV = "LAICAI_WORKER_ALERT_BROWSER_MANIFEST_SHA256"
OUTPUT_ENV = "LAICAI_WORKER_ALERT_BROWSER_OUTPUT"
RESULTS_ENV = "LAICAI_WORKER_ALERT_BROWSER_RESULTS"
PROJECTS = dict(executor.PROJECTS)
MAX_SECONDS, CLEANUP_SECONDS = 280, executor.CLEANUP_SECONDS
MAX_MANIFEST, MAX_RESULTS, MAX_LOG = 256 * 1024, 4 * 1024 * 1024, executor.MAX_LOG
MAX_PROOF, MAX_BODY = 2 * 1024 * 1024, 16 * 1024 * 1024
# Original finite-browser quantization only. Python/PG keeps microseconds;
# Node's original header/DOM Date clocks can quantize by this fixed31.25ms.
# No production interval, retry, SLA or same-clock ordering changes.
BROWSER_CLOCK_QUANTIZATION = timedelta(microseconds=31_250)
PRESERVE_ERRORS = executor.PRESERVE_ERRORS | {"CURRENT_WORKER_ALERT_BROWSER_CLEANUP_UNCONFIRMED"}
HASH = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z", re.ASCII)
UTC_CLOCK = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
    r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)\Z",
    re.ASCII,
)
PHASES = {"baseline", "automatic_fault", "manual_fault", "automatic_recovery", "verified"}
ALERTS, INCIDENTS = "/api/v1/system/alerts", "/api/v1/system/incidents"


class BrowserRejected(ValueError):
    def __init__(self, suffix):
        self.code = "CURRENT_WORKER_ALERT_BROWSER_" + suffix
        super().__init__(self.code)


def reject(suffix):
    raise BrowserRejected(suffix)


def _clock(value):
    try:
        if type(value) is str:
            if UTC_CLOCK.fullmatch(value) is None:
                raise ValueError
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
            raise ValueError
        return value.astimezone(UTC)
    except Exception:
        reject("CLOCK_INVALID")


def _hash(value):
    return type(value) is str and HASH.fullmatch(value) is not None


def _before_node(checked_at, node_clock):
    return checked_at <= _clock(node_clock) + BROWSER_CLOCK_QUANTIZATION


def _keys(value, names):
    if type(value) is not dict or set(value) != set(names):
        reject("PROOF_INVALID")


def _under(value, root):
    return executor._under(value, root)


def _read(path, maximum):
    if not path.is_file() or path.is_symlink() or path.is_junction():
        reject("PATH_INVALID")
    with path.open("rb") as source:
        raw = source.read(maximum + 1)
    if not raw or len(raw) > maximum:
        reject("ARTIFACT_INVALID")
    return raw, hashlib.sha256(raw).hexdigest()


def _decode(raw):
    value = json.loads(raw, object_pairs_hook=executor._pairs, parse_constant=executor._constant)
    if type(value) is not dict:
        reject("ARTIFACT_INVALID")
    return value


def _document(path, maximum):
    try:
        raw, digest = _read(path, maximum)
        return _decode(raw), digest
    except BrowserRejected:
        raise
    except Exception:
        reject("ARTIFACT_INVALID")


def asset_manifest():
    return executor.asset_manifest()


def validate_manifest(value):
    try:
        _keys(
            value,
            (
                "contract",
                "schema_revision",
                "origin",
                "created_at",
                "assets",
                "run_id",
                "account_id",
                "order_id",
                "instrument_id",
                "control_dir",
            ),
        )
        assets = value["assets"]
        if (
            value["contract"] != CONTRACT
            or value["schema_revision"] != HEAD
            or value["origin"] != ORIGIN
            or type(assets) is not dict
            or not 1 <= len(assets) <= 128
            or "index.html" not in assets
            or any(
                type(name) is not str
                or ".." in name
                or re.fullmatch(r"(?:assets/)?[A-Za-z0-9_.-]+", name) is None
                or not _hash(digest)
                for name, digest in assets.items()
            )
            or any(
                type(value[k]) is not str or UUID.fullmatch(value[k]) is None
                for k in ("run_id", "account_id")
            )
            or not _hash(value["order_id"])
            or type(value["instrument_id"]) is not str
            or re.fullmatch(r"TEST:[A-Za-z0-9._-]{1,47}", value["instrument_id"]) is None
            or type(value["control_dir"]) is not str
            or not _under(Path(value["control_dir"]), ARTIFACTS)
        ):
            raise ValueError
        _clock(value["created_at"])
        return value
    except Exception:
        reject("MANIFEST_INVALID")


def build_manifest(*, created_at, assets, run_id, account_id, order_id, instrument_id, control_dir):
    return validate_manifest(
        {
            "contract": CONTRACT,
            "schema_revision": HEAD,
            "origin": ORIGIN,
            "created_at": created_at,
            "assets": assets,
            "run_id": run_id,
            "account_id": account_id,
            "order_id": order_id,
            "instrument_id": instrument_id,
            "control_dir": str(control_dir),
        }
    )


def _target(page, manifest):
    values = [
        item
        for item in page.items
        if item.kind == "order_confirmation" and item.object_id == manifest["run_id"]
    ]
    if len(values) > 1:
        reject("HTTP_INVALID")
    if not values:
        return None
    item = values[0]
    subject = item.confirmation
    if (
        item.instrument_id != manifest["instrument_id"]
        or subject is None
        or subject.account_id != manifest["account_id"]
        or subject.account_role != "strategy"
        or subject.order_id != manifest["order_id"]
    ):
        reject("HTTP_INVALID")
    return item


def _alerts(raw, status):
    page = AlertPage.model_validate(raw)
    entries = page.attention.items
    total = (
        page.attention.counts.active + page.attention.counts.waiting
        if status == "active"
        else (page.counts.active + page.counts.waiting + page.counts.recovered + page.counts.closed)
    )
    if (
        page.scope != "fixture"
        or page.filtered_count != total
        or len(page.items) != min(20, total)
        or (page.next_cursor is None) != (total <= 20)
        or len(entries) != len(page.items)
        or len({item.id for item in page.items}) != len(page.items)
        or any(entry.alert_id != item.id for entry, item in zip(entries, page.items, strict=True))
        or (status == "active" and any(entry.state is None for entry in entries))
        or page.attention.counts.active > page.counts.active
        or page.attention.counts.waiting > page.counts.waiting
    ):
        reject("HTTP_INVALID")
    for kind in ("active", "waiting"):
        if sum(item.state == kind for item in entries) > getattr(page.attention.counts, kind):
            reject("HTTP_INVALID")
    if any(item.occurred_at > page.checked_at for item in page.items):
        reject("HTTP_INVALID")
    return page


def _fault(page, manifest):
    item = _target(page, manifest)
    return (
        item is not None
        and item.state == "active"
        and (item.reason_code == "SOURCE_TEMPORARILY_UNAVAILABLE" and item.severity == "warning")
    )


def _incident(row, manifest, original):
    evidence = row.snapshot.confirmation_transition
    if (
        row.state != "recovered"
        or row.binding.source_scope != "fixture"
        or row.binding.source_key != "order_confirmation"
        or row.binding.instrument_id != manifest["instrument_id"]
        or evidence is None
        or evidence.assessment != "success_verified"
    ):
        reject("HTTP_INVALID")
    source, result, fault = evidence.source_projection, evidence.result, evidence.fault
    identity = source.identity
    if (
        source.run_id != manifest["run_id"]
        or identity.account_id != manifest["account_id"]
        or identity.account_role != "strategy"
        or identity.order_id != manifest["order_id"]
        or identity.instrument_id != manifest["instrument_id"]
        or identity.data_mode != "fixture"
        or result is None
        or result.status != "verified"
        or result.reason != "VERIFIED"
        or result.verification != "immutable_command_and_replayed_prefix"
        or result.command_key != f"confirm:{manifest['run_id']}:2"
        or fault is None
        or fault.origin != "source"
        or fault.attempt != 1
        or fault.reason_code != "SOURCE_TEMPORARILY_UNAVAILABLE"
        or fault.occurred_at != original.occurred_at
    ):
        reject("HTTP_INVALID")


def _route(url):
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.netloc != "127.0.0.1:8044" or parsed.fragment:
        reject("HTTP_INVALID")
    query = parse_qs(parsed.query, keep_blank_values=True)
    if parsed.path.startswith("/api/"):
        if any(len(value) != 1 for value in query.values()) or query.get("scope") != ["fixture"]:
            reject("HTTP_INVALID")
        if parsed.path == ALERTS:
            good = (
                set(query) == {"scope", "status", "limit"}
                and query["status"][0] in {"active", "all"}
                and query["limit"] == ["20"]
            )
        elif parsed.path in {"/api/v1/system/scans", "/api/v1/system/incident-monitor"}:
            good = set(query) == {"scope"}
        elif parsed.path == INCIDENTS:
            good = (
                set(query) == {"scope", "status", "limit"}
                and query["status"][0] in {"unacknowledged", "all"}
                and query["limit"] == ["20"]
            )
        else:
            good = (
                re.fullmatch(r"/api/v1/system/incidents/[a-f0-9]{64}/events", parsed.path)
                is not None
                and set(query) == {"scope", "head_event_id", "watermark", "limit"}
                and _hash(query["head_event_id"][0])
                and query["limit"] == ["20"]
                and re.fullmatch(r"[1-9][0-9]*", query["watermark"][0]) is not None
            )
        if not good:
            reject("HTTP_INVALID")
    elif parsed.path == "/":
        if parsed.query != "page=market":
            reject("HTTP_INVALID")
    elif parsed.query:
        reject("HTTP_INVALID")
    return parsed, query


def _http(proof, folder, manifest, lower, upper):
    rows, saved, assets = proof["http"], [], set()
    if type(rows) is not list or not 5 <= len(rows) <= 256:
        reject("HTTP_INVALID")
    for index, item in enumerate(rows, 1):
        _keys(
            item,
            (
                "id",
                "phase",
                "method",
                "url",
                "path",
                "query",
                "status",
                "headers",
                "received_at",
                "captured_at",
                "capture",
                "byte_length",
                "sha256",
                "body_file",
            ),
        )
        parsed, query = _route(item["url"])
        bodyfile = folder / item["body_file"]
        if (
            type(item["id"]) is not int
            or item["id"] != index
            or item["phase"] not in PHASES
            or item["method"] != "GET"
            or type(item["status"]) is not int
            or item["status"] != 200
            or item["path"] != parsed.path
            or item["query"] != ("?" + parsed.query if parsed.query else "")
            or item["capture"] != "actual_body_saved"
            or not _hash(item["sha256"])
            or item["body_file"] != f"actual-response-{index:03}.bin"
            or not _under(bodyfile, folder)
            or type(item["byte_length"]) is not int
            or type(item["headers"]) is not dict
            or any(type(k) is not str or type(v) is not str for k, v in item["headers"].items())
            or not lower <= _clock(item["received_at"]) <= _clock(item["captured_at"]) <= upper
        ):
            reject("HTTP_INVALID")
        raw, digest = _read(bodyfile, MAX_BODY)
        if digest != item["sha256"] or len(raw) != item["byte_length"]:
            reject("HTTP_INVALID")
        body = None
        if parsed.path.startswith("/api/"):
            if item["headers"].get("cache-control") != "no-store" or not item["headers"].get(
                "content-type", ""
            ).startswith("application/json"):
                reject("HTTP_INVALID")
            body = _decode(raw)
            model = (
                _alerts(body, query["status"][0])
                if parsed.path == ALERTS
                else IncidentPage.model_validate(body)
                if parsed.path == INCIDENTS
                else ScanStatus.model_validate(body)
                if parsed.path.endswith("/scans")
                else IncidentMonitorStatus.model_validate(body)
                if parsed.path.endswith("/incident-monitor")
                else TimelinePage.model_validate(body)
            )
            if (
                model.scope != "fixture"
                or model.checked_at < lower
                or not _before_node(model.checked_at, item["received_at"])
            ):
                reject("HTTP_INVALID")
        else:
            asset = "index.html" if parsed.path == "/" else parsed.path.removeprefix("/")
            if manifest["assets"].get(asset) != digest:
                reject("ASSETS_CHANGED")
            assets.add(asset)
        saved.append((item, body))
    if "index.html" not in assets or not any(name.endswith(".js") for name in assets):
        reject("HTTP_INVALID")
    return saved


def _stage(raw, manifest, width, lower, upper, *, fault=False):
    _keys(
        raw,
        ("at", "summary", "client_width", "alert") if fault else ("at", "summary", "client_width"),
    )
    page = _alerts(raw["summary"], "active")
    if (
        type(raw["client_width"]) is not int
        or raw["client_width"] != width
        or page.checked_at < lower
        or not _before_node(page.checked_at, raw["at"])
        or _clock(raw["at"]) > upper
    ):
        reject("PROOF_INVALID")
    if fault and (
        not _fault(page, manifest)
        or _target(page, manifest) != AlertItem.model_validate(raw["alert"])
    ):
        reject("PROOF_INVALID")
    return page


def _checkpoint(control, project, kind, stage, digest):
    file = control / f"browser-{project}-{kind}.json"
    if not _under(file, control):
        reject("PATH_INVALID")
    value, _ = _document(file, MAX_PROOF)
    expected = {
        "contract": f"worker-alert-browser-{kind}/v1",
        "project": project,
        "manifest_sha256": digest,
        **{k: stage[k] for k in ("at", "summary", "client_width")},
    }
    if value != expected:
        reject("BASELINE_INVALID")


def _project(file, manifest, digest, lower, upper):
    proof, proof_hash = _document(file, MAX_PROOF)
    _keys(
        proof,
        (
            "contract",
            "project",
            "manifest_sha256",
            "run_id",
            "account_id",
            "order_id",
            "instrument_id",
            "client_width",
            "started_at",
            "finished_at",
            "completed",
            "baseline",
            "fault",
            "recovery",
            "verified",
            "http",
            "screenshots",
            "rejected",
            "errors",
            "request_failures",
        ),
    )
    name, width = proof["project"], proof["client_width"]
    if (
        proof["contract"] != PROOF_CONTRACT
        or name not in PROJECTS
        or proof["manifest_sha256"] != digest
        or proof["completed"] is not True
        or any(
            proof[key] != manifest[key]
            for key in ("run_id", "account_id", "order_id", "instrument_id")
        )
        or type(width) is not int
        or not PROJECTS[name][0] - 32 <= width <= PROJECTS[name][0]
        or any(proof[k] != [] for k in ("rejected", "errors", "request_failures"))
        or not lower <= _clock(proof["started_at"]) <= _clock(proof["finished_at"]) <= upper
    ):
        reject("PROOF_INVALID")
    start, finish = _clock(proof["started_at"]), _clock(proof["finished_at"])
    baseline = _stage(proof["baseline"], manifest, width, start, finish)
    fault = _stage(proof["fault"], manifest, width, start, finish, fault=True)
    recovery = _stage(proof["recovery"], manifest, width, start, finish)
    if (
        _fault(baseline, manifest)
        or _target(recovery, manifest) is not None
        or not _clock(manifest["created_at"])
        <= baseline.checked_at
        < fault.checked_at
        < recovery.checked_at
        or not _clock(proof["baseline"]["at"])
        < _clock(proof["fault"]["at"])
        < _clock(proof["recovery"]["at"])
    ):
        reject("PROOF_INVALID")
    control = Path(manifest["control_dir"])
    _checkpoint(control, name, "baseline", proof["baseline"], digest)
    _checkpoint(control, name, "fault", proof["fault"], digest)
    saved = _http(proof, file.parent, manifest, start, finish)
    for key, phase in (
        ("baseline", "baseline"),
        ("fault", "automatic_fault"),
        ("recovery", "automatic_recovery"),
    ):
        if not any(
            row["phase"] == phase
            and row["path"] == ALERTS
            and body == proof[key]["summary"]
            and _clock(row["captured_at"]) <= _clock(proof[key]["at"])
            for row, body in saved
        ):
            reject("HTTP_INVALID")
    value = proof["verified"]
    _keys(
        value,
        (
            "at",
            "list",
            "alert",
            "incidents",
            "incident",
            "timeline",
            "service_recovery_sha256",
            "fault_list_checked_at",
            "baseline_list_checked_at",
            "fault_summary_received_at",
            "recovery_summary_received_at",
        ),
    )
    all_page = _alerts(value["list"], "all")
    original, current = _target(fault, manifest), _target(all_page, manifest)
    if (
        current is None
        or current.state != "recovered"
        or current.source_status != "succeeded"
        or current.id != original.id
        or current.recovery is None
        or current.recovery.attempt != 2
        or value["alert"] != next(row for row in value["list"]["items"] if row["id"] == current.id)
        or not recovery.checked_at <= all_page.checked_at
        or not _before_node(all_page.checked_at, value["at"])
        or _clock(value["at"]) > finish
    ):
        reject("HTTP_INVALID")
    page, incident = (
        IncidentPage.model_validate(value["incidents"]),
        IncidentRow.model_validate(value["incident"]),
    )
    timeline = TimelinePage.model_validate(value["timeline"])
    _incident(incident, manifest, original)
    if (
        page.scope != "fixture"
        or [row for row in page.items if row.incident_id == incident.incident_id] != [incident]
        or timeline.scope != "fixture"
        or timeline.incident_id != incident.incident_id
        or timeline.head_event_id != incident.event_id
        or timeline.watermark != page.watermark
        or timeline.items[0].record != incident
        or timeline.next_cursor is not None
        or not all_page.checked_at <= page.checked_at <= timeline.checked_at
        or not _before_node(timeline.checked_at, value["at"])
    ):
        reject("HTTP_INVALID")
    service, service_hash = _document(control / "service-recovery.json", MAX_PROOF)
    _keys(service, ("contract", "run_id", "incident", "timeline"))
    service_timeline = TimelinePage.model_validate(service["timeline"])
    if (
        service["contract"] != "worker-alert-service-recovery/v1"
        or service["run_id"] != manifest["run_id"]
        or service_hash != value["service_recovery_sha256"]
        or service["incident"] != value["incident"]
        or service_timeline.items != timeline.items
        or service_timeline.head_event_id != timeline.head_event_id
        or service_timeline.total_events != timeline.total_events
        or not any(
            entry.event_type == "observed"
            and entry.record.snapshot.confirmation_transition is not None
            and entry.record.snapshot.confirmation_transition.assessment == "fault"
            and entry.record.snapshot.confirmation_transition.fault
            == incident.snapshot.confirmation_transition.fault
            for entry in timeline.items
        )
    ):
        reject("HTTP_INVALID")
    for field in ("list", "incidents", "timeline"):
        if not any(row["phase"] == "verified" and body == value[field] for row, body in saved):
            reject("HTTP_INVALID")
    if not any(
        row["phase"] == "manual_fault"
        and row["path"] == ALERTS
        and body is not None
        and _fault(_alerts(body, "active"), manifest)
        and _clock(body["checked_at"]) == _clock(value["fault_list_checked_at"])
        for row, body in saved
    ):
        reject("HTTP_INVALID")
    if (
        not start <= _clock(value["baseline_list_checked_at"])
        or not _before_node(_clock(value["baseline_list_checked_at"]), proof["baseline"]["at"])
        or not any(
            row["phase"] == "automatic_fault"
            and body == proof["fault"]["summary"]
            and row["received_at"] == value["fault_summary_received_at"]
            for row, body in saved
        )
        or not any(
            row["phase"] == "automatic_recovery"
            and body == proof["recovery"]["summary"]
            and row["received_at"] == value["recovery_summary_received_at"]
            for row, body in saved
        )
    ):
        reject("HTTP_INVALID")
    screenshots = proof["screenshots"]
    _keys(
        screenshots, ("baseline.png", "fault.png", "frozen-recovery.png", "verified-recovery.png")
    )
    images = {}
    for name, expected in screenshots.items():
        image = file.with_name(name)
        raw, image_hash = _read(image, 8 * 1024 * 1024)
        if (
            not _hash(expected)
            or expected != image_hash
            or len(raw) < 24
            or raw[:8] != b"\x89PNG\r\n\x1a\n"
            or (int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big"))
            != PROJECTS[proof["project"]]
        ):
            reject("PROOF_INVALID")
        images[name] = {"path": str(image), "sha256": expected}
    return {
        "project": proof["project"],
        "path": str(file),
        "sha256": proof_hash,
        "client_width": width,
        "screenshots": images,
        "http": [
            {
                "path": str(file.with_name(row["body_file"])),
                "sha256": row["sha256"],
                "byte_length": row["byte_length"],
            }
            for row, _ in saved
        ],
    }


def verify_results(
    output,
    manifest,
    manifest_hash,
    *,
    api_ready_at,
    started_at,
    finished_at,
    runner_exit_code,
    runner_exit_confirmed,
    descendants_confirmed,
):
    """Replay exact saved DTOs/bytes, not a proof's self-reported success alone."""
    try:
        manifest = validate_manifest(manifest)
        output = Path(output)
        lower, upper, ready = _clock(started_at), _clock(finished_at), _clock(api_ready_at)
        if (
            not _under(output, ARTIFACTS)
            or not output.is_dir()
            or output.parent != Path(manifest["control_dir"])
            or not _hash(manifest_hash)
            or type(runner_exit_code) is not int
            or runner_exit_code != 0
            or runner_exit_confirmed is not True
            or descendants_confirmed is not True
            or not ready <= _clock(manifest["created_at"]) <= lower <= upper
            or upper - lower > timedelta(seconds=MAX_SECONDS)
        ):
            reject("RESULTS_INVALID")
        results, result_hash = _document(output / "playwright-results.json", MAX_RESULTS)
        stats = results.get("stats", {})
        if (
            any(
                type(stats.get(k)) is not int
                for k in ("expected", "unexpected", "flaky", "skipped")
            )
            or [stats[k] for k in ("expected", "unexpected", "flaky", "skipped")] != [4, 0, 0, 0]
            or results.get("errors") != []
            or not lower <= _clock(stats["startTime"]) <= upper
        ):
            reject("RESULTS_INVALID")
        tests, names = executor._tests(results.get("suites", [])), set()
        for item in tests:
            values = item.get("results", [])
            if (
                item.get("projectName") not in PROJECTS
                or item["projectName"] in names
                or item.get("expectedStatus") != "passed"
                or item.get("status") != "expected"
                or type(values) is not list
                or len(values) != 1
                or values[0].get("status") != "passed"
                or values[0].get("errors") != []
                or type(values[0].get("retry")) is not int
                or values[0]["retry"] != 0
                or not lower <= _clock(values[0]["startTime"]) <= upper
            ):
                reject("RESULTS_INVALID")
            names.add(item["projectName"])
        directory = output / "browser"
        files = sorted(directory.rglob("worker-alert-proof.json"))
        if names != set(PROJECTS) or len(files) != 4:
            reject("RESULTS_INVALID")
        proofs = []
        for file in files:
            if not _under(file, directory):
                reject("PATH_INVALID")
            proofs.append(_project(file, manifest, manifest_hash, lower, upper))
        if {item["project"] for item in proofs} != set(PROJECTS):
            reject("PROOF_INVALID")
        log = output / "browser.log"
        if not _under(log, output) or not log.is_file() or log.stat().st_size > MAX_LOG:
            reject("RESULTS_INVALID")
        return {
            "contract": RECEIPT_CONTRACT,
            "status": "passed",
            "manifest_sha256": manifest_hash,
            "api_ready_at": ready.isoformat(),
            "started_at": lower.isoformat(),
            "finished_at": upper.isoformat(),
            "runner_exit_code": 0,
            "runner_exit_confirmed": True,
            "descendants_confirmed": True,
            "witness": "original_job_executor_result",
            "projects": sorted(names),
            "proofs": sorted(proofs, key=lambda item: item["project"]),
            "results_sha256": result_hash,
            "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
        }
    except BrowserRejected:
        raise
    except Exception:
        reject("RESULTS_INVALID")


def _environment(manifest_path, digest, output):
    value = {
        key: os.environ[key]
        for key in (
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "LOCALAPPDATA",
            "APPDATA",
            "USERPROFILE",
        )
        if key in os.environ
    }
    value.update(dict.fromkeys(FLAGS, "1"))
    value.update(
        {
            MANIFEST_ENV: str(manifest_path),
            HASH_ENV: digest,
            OUTPUT_ENV: str(output / "browser"),
            RESULTS_ENV: str(output / "playwright-results.json"),
            "NO_COLOR": "1",
            "CI": "1",
        }
    )
    return value


class Runner:
    def __init__(self, output, manifest_path, manifest, digest, api_ready_at, timeout):
        self.output, self.manifest_path = output, manifest_path
        self.manifest, self.digest, self.api_ready_at = manifest, digest, api_ready_at
        self.started_at, self.finished_at = datetime.now(UTC), None
        self.timeout, self.exit_code, self.error, self.receipt = timeout, None, None, None
        self.deadline = time.monotonic() + timeout
        self.baselines = None
        command = [
            str(NODE),
            str(CLI),
            "test",
            "--config",
            str(CONFIG),
            "--workers=4",
            "--retries=0",
            f"--global-timeout={int((timeout - 10) * 1000)}",
        ]

        def execute():
            try:
                self.exit_code = executor._execute(
                    command,
                    _environment(manifest_path, digest, output),
                    output / "browser.log",
                    timeout,
                )
            except BaseException as error:
                self.error = error
            finally:
                self.finished_at = datetime.now(UTC)

        self.thread = threading.Thread(
            target=execute, name="owned-worker-alert-browser", daemon=True
        )
        self.thread.start()

    @property
    def done(self):
        return not self.thread.is_alive()

    def check(self):
        if self.error is not None:
            raise self.error
        if not self.thread.is_alive() and (type(self.exit_code) is not int or self.exit_code != 0):
            reject("PROCESS_FAILED")
        return self.thread.is_alive()

    def wait_baselines(self, timeout=30):
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            reject("TIMEOUT_INVALID")
        deadline = min(self.deadline, time.monotonic() + timeout)
        control = Path(self.manifest["control_dir"])
        while True:
            self.check()
            values = []
            for name in PROJECTS:
                file = control / f"browser-{name}-baseline.json"
                if not _under(file, control):
                    reject("PATH_INVALID")
                if not file.exists():
                    continue
                value, _ = _document(file, MAX_PROOF)
                _keys(
                    value,
                    ("contract", "project", "manifest_sha256", "at", "summary", "client_width"),
                )
                if (
                    value["contract"] != "worker-alert-browser-baseline/v1"
                    or value["project"] != name
                    or value["manifest_sha256"] != self.digest
                    or type(value["client_width"]) is not int
                    or not PROJECTS[name][0] - 32 <= value["client_width"] <= PROJECTS[name][0]
                ):
                    reject("BASELINE_INVALID")
                try:
                    page = _alerts(value["summary"], "active")
                except Exception:
                    reject("BASELINE_INVALID")
                if (
                    _fault(page, self.manifest)
                    or page.checked_at < self.started_at
                    or not _before_node(page.checked_at, value["at"])
                    or _clock(value["at"]) > datetime.now(UTC)
                ):
                    reject("BASELINE_INVALID")
                values.append(value)
            if len(values) == 4:
                if self.baselines is not None and self.baselines != values:
                    reject("BASELINE_INVALID")
                self.baselines = values
                return values
            if not self.thread.is_alive() or time.monotonic() >= deadline:
                reject("BASELINE_TIMEOUT")
            time.sleep(0.05)

    def finish(self):
        self.thread.join(max(0, self.deadline - time.monotonic()) + 1)
        if self.thread.is_alive():
            reject("CLEANUP_UNCONFIRMED")
        self.check()
        if self.receipt is not None:
            return self.receipt
        current, digest = _document(self.manifest_path, MAX_MANIFEST)
        if (
            current != self.manifest
            or digest != self.digest
            or asset_manifest() != self.manifest["assets"]
        ):
            reject("ASSETS_CHANGED")
        self.receipt = verify_results(
            self.output,
            self.manifest,
            self.digest,
            api_ready_at=self.api_ready_at,
            started_at=self.started_at,
            finished_at=self.finished_at,
            runner_exit_code=self.exit_code,
            runner_exit_confirmed=True,
            descendants_confirmed=True,
        )
        return self.receipt


@contextmanager
def owned_browser(output, manifest_path, api_ready_at, timeout=MAX_SECONDS):
    """Start four owned observers before the caller starts its own TEST Worker."""
    if any(os.environ.get(key) != "1" for key in FLAGS):
        reject("OPT_IN_REQUIRED")
    runner = None
    try:
        output, manifest_path = Path(output), Path(manifest_path)
        if (
            not _under(output, ARTIFACTS)
            or output.exists()
            or not _under(manifest_path, ARTIFACTS)
            or not manifest_path.is_file()
            or output.parent != manifest_path.parent
        ):
            reject("PATH_INVALID")
        if (
            type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 15 <= timeout <= MAX_SECONDS
        ):
            reject("TIMEOUT_INVALID")
        manifest, digest = _document(manifest_path, MAX_MANIFEST)
        validate_manifest(manifest)
        at = datetime.now(UTC)
        if (
            Path(manifest["control_dir"]) != manifest_path.parent
            or not _clock(api_ready_at) <= _clock(manifest["created_at"]) <= at
            or at - _clock(manifest["created_at"]) > timedelta(seconds=300)
        ):
            reject("MANIFEST_INVALID")
        if asset_manifest() != manifest["assets"]:
            reject("ASSETS_CHANGED")
        if sys.platform != "win32" or any(
            not file.is_file() or file.is_symlink() or file.is_junction()
            for file in (NODE, CLI, CONFIG)
        ):
            reject("INTERPRETER_INVALID")
        output.mkdir()
        runner = Runner(output, manifest_path, manifest, digest, api_ready_at, timeout)
        yield runner
    except BaseException as original:
        if runner is not None:
            try:
                runner.finish()
            except BaseException as cleanup:
                if cleanup is not original and getattr(cleanup, "code", None) in PRESERVE_ERRORS:
                    raise BaseExceptionGroup(
                        "Owned browser body failed with unconfirmed cleanup", [original, cleanup]
                    ) from None
                original.add_note(
                    "Owned browser outcome: " + getattr(cleanup, "code", "UNCONFIRMED")
                )
        raise
    else:
        runner.finish()


def revalidate_saved(output, manifest_path, receipt):
    """Read-only replay after all original resources stopped; no runner launch."""
    try:
        manifest_path = Path(manifest_path)
        if not _under(manifest_path, ARTIFACTS):
            reject("PATH_INVALID")
        manifest, digest = _document(manifest_path, MAX_MANIFEST)
        if (
            receipt.get("contract") != RECEIPT_CONTRACT
            or receipt.get("witness") != "original_job_executor_result"
        ):
            reject("RESULTS_INVALID")
        if digest != receipt["manifest_sha256"] or asset_manifest() != manifest["assets"]:
            reject("ASSETS_CHANGED")
        replayed = verify_results(
            output,
            manifest,
            digest,
            **{
                key: receipt[key]
                for key in (
                    "api_ready_at",
                    "started_at",
                    "finished_at",
                    "runner_exit_code",
                    "runner_exit_confirmed",
                    "descendants_confirmed",
                )
            },
        )
        if replayed != receipt:
            reject("RESULTS_INVALID")
        return replayed
    except BrowserRejected:
        raise
    except Exception:
        reject("RESULTS_INVALID")
