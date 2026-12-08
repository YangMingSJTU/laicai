"""Fixed opt-in Playwright runner and completed-result oracle; no DB access.

The caller owns the normal API and its database. This module owns only one new
artifact directory and a Windows job containing its fixed Node/Chromium tree.
Importing never reads artifacts, opens sockets, or starts a child.
"""

import ctypes
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from datetime import UTC, datetime, timedelta
from pathlib import Path

from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus
from laicai.platform.incident_schemas import IncidentPage, IncidentRow
from laicai.platform.incident_timeline_schemas import TimelinePage

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
ARTIFACTS = ROOT / "artifacts"
NODE = Path("C:/Program Files/nodejs/node.exe")
CLI = FRONTEND / "node_modules/@playwright/test/cli.js"
CONFIG = FRONTEND / "playwright.api-monitor-live.config.ts"
CONTRACT = "current-api-monitor-browser/v1"
PROOF_CONTRACT = "current-api-monitor-browser-proof/v1"
HTTP_CONTRACT = "current-api-monitor-browser-http/v1"
ORIGIN = "http://127.0.0.1:8044"
HEAD = "0048_stock_share_evidence"
FLAGS = ("LAICAI_API_MONITOR_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
MANIFEST_ENV = "LAICAI_API_MONITOR_BROWSER_MANIFEST"
HASH_ENV = "LAICAI_API_MONITOR_BROWSER_MANIFEST_SHA256"
OUTPUT_ENV = "LAICAI_API_MONITOR_BROWSER_OUTPUT"
RESULTS_ENV = "LAICAI_API_MONITOR_BROWSER_RESULTS"
PROJECTS = {
    "desktop": (1440, 900),
    "tablet": (1024, 768),
    "mobile": (390, 844),
    "engineering-305": (305, 844),
}
MAX_MANIFEST = 256 * 1024
MAX_RESULTS = 4 * 1024 * 1024
MAX_PROOF = 32 * 1024
MAX_HTTP = 512 * 1024
MAX_LOG = 1024 * 1024
MAX_SECONDS = 120
CLEANUP_SECONDS = 5
PRESERVE_ERRORS = frozenset({"CURRENT_API_MONITOR_BROWSER_CLEANUP_UNCONFIRMED"})
ERROR_CODES = PRESERVE_ERRORS | frozenset(
    "CURRENT_API_MONITOR_BROWSER_" + x
    for x in (
        "OPT_IN_REQUIRED",
        "PATH_INVALID",
        "MANIFEST_INVALID",
        "ASSETS_CHANGED",
        "INTERPRETER_INVALID",
        "TIMEOUT_INVALID",
        "PROCESS_START_FAILED",
        "PROCESS_FAILED",
        "PROCESS_TIMEOUT",
        "LOG_OVERFLOW",
        "RESULTS_INVALID",
        "PROOF_INVALID",
        "HTTP_PROOF_INVALID",
    )
)
HASH = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
STATES = {"recorded", "source_unavailable", "delivery_pending"}


class BrowserRejected(ValueError):
    def __init__(self, code):
        self.code = code if code in ERROR_CODES else "CURRENT_API_MONITOR_BROWSER_RESULTS_INVALID"
        super().__init__(self.code)


def reject(suffix):
    raise BrowserRejected("CURRENT_API_MONITOR_BROWSER_" + suffix)


def _require():
    if any(os.environ.get(key) != "1" for key in FLAGS):
        reject("OPT_IN_REQUIRED")


def _clock(value):
    if type(value) is str:
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if type(value) is not datetime or value.utcoffset() != timedelta(0):
        reject("MANIFEST_INVALID")
    return value.astimezone(UTC)


def _hash(value):
    return type(value) is str and HASH.fullmatch(value) is not None


def _positive(value):
    return type(value) is int and 0 < value <= 9007199254740991


def _pairs(items):
    value = {}
    for key, item in items:
        if key in value:
            raise ValueError
        value[key] = item
    return value


def _constant(_value):
    raise ValueError


def _under(path, root):
    return (
        (type(path) is Path or isinstance(path, Path))
        and path.is_absolute()
        and path != root
        and path.is_relative_to(root)
        and ".." not in path.parts
        and all(
            not parent.is_symlink() and not parent.is_junction() for parent in (path, *path.parents)
        )
    )


def _document(path, maximum):
    try:
        if not path.is_file() or not 0 < path.stat().st_size <= maximum:
            raise ValueError
        with path.open("rb") as source:
            raw = source.read(maximum + 1)
        if not raw or len(raw) > maximum:
            raise ValueError
        value = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)
        if type(value) is not dict:
            raise ValueError
        return value, hashlib.sha256(raw).hexdigest()
    except Exception:
        reject("MANIFEST_INVALID")


def asset_manifest():
    directory = FRONTEND / "dist"
    try:
        files = sorted(item for item in directory.rglob("*") if item.is_file())
        if not files or len(files) > 128 or not (directory / "index.html").is_file():
            raise ValueError
        result, total = {}, 0
        for file in files:
            if not _under(file, directory) or file.stat().st_size > 8 * 1024 * 1024:
                raise ValueError
            raw = file.read_bytes()
            total += len(raw)
            if total > 64 * 1024 * 1024:
                raise ValueError
            result[file.relative_to(directory).as_posix()] = hashlib.sha256(raw).hexdigest()
        return result
    except Exception:
        reject("ASSETS_CHANGED")


def validate_manifest(value):
    """Pure exact public anchors. No source/DB/HTTP or private commitment replay."""
    try:
        if (
            type(value) is not dict
            or set(value)
            != {
                "contract",
                "schema_revision",
                "api_origin",
                "created_at",
                "assets",
                "source",
                "incident",
                "monitor",
            }
            or value["contract"] != CONTRACT
            or value["schema_revision"] != HEAD
            or value["api_origin"] != ORIGIN
        ):
            raise ValueError
        created = _clock(value["created_at"])
        source, assets = value["source"], value["assets"]
        if (
            type(source) is not dict
            or set(source) != {"id", "source_fingerprint", "captured_at"}
            or (not _positive(source["id"]) or not _hash(source["source_fingerprint"]))
        ):
            raise ValueError
        if (
            type(assets) is not dict
            or not 1 <= len(assets) <= 128
            or "index.html" not in assets
            or any(
                type(name) is not str
                or not re.fullmatch(r"(?:assets/[A-Za-z0-9._-]+|index\.html|[A-Za-z0-9._-]+)", name)
                or ".." in name
                or not _hash(digest)
                for name, digest in assets.items()
            )
        ):
            raise ValueError
        row = IncidentRow.model_validate(value["incident"])
        status = IncidentMonitorStatus.model_validate(value["monitor"])
        evidence = row.snapshot.task_transition
        original = evidence.source if evidence is not None else None
        if (
            evidence is None
            or row.snapshot.contract != "platform-task-transition/v1"
            or original.source_relation != "research_runs"
            or original.after.status != "blocked"
            or original.after.reason_code != "SOURCE_NOT_VERIFIED"
            or original.after.data_mode != "fixture"
            or not original.after.instrument_id.startswith("TEST:")
            or original.operation != "insert"
            or original.before is not None
            or original.id != source["id"]
            or evidence.source_fingerprint != source["source_fingerprint"]
            or original.captured_at != _clock(source["captured_at"])
            or evidence.assessment != "fault"
            or row.state != "open"
            or row.acknowledgement is not None
            or row.binding.source_scope != "fixture"
            or row.binding.source_key != "market_research"
            or status.scope != "fixture"
            or not status.enabled
            or status.state not in STATES
            or status.attempt is None
            or status.last_commit is None
            or status.attempt.cycle != status.last_commit.cycle
            or status.last_commit.cycle < 2
            or status.attempt.outcome != status.state
            or status.attempt.started_at is None
            or status.attempt.finished_at is None
            or not original.captured_at
            <= status.attempt.started_at
            <= row.detected_at
            <= row.recorded_at
            <= status.attempt.finished_at
            <= status.last_commit.confirmed_at
            <= status.checked_at
            <= created
        ):
            raise ValueError
        return value
    except BrowserRejected:
        raise
    except Exception:
        reject("MANIFEST_INVALID")


def build_manifest(*, incident, monitor, source, created_at, assets):
    return validate_manifest(
        {
            "contract": CONTRACT,
            "schema_revision": HEAD,
            "api_origin": ORIGIN,
            "created_at": created_at,
            "assets": assets,
            "source": source,
            "incident": incident,
            "monitor": monitor,
        }
    )


def _tests(suites):
    pending, found, visits = list(suites), [], 0
    while pending:
        item = pending.pop()
        visits += 1
        if visits > 32 or type(item) is not dict or type(item.get("suites", [])) is not list:
            reject("RESULTS_INVALID")
        pending.extend(item.get("suites", []))
        specs = item.get("specs", [])
        if type(specs) is not list:
            reject("RESULTS_INVALID")
        for spec in specs:
            if (
                type(spec) is not dict
                or spec.get("ok") is not True
                or type(spec.get("tests")) is not list
            ):
                reject("RESULTS_INVALID")
            found.extend(spec["tests"])
        if len(found) > 4:
            reject("RESULTS_INVALID")
    return found


def _fresh_monitor(raw, expected):
    status = IncidentMonitorStatus.model_validate(raw)
    anchor = IncidentMonitorStatus.model_validate(expected)
    if (
        status.scope != "fixture"
        or not status.enabled
        or status.state not in STATES
        or status.observer_context != anchor.observer_context
        or status.process_started_at != anchor.process_started_at
        or status.attempt is None
        or status.last_commit is None
        or status.last_commit.cycle < anchor.last_commit.cycle
        or status.attempt.cycle != status.last_commit.cycle
        or status.attempt.outcome != status.state
        or status.last_commit.confirmed_at < anchor.last_commit.confirmed_at
    ):
        reject("HTTP_PROOF_INVALID")
    return status


def _http(value, manifest):
    if (
        type(value) is not dict
        or set(value) != {"contract", "monitor", "incidents", "timeline"}
        or value["contract"] != HTTP_CONTRACT
    ):
        reject("HTTP_PROOF_INVALID")
    monitor = _fresh_monitor(value["monitor"], manifest["monitor"])
    page = IncidentPage.model_validate(value["incidents"])
    target = IncidentRow.model_validate(manifest["incident"])
    timeline = TimelinePage.model_validate(value["timeline"])
    rows = [row for row in page.items if row.incident_id == target.incident_id]
    if (
        page.scope != "fixture"
        or len(rows) != 1
        or rows[0] != target
        or timeline.scope != "fixture"
        or timeline.incident_id != target.incident_id
        or timeline.head_event_id != target.event_id
        or timeline.watermark != page.watermark
        or timeline.items[0].record != target
        or timeline.next_cursor is not None
        or timeline.total_events != 1
        or len(timeline.items) != 1
        or timeline.items[0].event_type != "observed"
        or _clock(page.checked_at) < _clock(manifest["created_at"])
        or _clock(timeline.checked_at) < _clock(manifest["created_at"])
    ):
        reject("HTTP_PROOF_INVALID")
    return monitor, page, timeline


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
    """Reject skips, copied partial files and unsuccessful process cleanup."""
    try:
        manifest = validate_manifest(manifest)
        output = Path(output)
        lower, upper = _clock(started_at), _clock(finished_at)
        ready = _clock(api_ready_at)
        if (
            not _under(output, ARTIFACTS)
            or not output.is_dir()
            or not _hash(manifest_hash)
            or type(runner_exit_code) is not int
            or runner_exit_code != 0
            or runner_exit_confirmed is not True
            or descendants_confirmed is not True
            or not ready <= _clock(manifest["created_at"]) <= lower <= upper
            or upper - lower > timedelta(seconds=MAX_SECONDS)
        ):
            reject("RESULTS_INVALID")
        results_path = output / "playwright-results.json"
        if not _under(results_path, output):
            reject("PATH_INVALID")
        result, results_hash = _document(results_path, MAX_RESULTS)
        stats = result.get("stats", {})
        if (
            type(stats) is not dict
            or any(
                type(stats.get(k)) is not int
                for k in ("expected", "unexpected", "flaky", "skipped")
            )
            or (
                [stats[k] for k in ("expected", "unexpected", "flaky", "skipped")] != [4, 0, 0, 0]
                or result.get("errors") != []
                or not lower <= _clock(stats["startTime"]) <= upper
            )
        ):
            reject("RESULTS_INVALID")
        tests, names = _tests(result.get("suites", [])), set()
        for test in tests:
            if (
                type(test) is not dict
                or test.get("projectName") not in PROJECTS
                or test["projectName"] in names
                or test.get("expectedStatus") != "passed"
                or test.get("status") != "expected"
                or type(test.get("results")) is not list
                or len(test["results"]) != 1
                or test["results"][0].get("status") != "passed"
                or test["results"][0].get("errors") != []
                or type(test["results"][0].get("retry")) is not int
                or test["results"][0]["retry"] != 0
                or not lower <= _clock(test["results"][0]["startTime"]) <= upper
            ):
                reject("RESULTS_INVALID")
            names.add(test["projectName"])
        if names != set(PROJECTS):
            reject("RESULTS_INVALID")
        directory = output / "browser"
        files = list(directory.rglob("monitor-proof.json"))
        if len(files) != 4:
            reject("PROOF_INVALID")
        proofs, seen = [], set()
        for file in files:
            if not _under(file, directory):
                reject("PATH_INVALID")
            proof, digest = _document(file, MAX_PROOF)
            if set(proof) != {
                "contract",
                "project",
                "manifest_sha256",
                "incident_id",
                "event_id",
                "source_id",
                "source_fingerprint",
                "observer_context",
                "monitor_cycle",
                "client_width",
                "layout_checked",
                "started_at",
                "finished_at",
                "http_sha256",
                "screenshots",
            } or (
                proof["contract"] != PROOF_CONTRACT
                or proof["project"] not in PROJECTS
                or proof["project"] in seen
                or proof["manifest_sha256"] != manifest_hash
                or proof["incident_id"] != manifest["incident"]["incident_id"]
                or proof["event_id"] != manifest["incident"]["event_id"]
                or not _positive(proof["source_id"])
                or proof["source_id"] != manifest["source"]["id"]
                or proof["source_fingerprint"] != manifest["source"]["source_fingerprint"]
                or proof["observer_context"] != manifest["monitor"]["observer_context"]
                or not _positive(proof["monitor_cycle"])
                or proof["monitor_cycle"] < manifest["monitor"]["last_commit"]["cycle"]
                or type(proof["client_width"]) is not int
                or not PROJECTS[proof["project"]][0] - 32
                <= proof["client_width"]
                <= PROJECTS[proof["project"]][0]
                or proof["layout_checked"] is not True
                or not lower <= _clock(proof["started_at"]) <= _clock(proof["finished_at"]) <= upper
            ):
                reject("PROOF_INVALID")
            http_path = file.with_name("http-proof.json")
            if not _under(http_path, directory):
                reject("PATH_INVALID")
            raw_http, http_hash = _document(http_path, MAX_HTTP)
            monitor, page, timeline = _http(raw_http, manifest)
            if (
                proof["http_sha256"] != http_hash
                or proof["monitor_cycle"] != monitor.last_commit.cycle
                or not _clock(proof["started_at"])
                <= monitor.checked_at
                <= page.checked_at
                <= timeline.checked_at
                <= _clock(proof["finished_at"])
            ):
                reject("HTTP_PROOF_INVALID")
            screenshots = proof["screenshots"]
            if type(screenshots) is not dict or set(screenshots) != {
                "summary.png",
                "details.png",
                "timeline.png",
            }:
                reject("PROOF_INVALID")
            images = {}
            for name, expected in screenshots.items():
                image = file.with_name(name)
                if (
                    not _under(image, directory)
                    or not image.is_file()
                    or not 24 <= image.stat().st_size <= 8 * 1024 * 1024
                ):
                    reject("PROOF_INVALID")
                raw = image.read_bytes()
                if (
                    raw[:8] != b"\x89PNG\r\n\x1a\n"
                    or (int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big"))
                    != PROJECTS[proof["project"]]
                    or hashlib.sha256(raw).hexdigest() != expected
                ):
                    reject("PROOF_INVALID")
                images[name] = {"path": str(image), "sha256": expected}
            seen.add(proof["project"])
            proofs.append(
                {
                    "project": proof["project"],
                    "path": str(file),
                    "sha256": digest,
                    "client_width": proof["client_width"],
                    "http_sha256": http_hash,
                    "screenshots": images,
                }
            )
        return {
            "status": "passed",
            "manifest_sha256": manifest_hash,
            "results_sha256": results_hash,
            "projects": sorted(names),
            "proofs": sorted(proofs, key=lambda item: item["project"]),
            "runner_exit_code": 0,
            "runner_exit_confirmed": True,
            "descendants_confirmed": True,
        }
    except BrowserRejected:
        raise
    except Exception:
        reject("RESULTS_INVALID")


# Standard Win32 job structures. No DLL or kernel handle is loaded until opt-in run.
class _Limits(ctypes.Structure):
    _fields_ = [
        ("user", ctypes.c_int64),
        ("kernel", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("min_ws", ctypes.c_size_t),
        ("max_ws", ctypes.c_size_t),
        ("active", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class _IO(ctypes.Structure):
    _fields_ = [
        (key, ctypes.c_uint64)
        for key in (
            "read_ops",
            "write_ops",
            "other_ops",
            "read_bytes",
            "write_bytes",
            "other_bytes",
        )
    ]


class _Extended(ctypes.Structure):
    _fields_ = [
        ("basic", _Limits),
        ("io", _IO),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peak_process", ctypes.c_size_t),
        ("peak_job", ctypes.c_size_t),
    ]


class _Accounting(ctypes.Structure):
    _fields_ = [
        (key, ctypes.c_int64) for key in ("user", "kernel", "period_user", "period_kernel")
    ] + [(key, wintypes.DWORD) for key in ("faults", "total", "active", "terminated")]


class _Job:
    def __init__(self):
        if sys.platform != "win32":
            reject("INTERPRETER_INVALID")
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        api = self.api
        api.CreateJobObjectW.argtypes, api.CreateJobObjectW.restype = (
            (ctypes.c_void_p, wintypes.LPCWSTR),
            wintypes.HANDLE,
        )
        api.SetInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        )
        api.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        api.QueryInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_void_p,
        )
        api.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        api.CloseHandle.argtypes = (wintypes.HANDLE,)
        api.ResumeThread.argtypes, api.ResumeThread.restype = (wintypes.HANDLE,), wintypes.DWORD
        self.handle = api.CreateJobObjectW(None, None)
        if not self.handle:
            reject("PROCESS_START_FAILED")
        value = _Extended()
        value.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not api.SetInformationJobObject(
            self.handle, 9, ctypes.byref(value), ctypes.sizeof(value)
        ):
            self.close()
            reject("PROCESS_START_FAILED")

    def assign(self, process):
        if not self.api.AssignProcessToJobObject(self.handle, process.handle):
            reject("PROCESS_START_FAILED")

    def resume(self, process):
        if self.api.ResumeThread(process.thread) != 1:
            reject("PROCESS_START_FAILED")
        process.close_thread()

    def active(self):
        value = _Accounting()
        if not self.api.QueryInformationJobObject(
            self.handle, 1, ctypes.byref(value), ctypes.sizeof(value), None
        ):
            reject("CLEANUP_UNCONFIRMED")
        return value.active

    def terminate(self):
        if not self.api.TerminateJobObject(self.handle, 1):
            reject("CLEANUP_UNCONFIRMED")

    def close(self):
        if self.handle:
            handle, self.handle = self.handle, None
            if not self.api.CloseHandle(handle):
                reject("CLEANUP_UNCONFIRMED")


class _Process:
    def __init__(self, handle, thread, pid, stdout, api):
        self.handle, self.thread, self.pid, self.stdout, self.api = handle, thread, pid, stdout, api

    def poll(self):
        return (
            self.api.GetExitCodeProcess(self.handle)
            if self.api.WaitForSingleObject(self.handle, 0) == 0
            else None
        )

    def wait(self, timeout):
        if self.api.WaitForSingleObject(self.handle, max(0, min(5000, int(timeout * 1000)))) != 0:
            raise TimeoutError
        return self.api.GetExitCodeProcess(self.handle)

    def terminate(self):
        self.api.TerminateProcess(self.handle, 1)

    def close_thread(self):
        if self.thread is not None:
            self.api.CloseHandle(self.thread)
            self.thread = None

    def close(self):
        self.close_thread()
        if self.handle is not None:
            self.api.CloseHandle(self.handle)
            self.handle = None


def _spawn_suspended(command, environment):
    import _winapi
    import msvcrt

    read_fd, write_fd = os.pipe()
    null, process = None, None
    handle = thread = None
    try:
        null = open(os.devnull, "rb")
        write_handle, input_handle = (
            msvcrt.get_osfhandle(write_fd),
            msvcrt.get_osfhandle(null.fileno()),
        )
        os.set_handle_inheritable(write_handle, True)
        os.set_handle_inheritable(input_handle, True)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags = subprocess.STARTF_USESTDHANDLES
        startup.hStdInput, startup.hStdOutput, startup.hStdError = (
            input_handle,
            write_handle,
            write_handle,
        )
        startup.lpAttributeList = {"handle_list": [input_handle, write_handle]}
        handle, thread, pid, _tid = _winapi.CreateProcess(
            command[0],
            subprocess.list2cmdline(command),
            None,
            None,
            True,
            subprocess.CREATE_NO_WINDOW | 0x4,
            environment,
            str(FRONTEND),
            startup,
        )
        stream = os.fdopen(read_fd, "rb", buffering=0)
        read_fd = None
        process = _Process(handle, thread, pid, stream, _winapi)
        return process
    except BaseException:
        if handle is not None:
            try:
                _winapi.TerminateProcess(handle, 1)
                if _winapi.WaitForSingleObject(handle, 5000) != 0:
                    reject("CLEANUP_UNCONFIRMED")
            finally:
                if thread is not None:
                    _winapi.CloseHandle(thread)
                _winapi.CloseHandle(handle)
        raise
    finally:
        os.close(write_fd)
        if read_fd is not None:
            os.close(read_fd)
        if null is not None:
            null.close()


def _environment(manifest_path, digest, output):
    # No inherited DB/PG, proxies, Node preloads, npm config or arbitrary entries.
    env = {
        key: os.environ[key]
        for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE")
        if key in os.environ
    }
    env.update(dict.fromkeys(FLAGS, "1"))
    env.update(
        {
            MANIFEST_ENV: str(manifest_path),
            HASH_ENV: digest,
            OUTPUT_ENV: str(output / "browser"),
            RESULTS_ENV: str(output / "playwright-results.json"),
            "NO_COLOR": "1",
            "CI": "1",
        }
    )
    return env


def _execute(command, environment, logfile, timeout):
    process = job = reader = log = None
    failure, overflow = None, threading.Event()
    deadline = time.monotonic() + timeout
    work_deadline = deadline - CLEANUP_SECONDS
    exit_code = None
    cleaned = True
    try:
        log = logfile.open("xb")
        job = _Job()
        process = _spawn_suspended(command, environment)

        def read_output():
            total = 0
            try:
                while data := process.stdout.read(8192):
                    total += len(data)
                    if total > MAX_LOG:
                        overflow.set()
                        return
                    log.write(data)
                log.flush()
            except BaseException:
                overflow.set()

        reader = threading.Thread(target=read_output, name="owned-monitor-browser-log", daemon=True)
        reader.start()
        job.assign(process)
        job.resume(process)
        while True:
            if overflow.is_set():
                reject("LOG_OVERFLOW")
            exit_code = process.poll()
            if exit_code is not None:
                break
            if time.monotonic() >= work_deadline:
                reject("PROCESS_TIMEOUT")
            time.sleep(0.02)
        if exit_code != 0:
            reject("PROCESS_FAILED")
        while job.active():
            if time.monotonic() >= work_deadline:
                reject("CLEANUP_UNCONFIRMED")
            time.sleep(0.02)
    except BrowserRejected as error:
        failure = error
    except BaseException:
        failure = BrowserRejected("CURRENT_API_MONITOR_BROWSER_PROCESS_START_FAILED")
    finally:
        try:
            # A direct Node exit does not prove its Chromium descendants stopped.
            if job is not None and job.active():
                job.terminate()
            if process is not None and process.poll() is None:
                process.terminate()  # Own direct child also covers an assignment failure.
            if process is not None:
                exit_code = process.wait(max(0, deadline - time.monotonic()))
            if job is not None:
                while job.active():
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    time.sleep(0.01)
        except BaseException:
            cleaned = False
        try:
            if reader is not None:
                reader.join(max(0, deadline - time.monotonic()))
                if reader.is_alive():
                    cleaned = False
            if reader is None or not reader.is_alive():
                if process is not None:
                    process.stdout.close()
                if log is not None:
                    log.close()
            if job is not None:
                job.close()
            if process is not None:
                process.close()
        except BaseException:
            cleaned = False
    if not cleaned:
        reject("CLEANUP_UNCONFIRMED")
    if failure is not None:
        raise failure
    if overflow.is_set():
        reject("LOG_OVERFLOW")
    return exit_code


def run_browser(output, manifest_path, *, api_ready_at, timeout=MAX_SECONDS):
    """Only launch the pinned runner after explicit opt-in; API stays caller-owned."""
    _require()
    try:
        output, path = Path(output), Path(manifest_path)
        if (
            not _under(path, ARTIFACTS)
            or not path.is_file()
            or not _under(output, ARTIFACTS)
            or output.exists()
            or output.parent != path.parent
        ):
            reject("PATH_INVALID")
        if (
            type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 15 <= timeout <= MAX_SECONDS
        ):
            reject("TIMEOUT_INVALID")
        manifest, digest = _document(path, MAX_MANIFEST)
        validate_manifest(manifest)
        now = datetime.now(UTC)
        if not _clock(api_ready_at) <= _clock(manifest["created_at"]) <= now or now - _clock(
            manifest["created_at"]
        ) > timedelta(seconds=300):
            reject("MANIFEST_INVALID")
        if asset_manifest() != manifest["assets"]:
            reject("ASSETS_CHANGED")
        if (
            sys.platform != "win32"
            or not NODE.is_file()
            or NODE.is_symlink()
            or NODE.is_junction()
            or not CLI.is_file()
            or not CONFIG.is_file()
        ):
            reject("INTERPRETER_INVALID")
        output.mkdir()
        environment = _environment(path, digest, output)
        command = [
            str(NODE),
            str(CLI),
            "test",
            "--config",
            str(CONFIG),
            "--workers=1",
            "--retries=0",
            f"--global-timeout={int((timeout - 10) * 1000)}",
        ]
        started = datetime.now(UTC)
        exit_code = _execute(command, environment, output / "browser.log", timeout)
        finished = datetime.now(UTC)
        if asset_manifest() != manifest["assets"]:
            reject("ASSETS_CHANGED")
        return verify_results(
            output,
            manifest,
            digest,
            api_ready_at=api_ready_at,
            started_at=started,
            finished_at=finished,
            runner_exit_code=exit_code,
            runner_exit_confirmed=True,
            descendants_confirmed=True,
        )
    except BrowserRejected:
        raise
    except Exception:
        reject("RESULTS_INVALID")
