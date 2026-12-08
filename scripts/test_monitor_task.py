"""No task registration or execution: PowerShell guards and in-memory COM XML only."""

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from xml.etree import ElementTree as ET

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "scripts/monitor-task.ps1"
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(os.name != "nt" or PWSH is None, reason="Windows/PowerShell7 only")


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def powershell(body):
    prefix = f"""
$ErrorActionPreference = 'Stop'
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
  {literal(SOURCE)}, [ref]$tokens, [ref]$errors)
if ($errors.Count -ne 0) {{ throw 'Script parse failed' }}
foreach ($name in @('Write-MonitorTaskOnce','Get-MonitorTask',
    'Assert-MonitorTaskIdle','Get-MonitorTaskXmlArguments','Assert-MonitorTaskXml',
    'Assert-MonitorTaskNoInstances','Get-MonitorRetireAdmission',
    'Assert-MonitorRetireAdmissionSame','Assert-MonitorOnlyDisabled',
    'Invoke-MonitorTaskRetirement')) {{
  $found = $ast.Find({{
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
      $node.Name -eq $name
  }}, $true)
  if ($null -eq $found) {{ throw 'Guard missing' }}
  . ([scriptblock]::Create($found.Extent.Text))
}}
"""
    encoded = base64.b64encode((prefix + body).encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_script_parses_and_first_write_cannot_be_overwritten(tmp_path):
    target = tmp_path / "original-intent.json"
    assert (
        powershell(f"""
Write-MonitorTaskOnce {literal(target)} 'original'
$blocked = $false
try {{ Write-MonitorTaskOnce {literal(target)} 'replacement' }} catch {{ $blocked = $true }}
if (-not $blocked -or [IO.File]::ReadAllText({literal(target)}) -ne 'original') {{
  throw 'First receipt lost'
}}
'first_receipt_preserved'
""")
        == "first_receipt_preserved"
    )


@pytest.mark.parametrize(
    "state,instances,allowed",
    [(0, 0, False), (1, 0, False), (2, 0, False), (3, 0, True), (4, 0, False), (3, 1, False)],
)
def test_only_ready_without_queued_or_running_instances_is_idle(
    tmp_path, state, instances, allowed
):
    expected = "$true" if allowed else "$false"
    assert (
        powershell(f"""
$taskRoot = {literal(tmp_path)}
$task = [pscustomobject]@{{ State={state}; InstanceCount={instances} }}
$task | Add-Member ScriptMethod GetInstances {{
  param($flags) [pscustomobject]@{{Count=$this.InstanceCount}}
}}
$permitted = $true
try {{ Assert-MonitorTaskIdle $task }} catch {{ $permitted = $false }}
if ($permitted -ne {expected}) {{ throw 'Task state guard failed' }}
'state_guard_confirmed'
""")
        == "state_guard_confirmed"
    )


@pytest.mark.parametrize("marker", ["active.json", "running.lock"])
def test_unknown_original_runtime_ownership_blocks_run_and_remove(tmp_path, marker):
    (tmp_path / marker).write_text("owned pending identity", encoding="utf-8")
    assert (
        powershell(f"""
$taskRoot = {literal(tmp_path)}
$task = [pscustomobject]@{{State=3}}
$task | Add-Member ScriptMethod GetInstances {{ param($flags) [pscustomobject]@{{Count=0}} }}
$blocked = $false
try {{ Assert-MonitorTaskIdle $task }} catch {{ $blocked = $true }}
if (-not $blocked) {{ throw 'Unknown runtime ownership ignored' }}
'ownership_retained'
""")
        == "ownership_retained"
    )


def test_missing_lookup_and_access_denied_are_not_conflated():
    assert (
        powershell("""
$missing = [pscustomobject]@{}
$missing | Add-Member ScriptMethod GetTask {
  param($name) throw [IO.FileNotFoundException]::new('TEST diagnostic')
}
if ($null -ne (Get-MonitorTask $missing 'TEST')) { throw 'Missing task was adopted' }
$denied = [pscustomobject]@{}
$denied | Add-Member ScriptMethod GetTask {
  param($name) throw [UnauthorizedAccessException]::new('TEST_PRIVATE')
}
$blocked = $false
try { Get-MonitorTask $denied 'TEST' } catch {
  $blocked = $_.Exception.Message -eq 'Task lookup was not confirmed.'
}
if (-not $blocked) { throw 'Unknown lookup became absent' }
'lookup_closed'
""")
        == "lookup_closed"
    )


def test_actual_task_scheduler_missing_lookup_is_read_only():
    name = "\\LaicaiReadOnlyMissing_" + uuid4().hex
    assert (
        powershell(f"""
$service = New-Object -ComObject 'Schedule.Service'
$service.Connect()
$folder = $service.GetFolder('\')
if ($null -ne (Get-MonitorTask $folder {literal(name)})) {{ throw 'Unexpected existing task' }}
'missing_task_confirmed_without_registration'
""")
        == "missing_task_confirmed_without_registration"
    )


def test_actual_com_in_memory_roundtrip_matches_exact_runtime_task_xml():
    from laicai.market import monitor_runtime as runtime

    root = ROOT / ".local" / ("f" * 32)
    document = {"owner_sid": runtime.windows.current_sid(), "python": sys.executable}
    with patch.object(runtime, "load_profile", return_value=(root, document, {}, "a" * 64)):
        expected = runtime.task_xml(root)
    original_defaults = dict(runtime.windows._SETTINGS)
    encoded = base64.b64encode(expected.encode("utf-8")).decode("ascii")
    actual = powershell(f"""
$service = New-Object -ComObject 'Schedule.Service'
$service.Connect()
$definition = $service.NewTask(0)
$definition.XmlText = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}'))
[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($definition.XmlText))
""")
    actual_xml = base64.b64decode(actual).decode("utf-8")
    assert runtime.matching_task(actual_xml, expected)
    assert runtime.windows._SETTINGS == original_defaults
    assert original_defaults["Hidden"] == "false"
    assert "LeastPrivilege" in expected and "PT0S" in expected
    assert runtime.matching_task(
        actual_xml.replace("<RunLevel>LeastPrivilege</RunLevel>", ""), expected
    )
    assert not runtime.matching_task(actual_xml.replace("PT0S", "PT72H"), expected)
    assert not runtime.matching_task(
        actual_xml.replace("LeastPrivilege", "HighestAvailable"), expected
    )


def test_script_mutations_remain_create_only_and_never_stop_a_task():
    text = SOURCE.read_text(encoding="utf-8")
    assert (
        "$taskFolder.RegisterTask($taskName, $taskExpectedXml, 2, $taskSid, $null, 3, $null)"
        in text
    )
    assert "$taskExisting.Stop(" not in text
    assert "Stop-ScheduledTask" not in text
    assert "-Force" not in text
    assert text.count("Assert-MonitorTaskIdle $taskExisting") == 2
    assert "$null -ne (Get-MonitorTask $taskFolder $taskName)" in text
    assert text.index(".intent.json')) $taskRequest") < text.index("$taskExisting.Run($null)")
    assert text.index("'task-registered.xml') $taskExisting.Xml") < text.index(
        "Assert-MonitorTaskXml $taskExisting.Xml"
    )


def test_only_removal_and_retirement_request_original_profile_without_start_authority():
    assert (
        powershell("""
foreach ($action in @('install','run','inspect','remove','retire')) {
  $arguments = @(Get-MonitorTaskXmlArguments $action 'C:\\TEST\\original-profile')
  if (($arguments -contains '--original-profile') -ne ($action -in @('remove','retire'))) {
    throw 'Original profile admission expanded beyond removal/retirement'
  }
  if ($arguments[4] -ne 'task-xml' -or $arguments[5] -ne '--root' -or
      $arguments[6] -ne 'C:\\TEST\\original-profile') { throw 'Original task binding changed' }
}
'original_profile_only_for_removal_or_retirement'
""")
        == "original_profile_only_for_removal_or_retirement"
    )


def test_registered_export_defaults_and_real_current_account_are_narrowly_normalized():
    from laicai.market import monitor_runtime as runtime

    root = ROOT / ".local" / ("f" * 32)
    document = {"owner_sid": runtime.windows.current_sid(), "python": sys.executable}
    with patch.object(runtime, "load_profile", return_value=(root, document, {}, "a" * 64)):
        expected = runtime.task_xml(root)
    namespace = "{" + runtime.windows.NS + "}"
    node = ET.fromstring(expected)
    settings = node.find(namespace + "Settings")
    for key, value in runtime.windows._DEFAULTS.items():
        item = settings.find(namespace + key)
        if item is not None and item.text == value:
            settings.remove(item)
    principal = node.find(namespace + "Principals/" + namespace + "Principal")
    principal.remove(principal.find(namespace + "RunLevel"))
    trigger = node.find(namespace + "Triggers/" + namespace + "LogonTrigger")
    trigger.remove(trigger.find(namespace + "Enabled"))
    account = powershell("[Security.Principal.WindowsIdentity]::GetCurrent().Name")
    trigger.find(namespace + "UserId").text = account
    actual = ET.tostring(node, encoding="unicode")
    assert runtime._task_trigger_sid(account) == document["owner_sid"]
    assert runtime.matching_task(actual, expected)
    assert not runtime.matching_task(actual.replace(account, r"FOREIGN\untrusted"), expected)
    assert not runtime.matching_task(actual.replace("PT0S", "PT72H"), expected)
    assert not runtime.matching_task(
        actual.replace("<ns0:AllowHardTerminate>false</ns0:AllowHardTerminate>", ""), expected
    )
    ET.SubElement(settings, namespace + "UnknownSecuritySetting").text = "true"
    assert not runtime.matching_task(ET.tostring(node, encoding="unicode"), expected)


@pytest.mark.parametrize(
    "running,state,instances,allowed",
    [
        (False, 3, 0, True),
        (True, 3, 0, False),
        (False, 2, 0, False),
        (False, 4, 0, False),
        (False, 3, 1, False),
    ],
)
def test_retire_guard_reads_hidden_running_tasks_without_ignoring_queued_state(
    running, state, instances, allowed
):
    body = r"""
$script:running = __RUNNING__
$service = [pscustomobject]@{}
$service | Add-Member ScriptMethod GetRunningTasks {
  param($flags)
  if ($flags -ne 1) { throw 'Hidden running tasks were not requested' }
  if ($script:running) { return [pscustomobject]@{Path='\TEST'} }
  return @()
}
$task = [pscustomobject]@{State=__STATE__; InstanceCount=__INSTANCES__}
$task | Add-Member ScriptMethod GetInstances {
  param($flags) [pscustomobject]@{Count=$this.InstanceCount}
}
$allowed = $true
try { Assert-MonitorTaskNoInstances $task $service '\TEST' 3 } catch { $allowed = $false }
if ($allowed -ne __ALLOWED__) { throw 'Retirement guard failed' }
'retirement_idle_guard_closed'
"""
    body = body.replace("__RUNNING__", "$true" if running else "$false")
    body = body.replace("__STATE__", str(state)).replace("__INSTANCES__", str(instances))
    body = body.replace("__ALLOWED__", "$true" if allowed else "$false")
    assert powershell(body) == "retirement_idle_guard_closed"


@pytest.mark.parametrize("failure", ["none", "before_run", "after_run", "setter", "extra_xml"])
def test_retirement_disables_only_after_original_intent_and_retains_unknown_failures(
    tmp_path, failure
):
    for name, content in (
        ("active.json", "ORIGINAL ACTIVE"),
        ("running.lock", "ORIGINAL LOCK"),
        ("task-expected.xml", "before"),
        ("task-registered.xml", "before"),
        ("old-database-sentinel", "ORIGINAL DATABASE"),
    ):
        (tmp_path / name).write_text(content, encoding="utf-8")
    body = r"""
$taskRoot = __ROOT__
$taskName = '\TEST'
$script:failure = '__FAILURE__'
$script:proofCount = 0
function Assert-MonitorTaskXml([string]$Actual) {
  if ($Actual -cne 'before') { throw 'Original XML changed' }
}
function Get-MonitorRetireAdmission {
  $script:proofCount++
  $run = 'original-run'
  if (($script:failure -eq 'before_run' -and $script:proofCount -eq 2) -or
      ($script:failure -eq 'after_run' -and $script:proofCount -eq 3)) { $run = 'changed-run' }
  $value = [pscustomobject]@{contract='monitor-task-retire-admission/v1'; task='\TEST';
    diagnosis=[pscustomobject]@{state='orphaned'; owner_sid='S-1-5-21-TEST';
      original_run_outcome='unknown'; run_id=$run}}
  return [pscustomobject]@{Text=($value | ConvertTo-Json -Depth 8); Value=$value}
}
function Assert-MonitorRetireAdmissionSame([string]$Before, [string]$After) {
  $beforeValue=ConvertFrom-Json $Before
  $afterValue=ConvertFrom-Json $After
  if ($beforeValue.diagnosis.run_id -cne $afterValue.diagnosis.run_id) {
    throw 'Original run changed'
  }
}
function Assert-MonitorOnlyDisabled([string]$After,[string]$Before) {
  if ($Before -cne 'before' -or $After -cne 'disabled') { throw 'Extra task XML change' }
}
$script:task = [pscustomobject]@{State=3; Xml='before'; EnabledValue=$true; MutationCount=0}
$script:task | Add-Member ScriptProperty Enabled {$this.EnabledValue} {
  param($value)
  if ($value -ne $false) { throw 'Enable was attempted' }
  if (@(Get-ChildItem -LiteralPath $taskRoot -Filter '*.intent.json').Count -ne 1 -or
      @(Get-ChildItem -LiteralPath $taskRoot -Filter '*.before.xml').Count -ne 1 -or
      @(Get-ChildItem -LiteralPath $taskRoot -Filter '*.original-unknown.json').Count -ne 1) {
    throw 'Original intent was not durable before mutation'
  }
  $this.MutationCount++
  $this.EnabledValue=$false; $this.State=1; $this.Xml='disabled'
  if ($script:failure -eq 'extra_xml') { $this.Xml='changed-action' }
  if ($script:failure -eq 'setter') { throw 'TEST unknown setter result' }
}
$script:task | Add-Member ScriptMethod GetInstances { param($flags) [pscustomobject]@{Count=0} }
$service = [pscustomobject]@{}
$service | Add-Member ScriptMethod GetRunningTasks { param($flags) @() }
$folder = [pscustomobject]@{}
$folder | Add-Member ScriptMethod GetTask { param($name) $script:task }
$failed = $false
try { $result=Invoke-MonitorTaskRetirement $script:task $service $folder '\TEST' }
catch { $failed = $true }
$confirmed = @(Get-ChildItem -LiteralPath $taskRoot -Filter '*.confirmed.json')
if ($script:failure -eq 'none') {
  if ($failed -or $script:task.MutationCount -ne 1 -or $confirmed.Count -ne 1 -or
      $result.original_run_outcome -cne 'unknown' -or $result.status -cne 'task_disabled') {
    throw 'Retirement confirmation failed'
  }
} else {
  if (-not $failed -or $confirmed.Count -ne 0) { throw 'Unknown outcome became confirmed' }
  if ($script:failure -eq 'before_run' -and $script:task.MutationCount -ne 0) {
    throw 'Changed original run granted disabling authority'
  }
}
'retirement_preserved_original_unknown'
"""
    body = body.replace("__ROOT__", literal(tmp_path)).replace("__FAILURE__", failure)
    assert powershell(body) == "retirement_preserved_original_unknown"
    assert (tmp_path / "active.json").read_text() == "ORIGINAL ACTIVE"
    assert (tmp_path / "running.lock").read_text() == "ORIGINAL LOCK"
    assert (tmp_path / "old-database-sentinel").read_text() == "ORIGINAL DATABASE"
    assert not (tmp_path / "completed.json").exists()
    assert len(list(tmp_path.glob("*.intent.json"))) == 1


def test_actual_com_enabled_only_xml_change_is_not_registration():
    from laicai.market import monitor_runtime as runtime

    root = ROOT / ".local" / ("f" * 32)
    document = {"owner_sid": runtime.windows.current_sid(), "python": sys.executable}
    with patch.object(runtime, "load_profile", return_value=(root, document, {}, "a" * 64)):
        expected = runtime.task_xml(root)
    encoded = base64.b64encode(expected.encode("utf-8")).decode("ascii")
    result = powershell(f"""
$service=New-Object -ComObject 'Schedule.Service'
$service.Connect()
$definition=$service.NewTask(0)
$definition.XmlText=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}'))
$before=$definition.XmlText
$definition.Settings.Enabled=$false
@{{before=$before; after=$definition.XmlText}} | ConvertTo-Json -Compress
""")
    observed = json.loads(result)
    assert runtime.only_task_disabled(observed["after"], observed["before"])


def test_retirement_proof_comparison_preserves_utc_strings_and_exact_native_ticks():
    from laicai.market import monitor_runtime as runtime

    native = {
        "pid": 5000,
        "parent_pid": 4999,
        "created_at_ticks": 134401715576085709,
        "image": sys.executable,
    }

    def absent(value):
        return {"expected": value, "state": "absent", "actual": None, "exit_code": None}

    unused = {"expected": None, "state": "not_applicable", "actual": None, "exit_code": None}
    diagnosis = {
        "contract": "monitor-runtime-diagnosis/v1",
        "observed_at": "2026-12-03T00:00:00.123456+00:00",
        "profile_id": "f" * 32,
        "run_id": "e" * 32,
        "owner_sid": runtime.windows.current_sid(),
        **{
            key: "a" * 64
            for key in (
                "profile_sha256",
                "bootstrap_sha256",
                "active_sha256",
                "launch_sha256",
                "ready_sha256",
            )
        },
        "active_present": True,
        "running_lock_present": True,
        "postmaster_pid_present": False,
        "original_run_outcome": "unknown",
        "state": "orphaned",
        "reason": "ORIGINAL_PROCESSES_NOT_RUNNING",
        "source_status": "not_checked",
        "processes": {
            "host": absent(native),
            "postgres": absent(native | {"pid": 5001}),
            "host_launcher": unused,
            "relay_server": unused,
            "relay_launcher": unused,
        },
        "listeners": {"8060": [], "8062": [], "15434": []},
    }
    original = {
        "contract": "monitor-task-retire-admission/v1",
        "task": "\\LaicaiMonitor_" + "f" * 32,
        "diagnosis": diagnosis,
        **{
            key: "b" * 64
            for key in ("install_intent_sha256", "expected_xml_sha256", "registered_xml_sha256")
        },
    }
    later = original | {
        "diagnosis": diagnosis | {"observed_at": "2026-12-03T00:00:01.123456+00:00"}
    }
    encoded = [base64.b64encode(json.dumps(value).encode()).decode() for value in (original, later)]
    assert (
        powershell(f"""
$taskPython={literal(sys.executable)}
$beforeText=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded[0]}'))
$afterText=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded[1]}'))
Assert-MonitorRetireAdmissionSame $beforeText $afterText
'original_json_clocks_and_ticks_preserved'
""")
        == "original_json_clocks_and_ticks_preserved"
    )
