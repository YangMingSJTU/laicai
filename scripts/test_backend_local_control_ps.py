"""Closed PowerShell control protocol doubles; no API, private file or native process query."""

import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "scripts/backend-local-control.ps1"
RUNTIME_LIBRARY = ROOT / "scripts/backend-runtime-check.ps1"
PREPARED = {
    "contract": "local-api-control-prepared/v2",
    "control_directory": r"C:\LaicaiUnitControl\owned",
    "launch_id": "1" * 32,
    "launch_sha256": "c" * 64,
}
EXPECTED = {
    "contract": "local-runtime-expected/v2",
    "schema_revision": "0051_intraday_monitor",
    "source_fingerprint": "a" * 64,
    "database_target_fingerprint": "b" * 64,
    "access_policy_fingerprint": "e" * 64,
}
RUNTIME = {
    **EXPECTED,
    "contract": "local-runtime/v2",
    "scope": "api_process",
    "api_instance_id": "77777777-7777-4777-8777-777777777777",
    "started_at": "2026-10-24T00:00:00.000001Z",
}
FILETIME = 134373600000000000
ANCHOR = {
    "listener_pid": 20,
    "listener_created_at": FILETIME + 504911232000000000,
    "listener_executable": r"D:\Python\python.exe",
    "listener_command": "python -m laicai.server",
    "root_pid": 10,
    "root_created_at": FILETIME - 10000000 + 504911232000000000,
    "root_executable": r"D:\repo\backend\.venv\Scripts\python.exe",
    "root_command": "python -m laicai.server",
}
READY = {
    **PREPARED,
    "contract": "local-api-control-ready/v2",
    "runtime": RUNTIME,
    "server": {
        "pid": 20,
        "created_at_ticks": FILETIME,
        "image": ANCHOR["listener_executable"],
        "parent_pid": 10,
    },
    "launcher": {
        "pid": 10,
        "created_at_ticks": FILETIME - 10000000,
        "image": ANCHOR["root_executable"],
        "parent_pid": 1,
    },
}
STOPPED = {
    "contract": "local-api-control-stopped/v2",
    "control_directory": PREPARED["control_directory"],
    "launch_id": PREPARED["launch_id"],
    "server_exit_code": 0,
    "launcher_exit_code": 0,
    "result_sha256": "d" * 64,
}


def cases():
    result = []

    def add(name, kind, value, expected=False):
        result.append({"name": name, "kind": kind, "wire": json.dumps(value), "accepted": expected})

    for name, value in (("prepared", PREPARED), ("ready", READY), ("stopped", STOPPED)):
        add(name, name, value, True)
        add(name + "-extra", name, {**value, "nonce": "PRIVATE_CONTROL_NONCE"})
        for field in value:
            add(name + "-missing-" + field, name, {k: v for k, v in value.items() if k != field})
    for field, value in (
        ("server_exit_code", False),
        ("launcher_exit_code", 1),
        ("result_sha256", "D" * 64),
        ("launch_id", "not-an-id"),
    ):
        add("stopped-bad-" + field, "stopped", {**STOPPED, field: value})
    for field, value in (
        ("launch_id", "not-an-id"),
        ("launch_sha256", "C" * 64),
        ("control_directory", "relative/path"),
        ("control_directory", 'C:\\bad"path'),
    ):
        add("prepared-bad-" + str(value), "prepared", {**PREPARED, field: value})
    for field, value in (
        ("launch_id", "2" * 32),
        ("launch_sha256", "e" * 64),
        ("control_directory", "C:\\different"),
    ):
        add("ready-other-" + field, "ready", {**READY, field: value})
    for native in ("server", "launcher"):
        for field, value in (
            ("pid", False),
            ("pid", 99),
            ("created_at_ticks", FILETIME + 504911232000000000),
            ("created_at_ticks", -1),
            ("created_at_ticks", 0.5),
            ("image", "C:\\foreign.exe"),
        ):
            changed = copy.deepcopy(READY)
            changed[native][field] = value
            add(f"{native}-{field}-{value}", "ready", changed)
    changed = copy.deepcopy(READY)
    changed["server"]["parent_pid"] = 99
    add("wrong-parent", "ready", changed)
    changed = copy.deepcopy(READY)
    changed["server"]["created_at_ticks"] += 9
    add("native-100ns-within-original-cim-microsecond", "ready", changed, True)
    changed = copy.deepcopy(READY)
    changed["server"]["created_at_ticks"] += 10
    add("native-next-cim-microsecond", "ready", changed)
    changed = copy.deepcopy(READY)
    changed["runtime"]["database_target_fingerprint"] = "e" * 64
    add("runtime-other-target", "ready", changed)
    changed = copy.deepcopy(READY)
    changed["runtime"]["access_policy_fingerprint"] = "f" * 64
    add("runtime-other-access-policy", "ready", changed)
    changed = copy.deepcopy(READY)
    changed["runtime"].pop("access_policy_fingerprint")
    add("runtime-missing-access-policy", "ready", changed)
    changed = copy.deepcopy(READY)
    changed["runtime"]["access_configuration_fingerprint"] = "PRIVATE_CONTROL_NONCE"
    add("runtime-private-credential-binding", "ready", changed)
    for name, value in (("prepared", PREPARED), ("ready", READY), ("stopped", STOPPED)):
        add(name + "-v1", name, {**value, "contract": value["contract"].replace("/v2", "/v1")})
    add("initial-owned-probe", "probe-first", READY, True)
    for field, value in (
        ("launch_id", "bad"),
        ("launch_sha256", "C" * 64),
        ("control_directory", "relative/path"),
    ):
        add("initial-probe-bad-" + field, "probe-first", {**READY, field: value})
    for case in list(result):
        if case["kind"] == "ready":
            result.append({**case, "name": "probe-" + case["name"], "kind": "probe"})
    return result


CASES = cases()


@pytest.fixture(scope="module")
def results():
    executable = shutil.which("pwsh")
    if executable is None:
        pytest.skip("PowerShell7 required for isolated protocol tests")
    script = r"""
$ErrorActionPreference='Stop'
. '__RUNTIME__'
. '__CONTROL__'
function Start-Process { throw 'NO_RESOURCE_UNIT' }
function Stop-Process { throw 'NO_RESOURCE_UNIT' }
function Get-NetTCPConnection { throw 'NO_RESOURCE_UNIT' }
function Get-CimInstance { throw 'NO_RESOURCE_UNIT' }
function Invoke-WebRequest { throw 'NO_RESOURCE_UNIT' }
function Invoke-RestMethod { throw 'NO_RESOURCE_UNIT' }
$doc=[Console]::In.ReadToEnd() | ConvertFrom-Json -AsHashtable
$prepared=ConvertFrom-LaicaiRuntimeJson $doc.prepared
$anchor=ConvertFrom-LaicaiRuntimeJson $doc.anchor
$expected=ConvertFrom-LaicaiRuntimeJson $doc.expected
$results=@()
foreach($case in $doc.cases){
    $accepted=$false; $message=$null
    try {
        $value=ConvertFrom-LaicaiRuntimeJson $case.wire
        switch($case.kind){
            'prepared' { Assert-LaicaiControlPrepared $value }
            'ready' { Assert-LaicaiControlReady $value $prepared $anchor $expected }
            'probe' { $null=Assert-LaicaiControlProbe $value $anchor $expected $prepared }
            'probe-first' { $null=Assert-LaicaiControlProbe $value $anchor $expected }
            'stopped' { Assert-LaicaiControlStopped $value $prepared }
            default { throw 'UNIT_INVALID_KIND' }
        }
        $accepted=$true
    } catch { $message=$_.Exception.Message }
    $results+=@{name=$case.name;accepted=$accepted;message=$message}
}
$results | ConvertTo-Json -Depth 8 -Compress
"""
    script = script.replace("__RUNTIME__", str(RUNTIME_LIBRARY).replace("'", "''")).replace(
        "__CONTROL__", str(LIBRARY).replace("'", "''")
    )
    document = {
        "prepared": json.dumps(PREPARED),
        "anchor": json.dumps(ANCHOR),
        "expected": json.dumps(EXPECTED),
        "cases": CASES,
    }
    result = subprocess.run(
        [executable, "-NoProfile", "-NonInteractive", "-Command", script],
        input=json.dumps(document),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    assert result.returncode == 0 and not result.stderr
    assert "PRIVATE_CONTROL_NONCE" not in result.stdout
    return {value["name"]: value for value in json.loads(result.stdout)}


@pytest.mark.parametrize("case", CASES, ids=lambda value: value["name"])
def test_public_control_wire_is_closed_and_native_epochs_are_explicit(results, case):
    result = results[case["name"]]
    assert result["accepted"] is case["accepted"]
    assert (
        result["message"] is None if case["accepted"] else result["message"].startswith("BACKEND_")
    )


def test_stop_entry_does_not_depend_on_current_configuration_readiness_or_cim():
    stop = (ROOT / "scripts/stop-backend.ps1").read_text()
    for forbidden in (
        "Get-LaicaiExpectedRuntime",
        "Invoke-LaicaiRuntimeHandshake",
        "LAICAI_DATABASE_URL",
        "Assert-LaicaiRuntimeAuthMode",
        "@('probe', '--port',",
        "Get-CimInstance",
        "Get-NetTCPConnection",
    ):
        assert forbidden not in stop
    assert "@('stop', '--port'," in stop


def test_controlled_api_scripts_never_force_terminate_and_bound_protocol_streams():
    helper = LIBRARY.read_text()
    for name in ("start-backend.ps1", "stop-backend.ps1", "backend-local-control.ps1"):
        text = (ROOT / "scripts" / name).read_text()
        assert "Stop-Process" not in text and ".Kill(" not in text
    assert "ReadToEndAsync" not in helper
    assert "$bytes.Length + $count -gt 16384" in helper
    assert "$errorBytes.Length + $count -gt 128" in helper
    assert "CreateNoWindow = $true" in helper and "UseShellExecute = $false" in helper
    assert "504911232000000000" in helper


def test_actual_python_prepare_public_shape_is_accepted_without_private_io():
    from unittest.mock import Mock, patch

    from laicai.platform import local_control

    executable = shutil.which("pwsh")
    if executable is None:
        pytest.skip("PowerShell7 required")
    index = Mock()
    index.exists.return_value = False
    index.with_suffix.return_value = index
    expected = Mock()
    expected.model_dump.return_value = EXPECTED
    with (
        patch("laicai.platform.config.Settings", return_value=SimpleNamespace(auth_enabled=False)),
        patch("laicai.platform.runtime_identity.expected_identity", return_value=expected),
        patch.object(local_control, "_root", return_value=Path(r"C:\LaicaiUnitControl")),
        patch.object(local_control, "_index", return_value=index),
        patch.object(local_control, "_private", side_effect=lambda path, **_kw: path),
        patch.object(local_control, "_write", return_value="c" * 64),
    ):
        public = local_control.prepare(host="127.0.0.1", port=8123)
    # This is the real public formatter/launch-id generation, with no filesystem,
    # DB, listener or process call. Its private nonce is neither returned nor printed.
    script = (
        "$ErrorActionPreference='Stop'; . '"
        + str(RUNTIME_LIBRARY).replace("'", "''")
        + "'; . '"
        + str(LIBRARY).replace("'", "''")
        + "'; $v=ConvertFrom-LaicaiRuntimeJson ([Console]::In.ReadToEnd());"
        + "$accepted=$false;try{Assert-LaicaiControlPrepared $v;$accepted=$true}catch{};"
        + "@{accepted=$accepted}|ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        [executable, "-NoProfile", "-NonInteractive", "-Command", script],
        input=json.dumps(public),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=False,
    )
    assert result.returncode == 0 and not result.stderr
    assert json.loads(result.stdout)["accepted"] is True


def test_native_cli_pipe_protocol_is_bounded_and_timeout_does_not_kill_the_test_child(tmp_path):
    executable = shutil.which("pwsh")
    if executable is None:
        pytest.skip("PowerShell7 required")
    # Shadow only this new child interpreter's -m namespace, not production
    # globals or a running server. The fake module has no DB/HTTP/process API.
    package = tmp_path / "laicai"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "local_control.py").write_text(
        "import json,os,sys,time\nfrom pathlib import Path\n"
        "kind=sys.argv[1]\n"
        "if kind=='timeout':\n"
        " time.sleep(0.3);Path('natural-child-finished').write_text('normal');os._exit(0)\n"
        "if kind=='not-ready':\n"
        " os.write(2,b'LOCAL_API_CONTROL_NOT_READY\\n');sys.exit(3)\n"
        "if kind=='private-error':\n"
        " os.write(2,b'PRIVATE_CONTROL_NONCE\\n');sys.exit(3)\n"
        "if kind=='large': print('x'*20000)\n"
        "elif kind=='duplicate': print('{\\\"a\\\":1,\\\"a\\\":2}')\n"
        "else: print(json.dumps({'contract':'synthetic-pipe-only'}))\n"
    )
    script = r"""
$ErrorActionPreference='Stop'
. '__RUNTIME__'
. '__CONTROL__'
$doc=[Console]::In.ReadToEnd() | ConvertFrom-Json -AsHashtable
$results=@()
foreach($kind in @('valid','not-ready','private-error','large','duplicate','timeout')) {
    $state='rejected'; $message=$null
    try {
        $timeout=if($kind -eq 'timeout'){0.05}else{3.0}
        $reply=Invoke-LaicaiControlCommand -Python $doc.python -Backend $doc.backend `
            -Arguments @($kind) -TimeoutSeconds $timeout -AllowNotReady
        $state=if($null -eq $reply){'not-ready'}else{'accepted'}
    } catch {$message=$_.Exception.Message}
    $results+=@{kind=$kind;state=$state;message=$message}
}
Start-Sleep -Milliseconds 500
$results | ConvertTo-Json -Compress
"""
    script = script.replace("__RUNTIME__", str(RUNTIME_LIBRARY).replace("'", "''")).replace(
        "__CONTROL__", str(LIBRARY).replace("'", "''")
    )
    result = subprocess.run(
        [executable, "-NoProfile", "-NonInteractive", "-Command", script],
        input=json.dumps({"python": sys.executable, "backend": str(tmp_path)}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    assert result.returncode == 0 and not result.stderr
    assert "PRIVATE_CONTROL_NONCE" not in result.stdout
    states = {row["kind"]: row["state"] for row in json.loads(result.stdout)}
    assert states == {
        "valid": "accepted",
        "not-ready": "not-ready",
        "private-error": "rejected",
        "large": "rejected",
        "duplicate": "rejected",
        "timeout": "rejected",
    }
    assert (tmp_path / "natural-child-finished").read_text() == "normal"
