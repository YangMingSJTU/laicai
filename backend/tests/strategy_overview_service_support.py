"""Fixed8046 normal-server acceptance helpers; importing creates no resources."""

import errno
import hashlib
import http.client
import json
import os
import re
import stat
import threading
import time
from concurrent.futures import Future
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import current_api_monitor_acceptance as resources
import current_api_monitor_browser as browser
import current_api_monitor_process as files
from process_database_support import ProcessDatabaseLease, RedactedEnvironment
from sqlalchemy.engine import make_url
from test_runtime_startup_pg import _powershell, _quote

from laicai.platform.runtime_identity import expected_identity

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "http://127.0.0.1:8046"
PORT = 8046
HEAD = "0046_forward_simulation"
CONTROL = "strategy-overview-live-control/v1"
FLAGS = ("LAICAI_STRATEGY_OVERVIEW_LIVE", "LAICAI_E2E_DATABASE_ISOLATED")
GATES = (
    "LAICAI_MARKET_COLLECTION_ENABLED",
    "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
    "LAICAI_FUND_PROFILES_ENABLED",
    "LAICAI_FUND_CASH_SOURCES_ENABLED",
    "LAICAI_STOCK_PROFILES_ENABLED",
    "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
    "LAICAI_INCIDENT_MONITOR_ENABLED",
    "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
)
OS_KEYS = {
    "SYSTEMROOT",
    "WINDIR",
    "TEMP",
    "TMP",
    "LOCALAPPDATA",
    "APPDATA",
    "USERPROFILE",
    "PROGRAMDATA",
    "PATH",
    "PATHEXT",
    "COMSPEC",
    "PSMODULEPATH",
}
UNKNOWN = "STRATEGY_OVERVIEW_SERVICE_CLEANUP_UNCONFIRMED"
PRESERVE = frozenset({UNKNOWN}) | browser.PRESERVE_ERRORS | resources.PRESERVE_ERRORS
MAX_HTTP = 4 * 1024 * 1024
MAX_LOG = 1024 * 1024
PROJECTS = frozenset(browser.PROJECTS)


class ServiceRejected(RuntimeError):
    def __init__(self, suffix):
        self.code = "STRATEGY_OVERVIEW_SERVICE_" + suffix
        super().__init__(self.code)


class OutcomeUnconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


def now():
    return datetime.now(UTC).isoformat()


def save(output, leaf, value, *, cap=MAX_HTTP):
    return files.write_new(output / leaf, value, cap=cap)


def save_bytes(output, leaf, raw, *, cap=MAX_HTTP):
    if type(raw) is not bytes or len(raw) > cap:
        raise ServiceRejected("OUTPUT_LIMIT")
    with (output / leaf).open("xb") as stream:
        stream.write(raw)
    return hashlib.sha256(raw).hexdigest()


def unknown(error):
    pending, seen = [error], set()
    while pending:
        item = pending.pop()
        if id(item) in seen or len(seen) >= 64:
            return True
        seen.add(id(item))
        code = vars(item).get("code")
        if type(code) is str and code in PRESERVE:
            return True
        if isinstance(item, BaseExceptionGroup):
            pending.extend(item.exceptions)
        pending.extend(link for link in (item.__cause__, item.__context__) if link is not None)
    return False


def final_failure(primary, cleanup):
    errors = ([primary] if primary is not None else []) + list(cleanup)
    for error in errors:
        if unknown(error):
            code = vars(error).get("code")
            return error if type(code) is str and code in PRESERVE else OutcomeUnconfirmed()
    return errors[0] if errors else None


def safe_reason(error):
    code = vars(error).get("code")
    known = {
        "OUTPUT_LIMIT",
        "ENVIRONMENT_INVALID",
        "PORT_OCCUPIED",
        "HTTP_PATH_INVALID",
        "HTTP_INVALID",
        "LOG_PATH_INVALID",
        "RUNTIME_MISMATCH",
        "CONTROL_INVALID",
        "BROWSER_EARLY_EXIT",
        "BROWSER_BARRIER_TIMEOUT",
        "BROWSER_FAILED",
        "OPT_IN_REQUIRED",
        "ADMIN_INVALID",
        "SCHEMA_INVALID",
        "BROWSER_RESULTS_INVALID",
        "BROWSER_PROOF_INVALID",
        "EDITOR_MISMATCH",
        "RESTART_IDENTITY_MISMATCH",
        "DATABASE_CHANGED",
        "PLATFORM_REQUIRED",
    }
    allowed = (
        PRESERVE
        | browser.ERROR_CODES
        | resources.ERROR_CODES
        | {"STRATEGY_OVERVIEW_SERVICE_" + item for item in known}
    )
    return code if type(code) is str and code in allowed else "STRATEGY_OVERVIEW_SERVICE_FAILED"


def environment(lease):
    if (
        type(lease) is not ProcessDatabaseLease
        or type(lease.environment) is not RedactedEnvironment
    ):
        raise ServiceRejected("ENVIRONMENT_INVALID")
    url = make_url(lease.settings.require_database_url())
    if (
        (url.drivername, url.host, url.port, url.username, url.database)
        != ("postgresql+psycopg", "127.0.0.1", 15432, "laicai", lease.name)
        or not re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", lease.name)
        or not url.password
        or url.query
        or any(key.upper().startswith("PG") for key in lease.environment)
    ):
        raise ServiceRejected("ENVIRONMENT_INVALID")
    result = RedactedEnvironment(
        {key: value for key, value in lease.environment.items() if key.upper() in OS_KEYS}
    )
    result.update(dict.fromkeys(GATES, "0"))
    result.update(
        {
            key: lease.settings.require_database_url()
            for key in ("LAICAI_DATABASE_URL", "LAICAI_TEST_DATABASE_URL")
        }
    )
    result.update(
        LAICAI_STATIC_DIR=str(ROOT / "frontend/dist"),
        LAICAI_DB_CONNECT_TIMEOUT="3",
        PYTHONUNBUFFERED="1",
        PYTHONIOENCODING="utf-8",
    )
    return result


def require_port_free(env):
    result = _powershell(
        f"$taskListeners=@(Get-NetTCPConnection -LocalPort {PORT} -State Listen "
        "-ErrorAction SilentlyContinue); if ($taskListeners.Count) {exit 1}; exit 0",
        env,
        timeout=10,
    )
    if result.returncode != 0:
        raise ServiceRejected("PORT_OCCUPIED")


def get(path):
    if not (
        path
        in (
            "/api/v1/runtime",
            "/api/v1/ready",
            "/api/v1/strategies/overview?scope=fixture&include_archived=true",
        )
        or re.fullmatch(r"/api/v1/strategies/drafts/[0-9a-f-]{36}", path)
    ):
        raise ServiceRejected("HTTP_PATH_INVALID")
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=3)
    started = now()
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        raw = response.read(MAX_HTTP + 1)
        if (
            response.status != 200
            or not 0 < len(raw) <= MAX_HTTP
            or response.getheader("content-type", "").split(";")[0].strip() != "application/json"
        ):
            raise ServiceRejected("HTTP_INVALID")
        if path != "/api/v1/ready" and response.getheader("cache-control") != "no-store":
            raise ServiceRejected("HTTP_INVALID")
        return (
            files.strict_json(raw),
            {
                "path": path,
                "started_at": started,
                "received_at": now(),
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            },
            raw,
        )
    finally:
        connection.close()


def anchor(env):
    result = _powershell(
        f"""
$ErrorActionPreference='Stop'
. {_quote(ROOT / "scripts/backend-runtime-check.ps1")}
$taskListeners=@(Get-NetTCPConnection -LocalPort {PORT} -State Listen -ErrorAction Stop)
if ($taskListeners.Count -ne 1) {{throw 'STRATEGY_SERVICE_LISTENER_INVALID'}}
$taskListener=Get-CimInstance Win32_Process -Filter "ProcessId = $($taskListeners[0].OwningProcess)"
$taskParent=Get-CimInstance Win32_Process -Filter "ProcessId = $($taskListener.ParentProcessId)"
$taskPython={_quote(ROOT / "backend/.venv/Scripts/python.exe")}
Get-LaicaiProcessAnchor $taskListener $taskParent $taskPython | ConvertTo-Json -Compress
""",
        env,
        timeout=15,
    )
    if result.returncode != 0:
        raise OutcomeUnconfirmed()
    value = files.strict_json(result.stdout.encode())
    validate_anchor(value)
    return value


def validate_anchor(value):
    if type(value) is not dict or set(value) != {
        "listener_pid",
        "listener_created_at",
        "listener_executable",
        "listener_command",
        "root_pid",
        "root_created_at",
        "root_executable",
        "root_command",
    }:
        raise OutcomeUnconfirmed()
    for key in ("listener_pid", "listener_created_at", "root_pid", "root_created_at"):
        if type(value[key]) is not int or not 0 < value[key] <= 2**63 - 1:
            raise OutcomeUnconfirmed()
    if any(value[key] >= 2**32 for key in ("listener_pid", "root_pid")) or any(
        type(value[key]) is not str or not value[key]
        for key in ("listener_executable", "listener_command", "root_executable", "root_command")
    ):
        raise OutcomeUnconfirmed()


def _ticks(stamp):
    value = stamp - datetime(1, 1, 1, tzinfo=UTC)
    return ((value.days * 86400 + value.seconds) * 1_000_000 + value.microseconds) * 10


def seal_logs(output, label):
    result = {}
    for kind in ("stdout", "stderr"):
        path = ROOT / f"artifacts/backend-{PORT}.{kind}.log"
        if not path.exists():
            continue
        if (
            any(part.is_symlink() or part.is_junction() for part in (path, *path.parents))
            or path.stat().st_nlink != 1
        ):
            raise ServiceRejected("LOG_PATH_INVALID")
        path = files.local_path(path)
        with path.open("rb") as source:
            info = os.fstat(source.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or not 0 <= info.st_size <= MAX_LOG
            ):
                raise ServiceRejected("LOG_PATH_INVALID")
            raw = source.read(MAX_LOG + 1)
            if len(raw) != info.st_size or len(raw) > MAX_LOG:
                raise ServiceRejected("LOG_PATH_INVALID")
        result[kind] = save_bytes(output, f"{label}-backend-{PORT}.{kind}.log", raw, cap=MAX_LOG)
    return result


def start(output, lease, env, receipt, *, label):
    # Preserve any earlier fixed-name log before the normal launcher overwrites it.
    receipt[label] = {"status": "starting", "previous_logs": seal_logs(output, label + "-previous")}
    started = datetime.now(UTC)
    receipt[label]["started_at"] = started.isoformat()
    result = _powershell(f"& {_quote(ROOT / 'scripts/start-backend.ps1')} -Port {PORT}", env)
    finished = datetime.now(UTC)
    receipt[label]["startup_exit_code"] = result.returncode
    # Persist only the fixed successful protocol, never arbitrary stderr/DSNs.
    matches = re.findall(
        r"^Backend ready with the current runtime: http://127\.0\.0\.1:8046 "
        r"\(PID ([1-9][0-9]*)\)\r?$",
        result.stdout,
        re.MULTILINE,
    )
    safe_stdout = "\n".join(
        line
        for line in result.stdout.splitlines()
        if re.fullmatch(
            r"Backend ready with the current runtime: http://127\.0\.0\.1:8046 \(PID [1-9][0-9]*\)",
            line,
        )
    )
    stdout_hash = save_bytes(output, label + "-startup.stdout.txt", safe_stdout.encode(), cap=32768)
    save(
        output,
        label + "-startup.json",
        {
            "exit_code": result.returncode,
            "new_pid_lines": len(matches),
            "safe_stdout_sha256": stdout_hash,
            "stderr_present": bool(result.stderr),
            "reason_code": "STARTED"
            if result.returncode == 0 and len(matches) == 1
            else "STARTUP_UNCONFIRMED",
        },
    )
    if result.returncode != 0 or len(matches) != 1:
        raise OutcomeUnconfirmed()
    current = anchor(env)
    receipt[label]["candidate_anchor"] = current
    save(output, label + "-candidate-anchor.json", current)
    if current["root_pid"] != int(matches[0]) or not _ticks(started) <= current[
        "root_created_at"
    ] <= _ticks(finished):
        raise OutcomeUnconfirmed()
    runtime, runtime_http, raw = get("/api/v1/runtime")
    save_bytes(output, label + "-runtime.json", raw)
    ready, ready_http, raw_ready = get("/api/v1/ready")
    save_bytes(output, label + "-ready.json", raw_ready)
    expected = expected_identity(lease.settings).model_dump()
    if (
        not all(
            runtime[key] == expected[key]
            for key in ("schema_revision", "source_fingerprint", "database_target_fingerprint")
        )
        or runtime["schema_revision"] != HEAD
        or ready["database"]["status"] != "ready"
        or ready["collection_enabled"] is not False
        or ready["simulation_enabled"] is not False
    ):
        raise ServiceRejected("RUNTIME_MISMATCH")
    if get("/api/v1/runtime")[0] != runtime or anchor(env) != current:
        raise OutcomeUnconfirmed()
    receipt[label].update(
        status="confirmed",
        anchor=current,
        runtime=runtime,
        confirmed_at=now(),
        runtime_http=runtime_http,
        ready_http=ready_http,
    )
    return current, runtime


def stop(current, env):
    validate_anchor(current)
    result = _powershell(
        f"""
$ErrorActionPreference='Stop'
. {_quote(ROOT / "scripts/backend-runtime-check.ps1")}
$taskExpected=ConvertFrom-LaicaiRuntimeJson {_quote(json.dumps(current, separators=(",", ":")))}
$taskListener=Get-CimInstance Win32_Process -Filter 'ProcessId = {current["listener_pid"]}'
$taskParent=Get-CimInstance Win32_Process -Filter 'ProcessId = {current["root_pid"]}'
$taskPython={_quote(ROOT / "backend/.venv/Scripts/python.exe")}
$taskActual=Get-LaicaiProcessAnchor $taskListener $taskParent $taskPython
Assert-LaicaiProcessAnchorPair $taskExpected $taskActual
$taskHandles=@()
try {{
  $taskPairs=@(@({current["listener_pid"]},[long]{current["listener_created_at"]}),@({current["root_pid"]},[long]{current["root_created_at"]}))
  foreach($taskPair in $taskPairs) {{
    if (@($taskHandles | Where-Object {{$_.Id -eq $taskPair[0]}}).Count) {{continue}}
    $taskHandle=[Diagnostics.Process]::GetProcessById($taskPair[0])
    $null=$taskHandle.Handle
    $taskTicks=$taskHandle.StartTime.ToUniversalTime().Ticks
    if (($taskTicks-($taskTicks%10)) -ne ($taskPair[1]-($taskPair[1]%10))) {{
      throw 'STRATEGY_SERVICE_PROCESS_CHANGED'
    }}
    $taskHandles += $taskHandle
  }}
  foreach($taskHandle in $taskHandles) {{
    if (-not $taskHandle.HasExited) {{$taskHandle.Kill()}}
    if (-not $taskHandle.WaitForExit(5000)) {{throw 'STRATEGY_SERVICE_EXIT_UNCONFIRMED'}}
  }}
}} finally {{foreach($taskHandle in $taskHandles) {{$taskHandle.Dispose()}}}}
$taskRemaining=@(Get-NetTCPConnection -LocalPort {PORT} -State Listen -ErrorAction SilentlyContinue)
if ($taskRemaining.Count) {{throw 'STRATEGY_SERVICE_PORT_REMAINS'}}
exit 0
""",
        env,
        timeout=20,
    )
    if result.returncode != 0:
        raise OutcomeUnconfirmed()


def control(output, phase, manifest_hash, nonce, *, runtime=None):
    value = {"contract": CONTROL, "phase": phase, "nonce": nonce, "manifest_sha256": manifest_hash}
    if phase == "stopped":
        value["stopped_at"] = now()
    elif phase == "restarted":
        value["runtime"] = runtime
    else:
        raise ServiceRejected("CONTROL_INVALID")
    leaf = "server-" + phase + ".json"
    pending = output / (leaf + ".pending")
    if (output / leaf).exists():
        raise ServiceRejected("CONTROL_INVALID")
    save(output, pending.name, value, cap=32 * 1024)
    # Windows rename does not replace an existing destination. Publish only a
    # complete fsynced control document, never an observable empty xb file.
    pending.rename(output / leaf)


def _read_project_control(path, future, deadline):
    retry_deadline = min(deadline, time.monotonic() + 2)
    while time.monotonic() < retry_deadline:
        if future.done():
            runner_result(future)
            raise ServiceRejected("BROWSER_EARLY_EXIT")
        if path.is_symlink() or path.is_junction():
            raise ServiceRejected("CONTROL_INVALID")
        try:
            raw = files.read_bounded(path, 8192)
        except OSError as error:
            if os.name != "nt" or not (
                error.errno == errno.EACCES or getattr(error, "winerror", None) in (32, 33)
            ):
                raise
            remaining = retry_deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.025, remaining))
            continue
        return files.strict_json(raw)
    raise ServiceRejected("CONTROL_INVALID")


def wait_projects(output, phase, manifest_hash, nonce, future, deadline):
    expected = set(PROJECTS)
    while time.monotonic() < deadline:
        if future.done():
            runner_result(future)
            raise ServiceRejected("BROWSER_EARLY_EXIT")
        found = set()
        for project in PROJECTS:
            path = output / f"browser-{phase}-{project}.json"
            if not path.exists():
                continue
            value = _read_project_control(path, future, deadline)
            if value != {
                "contract": CONTROL,
                "phase": phase,
                "nonce": nonce,
                "manifest_sha256": manifest_hash,
                "project": project,
            }:
                raise ServiceRejected("CONTROL_INVALID")
            found.add(project)
        if found == expected:
            return
        time.sleep(0.025)
    raise ServiceRejected("BROWSER_BARRIER_TIMEOUT")


def launch_browser(output, manifest_path, manifest_hash):
    environment = RedactedEnvironment(
        {key: value for key, value in os.environ.items() if key.upper() in OS_KEYS}
    )
    environment.update(
        LAICAI_STRATEGY_OVERVIEW_SERVICE_E2E="1",
        LAICAI_E2E_DATABASE_ISOLATED="1",
        LAICAI_STRATEGY_OVERVIEW_SERVICE_MANIFEST=str(manifest_path),
        LAICAI_STRATEGY_OVERVIEW_SERVICE_MANIFEST_SHA256=manifest_hash,
        LAICAI_STRATEGY_OVERVIEW_SERVICE_OUTPUT=str(output / "browser"),
        LAICAI_STRATEGY_OVERVIEW_SERVICE_RESULTS=str(output / "results.json"),
        CI="1",
        NO_COLOR="1",
    )
    command = [
        str(browser.NODE),
        str(browser.CLI),
        "test",
        "--config",
        str(ROOT / "frontend/playwright.strategy-overview-service.config.ts"),
        "--workers=4",
        "--retries=0",
        "--global-timeout=110000",
    ]
    future = Future()
    deadline = time.monotonic() + 120

    def run():
        try:
            future.set_result(browser._execute(command, environment, output / "browser.log", 120))
        except BaseException as error:
            future.set_exception(error)

    thread = threading.Thread(target=run, daemon=True, name="owned-strategy-service-browser")
    thread.start()
    return future, thread, deadline


def finish_browser(future, thread, deadline):
    thread.join(max(0, deadline - time.monotonic()))
    if thread.is_alive():
        raise OutcomeUnconfirmed()
    if runner_result(future) != 0:
        raise ServiceRejected("BROWSER_FAILED")


def runner_result(future):
    try:
        return future.result(timeout=0)
    except browser.BrowserRejected:
        raise
    except BaseException:
        raise OutcomeUnconfirmed() from None


def build_manifest(runtime, assets, overview, fixture):
    return {
        "contract": "strategy-overview-live/v1",
        "api_origin": ORIGIN,
        "created_at": now(),
        "runtime": runtime,
        "assets": assets,
        "expected": {
            "overview": overview,
            "editor": fixture["editor"],
            "targets": fixture["targets"],
        },
        "control_nonce": uuid4().hex,
    }
