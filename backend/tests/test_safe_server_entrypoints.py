"""Deployment wiring and mocked PowerShell ownership; never starts a real service."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SHELL = shutil.which("pwsh") or shutil.which("powershell")


def source(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_container_and_ci_use_the_controlled_server_without_new_exposure():
    dockerfile = source("Dockerfile")
    command = next(
        line.removeprefix("CMD ") for line in dockerfile.splitlines() if line.startswith("CMD ")
    )
    assert json.loads(command) == [
        "python",
        "-m",
        "laicai.server",
        "--host",
        "0.0.0.0",
        "--port",
        "8000",
    ]
    assert "USER laicai" in dockerfile
    workflow = source(".github/workflows/checks.yml")
    assert "uv run python -m laicai.server --host 127.0.0.1 --port 8000" in workflow
    assert "uv run uvicorn laicai.main:app" not in workflow
    assert 'LAICAI_E2E_DATABASE_ISOLATED: "1"' in workflow
    compose = source("compose.yaml")
    assert '"127.0.0.1:${LAICAI_PORT:-8000}:8000"' in compose
    assert '["python", "-m", "laicai.platform.migrate"]' in compose
    assert '["python", "-m", "laicai.worker"]' in compose


def test_windows_start_remains_hidden_environment_only_and_never_migrates():
    start = source("scripts/start-backend.ps1")
    assert "@('-m', 'laicai.server', '--host', '127.0.0.1', '--port'," in start
    assert "-WindowStyle Hidden -PassThru" in start
    assert "-RedirectStandardOutput" in start and "-RedirectStandardError" in start
    arguments = start.split("-ArgumentList", 1)[1].split("`", 1)[0]
    assert "DATABASE" not in arguments
    assert "laicai.platform.migrate" not in start
    for name in ("start", "stop"):
        script = source(f"scripts/{name}-backend.ps1")
        assert "uvicorn" not in script
        assert "-like" not in script
    # Startup retains its independent ownership proof. Cooperative stop delegates
    # frozen native ownership and private tickets to the controlled Python CLI.
    ownership = source("scripts/backend-runtime-check.ps1")
    assert "$Parent.ExecutablePath -ine $Python" in ownership
    assert "$Listener.ParentProcessId -ne $Parent.ProcessId" in ownership
    assert "$Parent.CreationDate -gt $Listener.CreationDate" in ownership
    stop = source("scripts/stop-backend.ps1")
    assert "@('stop', '--port'," in stop
    assert "Assert-LaicaiControlStopped" in stop
    assert "Get-LaicaiExpectedRuntime" not in stop and "Invoke-LaicaiRuntimeHandshake" not in stop
    assert "Stop-Process" not in start + stop and ".Kill(" not in start + stop


def powershell(program):
    if SHELL is None:
        pytest.skip("PowerShell is unavailable; static entrypoint checks still run")
    result = subprocess.run(
        [
            SHELL,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$code=[Console]::In.ReadToEnd(); & ([ScriptBlock]::Create($code))",
        ],
        input=program,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@pytest.mark.parametrize("name", ["start", "stop"])
def test_powershell_entrypoint_syntax(name):
    path = str(ROOT / "scripts" / f"{name}-backend.ps1").replace("'", "''")
    output = powershell(
        "$taskTokens=$null; $taskErrors=$null; "
        f"[System.Management.Automation.Language.Parser]::ParseFile('{path}', "
        "[ref]$taskTokens, [ref]$taskErrors) | Out-Null; "
        "if ($taskErrors.Count) { exit 1 }; Write-Output 'MOCK_SYNTAX_VALID'"
    )
    assert "MOCK_SYNTAX_VALID" in output


def mocked_script(name, scenario):
    path = str(ROOT / "scripts" / f"{name}-backend.ps1").replace("'", "''")
    root = str(ROOT).replace("'", "''")
    # Every command that could start/stop a process, contact an API, inspect a real
    # listener or mutate a directory is replaced before invoking either script.
    # No profile is loaded, and the inherited real database setting is overwritten.
    # The start script's fixed runtime functions and native-handle lookup are
    # replaced only in this in-memory test copy. Production wire validators and
    # the real start/stop control flow remain in use; no CLI/HTTP/PID is contacted.
    library = str(ROOT / "scripts/backend-runtime-check.ps1").replace("'", "''")
    control = str(ROOT / "scripts/backend-local-control.ps1").replace("'", "''")
    script = source(f"scripts/{name}-backend.ps1")
    replacements = {
        "$taskRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path": (
            "$taskRoot = '__ROOT__'"
        ),
        ". (Join-Path $PSScriptRoot 'backend-runtime-check.ps1')": (
            ". '" + library + "'\n" + RUNTIME_STUBS
        ),
        ". (Join-Path $PSScriptRoot 'backend-local-control.ps1')": (
            ". '" + control + "'\n" + CONTROL_STUBS
        ),
    }
    if name == "start":
        replacements["[Diagnostics.Stopwatch]::StartNew()"] = "New-MockClock"
    for needle, replacement in replacements.items():
        expected = 2 if needle == "[Diagnostics.Stopwatch]::StartNew()" else 1
        assert script.count(needle) == expected, "MOCK_START_BOUNDARY_CHANGED"
        script = script.replace(needle, replacement)
    # Avoid command-line length limits without writing another script file.
    invocation = "& ([ScriptBlock]::Create(@'\n" + script + "\n'@)) -Port 8123"
    program = r"""
$ErrorActionPreference = 'Stop'
$global:taskMockScenario = '__SCENARIO__'
$global:taskMockPython = Join-Path '__ROOT__' 'backend/.venv/Scripts/python.exe'
$global:taskMockOtherPython = Join-Path '__ROOT__' 'unrelated/python.exe'
$global:taskMockCreated = [datetime]'2026-01-01T00:00:00Z'
$global:taskMockStarted = $false
$global:taskMockElapsed = 0
$env:LAICAI_DATABASE_URL = 'synthetic-test-database-never-connected'
function Test-Path { param($LiteralPath) return $true }
function New-Item { throw 'MOCK_UNEXPECTED_FILESYSTEM_WRITE' }
function Start-Sleep { param($Milliseconds) $global:taskMockElapsed += 15 }
function New-MockClock {
    $value=[pscustomobject]@{}
    $value | Add-Member -MemberType ScriptProperty -Name Elapsed -Value {
        return [pscustomobject]@{TotalSeconds=$global:taskMockElapsed}
    }
    return $value
}
function Get-NetTCPConnection {
    param($LocalPort, $State, $ErrorAction)
    if ($global:taskMockScenario -in @('timeout', 'exited', 'none')) { return }
    if ($global:taskMockScenario -eq 'launch') {
        if ($global:taskMockStarted) { return [pscustomobject]@{OwningProcess=4243} }
        return
    }
    return [pscustomobject]@{ OwningProcess = 222 }
}
function New-MockCim {
    param($Id, $ParentId, $ExecutablePath, $CommandLine, $CreationDate)
    return [pscustomobject]@{
        ProcessId=$Id; ParentProcessId=$ParentId; ExecutablePath=$ExecutablePath
        CommandLine=$CommandLine; CreationDate=$CreationDate
    }
}
function Get-CimInstance {
    param($ClassName, $Filter, $OperationTimeoutSec)
    $scenario = $global:taskMockScenario
    $python = $global:taskMockPython
    $other = $global:taskMockOtherPython
    $created = $global:taskMockCreated
    $good = 'python -m laicai.server'
    $module = 'laicai.server'
    if ($Filter -eq 'ParentProcessId = 4242') {
        return @(
            (New-MockCim 4243 4242 '' $good ($created.AddSeconds(1))),
            (New-MockCim 4244 4242 '' ($good + '.fake') ($created.AddSeconds(1))),
            (New-MockCim 4245 4242 '' $good ($created.AddSeconds(-1))),
            (New-MockCim 4246 4999 '' $good ($created.AddSeconds(1)))
        )
    }
    if ($Filter -eq 'ProcessId = 4242') {
        return New-MockCim 4242 0 $python ('"' + $python + '" -m laicai.server') $created
    }
    if ($Filter -eq 'ProcessId = 4243') {
        return New-MockCim 4243 4242 $other $good ($created.AddSeconds(1))
    }
    if ($Filter -ne 'ProcessId = 222') {
        $parentCases = @('launcher', 'parent-reused', 'parent-wrong-id', 'parent-bad-command')
        $parentPath = if ($scenario -in $parentCases) { $python } else { $other }
        $parentCreated = if ($scenario -eq 'parent-reused') {
            $created.AddSeconds(5)
        } else { $created.AddSeconds(-1) }
        $parentCommand = '"' + $parentPath + '" -m laicai.server --port 8123'
        if ($scenario -eq 'parent-bad-command') { $parentCommand = $good + '.fake' }
        return New-MockCim 333 0 $parentPath $parentCommand $parentCreated
    }
    $otherCases = @(
        'launcher', 'parent-reused', 'parent-wrong-id', 'parent-bad-command', 'wrong-python'
    )
    $path = if ($scenario -in $otherCases) { $other } else { $python }
    if ($scenario -eq 'legacy') { $module = 'uvicorn laicai.main:app' }
    if ($scenario -eq 'module-suffix') { $module = 'laicai.server.fake' }
    $command = '"' + $path + '" -m ' + $module + ' --host 127.0.0.1 --port 8123'
    if ($scenario -eq 'quoted-command-text') {
        $command = '"' + $path + '" -c "print(''-m laicai.server'')"'
    }
    $processCreated = if ($scenario -eq 'creation-missing') { $null } else { $created }
    $parentId = if ($scenario -eq 'parent-wrong-id') { 999 } else { 333 }
    return New-MockCim 222 $parentId $path $command $processCreated
}
function Invoke-RestMethod {
    param($Uri, $TimeoutSec)
    if ($global:taskMockScenario -eq 'timeout') { throw 'MOCK_NOT_READY' }
    [Console]::WriteLine('MOCK_HEALTH:' + $Uri)
    return [pscustomobject]@{ database=[pscustomobject]@{status='ready'} }
}
function Start-Process {
    param(
        $FilePath, $ArgumentList, $WorkingDirectory, $WindowStyle, [switch]$PassThru,
        $RedirectStandardOutput, $RedirectStandardError
    )
    if ($FilePath -ne $global:taskMockPython -or $WindowStyle -ne 'Hidden') {
        throw 'MOCK_WRONG_START'
    }
    [Console]::WriteLine('MOCK_START:' + ($ArgumentList -join '|'))
    $global:taskMockStarted=$true
    $value = [pscustomobject]@{
        Id=4242; HasExited=($global:taskMockScenario -eq 'exited')
        SafeHandle='MOCK_OWNED_HANDLE'; StartTime=$global:taskMockCreated
    }
    $value | Add-Member -MemberType ScriptMethod -Name Refresh -Value { }
    $value | Add-Member -MemberType ScriptMethod -Name Kill -Value {
        $this.HasExited=$true; Write-Output 'MOCK_KILL:4242'
    }
    $value | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { return $true }
    $value | Add-Member -MemberType ScriptMethod -Name Dispose -Value { }
    return $value
}
function Get-MockProcessHandle {
    param($ProcessId)
    if ($ProcessId -ne 4243) { throw 'MOCK_UNEXPECTED_NATIVE_HANDLE' }
    $value=[pscustomobject]@{
        Id=4243; HasExited=$false; SafeHandle='MOCK_OWNED_CHILD_HANDLE'
        StartTime=$global:taskMockCreated.AddSeconds(1).AddTicks(9)
    }
    $value | Add-Member -MemberType ScriptMethod -Name Kill -Value {
        $this.HasExited=$true; Write-Output 'MOCK_HELD_KILL:4243'
    }
    $value | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { return $true }
    $value | Add-Member -MemberType ScriptMethod -Name Dispose -Value { }
    return $value
}
function Stop-Process { param($Id, $ErrorAction) Write-Output ('MOCK_STOP:' + $Id) }
try { __INVOCATION__ } catch {
    Write-Output ('MOCK_REJECTED:' + $_.FullyQualifiedErrorId)
}
"""
    return powershell(
        program.replace("__ROOT__", root)
        .replace("__SCRIPT__", path)
        .replace("__SCENARIO__", scenario)
        .replace("__INVOCATION__", invocation.replace("__ROOT__", root).replace("__SCRIPT__", path))
    )


RUNTIME_STUBS = r"""
function Get-LaicaiExpectedRuntime {
    param($Python, $Backend)
    if ($Python -ne $global:taskMockPython) { throw 'MOCK_WRONG_EXPECTED_CLI' }
    return @{
        contract='local-runtime-expected/v2'; schema_revision='0051_intraday_monitor'
        source_fingerprint=('a'*64); database_target_fingerprint=('b'*64)
        access_policy_fingerprint=('e'*64)
    }
}
function Invoke-LaicaiRuntimeRequest {
    param($Port, $Kind, $TimeoutSeconds)
    throw 'MOCK_ANONYMOUS_HTTP_FORBIDDEN'
}
"""

CONTROL_STUBS = r"""
function Invoke-LaicaiControlCommand {
    param($Python, $Backend, $Arguments, $TimeoutSeconds, [switch]$AllowNotReady)
    if ($Python -ne $global:taskMockPython) { throw 'MOCK_WRONG_CONTROL_PYTHON' }
    $mode = $Arguments[0]
    [Console]::WriteLine('MOCK_CONTROL:' + $mode)
    $directory = 'C:\LaicaiUnitControl\owned'
    $launch = '11111111111111111111111111111111'
    if ($mode -eq 'prepare') {
        return @{contract='local-api-control-prepared/v2'; control_directory=$directory;
                 launch_id=$launch; launch_sha256=('c'*64)}
    }
    if ($mode -eq 'stop') {
        if ($global:taskMockScenario -eq 'none') { return $null }
        if ($global:taskMockScenario -notin @('direct','launcher')) { throw 'MOCK_FOREIGN_CONTROL' }
        [Console]::WriteLine('MOCK_COOPERATIVE_STOP:222')
        return @{contract='local-api-control-stopped/v2'; control_directory=$directory;
                 launch_id=$launch; server_exit_code=0; launcher_exit_code=0
                 result_sha256=('d'*64)}
    }
    if ($mode -ne 'probe' -or $Arguments -notcontains '--port') { throw 'MOCK_BAD_CONTROL_MODE' }
    if ($global:taskMockScenario -eq 'launch') {
        $server = Get-CimInstance Win32_Process -Filter 'ProcessId = 4243'
        $launcher = Get-CimInstance Win32_Process -Filter 'ProcessId = 4242'
    } elseif ($global:taskMockScenario -in @('direct','launcher')) {
        $server = Get-CimInstance Win32_Process -Filter 'ProcessId = 222'
        $launcher = if ($global:taskMockScenario -eq 'direct') { $server }
                    else { Get-CimInstance Win32_Process -Filter 'ProcessId = 333' }
    } else { throw 'MOCK_NO_OWNED_PROBE_TICKET' }
    $runtime = @{
        contract='local-runtime/v2'; schema_revision='0051_intraday_monitor'
        source_fingerprint=('a'*64); database_target_fingerprint=('b'*64)
        access_policy_fingerprint=('e'*64)
        scope='api_process'; api_instance_id='7ff47c24-f282-41c9-8d55-34289f0987c0'
        started_at='2026-01-01T00:00:00.000001Z'
    }
    return @{
        contract='local-api-control-ready/v2'; control_directory=$directory
        launch_id=$launch; launch_sha256=('c'*64); runtime=$runtime
        server=@{pid=$server.ProcessId; created_at_ticks=$server.CreationDate.ToFileTimeUtc();
                 image=$server.ExecutablePath; parent_pid=$server.ParentProcessId}
        launcher=@{pid=$launcher.ProcessId; created_at_ticks=$launcher.CreationDate.ToFileTimeUtc();
                   image=$launcher.ExecutablePath; parent_pid=$launcher.ParentProcessId}
    }
}
"""


@pytest.mark.parametrize("name", ["start", "stop"])
@pytest.mark.parametrize("scenario", ["direct", "launcher"])
def test_scripts_accept_only_an_exact_repository_server_or_its_verified_launcher(name, scenario):
    output = mocked_script(name, scenario)
    assert "MOCK_REJECTED" not in output
    assert "MOCK_START:" not in output
    if name == "start":
        assert "Backend already ready with the current runtime:" in output
        assert output.count("MOCK_CONTROL:probe") == 2
        assert "MOCK_RUNTIME:" not in output and "MOCK_ANONYMOUS_HTTP_FORBIDDEN" not in output
        assert "MOCK_STOP:" not in output
    else:
        assert "MOCK_COOPERATIVE_STOP:222" in output
        assert "MOCK_STOP:" not in output


@pytest.mark.parametrize("name", ["start", "stop"])
@pytest.mark.parametrize(
    "scenario",
    [
        "legacy",
        "module-suffix",
        "quoted-command-text",
        "wrong-python",
        "creation-missing",
        "parent-reused",
        "parent-wrong-id",
        "parent-bad-command",
    ],
)
def test_scripts_reject_legacy_spoofed_or_reused_processes_without_stopping_them(name, scenario):
    output = mocked_script(name, scenario)
    assert "MOCK_REJECTED" in output
    assert "MOCK_START:" not in output
    assert "MOCK_STOP:" not in output
    assert "MOCK_KILL:" not in output
    assert "MOCK_HEALTH:" not in output
    assert "MOCK_RUNTIME:" not in output


def test_start_uses_only_the_controlled_loopback_entrypoint_when_the_port_is_free():
    output = mocked_script("start", "launch")
    assert "MOCK_START:-m|laicai.server|--host|127.0.0.1|--port|8123" in output
    assert "Backend ready with the current runtime:" in output
    assert "MOCK_REJECTED" not in output
    assert "MOCK_STOP:" not in output


def test_start_timeout_preserves_unknown_process_and_ticket_without_force_or_unready_stop():
    output = mocked_script("start", "timeout")
    assert "MOCK_HELD_KILL:" not in output and "MOCK_KILL:" not in output
    assert "MOCK_STOP:" not in output and "MOCK_CONTROL:stop" not in output
    assert "MOCK_REJECTED" in output


def test_start_does_not_report_readiness_for_an_exited_child():
    output = mocked_script("start", "exited")
    assert "MOCK_REJECTED" in output
    assert "Backend ready with the current runtime:" not in output
    assert "MOCK_STOP:" not in output


def test_stop_without_a_control_ticket_does_not_claim_a_stop_or_start_an_api():
    output = mocked_script("stop", "none")
    assert "MOCK_REJECTED:" in output
    assert "MOCK_CONTROL:stop" in output
    assert "MOCK_COOPERATIVE_STOP:" not in output
    assert "MOCK_STOP:" not in output
    assert "MOCK_START:" not in output
