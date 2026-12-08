"""Bounded real TEST down-cross orchestration; --help/no --run is inert.

The existing owner driver alone starts/stops its TEST services and writes its
precommitted rules. This wrapper only launches that driver and the frozen live
browser reader. It never creates a database, edits a quote/clock/threshold, sends
an API command, or kills a process. Caller must collect this wrapper's real exit.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "scripts/verify_tencent_monitor_live.py"
BROWSER = ROOT / "scripts/verify_live_monitor_stage_browser.mjs"
PYTHON = ROOT / "backend/.venv/Scripts/python.exe"
INPUTS = (
    DRIVER,
    BROWSER,
    ROOT / "scripts/verify_local_real_monitor_browser.mjs",
    ROOT / "frontend/src/monitor/monitor-contract.ts",
)
STAGES = ("fresh", "candidate", "expired")
MANIFEST_NAMES = {
    "fresh": "browser-fresh-manifest.json",
    "candidate": "browser-reminder-manifest.json",
    "expired": "browser-expired-manifest.json",
}
MANIFEST_KEYS = {
    "contract",
    "stage",
    "run_id",
    "local_url",
    "snapshot_file",
    "snapshot_sha256",
    "expected_source_id",
    "event_ids",
    "expected_instrument_ids",
    "created_at",
}
OUTER_SECONDS = 1500
NODE_SECONDS = 90
_RETAINED = []


class Unconfirmed(ValueError):
    def __init__(self, code="BELOW_ORCHESTRATION_UNCONFIRMED"):
        self.code = code
        super().__init__(code)


def require(value, code="BELOW_ORCHESTRATION_UNCONFIRMED"):
    if not value:
        raise Unconfirmed(code)


def now():
    return datetime.now(UTC)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def instant(value):
    require(type(value) is str and len(value) <= 32)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(parsed.utcoffset() == timedelta(0))
    return parsed


def path(value):
    target = Path(value)
    require(target.is_absolute())
    require(not any(p.is_symlink() or p.is_junction() for p in (target, *target.parents)))
    return target.absolute()


def read(file, cap=4 * 1024 * 1024):
    file = path(file)
    info = file.stat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= cap)
    with file.open("rb") as stream:
        raw = stream.read(cap + 1)
    later = file.stat()
    require(
        (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink)
        == (later.st_dev, later.st_ino, later.st_size, later.st_mtime_ns, later.st_nlink)
    )
    require(len(raw) == info.st_size)
    return raw


def json_value(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            require(key not in value)
            value[key] = item
        return value

    def invalid(_item):
        raise Unconfirmed()

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)


def json_read(file, cap=4 * 1024 * 1024):
    raw = read(file, cap)
    return json_value(raw), digest(raw)


def write(file, value):
    raw = value if type(value) is bytes else encode(value)
    with file.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return digest(raw)


def source_seals():
    return {str(file): digest(read(file)) for file in INPUTS}


def admit_seals(expected):
    require(source_seals() == expected, "FROZEN_TOOL_CHANGED")


def options(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--static-dir", type=Path)
    args = parser.parse_args(argv)
    if not args.run:
        parser.print_help()
        return None
    require(all(value is not None for value in (args.root, args.output, args.static_dir)))
    return args


def preflight(args):
    require(os.name == "nt", "WINDOWS_TEST_ONLY")
    root, output, static = path(args.root), path(args.output), path(args.static_dir)
    allowed = path(Path(os.environ["LOCALAPPDATA"]) / "LaicaiMonitorTests")
    require(root.parent == allowed and re.fullmatch(r"[0-9a-f]{32}", root.name))
    require(output.is_relative_to(ROOT / "artifacts") and output != ROOT / "artifacts")
    require(not output.exists() and output.parent.is_dir())
    require(
        (static / "index.html").is_file() and not (static / "public-monitor-config.json").exists()
    )
    require(not any((root / name).exists() for name in ("active.json", "running.lock", "runs")))
    profile, _ = json_read(root / "profile.json")
    require(profile["contract"] == "monitor-runtime-profile/v2")
    require(profile["relay"]["provider"] == "tencent")
    require(path(profile["static_dir"]) == static)
    node = shutil.which("node.exe")
    require(node is not None)
    return root, output, static, path(node)


class JsonTail:
    """Read complete original flushed stdout lines, never wait for inherited pipe EOF."""

    def __init__(self, file):
        self.file, self.offset, self.pending = file, 0, b""

    def poll(self):
        require(self.file.stat().st_size <= 4 * 1024 * 1024, "DRIVER_STDOUT_CAP")
        with self.file.open("rb") as stream:
            stream.seek(self.offset)
            raw = stream.read(65536)
        self.offset += len(raw)
        self.pending += raw
        require(len(self.pending) <= 65536, "DRIVER_STDOUT_LINE_CAP")
        lines = self.pending.split(b"\n")
        self.pending = lines.pop()
        result = []
        for line in lines:
            if line.strip():
                value = json_value(line)
                require(type(value) is dict, "DRIVER_STDOUT_INVALID")
                result.append((value, digest(line)))
        return result


def admit_case(root, candidate):
    candidate = path(candidate)
    require(candidate.parent == root / "live-source-acceptance")
    require(re.fullmatch(r"[0-9a-f]{32}", candidate.name))
    return candidate


def admit_manifest(file, root, stage, started_at, previous=None):
    file = path(file)
    case = admit_case(root, file.parent)
    require(file.name == MANIFEST_NAMES[stage])
    value, sha = json_read(file, 32768)
    require(set(value) == MANIFEST_KEYS)
    require(value["contract"] == "tencent-live-browser-stage/v1" and value["stage"] == stage)
    require(type(value["run_id"]) is str and re.fullmatch(r"[0-9a-f]{32}", value["run_id"]))
    require(instant(started_at) <= instant(value["created_at"]) <= now())
    local = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{3,4})", value["local_url"])
    require(local is not None and 1024 <= int(local[1]) <= 65535)
    require(value["expected_source_id"] == "tencent-local-monitor-v1")
    require(set(value["expected_instrument_ids"]) == {"ETF:SH.510300", "STOCK:SH.600519"})
    snapshot_file = path(value["snapshot_file"])
    require(snapshot_file.parent == case)
    snapshot_raw = read(snapshot_file, 512 * 1024)
    require(digest(snapshot_raw) == value["snapshot_sha256"])
    snapshot, _ = json_read(snapshot_file, 512 * 1024)
    ids = value["event_ids"]
    require(type(ids) is list and len(ids) == len(set(ids)) <= 50)
    require(
        all(type(identity) is str and re.fullmatch(r"[0-9a-f]{64}", identity) for identity in ids)
    )
    require(not ids if stage == "fresh" else bool(ids))
    selected = {row["id"]: row for row in snapshot["alerts"] if row["id"] in ids}
    require(set(selected) == set(ids))
    require(
        all(row["direction"] == "cross_below" for row in selected.values()),
        "TARGET_BELOW_NOT_OBSERVED",
    )
    if previous is not None:
        require(previous["case"] == case and previous["value"]["run_id"] == value["run_id"])
        require(previous["value"]["local_url"] == value["local_url"])
        if stage == "expired":
            require(previous["value"]["stage"] == "candidate")
            require(previous["value"]["event_ids"] == ids)
    return {"file": file, "case": case, "value": value, "sha256": sha}


def validate_proof(file, manifest, exit_code, static):
    require(type(exit_code) is int and exit_code == 0, "BROWSER_EXIT_UNCONFIRMED")
    proof, sha = json_read(file)
    expected = manifest["value"]
    require(proof["contract"] == "live-monitor-stage-browser/v1" and proof["status"] == "verified")
    require(proof["stage"] == expected["stage"] and proof["run_id"] == expected["run_id"])
    require(
        proof["base"] == expected["local_url"] and proof["manifest_sha256"] == manifest["sha256"]
    )
    require(proof["expected_event_ids"] == expected["event_ids"])
    require(
        proof["browser_close_completed"] is True and proof["browser_connected_after_close"] is False
    )
    require(all(proof[key] == [] for key in ("body_errors", "page_errors", "request_failures")))
    require(sorted(row["width"] for row in proof["widths"]) == [320, 390, 1024, 1440])
    require(
        all(
            row["status"] == "verified"
            and row["no_horizontal_overflow"] is True
            and row["monitor_reads"] == 2
            for row in proof["widths"]
        )
    )
    require(proof["responses"] and all(row["method"] == "GET" for row in proof["requests"]))
    monitor = [
        row for row in proof["responses"] if row["url"] == expected["local_url"] + "/api/v1/monitor"
    ]
    require(len(monitor) == 8)
    for width in (1440, 1024, 390, 320):
        rows = [row for row in monitor if row["width"] == width]
        require(len(rows) == 2 and all(row["status"] == 200 for row in rows))
    for response in proof["responses"]:
        child = file.parent / response["file"]
        require(child.parent == file.parent)
        raw = read(child, 8 * 1024 * 1024)
        require(len(raw) == response["bytes"] and digest(raw) == response["sha256"])
        if response.get("static_relative_path"):
            source = path(static / response["static_relative_path"])
            require(source.is_relative_to(static) and raw == read(source, 8 * 1024 * 1024))
    for width in (1440, 1024, 390, 320):
        screenshot = read(
            file.parent / f"live-monitor-{expected['stage']}-{width}.png", 16 * 1024 * 1024
        )
        require(screenshot.startswith(b"\x89PNG\r\n\x1a\n"))
    return proof, sha


def expired_receipt(manifest, proof_file, proof_sha, *, actual_exit, at=None):
    require(os.name == "nt", "WINDOWS_ATOMIC_CREATE_ONLY")
    require(type(actual_exit) is int and actual_exit == 0)
    require(
        path(proof_file).is_relative_to(ROOT / "artifacts")
        and proof_file.name == "browser-proof.json"
    )
    request_file = manifest["case"] / "browser-expired-request.json"
    request, _ = json_read(request_file, 32768)
    require(
        set(request)
        == {
            "contract",
            "run_id",
            "manifest_file",
            "manifest_sha256",
            "receipt_file",
            "requested_at",
            "window_seconds",
        }
    )
    value = manifest["value"]
    require(
        request["contract"] == "tencent-live-browser-request/v1" and request["window_seconds"] == 45
    )
    require(
        request["run_id"] == value["run_id"] and request["manifest_sha256"] == manifest["sha256"]
    )
    require(path(request["manifest_file"]) == manifest["file"])
    target = manifest["case"] / "browser-expired-complete.json"
    require(path(request["receipt_file"]) == target and not target.exists())
    supplied_test_clock = at is not None
    at = now() if at is None else at
    require(
        instant(request["requested_at"])
        <= at
        <= instant(request["requested_at"]) + timedelta(seconds=45),
        "ORIGINAL_BROWSER_WINDOW_EXPIRED",
    )
    require(digest(read(manifest["file"], 32768)) == manifest["sha256"])
    require(digest(read(proof_file)) == proof_sha)
    receipt = {
        "contract": "tencent-live-browser-complete/v1",
        "run_id": value["run_id"],
        "stage": "expired",
        "manifest_sha256": manifest["sha256"],
        "browser_exit_code": 0,
        "status": "passed",
        "proof_file": str(proof_file),
        "proof_sha256": proof_sha,
        "recorded_at": at.isoformat(),
    }
    # Fixed short name keeps the original private Windows path below MAX_PATH;
    # an unknown prior publication remains blocking rather than being retried.
    temporary = target.with_name("browser-callback.pending")
    write(temporary, receipt)
    if not supplied_test_clock:
        require(
            instant(request["requested_at"])
            <= now()
            <= instant(request["requested_at"]) + timedelta(seconds=45),
            "ORIGINAL_BROWSER_WINDOW_EXPIRED",
        )
    os.rename(temporary, target)  # Windows: atomic, and an existing target is never replaced.
    raw = read(target, 32768)
    require(raw == encode(receipt))
    return {"file": str(target), "sha256": digest(raw), "recorded_at": receipt["recorded_at"]}


class Child:
    def __init__(self, args, directory, label):
        from laicai.platform import local_control as control

        self.directory, self.label, self.native, self.closed = directory, label, None, False
        self.stdout_path, self.stderr_path = directory / "stdout.bin", directory / "stderr.bin"
        self.intent = {
            "contract": "original-child-launch/v1",
            "kind": label,
            "args": args,
            "started_at": now().isoformat(),
            "parent_pid": os.getpid(),
        }
        write(directory / "launch-intent.json", self.intent)
        self.stdout, self.stderr = self.stdout_path.open("xb"), self.stderr_path.open("xb")
        self.process = subprocess.Popen(
            args,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=self.stdout,
            stderr=self.stderr,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.intent["pid"] = self.process.pid
        write(
            directory / "original-popen.json",
            {
                "pid": self.process.pid,
                "parent_pid": os.getpid(),
                "started_at": self.intent["started_at"],
            },
        )
        try:
            self.native = control.NativeProcess(self.process.pid)
            require(self.native.identity["parent_pid"] == os.getpid())
            require(control._same_path(self.native.identity["image"], args[0]))
            self.intent["native"] = self.native.identity
            write(directory / "original-native.json", self.intent)
        except BaseException:
            _RETAINED.append(self)
            write(
                directory / "native-unknown.json",
                {"pid": self.process.pid, "status": "unconfirmed", "no_kill": True},
            )

    def poll(self):
        return self.process.poll()

    def collect(self):
        require(self.poll() is not None)
        code = self.process.wait()
        result = {
            "contract": "original-child-exit/v1",
            "kind": self.label,
            "pid": self.process.pid,
            "exit_code": code,
            "finished_at": now().isoformat(),
            "native": self.intent.get("native"),
            "native_handles_closed": False,
            "original_native_admitted": "native" in self.intent,
            "files": {},
        }
        if not (self.directory / "exit-observed.json").exists():
            write(self.directory / "exit-observed.json", result)
        if self.native is not None:
            result["native_exit_code"] = self.native.exit_code()
            require(result["native_exit_code"] == code)
            self.native.close()
            result["native_handles_closed"] = self.native.cleanup_confirmed is True
        self.stdout.close()
        self.stderr.close()
        for file in (self.stdout_path, self.stderr_path):
            raw = file.read_bytes()
            result["files"][file.name] = {"bytes": len(raw), "sha256": digest(raw)}
        write(self.directory / "actual-exit.json", result)
        self.closed = True
        return result


def normal_stop(case, result):
    require(result["stop_confirmed"] is True and result["all_native_closed"] is True)
    require(result["ports_released"] is True and result["original_launcher_exit"] == 0)
    require(not result.get("original_error_code") and not result.get("cleanup_error_code"))
    completed, _ = json_read(case / "original-completed.json", 32768)
    require(completed["contract"] == "monitor-runtime-completed/v2")
    require(completed["run_id"] == result["run_id"] and completed["handles_closed"] is True)
    require(
        all(
            completed[key] is None or type(completed[key]) is int and completed[key] == 0
            for key in (
                "host_exit_code",
                "launcher_exit_code",
                "postgres_exit_code",
                "relay_server_exit_code",
                "relay_launcher_exit_code",
            )
        )
    )
    require(completed["host_exit_code"] == completed["postgres_exit_code"] == 0)
    original = path(result["root"]) / "runs" / result["run_id"]
    require(
        read(original / "completed.json", 32768) == read(case / "original-completed.json", 32768)
    )
    runtime, runtime_sha = json_read(original / "result.json", 32768)
    require(runtime["contract"] == "monitor-runtime-result/v2" and runtime["status"] == "stopped")
    require(runtime_sha == completed["result_sha256"] and runtime["apps_drained"] is True)
    for key, file in (
        ("launch_sha256", "launch.json"),
        ("ready_sha256", "ready.json"),
        ("stop_sha256", "STOP"),
    ):
        require(digest(read(original / file, 32768)) == runtime[key])
    return {
        "completed_file": str(case / "original-completed.json"),
        "completed_sha256": digest(read(case / "original-completed.json", 32768)),
        "runtime_result_sha256": runtime_sha,
    }


def outcome(result, driver_exit, stages, errors):
    if errors or driver_exit != 0:
        return "unconfirmed", 2
    require(result["target_direction"] == "cross_below" and result["sample_limit"] == 4)
    require(result["production_modified"] is False and result["quotes_or_clocks_modified"] is False)
    require(result["test_rules_only"] is True)
    selected = result["target_cross_events"]
    require(all(event["direction"] == "cross_below" for event in selected))
    if result["status"] == "target_pending":
        require(not selected and set(stages) == {"fresh"})
        require(stages["fresh"]["status"] == "passed" and len(result["samples"]) == 4)
        return "target_pending", 4
    require(result["status"] == "real_source_and_cross_verified" and selected)
    require(
        set(stages) == set(STAGES) and all(value["status"] == "passed" for value in stages.values())
    )
    require(result["expired_browser"]["status"] == "confirmed")
    require(set(stages["candidate"]["event_ids"]) == {event["id"] for event in selected})
    return "verified", 0


def run(args):
    root, output, static, node = preflight(args)
    output.mkdir()
    started = now().isoformat()
    seals = source_seals()
    result = {
        "contract": "real-below-browser-orchestration/v1",
        "status": "unconfirmed",
        "started_at": started,
        "root": str(root),
        "static_dir": str(static),
        "target_direction": "cross_below",
        "sample_limit": 4,
        "outer_wait_limit_seconds": OUTER_SECONDS,
        "stages": {},
        "errors": [],
        "outer_exit_requires_caller_observation": True,
        "no_kill": True,
        "driver_exit": None,
        "case_result": None,
        "normal_stop": None,
    }
    write(output / "launch-intent.json", dict(result, frozen_inputs=seals))
    driver_dir = output / "driver"
    driver_dir.mkdir()
    try:
        driver = Child(
            [
                str(PYTHON),
                "-I",
                "-B",
                str(DRIVER),
                "--run",
                "--root",
                str(root),
                "--target-direction",
                "cross_below",
                "--samples",
                "4",
            ],
            driver_dir,
            "owner-driver",
        )
    except BaseException as error:
        result["errors"].append({"code": "DRIVER_LAUNCH_UNCONFIRMED", "kind": type(error).__name__})
        result.update(finished_at=now().isoformat(), selected_return_code=2)
        write(output / "orchestration-result.json", result)
        return 2
    tail, deadline, case, last, terminal = (
        JsonTail(driver.stdout_path),
        time.monotonic() + OUTER_SECONDS,
        None,
        None,
        None,
    )
    children, events = [driver], 0
    try:
        while True:
            for event, raw_sha in tail.poll():
                require(events < 128, "DRIVER_EVENT_CAP")
                write(
                    output / f"event-{events:04d}.json",
                    {
                        "received_at": now().isoformat(),
                        "driver_stdout_line_sha256": raw_sha,
                        "event": event,
                    },
                )
                events += 1
                stage = event.get("phase")
                if stage in STAGES:
                    require(set(event) == {"phase", "manifest", "local_url"})
                    require(stage not in result["stages"], "DUPLICATE_STAGE_NOT_RETRIED")
                    require(stage == STAGES[len(result["stages"])], "UNEXPECTED_STAGE_ORDER")
                    admit_seals(seals)
                    manifest = admit_manifest(Path(event["manifest"]), root, stage, started, last)
                    require(event["local_url"] == manifest["value"]["local_url"])
                    case = manifest["case"]
                    stage_dir = output / stage
                    stage_dir.mkdir()
                    write(stage_dir / "original-manifest.json", read(manifest["file"], 32768))
                    argv = [
                        str(node),
                        str(BROWSER),
                        "--manifest",
                        str(manifest["file"]),
                        "--output",
                        str(stage_dir / "browser"),
                        "--static-dir",
                        str(static),
                    ]
                    if stage == "expired":
                        argv += ["--prior-manifest", str(last["file"])]
                    child = Child(argv, stage_dir, "browser-" + stage)
                    children.append(child)
                    item = {
                        "status": "unconfirmed",
                        "manifest_sha256": manifest["sha256"],
                        "event_ids": manifest["value"]["event_ids"],
                    }
                    result["stages"][stage] = item
                    until = min(deadline, time.monotonic() + NODE_SECONDS)
                    while child.poll() is None and time.monotonic() < until:
                        time.sleep(0.05)
                    require(child.poll() is not None, "BROWSER_LIFETIME_UNCONFIRMED")
                    actual = child.collect()
                    require(
                        actual["native_handles_closed"] is True
                        and actual["original_native_admitted"] is True
                    )
                    proof_file = stage_dir / "browser/browser-proof.json"
                    _, proof_sha = validate_proof(proof_file, manifest, actual["exit_code"], static)
                    item.update(
                        status="passed",
                        actual_exit=actual["exit_code"],
                        proof_file=str(proof_file),
                        proof_sha256=proof_sha,
                    )
                    if stage == "expired":
                        item["completion_receipt"] = expired_receipt(
                            manifest, proof_file, proof_sha, actual_exit=actual["exit_code"]
                        )
                    last = manifest
                    print(encode({"phase": "browser-" + stage, **item}).decode("utf-8"), flush=True)
                elif stage == "expired_browser_wait":
                    require(
                        case is not None
                        and path(event["manifest"]) == case / MANIFEST_NAMES["expired"]
                    )
                    require(path(event["receipt_file"]) == case / "browser-expired-complete.json")
                    require(event["window_seconds"] == 45)
                elif "status" in event and "output" in event:
                    terminal = event
                    discovered = admit_case(root, Path(event["output"]))
                    require(case is None or case == discovered)
                    case = discovered
            if driver.poll() is not None:
                # A new complete terminal line is flushed before driver exit.
                if tail.offset < driver.stdout_path.stat().st_size:
                    continue
                break
            require(driver.stderr_path.stat().st_size <= 16 * 1024 * 1024, "DRIVER_STDERR_CAP")
            require(time.monotonic() < deadline, "OUTER_LIFETIME_UNCONFIRMED")
            time.sleep(0.05)
    except BaseException as error:
        result["errors"].append(
            {
                "code": error.code
                if isinstance(error, Unconfirmed)
                else "ORCHESTRATION_UNCONFIRMED",
                "kind": type(error).__name__,
            }
        )
        # Only the owner driver has ordinary service STOP authority. Let its
        # original bounded sampling/callback/finally finish; never kill/retry it.
        while driver.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
    try:
        if driver.poll() is not None:
            actual = driver.collect()
            result["driver_exit"] = actual
            require(
                actual["native_handles_closed"] is True
                and actual["original_native_admitted"] is True
            )
            if case is not None:
                owner, owner_sha = json_read(case / "result.json")
                require(path(owner["root"]) == root and path(owner["output"]) == case)
                require(last is None or owner["run_id"] == last["value"]["run_id"])
                require(instant(owner["started_at"]) >= instant(started))
                require(terminal is None or terminal["status"] == owner["status"])
                result["case_result"] = {
                    "file": str(case / "result.json"),
                    "sha256": owner_sha,
                    "status": owner["status"],
                    "run_id": owner.get("run_id"),
                }
                result["normal_stop"] = normal_stop(case, owner)
                result["status"], exit_code = outcome(
                    owner, actual["exit_code"], result["stages"], result["errors"]
                )
            else:
                exit_code = 2
        else:
            result["driver_still_running"] = {
                "pid": driver.process.pid,
                "original_native": driver.intent.get("native"),
            }
            exit_code = 2
        require(terminal is not None or result["status"] == "unconfirmed")
    except BaseException as error:
        result["errors"].append(
            {"code": "OWNER_STOP_OR_TERMINAL_UNCONFIRMED", "kind": type(error).__name__}
        )
        result["status"], exit_code = "unconfirmed", 2
    for child in children:
        if not child.closed:
            try:
                if child.poll() is not None:
                    child.collect()
                else:
                    _RETAINED.append(child)
                    result["errors"].append(
                        {"code": "ORIGINAL_CHILD_STILL_RUNNING", "pid": child.process.pid}
                    )
                    result["status"], exit_code = "unconfirmed", 2
            except BaseException:
                _RETAINED.append(child)
                result["errors"].append(
                    {"code": "CHILD_EXIT_OR_CLOSE_UNCONFIRMED", "pid": child.process.pid}
                )
                result["status"], exit_code = "unconfirmed", 2
    result.update(finished_at=now().isoformat(), selected_return_code=exit_code)
    write(output / "orchestration-result.json", result)
    print(
        encode(
            {"status": result["status"], "output": str(output), "return_code": exit_code}
        ).decode("utf-8"),
        flush=True,
    )
    return exit_code


def main(argv=None):
    try:
        args = options(argv)
        return 0 if args is None else run(args)
    except Exception:
        sys.stderr.write("BELOW_ORCHESTRATION_UNCONFIRMED\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
