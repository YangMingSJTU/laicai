"""Pure task XML/guards. Never registers a Task, starts a service or uses SQL."""

import base64
import io
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest
from laicai.market import monitor_runtime as profile
from laicai.market import monitor_windows
from laicai.platform import local_control as control

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / "scripts/monitor-public-bridge-task.ps1"
PWSH = shutil.which("pwsh")
SID = "S-1-5-21-100-200-300-1001"
DEP = "a" * 32
pytestmark = pytest.mark.skipif(os.name != "nt" or PWSH is None, reason="PowerShell7 on Windows")


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def powershell(body):
    prefix = f"""
$ErrorActionPreference = 'Stop'
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile(
    {literal(SOURCE)},[ref]$tokens,[ref]$errors)
if($errors.Count){{throw 'Script parse failed'}}
foreach($name in @('Get-PublicBridgeTaskHelper','Write-PublicBridgeTaskOnce',
    'Get-PublicBridgeTaskUtcNow',
    'Get-PublicBridgeTask','Assert-PublicBridgeTaskIdle','Assert-WatchdogLeaseReceipt',
    'Invoke-PublicBridgeTaskRemoval')){{
  $node=$ast.Find({{param($part)
    $part -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
      $part.Name -eq $name
  }},$true)
  if($null -eq $node){{throw 'Function missing'}}
  . ([scriptblock]::Create($node.Extent.Text))
}}
"""
    encoded = base64.b64encode((prefix + body).encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        cwd=REPO,
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture(scope="module")
def helper():
    raw = powershell(
        "[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes((Get-PublicBridgeTaskHelper)))"
    )
    namespace = {"__name__": "TEST_supervisor_task_helper"}
    exec(compile(base64.b64decode(raw), str(SOURCE) + ":helper", "exec"), namespace)
    return namespace


@pytest.fixture
def case(tmp_path, monkeypatch, helper):
    root = tmp_path / ("a" * 32)
    root.mkdir()
    monkeypatch.setattr(profile.windows, "current_sid", lambda: SID)

    def private(path, *, create=False):
        if create:
            path.mkdir()
        assert path.is_dir()
        return path

    def write(path, value):
        raw = control.encode(value)
        with path.open("xb") as stream:
            stream.write(raw)
        return helper["sha"](raw)

    monkeypatch.setattr(control, "_private", private)
    monkeypatch.setattr(control, "_write", write)
    binding = {
        "root": str(root),
        "owner_sid": SID,
        "created_at": "2026-12-07T04:20:31.987654Z",
        "python": sys.executable,
        "script": str(REPO / "scripts/public_monitor_bridge.py"),
        "script_sha256": "f" * 64,
        "dependency_seals": {str(REPO / "scripts/public_monitor_bridge.py"): "f" * 64},
        "binding_sha256": "b" * 64,
        "upstream_binding_sha256": "c" * 64,
    }
    loads = []

    def load(value):
        assert Path(value) == root
        loads.append(True)
        return dict(binding)

    monkeypatch.setitem(helper, "bridge_binding", load)
    return SimpleNamespace(root=root, binding=binding, helper=helper, loads=loads, write=write)


def installed(case):
    helper = case.helper
    value = helper["create"](case.root, DEP)
    directory = Path(value["receipt_dir"])
    registered = value["expected_xml"].encode("utf8")
    helper["write_bytes"](directory / "registered.xml", registered)
    case.write(
        directory / "install-confirmed.json",
        {
            "contract": "monitor-public-bridge-task-installed/v1",
            "task": value["task_name"],
            "status": "registered",
            "binding_sha256": value["binding_sha256"],
            "expected_xml_sha256": value["expected_xml_sha256"],
            "registered_xml_sha256": helper["sha"](registered),
            "recorded_at": control.now(),
        },
    )
    return helper["original"](case.root, DEP)


def test_prepare_is_readonly_current_and_has_exact_least_privilege_xml(case):
    original = dict(profile.windows._SETTINGS)
    value = case.helper["plan"](case.root, DEP)
    assert len(case.loads) == 2 and not list(case.root.iterdir())
    assert value["task_name"] == "\\LaicaiMonitorPublicBridge_" + case.root.name
    xml = ET.fromstring(value["expected_xml"])
    ns = {"t": profile.windows.NS}

    def get(path):
        return xml.find(path, ns).text

    assert get("t:Principals/t:Principal/t:UserId") == SID
    assert get("t:Principals/t:Principal/t:LogonType") == "InteractiveToken"
    assert get("t:Principals/t:Principal/t:RunLevel") == "LeastPrivilege"
    assert get("t:Triggers/t:LogonTrigger/t:UserId") == SID
    assert get("t:Settings/t:MultipleInstancesPolicy") == "IgnoreNew"
    assert get("t:Settings/t:ExecutionTimeLimit") == "PT0S"
    assert get("t:Settings/t:Hidden") == "true"
    assert get("t:Settings/t:AllowHardTerminate") == "false"
    assert get("t:Settings/t:StartWhenAvailable") == "true"
    assert xml.find("t:Settings/t:RestartOnFailure", ns) is None
    assert get("t:Triggers/t:TimeTrigger/t:Repetition/t:Interval") == "PT1M"
    assert get("t:Triggers/t:TimeTrigger/t:Repetition/t:StopAtDurationEnd") == "false"
    assert xml.find("t:Triggers/t:TimeTrigger/t:Repetition/t:Duration", ns) is None
    assert get("t:Triggers/t:TimeTrigger/t:StartBoundary") == "2026-12-07T04:20:31Z"
    assert value["start_boundary"] == "2026-12-07T04:20:31Z"
    assert get("t:Actions/t:Exec/t:Arguments") == subprocess.list2cmdline(
        [
            "-I",
            "-B",
            str(REPO / "scripts/public_monitor_bridge.py"),
            "run",
            "--root",
            str(case.root),
        ]
    )
    assert value["bridge_config_sha256"] in get("t:RegistrationInfo/t:Description")
    assert profile.windows._SETTINGS == original
    assert case.helper["matching_watchdog_task"](value["expected_xml"], value["expected_xml"])


@pytest.mark.parametrize(
    "old,new",
    [
        ("LeastPrivilege", "HighestAvailable"),
        ("PT0S", "PT72H"),
        ("PT1M", "PT30S"),
        ("<StopAtDurationEnd>false", "<StopAtDurationEnd>true"),
        ("IgnoreNew", "Parallel"),
        (DEP, "e" * 32),
        ("-I -B", "-B"),
        ("<AllowHardTerminate>false", "<AllowHardTerminate>true"),
    ],
)
def test_whole_task_comparison_rejects_widening_or_different_deployment(case, old, new):
    xml = case.helper["plan"](case.root, DEP)["expected_xml"]
    assert old in xml
    assert not case.helper["matching_watchdog_task"](xml.replace(old, new), xml)


def test_creation_is_create_new_and_original_inspection_needs_no_current_profile(case, monkeypatch):
    value = installed(case)
    assert value["install_confirmed"] is True
    before = {path.name: path.read_bytes() for path in Path(value["receipt_dir"]).iterdir()}
    monkeypatch.setitem(
        case.helper, "bridge_binding", lambda *a, **k: pytest.fail("current bridge source")
    )
    monkeypatch.setattr(profile, "load_profile", lambda *a, **k: pytest.fail("profile"))
    monkeypatch.setattr(profile, "load_secret", lambda *a, **k: pytest.fail("secret"))
    monkeypatch.setattr(profile, "inspect_database", lambda *a, **k: pytest.fail("SQL"))
    assert case.helper["original"](case.root, DEP) == value
    assert {path.name: path.read_bytes() for path in Path(value["receipt_dir"]).iterdir()} == before


def test_original_install_intent_is_never_overwritten(case):
    value = case.helper["create"](case.root, DEP)
    original = (Path(value["receipt_dir"]) / "install-intent.json").read_bytes()
    with pytest.raises(FileExistsError):
        case.helper["create"](case.root, DEP)
    assert (Path(value["receipt_dir"]) / "install-intent.json").read_bytes() == original
    assert value["install_confirmed"] is False


@pytest.mark.parametrize("change", ["expected", "registered", "binding", "confirmation"])
def test_original_xml_and_receipt_corruption_is_not_adopted(case, change):
    value = installed(case)
    directory = Path(value["receipt_dir"])
    if change in {"expected", "registered"}:
        path = directory / (change + ".xml")
        path.write_bytes(path.read_bytes().replace(b"PT1M", b"PT30S"))
    else:
        path = directory / ("binding.json" if change == "binding" else "install-confirmed.json")
        document, _ = control._read(path)
        document["bridge_id" if change == "binding" else "binding_sha256"] = "f" * 32
        path.write_bytes(control.encode(document))
    with pytest.raises((profile.RuntimeRejected, control.ControlError)):
        case.helper["original"](case.root, DEP)


@pytest.mark.parametrize("mode", ["normal", "busy", "marker", "wrong_release", "close_unknown"])
def test_remove_lease_only_releases_after_explicit_bound_handshake(case, monkeypatch, capsys, mode):
    installed(case)
    handles = []

    class Lease:
        def __init__(self, root):
            assert root == case.root
            self.cleanup_confirmed = False
            handles.append(self)

        def __enter__(self):
            if mode == "busy":
                raise monitor_windows.LeaseBusy()
            return self

        def __exit__(self, *_):
            self.cleanup_confirmed = mode != "close_unknown"

    monkeypatch.setattr(monitor_windows, "StoreLease", Lease)
    nonce = "e" * 32
    monkeypatch.setattr(
        sys, "stdin", io.StringIO("release:" + ("bad" if mode == "wrong_release" else nonce) + "\n")
    )
    if mode == "marker":
        (case.root / "bridge-active.json").write_text("TEST unknown")
    if mode == "normal":
        case.helper["lease"](case.root, DEP, nonce)
    else:
        with pytest.raises((profile.RuntimeRejected, monitor_windows.LeaseBusy)):
            case.helper["lease"](case.root, DEP, nonce)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(lines) == (
        2 if mode == "normal" else 1 if mode in {"wrong_release", "close_unknown"} else 0
    )
    if lines:
        assert lines[0]["held"] is True and lines[0]["nonce"] == nonce
        assert lines[0]["task"] == "\\LaicaiMonitorPublicBridge_" + case.root.name
    if mode == "normal":
        assert lines[1]["released"] is True and handles[0].cleanup_confirmed


@pytest.mark.parametrize(
    "state,instances,hidden,allowed",
    [
        (3, 0, 0, True),
        (1, 0, 0, False),
        (2, 0, 0, False),
        (4, 0, 0, False),
        (3, 1, 0, False),
        (3, 0, 1, False),
    ],
)
def test_queued_running_or_hidden_instances_block_removal(
    tmp_path, state, instances, hidden, allowed
):
    assert (
        powershell(f"""
$taskRoot={literal(tmp_path)}
$task=[pscustomobject]@{{State={state};Count={instances}}}
$task | Add-Member ScriptMethod GetInstances {{
  param($flags) [pscustomobject]@{{Count=$this.Count}}
}}
$service=[pscustomobject]@{{Count={hidden}}}
$service | Add-Member ScriptMethod GetRunningTasks {{
  param($flags) if($flags -ne 1){{throw 'Hidden tasks omitted'}}
  if($this.Count){{[pscustomobject]@{{Path='original'}}}}
}}
$permitted=$true
try{{Assert-PublicBridgeTaskIdle $task $service 'original'}}catch{{$permitted=$false}}
if($permitted -ne {"$true" if allowed else "$false"}){{throw 'Idle boundary failed'}}
'idle_guard_verified'
""")
        == "idle_guard_verified"
    )


@pytest.mark.parametrize("marker", ["bridge-active.json"])
def test_any_original_active_marker_blocks_removal(tmp_path, marker):
    (tmp_path / marker).write_text("TEST original unknown")
    assert (
        powershell(f"""
$taskRoot={literal(tmp_path)}
$task=[pscustomobject]@{{State=3}}
$task | Add-Member ScriptMethod GetInstances {{param($flags) [pscustomobject]@{{Count=0}}}}
$service=[pscustomobject]@{{}}
$service | Add-Member ScriptMethod GetRunningTasks {{param($flags)}}
$blocked=$false
try{{Assert-PublicBridgeTaskIdle $task $service 'original'}}catch{{$blocked=$true}}
if(-not $blocked){{throw 'Original marker ignored'}}
'original_marker_retained'
""")
        == "original_marker_retained"
    )


@pytest.mark.parametrize(
    "change", [None, "nonce", "bridge_config_sha256", "binding_sha256", "held", "extra"]
)
def test_lease_receipt_requires_exact_original_binding(tmp_path, change):
    receipt = {
        "contract": "monitor-public-bridge-task-remove-lease/v1",
        "root": str(tmp_path),
        "bridge_id": DEP,
        "bridge_config_sha256": "b" * 64,
        "binding_sha256": "c" * 64,
        "task": "original",
        "nonce": "e" * 32,
        "held": True,
    }
    if change == "held":
        receipt[change] = 1
    elif change is not None:
        receipt[change] = "foreign"
    encoded = base64.b64encode(json.dumps(receipt).encode()).decode()
    assert (
        powershell(f"""
$taskRoot={literal(tmp_path)};$BridgeId='{DEP}';$taskName='original'
$plan=[pscustomobject]@{{bridge_config_sha256=('b'*64);binding_sha256=('c'*64)}}
$receipt=[Text.Encoding]::UTF8.GetString(
  [Convert]::FromBase64String('{encoded}')) | ConvertFrom-Json
$allowed=$true
try{{Assert-WatchdogLeaseReceipt $receipt $plan ('e'*32) 'held'}}catch{{$allowed=$false}}
if($allowed -ne {"$true" if change is None else "$false"}){{throw 'Lease receipt not closed'}}
'lease_receipt_verified'
""")
        == "lease_receipt_verified"
    )


def test_script_has_no_run_stop_update_or_automatic_resume_actions():
    source = SOURCE.read_text(encoding="utf8")
    assert "RegisterTask($taskName, $taskPlan.expected_xml, 2," in source
    assert "GetRunningTasks(1)" in source
    assert "'resume'" in source  # Returned as an explicit command only.
    for forbidden in (
        ".Run(",
        ".Stop(",
        ".Kill(",
        "Stop-Process",
        "RegisterTaskDefinition(",
        "TASK_CREATE_OR_UPDATE",
        "Enabled = $false",
    ):
        assert forbidden not in source


@pytest.mark.parametrize(
    "mode",
    [
        "normal",
        "lease_busy",
        "changed_xml",
        "new_hidden_instance",
        "hidden_after_delete",
        "lease_lost",
        "release_unknown",
    ],
)
def test_remove_mutates_only_original_task_under_held_lease_and_keeps_unknown(tmp_path, mode):
    assert (
        powershell(f"""
$taskRoot={literal(tmp_path)};$BridgeId='{DEP}';$taskName='original'
$script:mode='{mode}';$script:deleted=$false;$script:released=$false
$script:leaseHeld=$false;$script:lookups=0;$script:checks=0
$task=[pscustomobject]@{{State=3;Xml='expected'}}
$task | Add-Member ScriptMethod GetInstances {{param($flags) [pscustomobject]@{{Count=0}}}}
$folder=[pscustomobject]@{{Original=$task}}
$folder | Add-Member ScriptMethod GetTask {{
  param($name)
  if($name -cne 'original'){{throw 'Foreign name'}}
  $script:lookups++
  if($script:deleted){{throw [IO.FileNotFoundException]::new('Missing')}}
  if($script:lookups -eq 2 -and $script:mode -eq 'changed_xml'){{$this.Original.Xml='foreign'}}
  return $this.Original
}}
$folder | Add-Member ScriptMethod DeleteTask {{
  param($name,$flags)
  if($name -cne 'original' -or $flags -ne 0 -or -not $script:leaseHeld){{throw 'Unsafe delete'}}
  $script:deleted=$true
}}
$service=[pscustomobject]@{{}}
$service | Add-Member ScriptMethod GetRunningTasks {{
  param($flags)
  if($flags -ne 1){{throw 'Hidden instances omitted'}}
  $script:checks++
  if($script:checks -ge 2 -and $script:mode -eq 'new_hidden_instance'){{
    [pscustomobject]@{{Path='original'}}
  }}
  if($script:checks -ge 3 -and $script:mode -eq 'hidden_after_delete'){{
    [pscustomobject]@{{Path='original'}}
  }}
}}
function Invoke-PublicBridgeTaskHelper([string]$Action){{
  if($Action -ne 'stopped'){{throw 'Unexpected mode'}}
}}
function Assert-PublicBridgeTaskXml([string]$Actual,[string]$Expected){{
  if($Actual -cne 'expected' -or $Expected -cne 'expected'){{throw 'Foreign XML'}}
}}
function Start-PublicBridgeTaskLease([object]$Plan,[string]$Nonce){{
  if($script:mode -eq 'lease_busy'){{throw 'Busy'}}
  $script:leaseHeld=$true
  return [pscustomobject]@{{HasExited=($script:mode -eq 'lease_lost')}}
}}
function Close-PublicBridgeTaskLease([object]$Process,[object]$Plan,[string]$Nonce){{
  $script:released=$true;$script:leaseHeld=$false
  if($script:mode -eq 'release_unknown'){{throw 'Original close unknown'}}
}}
$plan=[pscustomobject]@{{install_confirmed=$true;expected_xml='expected';receipt_dir=$taskRoot;
  bridge_config_sha256=('b'*64);binding_sha256=('c'*64)}}
$confirmed=$true
try{{$null=Invoke-PublicBridgeTaskRemoval $folder $service $plan}}catch{{$confirmed=$false}}
if($confirmed -ne ($script:mode -eq 'normal')){{throw 'Wrong final claim'}}
if($script:deleted -ne ($script:mode -in @('normal','release_unknown','hidden_after_delete'))){{
  throw 'Wrong delete boundary'
}}
if($script:released -ne ($script:mode -ne 'lease_busy')){{throw 'Owned lease was not released'}}
$intents=@(Get-ChildItem -LiteralPath $taskRoot -Filter '*.intent.json')
$final=@(Get-ChildItem -LiteralPath $taskRoot -Filter '*.confirmed.json')
if($intents.Count -ne 1 -or $final.Count -ne $(if($script:mode -eq 'normal'){{1}}else{{0}})){{
  throw 'Unknown outcome was overwritten'
}}
$intent=Get-Content -LiteralPath $intents[0].FullName -Raw | ConvertFrom-Json
if($intent.status -cne 'outcome_unconfirmed'){{throw 'Original intent relabeled'}}
'remove_boundary_verified'
""")
        == "remove_boundary_verified"
    )


def test_lookup_only_treats_exact_missing_hresult_as_absent():
    assert (
        powershell("""
$folder=[pscustomobject]@{}
$folder | Add-Member ScriptMethod GetTask {
  param($name) throw [UnauthorizedAccessException]::new('PRIVATE')
}
$blocked=$false
try{Get-PublicBridgeTask $folder 'original'}catch{
  $blocked=$_.Exception.Message -eq 'Task lookup was not confirmed.'
}
if(-not $blocked){throw 'Unknown access became absence'}
$missing=[pscustomobject]@{}
$missing | Add-Member ScriptMethod GetTask {
  param($name) throw [IO.FileNotFoundException]::new('Missing')
}
if($null -ne (Get-PublicBridgeTask $missing 'original')){throw 'Missing became owned'}
'lookup_boundary_verified'
""")
        == "lookup_boundary_verified"
    )


def test_new_powershell_receipt_is_explicit_six_digit_utc(helper):
    value = powershell("Get-PublicBridgeTaskUtcNow")
    assert len(value) == 27 and value.endswith("Z")
    control.clock(value)


def test_original_actual_seven_digit_install_receipt_remains_byte_identical(case):
    value = installed(case)
    path = Path(value["receipt_dir"]) / "install-confirmed.json"
    receipt, _ = control._read(path)
    receipt["recorded_at"] = "2026-12-07T03:58:51.5701973Z"
    path.write_bytes(control.encode(receipt))
    original = path.read_bytes()
    assert case.helper["original"](case.root, DEP)["install_confirmed"] is True
    assert path.read_bytes() == original
    with pytest.raises(control.ControlError):
        control.clock(receipt["recorded_at"])  # Existing control/source clocks are not loosened.


@pytest.mark.parametrize(
    "value",
    [
        "2026-12-07T03:58:51.57019733Z",
        "2026-12-07T11:58:51.5701973+08:00",
        "2026-02-30T03:58:51.5701973Z",
        123,
    ],
)
def test_task_only_legacy_clock_rejects_non_utc_or_invalid_shape(helper, value):
    with pytest.raises((control.ControlError, ValueError)):
        helper["receipt_clock"](value)


@pytest.mark.parametrize("form", ["offset", "utc_offset", "local_naive", "zero_fraction"])
def test_only_new_time_boundary_normalizes_scheduler_timezone_representation(case, form):
    value = case.helper["plan"](case.root, DEP)
    xml = value["expected_xml"]
    original = value["start_boundary"]
    if form == "offset":
        replacement = "2026-12-07T12:20:31+08:00"
    elif form == "utc_offset":
        replacement = "2026-12-07T04:20:31+00:00"
    elif form == "zero_fraction":
        replacement = "2026-12-07T04:20:31.0000000Z"
    else:
        replacement = (
            datetime(2026, 12, 7, 4, 20, 31, tzinfo=UTC)
            .astimezone()
            .replace(tzinfo=None)
            .isoformat(timespec="seconds")
        )
    actual = xml.replace(original, replacement)
    assert case.helper["matching_watchdog_task"](actual, xml)
    assert not profile.matching_task(actual, xml)  # Original generic task comparator is unchanged.
    assert value["start_boundary"] == original  # No stored manifest or XML was rewritten.


@pytest.mark.parametrize(
    "change", ["second", "fraction", "duration", "end", "duplicate", "missing"]
)
def test_boundary_normalization_never_relaxes_other_trigger_contract(case, change):
    value = case.helper["plan"](case.root, DEP)
    xml = value["expected_xml"]
    start = value["start_boundary"]
    if change == "second":
        actual = xml.replace(start, "2026-12-07T04:20:32Z")
    elif change == "fraction":
        actual = xml.replace(start, "2026-12-07T04:20:31.000001Z")
    elif change == "duration":
        actual = xml.replace("</Repetition>", "<Duration>PT0S</Duration></Repetition>")
    elif change == "end":
        actual = xml.replace(
            "</TimeTrigger>", "<EndBoundary>2027-01-01T00:00:00Z</EndBoundary></TimeTrigger>"
        )
    elif change == "missing":
        actual = xml.replace("<StartBoundary>" + start + "</StartBoundary>", "")
    else:
        actual = xml.replace(
            "</Triggers>",
            "<TimeTrigger><StartBoundary>" + start + "</StartBoundary></TimeTrigger></Triggers>",
        )
    assert not case.helper["matching_watchdog_task"](actual, xml)


def test_new_bridge_task_is_independent_of_original_supervisor_tasks():
    old = REPO / "scripts/monitor-watchdog-task.ps1"
    assert "monitor-watchdog-task-plan/v1" in old.read_text(encoding="utf8")
    source = SOURCE.read_text(encoding="utf8")
    assert "monitor-public-bridge-task-plan/v1" in source and "public_monitor_bridge.py" in source
    assert "RestartOnFailure" not in source and "TimeTrigger" in source
    assert "monitor_supervisor" not in source


def test_registration_preserves_returned_and_observed_xml_before_admission():
    source = SOURCE.read_text(encoding="utf8")
    register = source.index("$registered = $taskFolder.RegisterTask(")
    returned = source.index("'registration-returned.xml'", register)
    admit = source.index("Assert-PublicBridgeTaskXml $registered.Xml", register)
    observed = source.index("'registration-observed.xml'", admit)
    admit_observed = source.index("Assert-PublicBridgeTaskXml $taskExisting.Xml", admit)
    assert register < returned < admit < observed < admit_observed
    assert "instance_started" not in source
    assert "task_run_invoked=$false" in source
    assert "actual_instance_start='not_observed_by_install'" in source


@pytest.mark.parametrize("which", ["enabled", "end"])
def test_time_trigger_schema_default_omission_is_equivalent_but_inversion_rejected(case, which):
    value = case.helper["plan"](case.root, DEP)
    xml = value["expected_xml"]
    ns = "{" + profile.windows.NS + "}"
    tree = ET.fromstring(xml)
    timed = tree.find(ns + "Triggers/" + ns + "TimeTrigger")
    parent = timed if which == "enabled" else timed.find(ns + "Repetition")
    tag = ns + ("Enabled" if which == "enabled" else "StopAtDurationEnd")
    leaf = parent.find(tag)
    parent.remove(leaf)
    actual = ET.tostring(tree, encoding="unicode")
    assert case.helper["matching_watchdog_task"](actual, xml)
    ET.SubElement(parent, tag).text = "false" if which == "enabled" else "true"
    assert not case.helper["matching_watchdog_task"](ET.tostring(tree, encoding="unicode"), xml)


@pytest.mark.parametrize(
    "change", ["extra", "root", "sid", "script", "hash", "dependency", "empty"]
)
def test_bridge_task_prepare_rejects_invalid_binding_metadata(case, monkeypatch, change):
    binding = dict(case.binding)
    if change == "extra":
        binding["unexpected"] = True
    elif change == "root":
        binding["root"] = str(case.root.parent)
    elif change == "sid":
        binding["owner_sid"] = "S-1-5-21-1-2-3-1001"
    elif change == "script":
        binding["script"] = str(REPO / "scripts/foreign.py")
    elif change == "hash":
        binding["binding_sha256"] = "invalid"
    elif change == "empty":
        binding["dependency_seals"] = {}
    else:
        binding["dependency_seals"] = {"relative.py": "f" * 64}
    monkeypatch.setitem(case.helper, "bridge_binding", lambda _: binding)
    with pytest.raises((control.ControlError, profile.RuntimeRejected)):
        case.helper["plan"](case.root, DEP)


def test_bridge_binding_is_rechecked_before_any_task_registration(case, monkeypatch):
    calls = 0

    def changing(_):
        nonlocal calls
        calls += 1
        return dict(case.binding, script_sha256=("f" if calls == 1 else "e") * 64)

    monkeypatch.setitem(case.helper, "bridge_binding", changing)
    with pytest.raises((control.ControlError, profile.RuntimeRejected)):
        case.helper["plan"](case.root, DEP)
    assert calls == 2 and not list(case.root.iterdir())


@pytest.mark.parametrize(
    "change", ["valid", "missing", "running", "wrong_binding", "copy_mismatch"]
)
def test_remove_only_accepts_original_stopped_intent(case, change):
    if change == "missing":
        case.helper["stopped"](case.root, "b" * 64)
        return
    directory = case.root / "bridge-control"
    (directory / "commands").mkdir(parents=True)
    value = {
        "contract": "public-monitor-bridge-desired/v1",
        "binding_sha256": "b" * 64,
        "command_id": "f" * 32,
        "desired": "stopped",
        "requested_at": control.now(),
    }
    if change == "running":
        value["desired"] = "running"
    if change == "wrong_binding":
        value["binding_sha256"] = "c" * 64
    case.write(directory / "desired.json", value)
    original = dict(value)
    if change == "copy_mismatch":
        original["command_id"] = "e" * 32
    case.write(directory / "commands" / (value["command_id"] + ".json"), original)
    if change == "valid":
        case.helper["stopped"](case.root, "b" * 64)
    else:
        with pytest.raises((control.ControlError, profile.RuntimeRejected)):
            case.helper["stopped"](case.root, "b" * 64)
