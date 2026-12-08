"""Isolated PowerShell checks: no database or application service startup."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "scripts" / "backend-runtime-check.ps1"
START = ROOT / "scripts" / "start-backend.ps1"
PRIVATE = "SYNTHETIC_PRIVATE_RUNTIME_CANARY"
EXPECTED = {
    "contract": "local-runtime-expected/v2",
    "schema_revision": "0051_intraday_monitor",
    "source_fingerprint": "a" * 64,
    "database_target_fingerprint": "b" * 64,
    "access_policy_fingerprint": "e" * 64,
}
RUNTIME = EXPECTED | {
    "contract": "local-runtime/v2",
    "api_instance_id": "f85ac9df-934a-47b6-b877-9d40c4ba243e",
    "started_at": "2026-10-21T00:00:00.123456Z",
    "scope": "api_process",
}


def _wire(value):
    return json.dumps(value, separators=(",", ":"))


def _disabled_auth_environment():
    environment = os.environ.copy()
    environment.pop("LAICAI_AUTH_ENABLED", None)
    return environment


def _case(name, kind, value, accepted=False, **kwargs):
    return dict(name=name, kind=kind, value=value, accepted=accepted, **kwargs)


CASES = [
    _case("expected", "expected", _wire(EXPECTED), True),
    _case("expected-v1", "expected", _wire(EXPECTED | {"contract": "local-runtime-expected/v1"})),
    _case("runtime-v1", "runtime", _wire(RUNTIME | {"contract": "local-runtime/v1"})),
    _case(
        "expected-policy-missing",
        "expected",
        _wire({k: v for k, v in EXPECTED.items() if k != "access_policy_fingerprint"}),
    ),
    _case(
        "expected-policy-uppercase",
        "expected",
        _wire(EXPECTED | {"access_policy_fingerprint": "E" * 64}),
    ),
    _case(
        "expected-policy-newline",
        "expected",
        _wire(EXPECTED | {"access_policy_fingerprint": "e" * 64 + "\n"}),
    ),
    _case(
        "runtime-policy-mismatch",
        "runtime",
        _wire(RUNTIME | {"access_policy_fingerprint": "f" * 64}),
    ),
    _case(
        "runtime-policy-missing",
        "runtime",
        _wire({k: v for k, v in RUNTIME.items() if k != "access_policy_fingerprint"}),
    ),
    _case(
        "runtime-private-binding",
        "runtime",
        _wire(RUNTIME | {"access_configuration_fingerprint": PRIVATE}),
    ),
    _case(
        "previous-head",
        "expected",
        _wire(EXPECTED | {"schema_revision": "0039_decision_source_events"}),
    ),
    _case("runtime", "runtime", _wire(RUNTIME), True),
    _case(
        "expected-previous-current-head",
        "expected",
        _wire(EXPECTED | {"schema_revision": "0044_exchange_schedule"}),
    ),
    _case(
        "expected-previous-stock-cash-head",
        "expected",
        _wire(EXPECTED | {"schema_revision": "0045_stock_cash_evidence"}),
    ),
    _case(
        "runtime-previous-current-head",
        "runtime",
        _wire(RUNTIME | {"schema_revision": "0044_exchange_schedule"}),
    ),
    _case(
        "utc-offset-zero",
        "runtime",
        _wire(RUNTIME | {"started_at": "2026-10-21T00:00:00+00:00"}),
        True,
    ),
    _case("pair", "pair", _wire(RUNTIME), True),
    _case("http", "http", _wire(RUNTIME), True),
    _case("empty", "json", ""),
    _case("html", "json", "<html>" + PRIVATE + "</html>"),
    _case("array", "json", "[]"),
    _case("json-null", "json", "null"),
    _case("json-trailing", "json", _wire(EXPECTED) + PRIVATE),
    _case("json-comment", "json", "/* private */" + _wire(EXPECTED)),
    _case("json-duplicate", "json", '{"contract":"first","contract":"' + PRIVATE + '"}'),
    _case("json-too-large", "json", _wire({"private": PRIVATE * 600})),
    _case("json-too-deep", "json", '{"nested":' * 18 + "null" + "}" * 18),
    _case("expected-extra", "expected", _wire(EXPECTED | {"private": PRIVATE})),
    _case(
        "expected-missing",
        "expected",
        _wire({k: v for k, v in EXPECTED.items() if k != "contract"}),
    ),
    _case(
        "expected-case-key",
        "expected",
        _wire(
            {"Contract": EXPECTED["contract"]}
            | {k: v for k, v in EXPECTED.items() if k != "contract"}
        ),
    ),
    _case(
        "expected-old-head",
        "expected",
        _wire(EXPECTED | {"schema_revision": "0033_stock_profiles"}),
    ),
    _case(
        "expected-old-contract",
        "expected",
        _wire(EXPECTED | {"contract": "local-runtime-expected/v0"}),
    ),
    _case(
        "expected-uppercase-hash", "expected", _wire(EXPECTED | {"source_fingerprint": "A" * 64})
    ),
    _case("runtime-extra", "runtime", _wire(RUNTIME | {"private": PRIVATE})),
    _case("runtime-missing", "runtime", _wire({k: v for k, v in RUNTIME.items() if k != "scope"})),
    _case("runtime-wrong-contract", "runtime", _wire(RUNTIME | {"contract": EXPECTED["contract"]})),
    _case("runtime-wrong-scope", "runtime", _wire(RUNTIME | {"scope": "worker"})),
    _case(
        "runtime-wrong-head", "runtime", _wire(RUNTIME | {"schema_revision": "0033_stock_profiles"})
    ),
    _case("runtime-wrong-source", "runtime", _wire(RUNTIME | {"source_fingerprint": "c" * 64})),
    _case(
        "runtime-wrong-target",
        "runtime",
        _wire(RUNTIME | {"database_target_fingerprint": "c" * 64}),
    ),
    _case("runtime-short-hash", "runtime", _wire(RUNTIME | {"source_fingerprint": "a" * 63})),
    _case("runtime-private", "runtime", _wire(RUNTIME | {"source_fingerprint": PRIVATE})),
    _case("runtime-numeric-schema", "runtime", _wire(RUNTIME | {"schema_revision": 39})),
    _case("runtime-bool-scope", "runtime", _wire(RUNTIME | {"scope": True})),
    _case("runtime-null-time", "runtime", _wire(RUNTIME | {"started_at": None})),
    _case(
        "runtime-uppercase-uuid",
        "runtime",
        _wire(RUNTIME | {"api_instance_id": RUNTIME["api_instance_id"].upper()}),
    ),
    _case(
        "runtime-braced-uuid",
        "runtime",
        _wire(RUNTIME | {"api_instance_id": "{" + RUNTIME["api_instance_id"] + "}"}),
    ),
    _case("runtime-uuid-short", "runtime", _wire(RUNTIME | {"api_instance_id": "123"})),
    _case("runtime-naive-time", "runtime", _wire(RUNTIME | {"started_at": "2026-10-21T00:00:00"})),
    _case(
        "runtime-offset-time",
        "runtime",
        _wire(RUNTIME | {"started_at": "2026-10-21T08:00:00+08:00"}),
    ),
    _case(
        "runtime-invalid-time", "runtime", _wire(RUNTIME | {"started_at": "2026-02-30T00:00:00Z"})
    ),
    _case("runtime-space-time", "runtime", _wire(RUNTIME | {"started_at": "2026-10-21 00:00:00Z"})),
    _case("runtime-duplicate-key", "runtime", _wire(RUNTIME)[:-1] + ',"scope":"api_process"}'),
    _case(
        "pair-instance-rollover",
        "pair",
        _wire(RUNTIME | {"api_instance_id": "a85ac9df-934a-47b6-b877-9d40c4ba243e"}),
    ),
    _case("pair-start-rollover", "pair", _wire(RUNTIME | {"started_at": "2026-10-21T00:00:01Z"})),
    _case("http-404", "http", _wire(RUNTIME), status=404),
    _case("http-redirect", "http", _wire(RUNTIME), status=307),
    _case(
        "http-followed-redirect", "http", _wire(RUNTIME), uri="http://127.0.0.1:8001/api/v1/runtime"
    ),
    _case("http-missing-no-store", "http", _wire(RUNTIME), cache=""),
    _case("http-extra-cache", "http", _wire(RUNTIME), cache="no-store, max-age=0"),
    _case("http-html", "http", _wire(RUNTIME), content_type="text/html"),
    _case("http-empty", "http", ""),
    _case("http-bad-utf8", "http-utf8", ""),
    _case("http-too-large", "http", _wire({"private": PRIVATE * 600})),
]

for _name, _value in ("null", None), ("bool", False), ("int", 0), ("float", 0.0), ("object", {}):
    CASES.append(
        _case("strict-hash-" + _name, "runtime", _wire(RUNTIME | {"source_fingerprint": _value}))
    )


@pytest.fixture(scope="module")
def powershell_results():
    executable = shutil.which("pwsh")
    if executable is None:
        pytest.skip("PowerShell 7 is required for isolated script wire tests")
    document = dict(expected=_wire(EXPECTED), runtime=_wire(RUNTIME), cases=CASES)
    escaped = str(LIBRARY).replace("'", "''")
    script = r"""
$ErrorActionPreference = 'Stop'
. '__LIBRARY__'
function Start-Process { throw 'NO_PROCESS_START_IN_UNIT_TEST' }
function Get-NetTCPConnection { throw 'NO_SOCKET_IN_UNIT_TEST' }
function Get-CimInstance { throw 'NO_OS_PROCESS_QUERY_IN_UNIT_TEST' }
function Invoke-WebRequest { throw 'NO_HTTP_IN_UNIT_TEST' }
function Invoke-RestMethod { throw 'NO_HTTP_IN_UNIT_TEST' }
$document = [Console]::In.ReadToEnd() | ConvertFrom-Json -AsHashtable
$expected = ConvertFrom-LaicaiRuntimeJson $document.expected
$runtime = ConvertFrom-LaicaiRuntimeJson $document.runtime
$results = @()
foreach ($case in $document.cases) {
    $accepted = $false
    $message = $null
    try {
        if ($case.kind -eq 'http' -or $case.kind -eq 'http-utf8') {
            $uri = 'http://127.0.0.1:8000/api/v1/runtime'
            $body = if ($case.kind -eq 'http-utf8') {
                [byte[]]@(255, 254)
            } else { [Text.Encoding]::UTF8.GetBytes($case.value) }
            $response = @{
                StatusCode = $(if ($case.ContainsKey('status')) { $case.status } else { 200 })
                ResponseUri = $(if ($case.ContainsKey('uri')) { $case.uri } else { $uri })
                ExpectedUri = $uri
                CacheControl = $(
                    if ($case.ContainsKey('cache')) { $case.cache } else { 'no-store' }
                )
                ContentType = $(
                    if ($case.ContainsKey('content_type')) { $case.content_type }
                    else { 'application/json' }
                )
                Body = $body
            }
            $value = Assert-LaicaiRuntimeHttpResponse @response
            Assert-LaicaiRuntime $value $expected
        } else {
            $value = ConvertFrom-LaicaiRuntimeJson $case.value
            switch ($case.kind) {
                'expected' { Assert-LaicaiExpectedRuntime $value }
                'runtime' { Assert-LaicaiRuntime $value $expected }
                'pair' { Assert-LaicaiRuntimePair $runtime $value $expected }
                'json' { }
                default { throw 'BAD_UNIT_CASE' }
            }
        }
        $accepted = $true
    } catch { $message = $_.Exception.Message }
    $results += @{name=$case.name; accepted=$accepted; message=$message}
}

$python = 'D:\repo\backend\.venv\Scripts\python.exe'
$base = 'C:\Python312\python.exe'
$at = [DateTime]::Parse('2026-10-21T00:00:00Z').ToUniversalTime()
function Unit-Process($PidValue, $ParentValue, $Executable, $Command, $Created) {
    return [pscustomobject]@{
        ProcessId=$PidValue; ParentProcessId=$ParentValue; ExecutablePath=$Executable
        CommandLine=$Command; CreationDate=$Created
    }
}
$root = Unit-Process 100 10 $python ('"'+$python+'" -m laicai.server --port 8000') $at
$childCommand = '"'+$base+'" -m laicai.server --port 8000'
$child = Unit-Process 101 100 $base $childCommand $at.AddMilliseconds(1)
$names = @(
    'direct', 'child', 'wrong-exe', 'c-argument', 'wrong-parent', 'later-parent'
    'anchor-rollover', 'null-pair'
)
foreach ($name in $names) {
    $accepted=$false
    $message=$null
    try {
        switch ($name) {
            'direct' { $null=Get-LaicaiProcessAnchor $root $null $python }
            'child' { $null=Get-LaicaiProcessAnchor $child $root $python }
            'wrong-exe' { $null=Get-LaicaiProcessAnchor $child $null $python }
            'c-argument' {
                $fake=Unit-Process 100 10 $python 'python -c "-m laicai.server"' $at
                $null=Get-LaicaiProcessAnchor $fake $null $python
            }
            'wrong-parent' {
                $fake=Unit-Process 101 999 $base $child.CommandLine $child.CreationDate
                $null=Get-LaicaiProcessAnchor $fake $root $python
            }
            'later-parent' {
                $fake=Unit-Process 100 10 $python $root.CommandLine $at.AddSeconds(1)
                $null=Get-LaicaiProcessAnchor $child $fake $python
            }
            'anchor-rollover' {
                $before=Get-LaicaiProcessAnchor $root $null $python
                $fake=Unit-Process 100 10 $python $root.CommandLine $at.AddSeconds(1)
                $after=Get-LaicaiProcessAnchor $fake $null $python
                Assert-LaicaiProcessAnchorPair $before $after
            }
            'null-pair' { Assert-LaicaiProcessAnchorPair $null $null }
        }
        $accepted=$true
    } catch { $message=$_.Exception.Message }
    $results += @{name='process-'+$name; accepted=$accepted; message=$message}
}
foreach ($name in @('same-microsecond', 'new-pid', 'new-start')) {
    $accepted=$false
    $message=$null
    try {
        $held=[pscustomobject]@{Id=100; StartTime=$at.AddTicks(9)}
        if ($name -eq 'new-pid') { $held.Id=101 }
        if ($name -eq 'new-start') { $held.StartTime=$at.AddTicks(10) }
        Assert-LaicaiHeldProcessIdentity $root $held
        $accepted=$true
    } catch { $message=$_.Exception.Message }
    $results += @{name='held-'+$name; accepted=$accepted; message=$message}
}
$anchor=Get-LaicaiProcessAnchor $root $null $python
$anchorJson=$anchor | ConvertTo-Json -Compress
foreach ($name in @(
    'generic-json', 'reordered-json', 'fractional', 'extra-key', 'float', 'numeric-string'
    'zero', 'negative', 'overflow', 'bool', 'changed-command', 'case-key', 'long-max'
)) {
    $accepted=$false
    $message=$null
    try {
        $left=ConvertFrom-LaicaiRuntimeJson $anchorJson
        $right=ConvertFrom-LaicaiRuntimeJson $anchorJson
        switch ($name) {
            'reordered-json' {
                $reordered=[ordered]@{}
                foreach ($key in @($anchor.Keys | Sort-Object)) { $reordered[$key]=$anchor[$key] }
                $right=ConvertFrom-LaicaiRuntimeJson ($reordered | ConvertTo-Json -Compress)
            }
            'fractional' { $right['listener_pid']=[decimal]100.5 }
            'extra-key' { $right.Add('extra','value') }
            'float' { $right['listener_pid']=[double]100 }
            'numeric-string' { $right['listener_pid']='100' }
            'zero' { $right['listener_pid']=0 }
            'negative' { $right['listener_pid']=-1 }
            'overflow' { $right['listener_pid']=[decimal][long]::MaxValue+1 }
            'bool' { $right['listener_pid']=$true }
            'changed-command' { $right['listener_command']=$right['listener_command'].ToUpper() }
            'case-key' {
                $number=$right['listener_pid']
                $null=$right.Remove('listener_pid')
                $right.Add('Listener_pid',$number)
            }
            'long-max' {
                $left['listener_pid']=[long]::MaxValue
                $right['listener_pid']=[decimal][long]::MaxValue
            }
        }
        Assert-LaicaiProcessAnchorPair $left $right
        $accepted=$true
    } catch { $message=$_.Exception.Message }
    $results += @{name='anchor-'+$name; accepted=$accepted; message=$message}
}
$results | ConvertTo-Json -Depth 8 -Compress
"""
    script = script.replace("__LIBRARY__", escaped)
    result = subprocess.run(
        [executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        cwd=ROOT,
        input=_wire(document),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
        env=_disabled_auth_environment(),
    )
    assert result.returncode == 0, "ISOLATED_POWERSHELL_BATCH_FAILED"
    assert not result.stderr, "ISOLATED_POWERSHELL_BATCH_EMITTED_DIAGNOSTICS"
    values = json.loads(result.stdout)
    assert len(values) == len(CASES) + 24
    assert PRIVATE not in result.stdout
    return {item["name"]: item for item in values}


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_strict_expected_runtime_and_http_wires(powershell_results, case):
    result = powershell_results[case["name"]]
    assert result["accepted"] is case["accepted"]
    if not case["accepted"]:
        assert result["message"] in {"BACKEND_RUNTIME_INVALID", "BACKEND_RUNTIME_CHANGED"}


@pytest.mark.parametrize(
    "name,accepted",
    [
        ("direct", True),
        ("child", True),
        ("wrong-exe", False),
        ("c-argument", False),
        ("wrong-parent", False),
        ("later-parent", False),
        ("anchor-rollover", False),
        ("null-pair", False),
    ],
)
def test_original_venv_parent_child_and_immutable_process_identity(
    powershell_results, name, accepted
):
    assert powershell_results["process-" + name]["accepted"] is accepted


@pytest.mark.parametrize(
    "name,accepted", [("same-microsecond", True), ("new-pid", False), ("new-start", False)]
)
def test_held_cleanup_handle_keeps_cim_microsecond_identity(powershell_results, name, accepted):
    assert powershell_results["held-" + name]["accepted"] is accepted


@pytest.mark.parametrize(
    "name,accepted",
    [
        ("generic-json", True),
        ("reordered-json", True),
        ("fractional", False),
        ("extra-key", False),
        ("float", False),
        ("numeric-string", False),
        ("zero", False),
        ("negative", False),
        ("overflow", False),
        ("bool", False),
        ("changed-command", False),
        ("case-key", False),
        ("long-max", True),
    ],
)
def test_process_anchor_closed_fields_are_order_independent_and_strict(
    powershell_results, name, accepted
):
    result = powershell_results["anchor-" + name]
    assert result["accepted"] is accepted
    if not accepted:
        assert result["message"] in {"BACKEND_RUNTIME_INVALID", "BACKEND_RUNTIME_PROCESS_CHANGED"}


def test_start_script_keeps_existing_and_new_process_boundaries():
    source = START.read_text(encoding="utf-8")
    expected = source.index("$taskExpected = Get-LaicaiExpectedRuntime")
    occupied = source.index("$taskListener = Get-NetTCPConnection")
    launch = source.index("$taskApiProcess = Start-Process")
    assert source.index("function Get-LaicaiListenerAnchor") < expected < occupied < launch
    existing = source[occupied:launch]
    assert "Assert-LaicaiProcessAnchorPair" in existing
    assert "Nothing was stopped." in existing
    assert existing.count("@('probe', '--port',") == 2
    assert "Assert-LaicaiControlProbe $taskReady $taskBefore $taskExpected" in existing
    assert "Assert-LaicaiRuntimePair $taskReady['runtime'] $taskReadyAfter['runtime']" in existing
    new = source[launch:]
    assert "$taskBefore.root_pid -ne $taskApiProcess.Id" in new
    assert "$taskBefore.root_created_at -ne $taskStarted.CreationDate" in new
    assert "Assert-LaicaiProcessAnchorPair" in new
    assert "-WindowStyle Hidden" in new and "$null = $taskApiProcess.SafeHandle" in new
    assert "Assert-LaicaiControlPrepared $taskControl" in existing
    assert new.count("@('probe', '--port',") == 2
    assert "Assert-LaicaiControlProbe $taskReady $taskBefore $taskExpected $taskControl" in new
    assert "Assert-LaicaiControlProbe $taskReadyAfter $taskAfter $taskExpected $taskControl" in new
    assert "Assert-LaicaiRuntimePair $taskReady['runtime'] $taskReadyAfter['runtime']" in new
    assert "$taskStartupClock.Elapsed.TotalSeconds -ge 30" in new
    assert "30 - $taskStartupClock.Elapsed.TotalSeconds" in new
    for forbidden in (
        "Stop-Process",
        ".Kill(",
        "Invoke-RestMethod",
        "Invoke-WebRequest",
        "Invoke-LaicaiRuntimeHandshake",
        "Invoke-LaicaiRuntimeRequest",
        "Assert-LaicaiRuntimeAuthMode",
        "LAICAI_AUTH_ENABLED",
    ):
        assert forbidden not in source


def test_expected_cli_is_closed_and_startup_has_no_anonymous_http_transport():
    source = LIBRARY.read_text(encoding="utf-8")
    assert "function Invoke-LaicaiRuntimeRequest" not in source
    assert "function Invoke-LaicaiRuntimeHandshake" not in source
    assert "HttpClient" not in source
    assert "'laicai.platform.runtime_identity', '--expected'" in source
    assert "$info.CreateNoWindow = $true" in source
    assert "$process.WaitForExit(15000)" in source
    assert "Write-Host" not in source and "Write-Output" not in source
    assert "$stderr.GetAwaiter().GetResult().Length" in source
    assert "LAICAI_AUTH_ENABLED" not in source


def test_strict_windows_pin_and_fixture_follow_the_current_python_schema():
    from laicai.platform.health import SCHEMA_REVISION

    assert EXPECTED["schema_revision"] == SCHEMA_REVISION
    source = LIBRARY.read_text(encoding="utf-8")
    assert "$Value['schema_revision'] -cne '" + SCHEMA_REVISION + "'" in source


AUTH_CONFIGURED_CASES = [
    ("unset", None),
    ("off", "false"),
    ("zero", "0"),
    ("disabled-upper", "OFF"),
    ("on", "true"),
    ("one", "1"),
    ("enabled-upper", "TRUE"),
]


@pytest.fixture(scope="module")
def configuration_delegation_results(tmp_path_factory):
    """A short owned Python formatter double; no socket, API or database is opened."""
    executable = shutil.which("pwsh")
    if executable is None:
        pytest.skip("PowerShell7 required for isolated protocol tests")
    temporary = tmp_path_factory.mktemp("runtime-v2-configuration-delegation")
    module = temporary / "laicai" / "platform"
    module.mkdir(parents=True)
    (module.parent / "__init__.py").write_text("", encoding="utf-8")
    (module / "__init__.py").write_text("", encoding="utf-8")
    marker = temporary / "owned-configuration-calls.txt"
    (module / "runtime_identity.py").write_text(
        "import os,sys\nfrom pathlib import Path\n"
        f"with Path({str(marker)!r}).open('a',encoding='utf-8') as f:f.write('called\\n')\n"
        "if os.environ.get('LAICAI_UNIT_CONFIGURATION_REJECT')=='1':\n"
        " print('RUNTIME_IDENTITY_UNAVAILABLE',file=sys.stderr);sys.exit(1)\n"
        f"print({_wire(EXPECTED)!r})\n",
        encoding="utf-8",
    )
    script = r"""
$ErrorActionPreference='Stop'
. '__LIBRARY__'
$doc=[Console]::In.ReadToEnd() | ConvertFrom-Json -AsHashtable
$script:forbidden=@()
function Start-Process {$script:forbidden+='start';throw 'FORBIDDEN'}
function Stop-Process {$script:forbidden+='stop';throw 'FORBIDDEN'}
function Get-NetTCPConnection {$script:forbidden+='tcp';throw 'FORBIDDEN'}
function Get-CimInstance {$script:forbidden+='cim';throw 'FORBIDDEN'}
function Invoke-WebRequest {$script:forbidden+='web';throw 'FORBIDDEN'}
function Invoke-RestMethod {$script:forbidden+='rest';throw 'FORBIDDEN'}
$results=@()
foreach($case in $doc.cases) {
  $value=if($null -eq $case.value){[NullString]::Value}else{$case.value}
  [Environment]::SetEnvironmentVariable('LAICAI_AUTH_ENABLED',$value,'Process')
  $reply=Get-LaicaiExpectedRuntime $doc.python $doc.backend
  $results+=@{name=$case.name;accepted=$true;value=$reply}
}
[Environment]::SetEnvironmentVariable('LAICAI_UNIT_CONFIGURATION_REJECT','1','Process')
$accepted=$false;$message=$null
try {$null=Get-LaicaiExpectedRuntime $doc.python $doc.backend;$accepted=$true}
catch {$message=$_.Exception.Message}
@{results=$results;rejected=@{accepted=$accepted;message=$message};forbidden=$script:forbidden} |
  ConvertTo-Json -Depth 8 -Compress
"""
    result = subprocess.run(
        [
            executable,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            script.replace("__LIBRARY__", str(LIBRARY).replace("'", "''")),
        ],
        cwd=ROOT,
        input=_wire(
            {
                "cases": [dict(name=k, value=v) for k, v in AUTH_CONFIGURED_CASES],
                "python": sys.executable,
                "backend": str(temporary),
            }
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
        env=_disabled_auth_environment(),
    )
    assert result.returncode == 0 and not result.stderr
    assert PRIVATE not in result.stdout
    value = json.loads(result.stdout)
    assert value["forbidden"] == []
    assert marker.read_text(encoding="utf-8") == "called\n" * (len(AUTH_CONFIGURED_CASES) + 1)
    return value


@pytest.mark.parametrize("name,value", AUTH_CONFIGURED_CASES)
def test_auth_configuration_is_delegated_to_the_closed_current_python_cli(
    configuration_delegation_results, name, value
):
    # These are shell-delegation controls, not password or policy validation.
    result = next(r for r in configuration_delegation_results["results"] if r["name"] == name)
    assert result == {"name": name, "accepted": True, "value": EXPECTED}


def test_python_configuration_failure_stops_before_any_launch_probe_or_process_query(
    configuration_delegation_results,
):
    result = configuration_delegation_results["rejected"]
    assert result == {"accepted": False, "message": "BACKEND_RUNTIME_EXPECTED_UNAVAILABLE"}
