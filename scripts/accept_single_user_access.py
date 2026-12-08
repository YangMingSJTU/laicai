"""Finite no-database access acceptance; --run is the only allocation entry.

Two newly owned API processes, real built UI, no daily service adoption. A
failure preserves its original result; unknown child exit is never called stop.
Passwords, cookies, CSRF values and authenticated bodies are never saved.
"""

import asyncio
import hashlib
import http.client
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import sysconfig
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
ORIGIN, PORT = "http://127.0.0.1:8047", 8047


def stamp():
    return datetime.now(UTC).isoformat()


def save(path, value):
    # Publish complete JSON atomically, without replacing an existing control.
    temporary = path.with_name(path.name + "." + uuid4().hex + ".partial")
    try:
        with temporary.open("x", encoding="utf-8") as output:
            json.dump(value, output, sort_keys=True, allow_nan=False)
            output.flush()
            os.fsync(output.fileno())
        os.link(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def read(path):
    if path.is_symlink() or path.is_junction() or path.stat().st_size > 65536:
        raise ValueError("ACCESS_ACCEPTANCE_CONTROL_REJECTED")
    return json.loads(path.read_bytes())


def environment():
    allowed = {
        "systemroot",
        "systemdrive",
        "programdata",
        "allusersprofile",
        "windir",
        "temp",
        "tmp",
        "path",
        "userprofile",
        "localappdata",
        "appdata",
        "programfiles",
        "programfiles(x86)",
    }
    result = {key: value for key, value in os.environ.items() if key.lower() in allowed}
    result.update(PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
    return result


def assets():
    directory = ROOT / "frontend/dist"
    result, total = {}, 0
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or path.is_junction():
            raise ValueError("ACCESS_ACCEPTANCE_ASSETS_REJECTED")
        if not path.is_file():
            continue
        name = path.relative_to(directory).as_posix()
        if not re.fullmatch(r"index\.html|assets/[A-Za-z0-9_.-]+", name):
            raise ValueError("ACCESS_ACCEPTANCE_ASSETS_REJECTED")
        if path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("ACCESS_ACCEPTANCE_ASSETS_REJECTED")
        raw = path.read_bytes()
        total += len(raw)
        result[name] = hashlib.sha256(raw).hexdigest()
        if len(result) > 128 or total > 16 * 1024 * 1024:
            raise ValueError("ACCESS_ACCEPTANCE_ASSETS_REJECTED")
    if "index.html" not in result:
        raise ValueError("ACCESS_ACCEPTANCE_BUILD_REQUIRED")
    return result


def verify_browser_result(value):
    expected = {"desktop", "tablet", "mobile", "narrow"}
    if (
        type(value) is not dict
        or set(value) != {"contract", "runner_status", "errors_count", "elapsed_ms", "tests"}
        or value["contract"] != "single-user-access-results/v1"
        or value["runner_status"] != "passed"
        or type(value["errors_count"]) is not int
        or value["errors_count"] != 0
        or type(value["tests"]) is not list
        or len(value["tests"]) != 4
    ):
        raise ValueError("ACCESS_ACCEPTANCE_BROWSER_RESULT_REJECTED")
    projects = []
    for case in value["tests"]:
        if (
            type(case) is not dict
            or set(case) != {"project", "status", "errors_count", "elapsed_ms"}
            or case["status"] != "passed"
            or type(case["errors_count"]) is not int
            or case["errors_count"] != 0
        ):
            raise ValueError("ACCESS_ACCEPTANCE_BROWSER_RESULT_REJECTED")
        projects.append(case["project"])
    if set(projects) != expected:
        raise ValueError("ACCESS_ACCEPTANCE_BROWSER_RESULT_REJECTED")


def verify_listener(pid):
    result = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "@(Get-NetTCPConnection -LocalPort 8047 -State Listen "
            "-ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess "
            "| Sort-Object -Unique) | ConvertTo-Json -Compress",
        ],
        capture_output=True,
        timeout=5,
        check=False,
    )
    if result.returncode != 0 or json.loads(result.stdout) != pid:
        raise ValueError("ACCESS_ACCEPTANCE_LISTENER_REJECTED")


def spawn(command, env, *, cwd=ROOT):
    return subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
        close_fds=True,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )


def wait(process, deadline):
    while process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    if process.poll() is None:
        raise ValueError("ACCESS_ACCEPTANCE_CHILD_EXIT_UNCONFIRMED")
    return process.returncode


_PROCESS_CODES = {
    "ACCESS_ACCEPTANCE_PROCESS_UNCONFIRMED",
    "ACCESS_ACCEPTANCE_PROCESS_SNAPSHOT_REJECTED",
    "ACCESS_ACCEPTANCE_PROCESS_DEADLINE_EXPIRED",
    "ACCESS_ACCEPTANCE_PROCESS_ANCHOR_REJECTED",
    "ACCESS_ACCEPTANCE_PROCESS_COVERAGE_INCOMPLETE",
    "ACCESS_ACCEPTANCE_PROCESS_STILL_PRESENT",
}
_CIM_PROCESS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
try {
    $rows = @(Get-CimInstance Win32_Process -OperationTimeoutSec 2 `
        -Property ProcessId,ParentProcessId,CreationDate,Name | ForEach-Object {
        if ($null -ne $_.CreationDate -and $_.ProcessId -gt 0) {
            $kind = switch -Regex ($_.Name) {
                '^node(?:\.exe)?$' { 'node'; break }
                '^(?:chrome(?:-headless-shell)?|headless_shell)(?:\.exe)?$' { 'chromium'; break }
                default { 'other' }
            }
            @{
                pid = [long]$_.ProcessId
                parent_pid = [long]$_.ParentProcessId
                created_at_ticks = $_.CreationDate.ToUniversalTime().Ticks.ToString(
                    [Globalization.CultureInfo]::InvariantCulture)
                kind = $kind
            }
        }
    })
    [Console]::Out.Write((ConvertTo-Json -InputObject $rows -Depth 3 -Compress))
} catch {
    [Console]::Error.WriteLine('ACCESS_ACCEPTANCE_PROCESS_SNAPSHOT_REJECTED')
    exit 1
}
"""


def _held_process_anchor(process):
    # Read only the original Popen handle; never look up/adopt a process by PID.
    if sys.platform != "win32":
        raise ValueError("ACCESS_ACCEPTANCE_PROCESS_ANCHOR_REJECTED")
    try:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        get_times = kernel.GetProcessTimes
        get_times.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4)]
        get_times.restype = wintypes.BOOL
        created, exited, system, user = (wintypes.FILETIME() for _ in range(4))
        if not get_times(
            wintypes.HANDLE(int(process._handle)),
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(system),
            ctypes.byref(user),
        ):
            raise ValueError
        ticks = (created.dwHighDateTime << 32) + created.dwLowDateTime + 504911232000000000
        return {
            "pid": process.pid,
            "parent_pid": os.getpid(),
            "created_at_ticks": str(ticks - ticks % 10),
            "kind": "node",
        }
    except Exception:
        raise ValueError("ACCESS_ACCEPTANCE_PROCESS_ANCHOR_REJECTED") from None


def _unique_process_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("ACCESS_ACCEPTANCE_PROCESS_SNAPSHOT_REJECTED")
        result[key] = value
    return result


def _parse_process_rows(raw):
    try:
        if type(raw) is not bytes or not 1 <= len(raw) <= 512 * 1024:
            raise ValueError
        rows = json.loads(raw, object_pairs_hook=_unique_process_fields)
        if type(rows) is not list or len(rows) > 4096:
            raise ValueError
        seen = set()
        for row in rows:
            if (
                type(row) is not dict
                or set(row) != {"pid", "parent_pid", "created_at_ticks", "kind"}
                or type(row["pid"]) is not int
                or not 1 <= row["pid"] <= 2**32 - 1
                or row["pid"] in seen
                or type(row["parent_pid"]) is not int
                or not 0 <= row["parent_pid"] <= 2**32 - 1
                or type(row["created_at_ticks"]) is not str
                or re.fullmatch(r"[1-9][0-9]{16,18}", row["created_at_ticks"]) is None
                or int(row["created_at_ticks"]) > 3155378975999999999
                or int(row["created_at_ticks"]) % 10 != 0
                or type(row["kind"]) is not str
                or row["kind"] not in {"node", "chromium", "other"}
            ):
                raise ValueError
            seen.add(row["pid"])
        return rows
    except Exception:
        raise ValueError("ACCESS_ACCEPTANCE_PROCESS_SNAPSHOT_REJECTED") from None


def _process_snapshot(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError("ACCESS_ACCEPTANCE_PROCESS_DEADLINE_EXPIRED")
    try:
        result = subprocess.run(
            ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _CIM_PROCESS_SCRIPT],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=min(3.0, remaining),
            env=environment(),
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if result.returncode != 0 or result.stderr:
            raise ValueError
        if time.monotonic() >= deadline:
            raise ValueError("ACCESS_ACCEPTANCE_PROCESS_DEADLINE_EXPIRED")
        return _parse_process_rows(result.stdout)
    except Exception as error:
        if type(error) is ValueError and error.args == (
            "ACCESS_ACCEPTANCE_PROCESS_DEADLINE_EXPIRED",
        ):
            raise
        raise ValueError("ACCESS_ACCEPTANCE_PROCESS_SNAPSHOT_REJECTED") from None


def _descendants(rows, root):
    indexed = {row["pid"]: row for row in rows}
    if indexed.get(root["pid"]) != root:
        raise ValueError("ACCESS_ACCEPTANCE_PROCESS_ANCHOR_REJECTED")
    children = {}
    for row in rows:
        children.setdefault(row["parent_pid"], []).append(row)
    admitted, pending = {}, [root]
    while pending:
        parent = pending.pop()
        admitted[parent["pid"]] = parent
        for child in children.get(parent["pid"], []):
            # An old orphan referencing a reused parent PID is not its child.
            if child["pid"] not in admitted and int(child["created_at_ticks"]) >= int(
                parent["created_at_ticks"]
            ):
                pending.append(child)
    return list(admitted.values())


def _process_exit_checks(known, rows):
    indexed = {row["pid"]: row for row in rows}
    result = []
    for row in known:
        current = indexed.get(row["pid"])
        state = (
            "absent"
            if current is None
            else "different_birth"
            if current["created_at_ticks"] != row["created_at_ticks"]
            else "same_birth"
        )
        result.append({**row, "terminal_state": state})
    return result


def wait_browser(process, deadline, output):
    evidence = {
        "contract": "sampled-browser-processes/v1",
        "started_at": stamp(),
        "status": "unconfirmed",
        "coverage": "finite_samples_only_not_all_short_lived_processes",
        "birth_precision": "cim_microseconds_bound_to_original_native_handle",
        "context_shutdown": "not_independently_observed_by_process_sampling",
        "native_runner_exit_code": None,
        "samples": [],
        "processes": [],
        "exit_checks": [],
    }
    primary = None
    try:
        if time.monotonic() >= deadline:
            raise ValueError("ACCESS_ACCEPTANCE_PROCESS_DEADLINE_EXPIRED")
        root = _held_process_anchor(process)
        evidence["root"] = root
        known = {}
        while process.poll() is None:
            started = stamp()
            rows = _process_snapshot(deadline)
            if process.poll() is not None:
                # A sample straddling original-root exit cannot introduce identities.
                evidence["samples"].append(
                    {
                        "started_at": started,
                        "finished_at": stamp(),
                        "admitted": False,
                    }
                )
                break
            admitted = _descendants(rows, root)
            for row in admitted:
                known[(row["pid"], row["created_at_ticks"])] = row
            if len(known) > 2048:
                raise ValueError("ACCESS_ACCEPTANCE_PROCESS_SNAPSHOT_REJECTED")
            evidence["processes"] = list(known.values())
            evidence["samples"].append(
                {
                    "started_at": started,
                    "finished_at": stamp(),
                    "admitted": True,
                    "descendants": len(admitted) - 1,
                }
            )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("ACCESS_ACCEPTANCE_PROCESS_DEADLINE_EXPIRED")
            time.sleep(min(0.25, remaining))
        evidence["native_runner_exit_code"] = process.poll()
        if evidence["native_runner_exit_code"] is None:
            raise ValueError("ACCESS_ACCEPTANCE_PROCESS_UNCONFIRMED")
        terminal = _process_snapshot(deadline)
        checks = _process_exit_checks(list(known.values()), terminal)
        evidence["exit_checks"] = checks
        if any(row["terminal_state"] == "same_birth" for row in checks):
            raise ValueError("ACCESS_ACCEPTANCE_PROCESS_STILL_PRESENT")
        if (
            not known
            or not any(row["kind"] == "chromium" for row in known.values())
            or not any(row["kind"] == "node" and row != root for row in known.values())
        ):
            raise ValueError("ACCESS_ACCEPTANCE_PROCESS_COVERAGE_INCOMPLETE")
        evidence["status"] = "sampled_identities_exited"
    except BaseException as error:
        primary = error
        evidence["failure_code"] = (
            error.args[0]
            if type(error) is ValueError
            and len(error.args) == 1
            and type(error.args[0]) is str
            and error.args[0] in _PROCESS_CODES
            else "ACCESS_ACCEPTANCE_PROCESS_UNCONFIRMED"
        )
    finally:
        evidence["finished_at"] = stamp()
        evidence["native_runner_exit_code"] = process.poll()
        try:
            save(output, evidence)
        except BaseException:
            if primary is None:
                primary = ValueError("ACCESS_ACCEPTANCE_PROCESS_UNCONFIRMED")
    if primary is not None:
        raise primary
    return evidence["native_runner_exit_code"]


def _private_bytes(values):
    result = set()
    for value in values:
        if type(value) not in {str, bytes}:
            raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
        raw = value.encode("utf-8", errors="strict") if type(value) is str else value
        if not 14 <= len(raw) <= 1024:
            raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
        result.add(raw)
    if not result or len(result) > 64:
        raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
    return result


def _scan_resources(directory, deadline):
    if directory.resolve(strict=True) != directory.absolute():
        raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
    pending, files, directories = [directory], {}, 0
    while pending:
        if time.monotonic() >= deadline:
            raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
        current = pending.pop()
        identity = current.lstat()
        if not stat.S_ISDIR(identity.st_mode) or getattr(identity, "st_file_attributes", 0) & 0x400:
            raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
        directories += 1
        if directories > 256:
            raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
        for path in current.iterdir():
            identity = path.lstat()
            if stat.S_ISLNK(identity.st_mode) or getattr(identity, "st_file_attributes", 0) & 0x400:
                raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
            if stat.S_ISDIR(identity.st_mode):
                pending.append(path)
                if directories + len(pending) > 256:
                    raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
            elif stat.S_ISREG(identity.st_mode) and identity.st_nlink == 1:
                files[path.relative_to(directory).as_posix()] = path
                if len(files) > 256:
                    raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
            else:
                raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
    return files


def _file_identity(value):
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_nlink


def scan_private_artifacts(directory, values, deadline):
    witness = {
        "contract": "known-private-artifact-scan/v1",
        "started_at": stamp(),
        "status": "unconfirmed",
        "coverage": "known_values_only_in_this_owned_run_pre_protocol_outputs",
        "checked_values": 0,
        "checked_files": 0,
        "matched_files": 0,
        "files": [],
    }
    try:
        private = _private_bytes(values)
        witness["checked_values"] = len(private)
        resources = _scan_resources(directory, deadline)
        total, sealed = 0, {}
        for name, path in sorted(resources.items()):
            if time.monotonic() >= deadline:
                raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
            before = path.lstat()
            if before.st_size > 8 * 1024 * 1024:
                raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
            with path.open("rb") as source:
                opened = os.fstat(source.fileno())
                if _file_identity(before) != _file_identity(opened):
                    raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
                raw = source.read(8 * 1024 * 1024 + 1)
                after = os.fstat(source.fileno())
            if (
                len(raw) != before.st_size
                or _file_identity(before) != _file_identity(after)
                or _file_identity(before) != _file_identity(path.lstat())
            ):
                raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
            total += len(raw)
            if total > 64 * 1024 * 1024:
                raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
            relative = name.encode("utf-8", errors="strict")
            witness["checked_files"] += 1
            sealed[name] = _file_identity(before)
            if any(value in raw or value in relative for value in private):
                witness["matched_files"] += 1
            witness["files"].append(
                {
                    "path_sha256": hashlib.sha256(relative).hexdigest(),
                    "bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
            )
        final = _scan_resources(directory, deadline)
        if set(final) != set(resources) or any(
            _file_identity(final[name].lstat()) != identity for name, identity in sealed.items()
        ):
            raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
        witness["status"] = "matched" if witness["matched_files"] else "verified_no_known_values"
    except Exception:
        # No paths, errors, matching values or original file bodies are rendered.
        witness["status"] = "matched" if witness["matched_files"] else "unconfirmed"
    witness["finished_at"] = stamp()
    if "private" in locals():
        save_private_checked(directory / "private-artifact-scan.json", witness, private)
    else:
        save(directory / "private-artifact-scan.json", witness)
    return witness


def save_private_checked(path, value, values):
    raw = json.dumps(value, sort_keys=True, allow_nan=False).encode("utf-8")
    if any(private in raw for private in _private_bytes(values)):
        raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")
    save(path, value)


def request(method, path, *, cookie=None, body=None, extra=None):
    headers = {"Origin": ORIGIN}
    if cookie is not None:
        headers["Cookie"] = cookie
    if body is not None:
        headers["Content-Type"] = "application/json"
    headers.update(extra or {})
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=3)
    started = stamp()
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("ACCESS_ACCEPTANCE_RESPONSE_TOO_LARGE")
        receipt = {
            "method": method,
            "path": path,
            "started_at": started,
            "finished_at": stamp(),
            "status": response.status,
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "cache_control": response.getheader("Cache-Control"),
            "capture": "actual_body_hashed_not_retained",
        }
        return receipt, json.loads(raw), response.getheader("Set-Cookie")
    finally:
        connection.close()


def assert_anonymous(value):
    assert value == {
        "contract": "single-user-session/v1",
        "mode": "password",
        "state": "anonymous",
        "csrf_token": None,
        "expires_in_seconds": None,
    }, "ACCESS_ACCEPTANCE_ANONYMOUS_REJECTED"


def login(password):
    receipt, value, cookie = request(
        "POST",
        "/api/v1/auth/login",
        body=json.dumps({"password": password}),
        extra={"X-Laicai-Request": "same-origin"},
    )
    assert receipt["status"] == 200 and receipt["cache_control"] == "no-store"
    assert value["state"] == "authenticated" and re.fullmatch("[0-9a-f]{64}", value["csrf_token"])
    assert cookie is not None and "HttpOnly" in cookie and "SameSite=strict" in cookie
    # This private value never enters a receipt, path, stdout or exception message.
    return receipt, value["csrf_token"], cookie.split(";", 1)[0]


async def serve(directory, generation):
    # Configure safe stderr before importing any application/runtime modules.
    from laicai.platform.safe_logging import configure_safe_logging

    configure_safe_logging()
    import uvicorn
    from laicai.main import create_app
    from laicai.platform.config import Settings

    app = create_app(
        Settings(
            database_url=None,
            static_dir=ROOT / "frontend/dist",
            auth_enabled=True,
            auth_origin=ORIGIN,
            auth_password_hash=os.environ["LAICAI_AUTH_ACCEPTANCE_HASH"],
        )
    )
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=PORT,
            access_log=False,
            log_config=None,
            log_level=None,
            proxy_headers=False,
            lifespan="on",
            ws="none",
        )
    )
    deadline = time.monotonic() + 120

    async def control():
        try:
            while not server.started and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            if server.started:
                save(
                    directory / f"ready-{generation}.json",
                    {
                        "contract": "access-owned-api/v1",
                        "run_id": directory.name,
                        "generation": generation,
                        "pid": os.getpid(),
                        "ready_at": stamp(),
                        "database_configured": False,
                    },
                )
            while time.monotonic() < deadline:
                stop = directory / f"stop-{generation}.json"
                if stop.exists():
                    if read(stop) != {"run_id": directory.name, "generation": generation}:
                        raise ValueError("ACCESS_ACCEPTANCE_CONTROL_REJECTED")
                    return
                await asyncio.sleep(0.05)
            raise ValueError("ACCESS_ACCEPTANCE_HOLD_EXPIRED")
        finally:
            # A failed/invalid control must not remove the finite server bound.
            server.should_exit = True

    controller = asyncio.create_task(control())
    try:
        await server.serve()
        await controller
        lifecycle = server.lifespan
        if not server.started or any(
            getattr(lifecycle, flag, False)
            for flag in (
                "startup_failed",
                "shutdown_failed",
                "error_occurred",
            )
        ):
            raise ValueError("ACCESS_ACCEPTANCE_LIFESPAN_FAILED")
        save(
            directory / f"stopped-{generation}.json",
            {
                "pid": os.getpid(),
                "generation": generation,
                "stopped_at": stamp(),
                "lifespan_shutdown_confirmed": True,
            },
        )
    finally:
        if not controller.done():
            controller.cancel()
            await asyncio.gather(controller, return_exceptions=True)


def run():
    # Reject all existing TCP states, not only listeners. Never reclaim this port.
    probe = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "@(Get-NetTCPConnection -LocalPort 8047 -ErrorAction SilentlyContinue).Count",
        ],
        capture_output=True,
        timeout=5,
        check=False,
    )
    if probe.returncode != 0 or probe.stdout.strip() != b"0":
        raise ValueError("ACCESS_ACCEPTANCE_PORT_OCCUPIED")
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise ValueError("ACCESS_ACCEPTANCE_BUILD_REQUIRED")
    directory = ROOT / "artifacts" / ("single-user-access-" + uuid4().hex)
    directory.mkdir(parents=True)
    receipt = {
        "contract": "single-user-access-acceptance/v1",
        "started_at": stamp(),
        "status": "running",
        "database_configured": False,
        "api_origin": ORIGIN,
        "processes": [],
        "http": [],
        "browser_exit_code": None,
        "browser_sampled_processes_verified": False,
        "assets": assets(),
    }
    processes = []
    python = str(Path(sys._base_executable).resolve(strict=True))
    env = environment()
    env["PYTHONPATH"] = os.pathsep.join((str(ROOT / "backend/src"), sysconfig.get_path("purelib")))
    password = "TEST:" + secrets.token_urlsafe(32)
    # Fixed product verifier format, same work factor as the application.
    salt = secrets.token_bytes(16)
    verifier = hashlib.scrypt(
        password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024 * 1024
    )
    env["LAICAI_AUTH_ACCEPTANCE_HASH"] = "scrypt$v1$" + salt.hex() + "$" + verifier.hex()
    private_values = {password, verifier, verifier.hex(), env["LAICAI_AUTH_ACCEPTANCE_HASH"]}
    deadline = time.monotonic() + 220

    def start(generation):
        process = spawn(
            [python, str(Path(__file__).resolve()), "--child", str(directory), str(generation)], env
        )
        processes.append(process)
        entry = {"generation": generation, "pid": process.pid, "exit_code": None}
        receipt["processes"].append(entry)
        ready_deadline = min(deadline, time.monotonic() + 15)
        path = directory / f"ready-{generation}.json"
        while not path.exists() and time.monotonic() < ready_deadline and process.poll() is None:
            time.sleep(0.05)
        ready = read(path)
        assert ready["pid"] == process.pid and ready["generation"] == generation
        assert ready["run_id"] == directory.name and ready["database_configured"] is False
        assert process.poll() is None
        verify_listener(process.pid)
        entry["ready_at"] = ready["ready_at"]
        return process

    def stop(process, generation):
        path = directory / f"stop-{generation}.json"
        if not path.exists():
            save(path, {"run_id": directory.name, "generation": generation})
        code = wait(process, min(deadline, time.monotonic() + 10))
        receipt["processes"][generation - 1]["exit_code"] = code
        assert code == 0, "ACCESS_ACCEPTANCE_API_EXIT_FAILED"
        stopped = read(directory / f"stopped-{generation}.json")
        assert stopped["pid"] == process.pid and stopped["lifespan_shutdown_confirmed"] is True

    original_failed = False
    try:
        first = start(1)
        # Independent cookie survives only in this parent; the browser has a separate session.
        evidence, old_csrf, old_cookie = login(password)
        private_values.update((old_csrf, old_cookie, old_cookie.partition("=")[2]))
        receipt["http"].append(evidence)
        browser_env = environment()
        browser_env.update(
            LAICAI_AUTH_ACCESS_E2E="1",
            LAICAI_AUTH_ACCESS_PASSWORD=password,
            LAICAI_AUTH_ACCESS_OUTPUT=str(directory / "browser"),
            PLAYWRIGHT_NO_COPY_PROMPT="1",
        )
        node = shutil_node()
        browser = spawn(
            [
                node,
                str(ROOT / "frontend/node_modules/@playwright/test/cli.js"),
                "test",
                "--config",
                "playwright.auth-access.config.ts",
            ],
            browser_env,
            cwd=ROOT / "frontend",
        )
        processes.append(browser)
        receipt["browser_pid"] = browser.pid
        receipt["browser_process_witness"] = "browser-processes.json"
        try:
            receipt["browser_exit_code"] = wait_browser(
                browser, min(deadline, time.monotonic() + 65), directory / "browser-processes.json"
            )
            receipt["browser_sampled_processes_verified"] = True
        finally:
            # Preserve this original observation before unrelated API cleanup.
            receipt["browser_exit_code"] = browser.poll()
        assert receipt["browser_exit_code"] == 0, "ACCESS_ACCEPTANCE_BROWSER_FAILED"
        verify_browser_result(read(directory / "browser/results.json"))
        verify_listener(first.pid)
        # Require all four terminal project proofs, not only a runner exit.
        expected = {"desktop", "tablet", "mobile", "narrow"}
        proofs = list((directory / "browser").glob("*/proof.json"))
        assert len(proofs) == 4 and {read(path)["project"] for path in proofs} == expected
        assert all(read(path)["status"] == "passed" for path in proofs)
        for path in proofs:
            for body in read(path)["actual_body_hashes"]:
                if body["path"].startswith("/assets/"):
                    assert body["status"] == 200
                    assert body["sha256"] == receipt["assets"][body["path"].lstrip("/")]
        stop(first, 1)
        second = start(2)
        evidence, _, _ = request("GET", "/api/v1/health", cookie=old_cookie)
        receipt["http"].append(evidence)
        assert evidence["status"] == 401 and evidence["cache_control"] == "no-store"
        evidence, csrf, current_cookie = login(password)
        private_values.update((csrf, current_cookie, current_cookie.partition("=")[2]))
        receipt["http"].append(evidence)
        evidence, _, _ = request("GET", "/api/v1/health", cookie=current_cookie)
        receipt["http"].append(evidence)
        assert evidence["status"] == 200 and evidence["cache_control"] == "no-store"
        evidence, state, _ = request(
            "POST",
            "/api/v1/auth/logout",
            cookie=current_cookie,
            body="{}",
            extra={"X-Laicai-CSRF": csrf},
        )
        receipt["http"].append(evidence)
        assert evidence["status"] == 200
        assert_anonymous(state)
        evidence, _, _ = request("GET", "/api/v1/health", cookie=current_cookie)
        receipt["http"].append(evidence)
        assert evidence["status"] == 401
        stop(second, 2)
        assert assets() == receipt["assets"], "ACCESS_ACCEPTANCE_ASSETS_CHANGED"
        receipt["status"] = "passed"
    except BaseException:
        original_failed = True
        receipt["status"] = "failed_or_unconfirmed"
        raise
    finally:
        # Ask only original API children to stop. No Kill, process lookup or port adoption.
        for entry, process in zip(
            receipt["processes"],
            [p for p in processes if p.pid != receipt.get("browser_pid")],
            strict=True,
        ):
            if process.poll() is None:
                try:
                    stop(process, entry["generation"])
                except BaseException:
                    entry["cleanup"] = "unconfirmed"
            entry["exit_code"] = process.poll()
        receipt["finished_at"] = stamp()
        receipt["all_original_children_exited"] = all(p.poll() is not None for p in processes)
        if not receipt["all_original_children_exited"]:
            receipt["status"] = "failed_or_unconfirmed"
        try:
            scan = scan_private_artifacts(directory, private_values, deadline)
            receipt["private_artifact_scan"] = {
                "status": scan["status"],
                "checked_values": scan["checked_values"],
                "checked_files": scan["checked_files"],
                "matched_files": scan["matched_files"],
                "witness": "private-artifact-scan.json",
            }
            if scan["status"] != "verified_no_known_values":
                receipt["status"] = "failed_or_unconfirmed"
        except BaseException:
            receipt["status"] = "failed_or_unconfirmed"
            receipt["private_artifact_scan"] = {"status": "unconfirmed"}
        try:
            save_private_checked(directory / "receipt.json", receipt, private_values)
        except BaseException:
            receipt["status"] = "failed_or_unconfirmed"
        print(json.dumps({"status": receipt["status"], "artifact": str(directory)}))
        if not original_failed and receipt["status"] != "passed":
            raise ValueError("ACCESS_ACCEPTANCE_PRIVATE_SCAN_REJECTED")


def shutil_node():
    import shutil

    node = shutil.which("node")
    if node is None:
        raise ValueError("ACCESS_ACCEPTANCE_NODE_REQUIRED")
    return node


def main():
    if sys.argv[1:] == ["--run"]:
        run()
        return 0
    if len(sys.argv) == 4 and sys.argv[1] == "--child":
        directory = Path(sys.argv[2]).resolve(strict=True)
        if (
            directory.parent != ROOT / "artifacts"
            or re.fullmatch("single-user-access-[0-9a-f]{32}", directory.name) is None
            or sys.argv[3] not in {"1", "2"}
        ):
            return 2
        asyncio.run(serve(directory, int(sys.argv[3])))
        return 0
    print("ACCESS_ACCEPTANCE_REQUIRES_RUN", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print("ACCESS_ACCEPTANCE_FAILED_OR_UNCONFIRMED", file=sys.stderr)
        raise SystemExit(1) from None
