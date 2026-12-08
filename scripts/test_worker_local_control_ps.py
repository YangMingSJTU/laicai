"""Worker shell contracts and no-resource entry doubles; never start a Worker/DB."""

import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "scripts/worker-local-control.ps1"
FILETIME = 134373600000000000
DIRECTORY = str(Path(r"C:\LaicaiWorkerUnit") / ("1" * 32))
PREPARED = {
    "contract": "local-worker-control-prepared/v1",
    "control_directory": DIRECTORY,
    "launch_id": "1" * 32,
    "launch_sha256": "c" * 64,
}
IDENTITY = {
    "contract": "local-worker-identity/v1",
    "scope": "worker_process",
    "schema_revision": "0051_intraday_monitor",
    "source_fingerprint": "a" * 64,
    "database_target_fingerprint": "b" * 64,
    "worker_instance_id": "77777777-7777-4777-8777-777777777777",
    "started_at": "2026-10-24T00:00:00.000001Z",
    "research_only": True,
}
READY = {
    **PREPARED,
    "contract": "local-worker-control-ready/v1",
    "identity": IDENTITY,
    "worker": {
        "pid": 20,
        "created_at_ticks": FILETIME,
        "image": r"C:\Python\python.exe",
        "parent_pid": 10,
    },
    "launcher": {
        "pid": 10,
        "created_at_ticks": FILETIME - 10000000,
        "image": str(ROOT / "backend/.venv/Scripts/python.exe"),
        "parent_pid": 1,
    },
    "presence": {
        "instance_id": IDENTITY["worker_instance_id"],
        "database": "laicai_test_worker_unit",
        "backend_pid": 30,
    },
    "consumer": {
        "worker_id": 40,
        "queues": ["platform", "research"],
        "concurrency": 1,
        "wait": True,
    },
}
STOPPED = {
    "contract": "local-worker-control-stopped/v1",
    "control_directory": DIRECTORY,
    "launch_id": PREPARED["launch_id"],
    "worker_exit_code": 0,
    "launcher_exit_code": 0,
    "result_sha256": "d" * 64,
}


def run_ps(script, document, *, timeout=20):
    executable = shutil.which("pwsh")
    if executable is None:
        pytest.skip("PowerShell7 required for isolated shell tests")
    result = subprocess.run(
        [executable, "-NoProfile", "-NonInteractive", "-Command", script],
        input=json.dumps(document),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    assert result.returncode == 0 and not result.stderr
    assert "PRIVATE_WORKER_NONCE" not in result.stdout
    return json.loads(result.stdout)


def public_cases():
    result = []

    def add(name, kind, value, accepted=False, research_only=True):
        result.append(
            {
                "name": name,
                "kind": kind,
                "wire": json.dumps(value),
                "accepted": accepted,
                "research_only": research_only,
            }
        )

    for name, value in (("prepared", PREPARED), ("ready", READY), ("stopped", STOPPED)):
        add(name, name, value, True)
        add(name + "-extra", name, {**value, "nonce": "PRIVATE_WORKER_NONCE"})
        for field in value:
            add(
                name + "-missing-" + field,
                name,
                {key: item for key, item in value.items() if key != field},
            )
        changed = copy.deepcopy(value)
        changed["contract"] = changed["contract"].replace("worker", "api")
        add(name + "-api-ticket", name, changed)
    for field, value in (
        ("launch_id", "77777777-7777-4777-8777-777777777777"),
        ("launch_id", "A" * 32),
        ("launch_id", "1" * 32 + "\n"),
        ("launch_sha256", "C" * 64),
        ("control_directory", "relative"),
        ("control_directory", "C:\\private\npath"),
        ("control_directory", "C:\\private\\"),
    ):
        add("prepared-invalid-" + field + repr(value), "prepared", {**PREPARED, field: value})
    for field, value in (
        ("launch_id", "2" * 32),
        ("launch_sha256", "e" * 64),
        ("control_directory", r"C:\other"),
    ):
        add("ready-other-" + field, "ready", {**READY, field: value})
    for family in ("identity", "worker", "launcher", "presence", "consumer"):
        for field in READY[family]:
            changed = copy.deepcopy(READY)
            del changed[family][field]
            add(f"ready-missing-{family}-{field}", "ready", changed)
        changed = copy.deepcopy(READY)
        changed[family]["private"] = "PRIVATE_WORKER_NONCE"
        add("ready-extra-" + family, "ready", changed)
    for family, field, value in (
        ("identity", "contract", "local-runtime/v1"),
        ("identity", "scope", "api_process"),
        ("identity", "schema_revision", "0044_exchange_schedule"),
        ("identity", "research_only", False),
        ("identity", "research_only", "true"),
        ("identity", "worker_instance_id", "1" * 32),
        ("identity", "started_at", "2026-10-24T08:00:00+08:00"),
        ("identity", "started_at", "2026-02-30T00:00:00Z"),
        ("identity", "started_at", "2026-10-24T00:00:00Z\n"),
        ("presence", "instance_id", "88888888-8888-4888-8888-888888888888"),
        ("presence", "backend_pid", False),
        ("presence", "database", ""),
        ("consumer", "worker_id", 0),
        ("consumer", "queues", ["platform", "research", "simulation"]),
        ("consumer", "queues", ["research", "platform"]),
        ("consumer", "queues", "platform,research"),
        ("consumer", "concurrency", 2),
        ("consumer", "wait", False),
        ("consumer", "wait", 1),
    ):
        changed = copy.deepcopy(READY)
        changed[family][field] = value
        add(f"ready-invalid-{family}-{field}-{value!r}", "ready", changed)
    for family in ("worker", "launcher"):
        for field, value in (
            ("pid", False),
            ("pid", 99),
            ("created_at_ticks", FILETIME + 10),
            ("parent_pid", 99),
            ("image", r"C:\foreign.exe"),
        ):
            changed = copy.deepcopy(READY)
            changed[family][field] = value
            add(f"native-invalid-{family}-{field}-{value!r}", "ready", changed)
    changed = copy.deepcopy(READY)
    changed["worker"]["created_at_ticks"] += 9
    add("native-original-cim-microsecond", "ready", changed, True)
    full = copy.deepcopy(READY)
    full["identity"]["research_only"] = False
    full["consumer"]["queues"] += ["simulation"]
    add("full-mode-exact-queues", "ready", full, True, False)
    add("full-mode-not-research", "ready", full)
    add("research-not-full", "ready", READY, False, False)
    for field, value in (
        ("worker_exit_code", False),
        ("worker_exit_code", 1),
        ("launcher_exit_code", -1),
        ("control_directory", r"C:\other"),
        ("result_sha256", "D" * 64),
    ):
        add("stopped-invalid-" + field, "stopped", {**STOPPED, field: value})
    return result


CASES = public_cases()
WIRE_SCRIPT = r"""
$ErrorActionPreference='Stop'
. '__LIBRARY__'
function Start-Process { throw 'NO_RESOURCE_UNIT' }
function Stop-Process { throw 'NO_RESOURCE_UNIT' }
function Get-NetTCPConnection { throw 'NO_RESOURCE_UNIT' }
function Get-CimInstance { throw 'NO_RESOURCE_UNIT' }
function Invoke-WebRequest { throw 'NO_RESOURCE_UNIT' }
function Invoke-RestMethod { throw 'NO_RESOURCE_UNIT' }
function Unit-Snapshot($value) {
    [pscustomobject]@{ProcessId=$value['pid'];ParentProcessId=$value['parent_pid'];
        ExecutablePath=$value['image'];
        CommandLine=('"'+$value['image']+'" -m laicai.worker --research-only');
        CreationDate=[DateTime]::new(($value['created_at_ticks']+504911232000000000),[DateTimeKind]::Utc)}
}
$doc=[Console]::In.ReadToEnd()|ConvertFrom-Json -AsHashtable
$prepared=ConvertFrom-LaicaiWorkerJson $doc.prepared
$original=ConvertFrom-LaicaiWorkerJson $doc.original
$worker=Unit-Snapshot $original['worker']
$launcher=Unit-Snapshot $original['launcher']
$results=@()
foreach($case in $doc.cases){
    $accepted=$false;$message=$null
    try {
        $value=ConvertFrom-LaicaiWorkerJson $case.wire
        switch($case.kind){
            'prepared' { Assert-LaicaiWorkerPrepared $value }
            'ready' {
                Assert-LaicaiWorkerReady $value $prepared $worker $launcher $case.research_only
            }
            'stopped' { Assert-LaicaiWorkerStopped $value $prepared['control_directory'] }
            'pair' {
                Assert-LaicaiWorkerReady $value $prepared $worker $launcher $true
                Assert-LaicaiWorkerReadyPair $original $value
            }
            'parse' { }
            default { throw 'UNIT_KIND_INVALID' }
        }
        $accepted=$true
    }catch{$message=$_.Exception.Message}
    $results+=@{name=$case.name;accepted=$accepted;message=$message}
}
ConvertTo-Json -InputObject @($results) -Depth 8 -Compress
""".replace("__LIBRARY__", str(LIBRARY).replace("'", "''"))


def evaluate(cases, prepared=PREPARED, original=READY):
    return run_ps(
        WIRE_SCRIPT,
        {"prepared": json.dumps(prepared), "original": json.dumps(original), "cases": cases},
    )


@pytest.fixture(scope="module")
def wire_results():
    return {item["name"]: item for item in evaluate(CASES)}


@pytest.mark.parametrize("case", CASES, ids=lambda value: value["name"])
def test_closed_worker_control_wire_has_independent_identity_and_original_native_birth(
    wire_results, case
):
    result = wire_results[case["name"]]
    assert result["accepted"] is case["accepted"]
    assert (
        result["message"] is None
        if case["accepted"]
        else result["message"] == "WORKER_CONTROL_UNCONFIRMED"
    )


@pytest.mark.parametrize(
    "raw",
    [
        '{"a":1,"a":2}',
        '{"a":{"x":1,"x":2}}',
        '{"pid":1.0}',
        '{"pid":1e0}',
        '{"pid":9223372036854775808}',
        '{"pid":NaN}',
        "[]",
        "{} {}",
        '{"a":1,}',
        json.dumps({"a": "x" * 16385}),
    ],
    ids=[
        "duplicate",
        "nested-duplicate",
        "fraction",
        "exponent",
        "overflow",
        "nonfinite",
        "array",
        "two-roots",
        "trailing-comma",
        "oversized-valid-json",
    ],
)
def test_strict_parser_rejects_duplicate_noninteger_nonfinite_or_nonobject_wire(raw):
    result = evaluate([{"name": "invalid", "kind": "parse", "wire": raw}])[0]
    assert result == {"name": "invalid", "accepted": False, "message": "WORKER_CONTROL_UNCONFIRMED"}


def test_two_ready_reads_cannot_change_instance_source_target_mode_presence_or_consumer():
    cases = [{"name": "same", "kind": "pair", "wire": json.dumps(READY)}]
    for family, field, value in (
        ("identity", "source_fingerprint", "e" * 64),
        ("identity", "database_target_fingerprint", "e" * 64),
        ("identity", "started_at", "2026-10-24T00:00:00.000002Z"),
        ("presence", "database", "another_test_database"),
        ("presence", "backend_pid", 31),
        ("consumer", "worker_id", 41),
    ):
        changed = copy.deepcopy(READY)
        changed[family][field] = value
        cases.append({"name": family + field, "kind": "pair", "wire": json.dumps(changed)})
    results = evaluate(cases)
    assert results[0]["accepted"] is True
    assert all(
        not item["accepted"] and item["message"] == "WORKER_CONTROL_UNCONFIRMED"
        for item in results[1:]
    )


@pytest.mark.parametrize("research_only", [True, False])
def test_actual_python_public_formatters_cross_the_powershell_wire_without_private_io(
    research_only,
):
    from laicai.platform import worker_control

    written = {}
    index = Mock()
    index.name = "b" * 64 + ".json"
    index.exists.return_value = False
    index.with_name.return_value = index
    settings = Mock()
    settings.require_database_url.return_value = (
        "postgresql://unit:unit@127.0.0.1/laicai_test_worker_unit"
    )

    def write(path, value):
        written[str(path)] = copy.deepcopy(value)
        return "c" * 64

    with (
        patch("laicai.platform.config.Settings", return_value=settings),
        patch("laicai.platform.runtime_identity.source_fingerprint", return_value="a" * 64),
        patch(
            "laicai.platform.runtime_identity.database_target_fingerprint", return_value="b" * 64
        ),
        patch.object(worker_control, "_root", return_value=Path(r"C:\LaicaiWorkerUnit")),
        patch.object(worker_control, "_index", return_value=index),
        patch.object(worker_control.leaf, "_private", side_effect=lambda path, **_kw: path),
        patch.object(worker_control.leaf, "_write", side_effect=write),
    ):
        prepared = worker_control.prepare(research_only=research_only)
    directory = Path(prepared["control_directory"])
    launch = written[str(directory / "launch.json")]
    control = worker_control.WorkerControl.__new__(worker_control.WorkerControl)
    control.directory, control.launch, control.digest = directory, launch, prepared["launch_sha256"]
    control.started_at = worker_control.now()
    worker = MagicMock()
    worker.identity = {**READY["worker"], "image": launch["base_executable"]}
    worker.__enter__.return_value = worker
    worker.exit_code.return_value = 259
    launcher = MagicMock()
    launcher.identity = READY["launcher"]
    launcher.__enter__.return_value = launcher
    launcher.exit_code.return_value = 259
    presence = SimpleNamespace(**READY["presence"], assert_owned=Mock())
    consumer = SimpleNamespace(
        **{**READY["consumer"], "queues": worker_control.queues(research_only)},
        shutdown_graceful_timeout=None,
        _running_jobs={},
    )
    with (
        patch.object(worker_control.leaf, "_write", side_effect=write),
        patch.object(
            worker_control.leaf, "_read", side_effect=lambda path: (written[str(path)], "c" * 64)
        ),
        patch.object(worker_control.leaf, "NativeProcess", side_effect=[worker, launcher]),
    ):
        control.publish_ready(presence, consumer)
    presence.assert_owned.assert_called_once()
    ready = control.value
    stopped = worker_control._completion(directory, launch, "d" * 64)
    cases = [
        {"name": name, "kind": name, "wire": json.dumps(value), "research_only": research_only}
        for name, value in (("prepared", prepared), ("ready", ready), ("stopped", stopped))
    ]
    wrong = {**prepared, "launch_id": IDENTITY["worker_instance_id"]}
    cases.append({"name": "uuid-is-not-launch", "kind": "prepared", "wire": json.dumps(wrong)})
    changed = copy.deepcopy(ready)
    changed["identity"]["worker_instance_id"] = prepared["launch_id"]
    cases.append(
        {
            "name": "launch-is-not-instance",
            "kind": "ready",
            "wire": json.dumps(changed),
            "research_only": research_only,
        }
    )
    results = evaluate(cases, prepared, ready)
    assert [item["accepted"] for item in results] == [True, True, True, False, False]
    assert all("nonce" not in value for value in (prepared, ready, stopped))


def test_worker_entries_are_explicit_and_do_not_inherit_api_stop_or_current_environment_selection():
    start = (ROOT / "scripts/start-worker.ps1").read_text()
    stop = (ROOT / "scripts/stop-worker.ps1").read_text()
    helper = LIBRARY.read_text()
    assert "param([switch]$FullQueues)" in start
    assert "@('prepare', '--research-only')" in start and "@('prepare', '--full')" in start
    assert "--once" not in start and "--enqueue-check" not in start
    assert "LAICAI_DATABASE_URL" in start and "-WindowStyle Hidden" in start
    assert "$null = $taskWorkerProcess.SafeHandle" in start
    assert "$taskStartupClock" in start and "30 - $taskStartupClock.Elapsed.TotalSeconds" in start
    assert "worker-$($taskControl['launch_id']).stdout.log" in start
    assert "[Parameter(Mandatory = $true)]" in stop
    assert "@('stop', '--control-directory', $ControlDirectory, '--timeout-seconds', '30')" in stop
    for text in (stop, helper):
        for forbidden in (
            "LAICAI_DATABASE_URL",
            "Get-NetTCPConnection",
            "Invoke-RestMethod",
            "Invoke-WebRequest",
            "laicai.local_control",
            "local-api-control",
            "local-runtime/v1",
            "Get-LaicaiExpectedRuntime",
        ):
            assert forbidden not in text
    for text in (start, stop, helper):
        assert "Stop-Process" not in text and ".Kill(" not in text
    assert "$process.HasExited -and $outDone -and $errDone" in helper
    assert "$bytes.Length + $count -gt 16384" in helper
    assert "$errorBytes.Length + $count -gt 128" in helper
    assert "ReadToEnd" not in helper and "UseShellExecute = $false" in helper


def test_cli_pipe_failures_are_closed_and_timeout_does_not_terminate_the_test_child(tmp_path):
    package = tmp_path / "laicai"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "worker_control.py").write_text(
        "import os,sys,time\nfrom pathlib import Path\nkind=sys.argv[1]\n"
        "if kind=='timeout':\n time.sleep(.3)\n"
        " Path('natural-child-finished').write_text('normal');os._exit(0)\n"
        "if kind=='not-ready':\n os.write(2,b'LOCAL_WORKER_CONTROL_NOT_READY\\n');sys.exit(3)\n"
        "if kind=='not-ready-crlf':\n"
        " os.write(2,b'LOCAL_WORKER_CONTROL_NOT_READY\\r\\n');sys.exit(3)\n"
        "if kind=='api-error':\n os.write(2,b'LOCAL_API_CONTROL_NOT_READY\\n');sys.exit(3)\n"
        "if kind=='private-error':\n os.write(2,b'PRIVATE_WORKER_NONCE\\n');sys.exit(1)\n"
        "if kind=='large': print('x'*20000)\n"
        "elif kind=='duplicate': print('{\\\"a\\\":1,\\\"a\\\":2}')\n"
        'else: print(\'{\\"contract\\":\\"pipe-only\\"}\')\n'
    )
    script = r"""
$ErrorActionPreference='Stop';. '__LIBRARY__'
$doc=[Console]::In.ReadToEnd()|ConvertFrom-Json -AsHashtable
$results=@()
$kinds=@('valid','not-ready','not-ready-crlf','api-error','private-error','large','duplicate','timeout')
foreach($kind in $kinds){
    $state='rejected';$message=$null
    try{
        $timeout=if($kind -eq 'timeout'){.05}else{3.0}
        $reply=Invoke-LaicaiWorkerControlCommand -Python $doc.python -Backend $doc.backend `
            -Arguments @($kind) -TimeoutSeconds $timeout -AllowNotReady
        $state=if($null -eq $reply){'not-ready'}else{'accepted'}
    }catch{$message=$_.Exception.Message}
    $results+=@{kind=$kind;state=$state;message=$message}
}
Start-Sleep -Milliseconds 500
$results|ConvertTo-Json -Compress
""".replace("__LIBRARY__", str(LIBRARY).replace("'", "''"))
    results = run_ps(script, {"python": sys.executable, "backend": str(tmp_path)})
    assert {item["kind"]: item["state"] for item in results} == {
        "valid": "accepted",
        "not-ready": "not-ready",
        "not-ready-crlf": "not-ready",
        "api-error": "rejected",
        "private-error": "rejected",
        "large": "rejected",
        "duplicate": "rejected",
        "timeout": "rejected",
    }
    assert all(
        item["message"] == "WORKER_CONTROL_UNCONFIRMED"
        for item in results
        if item["state"] == "rejected"
    )
    assert (tmp_path / "natural-child-finished").read_text() == "normal"
