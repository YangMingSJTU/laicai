"""Opt-in actual normal startup/handshake on one new owned empty TEST database.

No Worker, migration of retained data, external provider or daily service work.
The existing startup script owns the API; this test closes only its exact
recorded native process handles. That stop is not a graceful-lifespan claim.
"""

import http.client
import json
import os
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import current_api_monitor_acceptance as monitor_support
import current_api_monitor_browser as browser_support
import current_api_monitor_process as process_support
import current_worker_restore_checks as catalog
import pytest
from process_database_support import RedactedEnvironment, isolated_process_database
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.runtime_identity import expected_identity

ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("LAICAI_RUNTIME_STARTUP_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_ENV = "LAICAI_RUNTIME_TEST_ADMIN_URL"
PORT = 8045
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(key) != "1" for key in FLAGS),
        reason="Explicit current runtime startup and TEST isolation flags required",
    ),
]


class CleanupUnconfirmed(RuntimeError):
    code = "RUNTIME_TEST_CLEANUP_UNCONFIRMED"

    def __init__(self, _message=None):
        # The lease helper deliberately checks instance attributes, not class
        # defaults, when deciding whether an unknown outcome must retain a DB.
        self.code = "RUNTIME_TEST_CLEANUP_UNCONFIRMED"
        super().__init__(self.code)


def _quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _powershell(script, environment, *, timeout=55):
    # Background descendants can retain pipe handles after pwsh exits. Wait for
    # this exact parent process, not EOF from every inherited stdout handle.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        result = subprocess.run(
            [
                shutil.which("pwsh"),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
                "$OutputEncoding=[Console]::OutputEncoding; $PSStyle.OutputRendering='PlainText'; "
                + script,
            ],
            cwd=ROOT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            timeout=timeout,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        stdout.seek(0)
        stderr.seek(0)
        out, err = stdout.read(32769), stderr.read(32769)
        if len(out) > 32768 or len(err) > 32768:
            raise RuntimeError("RUNTIME_TEST_OUTPUT_LIMIT")
        return subprocess.CompletedProcess(
            # stderr is human diagnostics, never protocol or acceptance input.
            result.args,
            result.returncode,
            out.decode("utf-8"),
            err.decode("utf-8", errors="replace"),
        )


def _get(path):
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=3)
    try:
        connection.request("GET", "/api/v1/" + path)
        response = connection.getresponse()
        raw = response.read(16385)
        assert response.status == 200 and len(raw) <= 16384
        if path == "runtime":
            assert response.getheader("cache-control") == "no-store"
        return process_support.strict_json(raw)
    finally:
        connection.close()


def _port_free_script():
    return f"""
$taskListeners=@(Get-NetTCPConnection -LocalPort {PORT} -State Listen -ErrorAction SilentlyContinue)
if ($taskListeners.Count) {{exit 1}}
exit 0
"""


def _anchor(environment):
    script = f"""
$ErrorActionPreference='Stop'
. {_quote(ROOT / "scripts/backend-runtime-check.ps1")}
$taskListener=Get-NetTCPConnection -LocalPort {PORT} -State Listen -ErrorAction Stop
if (@($taskListener).Count -ne 1) {{ throw 'RUNTIME_TEST_LISTENER_INVALID' }}
$taskProcess=Get-CimInstance Win32_Process -Filter "ProcessId = $($taskListener.OwningProcess)"
$taskParent=Get-CimInstance Win32_Process -Filter "ProcessId = $($taskProcess.ParentProcessId)"
$taskPython={_quote(ROOT / "backend/.venv/Scripts/python.exe")}
Get-LaicaiProcessAnchor $taskProcess $taskParent $taskPython | ConvertTo-Json -Compress
"""
    result = _powershell(script, environment, timeout=15)
    assert result.returncode == 0, "RUNTIME_TEST_PROCESS_ANCHOR_FAILED"
    return process_support.strict_json(result.stdout.encode())


def _stop_owned(anchor, environment):
    # Native handles are opened and timestamp-checked before any termination;
    # a reused PID cannot become a new cleanup target after handle acquisition.
    script = f"""
$ErrorActionPreference='Stop'
. {_quote(ROOT / "scripts/backend-runtime-check.ps1")}
$taskExpected=ConvertFrom-LaicaiRuntimeJson {_quote(json.dumps(anchor, separators=(",", ":")))}
$taskListener=Get-CimInstance Win32_Process -Filter 'ProcessId = {anchor["listener_pid"]}'
$taskParent=Get-CimInstance Win32_Process -Filter 'ProcessId = {anchor["root_pid"]}'
$taskPython={_quote(ROOT / "backend/.venv/Scripts/python.exe")}
$taskActual=Get-LaicaiProcessAnchor $taskListener $taskParent $taskPython
Assert-LaicaiProcessAnchorPair $taskExpected $taskActual
$taskHandles=@()
try {{
  $taskPairs=@(
    @({anchor["listener_pid"]},[long]{anchor["listener_created_at"]}),
    @({anchor["root_pid"]},[long]{anchor["root_created_at"]})
  )
  foreach($taskPair in $taskPairs) {{
    if (@($taskHandles | Where-Object {{$_.Id -eq $taskPair[0]}}).Count) {{ continue }}
    $taskHandle=[Diagnostics.Process]::GetProcessById($taskPair[0])
    $null=$taskHandle.Handle
    $taskTicks=$taskHandle.StartTime.ToUniversalTime().Ticks
    if (($taskTicks-($taskTicks%10)) -ne ($taskPair[1]-($taskPair[1]%10))) {{
      throw 'RUNTIME_TEST_PROCESS_CHANGED'
    }}
    $taskHandles += $taskHandle
  }}
  foreach($taskHandle in $taskHandles) {{
    if (-not $taskHandle.HasExited) {{ $taskHandle.Kill() }}
    if (-not $taskHandle.WaitForExit(5000)) {{ throw 'RUNTIME_TEST_EXIT_UNCONFIRMED' }}
  }}
}} finally {{ foreach($taskHandle in $taskHandles) {{ $taskHandle.Dispose() }} }}
$taskRemaining=@(Get-NetTCPConnection -LocalPort {PORT} -State Listen -ErrorAction SilentlyContinue)
if ($taskRemaining.Count) {{ throw 'RUNTIME_TEST_PORT_REMAINS' }}
exit 0
"""
    try:
        result = _powershell(script, environment, timeout=20)
        if result.returncode != 0:
            raise CleanupUnconfirmed()
    except BaseException:
        raise CleanupUnconfirmed() from None


def _browser(output, identity, environment):
    if os.environ.get("LAICAI_RUNTIME_LIVE_E2E") != "1":
        return {"status": "not_run"}
    path = output / "browser-manifest.json"
    process_support.write_new(
        path,
        {
            "contract": "local-runtime-browser/v1",
            "schema_revision": "0046_forward_simulation",
            "api_origin": "http://127.0.0.1:8045",
            "created_at": datetime.now(UTC).isoformat(),
            "identity": identity,
            "assets": browser_support.asset_manifest(),
        },
        cap=256 * 1024,
    )
    ui = output / "ui"
    ui.mkdir()
    env = RedactedEnvironment(
        {
            key: environment[key]
            for key in (
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "LOCALAPPDATA",
                "APPDATA",
                "USERPROFILE",
            )
            if key in environment
        }
    )
    env.update(
        LAICAI_RUNTIME_LIVE_E2E="1",
        LAICAI_E2E_DATABASE_ISOLATED="1",
        LAICAI_RUNTIME_BROWSER_MANIFEST=str(path),
        LAICAI_RUNTIME_BROWSER_MANIFEST_SHA256=process_support.digest_bytes(path.read_bytes()),
        LAICAI_RUNTIME_BROWSER_OUTPUT=str(ui / "browser"),
        LAICAI_RUNTIME_BROWSER_RESULTS=str(ui / "results.json"),
        CI="1",
        NO_COLOR="1",
    )
    exit_code = browser_support._execute(
        [
            str(browser_support.NODE),
            str(browser_support.CLI),
            "test",
            "--config",
            str(ROOT / "frontend/playwright.runtime-live.config.ts"),
            "--workers=1",
            "--retries=0",
            "--global-timeout=100000",
        ],
        env,
        ui / "browser.log",
        115,
    )
    assert exit_code == 0, "RUNTIME_TEST_BROWSER_FAILED"
    results = process_support.strict_json((ui / "results.json").read_bytes())
    assert results["stats"]["expected"] == 4
    assert all(results["stats"][key] == 0 for key in ("unexpected", "flaky", "skipped"))
    proofs = list((ui / "browser").glob("*/runtime-proof.json"))
    assert len(proofs) == 4, "RUNTIME_TEST_BROWSER_PROOF_MISSING"
    projects = set()
    for proof_path in proofs:
        proof = process_support.strict_json(process_support.read_bounded(proof_path, 128 * 1024))
        projects.add(proof["project"])
        assert proof["contract"] == "local-runtime-browser-proof/v1"
        assert proof["runtime"] == identity
        assert proof["manifest_sha256"] == env["LAICAI_RUNTIME_BROWSER_MANIFEST_SHA256"]
        assert proof["layout_checked"] is True
        assert (
            proof["initial_runtime_gets"],
            proof["settings_runtime_gets"],
            proof["clicked_runtime_gets"],
        ) == (0, 0, 1)
        assert proof["assets"] == browser_support.asset_manifest()
        assert proof["rejected"] == proof["page_errors"] == []
        assert set(proof["screenshots"]) == {"summary.png", "details.png"}
        for leaf, digest in proof["screenshots"].items():
            assert process_support.digest_bytes((proof_path.parent / leaf).read_bytes()) == digest
    assert projects == set(browser_support.PROJECTS)
    return {"status": "passed", "projects": 4, "descendants_confirmed": True}


def test_current_normal_startup_matches_runtime_and_refuses_wrong_target_without_stopping_it():
    assert os.name == "nt" and shutil.which("pwsh"), "RUNTIME_TEST_PLATFORM_REQUIRED"
    assert not _powershell(
        _port_free_script(),
        RedactedEnvironment(os.environ),
    ).returncode, "RUNTIME_TEST_PORT_OCCUPIED"
    url = make_url(os.environ.get(ADMIN_ENV, ""))
    assert (
        (url.drivername, url.host, url.port, url.username, url.database)
        == (
            "postgresql+psycopg",
            "127.0.0.1",
            15432,
            "laicai",
            "laicai_test_runtime_admin",
        )
        and not url.query
        and url.password
    ), "RUNTIME_TEST_ADMIN_INVALID"
    settings = Settings(database_url=SecretStr(os.environ[ADMIN_ENV]), static_dir=None)
    output = (
        ROOT
        / "artifacts"
        / ("runtime-startup-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
    )
    output.mkdir()
    receipt = {
        "contract": "local-runtime-startup-test/v1",
        "status": "not_completed",
        "ui": {"status": "not_run"},
        "started_at": datetime.now(UTC).isoformat(),
    }
    try:
        with isolated_process_database(
            settings,
            preserve_on_error_codes=(
                frozenset({CleanupUnconfirmed.code})
                | browser_support.PRESERVE_ERRORS
                | monitor_support.PRESERVE_ERRORS
            ),
        ) as lease:
            engine = create_database_engine(lease.settings)
            anchor = None
            environment = lease.environment.copy()
            for key in tuple(environment):
                if key.upper().startswith("PG"):
                    del environment[key]
            for key in (
                *process_support.EXTERNAL_GATES,
                "LAICAI_INCIDENT_MONITOR_ENABLED",
                "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
            ):
                environment[key] = "0"
            environment["LAICAI_STATIC_DIR"] = str(ROOT / "frontend/dist")
            receipt["identity"] = monitor_support.identity(engine)
            before = catalog.snapshot(engine)
            process_support.write_new(output / "catalog-before.json", before, cap=16 * 1024 * 1024)
            command = f"& {_quote(ROOT / 'scripts/start-backend.ps1')} -Port {PORT}"
            try:
                result = _powershell(command, environment)
                receipt["startup_exit_code"] = result.returncode
                assert result.returncode == 0, "RUNTIME_TEST_STARTUP_FAILED"
                anchor = _anchor(environment)
                receipt["process_anchor"] = anchor
                runtime = _get("runtime")
                expected = expected_identity(lease.settings).model_dump()
                assert all(
                    runtime[key] == expected[key]
                    for key in (
                        "schema_revision",
                        "source_fingerprint",
                        "database_target_fingerprint",
                    )
                ), "RUNTIME_TEST_IDENTITY_MISMATCH"
                receipt["runtime"] = runtime
                receipt["api_confirmed_at"] = datetime.now(UTC).isoformat()
                assert _get("ready")["database"]["status"] == "ready"
                repeated = _powershell(command, environment)
                assert repeated.returncode == 0, "RUNTIME_TEST_REUSE_FAILED"
                wrong = environment.copy()
                wrong["LAICAI_DATABASE_URL"] = url.set(
                    database="laicai_test_runtime_wrong_target"
                ).render_as_string(hide_password=False)
                rejected = _powershell(command, wrong)
                assert rejected.returncode != 0, "RUNTIME_TEST_WRONG_TARGET_ACCEPTED"
                assert _anchor(environment) == anchor and _get("runtime") == runtime
                receipt["wrong_target_rejected_same_process"] = True
                receipt["ui"] = _browser(output, runtime, environment)
            finally:
                if anchor is not None:
                    _stop_owned(anchor, environment)
                    receipt["owned_processes_stopped"] = True
                    receipt["api_stopped_at"] = datetime.now(UTC).isoformat()
                else:
                    # Port absence alone cannot prove that an unconfirmed
                    # background startup left no process. Retain for inspection.
                    raise CleanupUnconfirmed("RUNTIME_TEST_CLEANUP_UNCONFIRMED")
                monitor_support.quiesce(engine)
                after = catalog.snapshot(engine)
                process_support.write_new(
                    output / "catalog-after.json", after, cap=16 * 1024 * 1024
                )
                assert after == before, "RUNTIME_TEST_DATABASE_CHANGED"
                receipt["all_tables_structure_and_sequences_unchanged"] = True
                engine.dispose()
        receipt.update(
            status="passed", owned_database_cleaned=True, finished_at=datetime.now(UTC).isoformat()
        )
    finally:
        process_support.write_new(output / "receipt.json", receipt, cap=1024 * 1024)
