param(
    [Parameter(Mandatory)] [string]$Root,
    [ValidateSet('install', 'run', 'inspect', 'remove', 'retire')] [string]$Operation = 'inspect'
)

$ErrorActionPreference = 'Stop'
$taskRepo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$taskPython = Join-Path $taskRepo 'backend/.venv/Scripts/python.exe'
$taskRoot = (Resolve-Path -LiteralPath $Root).Path
if ($PSVersionTable.PSVersion.Major -lt 7) { throw 'PowerShell 7 is required.' }
if ((Split-Path -Leaf $taskRoot) -notmatch '^[0-9a-f]{32}$') { throw 'Unknown monitor profile.' }
$taskName = '\LaicaiMonitor_' + (Split-Path -Leaf $taskRoot)

function Write-MonitorTaskOnce([string]$Path, [string]$Content) {
    $taskStream = [IO.FileStream]::new($Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        $taskBytes = [Text.UTF8Encoding]::new($false).GetBytes($Content)
        $taskStream.Write($taskBytes, 0, $taskBytes.Length)
        $taskStream.Flush($true)
    }
    finally { $taskStream.Dispose() }
}

function Get-MonitorTask([object]$Folder, [string]$Name) {
    try { return $Folder.GetTask($Name) }
    catch {
        $taskException = $_.Exception
        while ($null -ne $taskException) {
            if ($taskException.HResult -eq -2147024894) { return $null }
            $taskException = $taskException.InnerException
        }
        throw 'Task lookup was not confirmed.'
    }
}

function Assert-MonitorTaskIdle([object]$Task) {
    # TASK_STATE_READY is the only state proving neither queued nor running.
    if ([int]$Task.State -ne 3 -or [int]($Task.GetInstances(0).Count) -ne 0 -or
        (Test-Path -LiteralPath (Join-Path $taskRoot 'active.json')) -or
        (Test-Path -LiteralPath (Join-Path $taskRoot 'running.lock'))) {
        throw 'Stop and confirm the original monitor before changing or starting its task.'
    }
}

function Get-MonitorTaskXmlArguments(
    [ValidateSet('install', 'run', 'inspect', 'remove', 'retire')] [string]$Action,
    [string]$ProfileRoot
) {
    $taskArguments = @('-I', '-B', '-m', 'laicai.market.monitor_runtime', 'task-xml', '--root', $ProfileRoot)
    if ($Action -in @('remove', 'retire')) { $taskArguments += '--original-profile' }
    return $taskArguments
}

# Only removal/retirement may use the original profile after source changes.
# Install/run/inspect still require current source, assets and PostgreSQL seals.
$taskXmlArguments = Get-MonitorTaskXmlArguments $Operation $taskRoot
$taskXmlLines = & $taskPython @taskXmlArguments
if ($LASTEXITCODE -ne 0) { throw 'Monitor profile is not confirmed; no scheduler change.' }
$taskExpectedXml = $taskXmlLines -join "`n"
$taskService = New-Object -ComObject 'Schedule.Service'
$taskService.Connect()
$taskFolder = $taskService.GetFolder('\')
$taskExisting = Get-MonitorTask $taskFolder $taskName

function Assert-MonitorTaskXml([string]$Actual) {
    $taskComparison = @{actual=$Actual; expected=$taskExpectedXml} | ConvertTo-Json -Compress
    $taskComparison | & $taskPython -I -B -c 'import json,sys; from laicai.market.monitor_runtime import matching_task; d=json.load(sys.stdin); sys.exit(0 if matching_task(d["actual"],d["expected"]) else 2)'
    if ($LASTEXITCODE -ne 0) { throw 'Existing task does not exactly match this monitor profile.' }
}

function Assert-MonitorTaskNoInstances([object]$Task, [object]$Service, [string]$Name, [int]$State) {
    if ([int]$Task.State -ne $State -or [int]($Task.GetInstances(0).Count) -ne 0) {
        throw 'Task idle state was not confirmed.'
    }
    $taskMatches = @($Service.GetRunningTasks(1) | Where-Object { $_.Path -ceq $Name })
    if ($taskMatches.Count -ne 0) { throw 'Task has a queued or running original instance.' }
}

function Get-MonitorRetireAdmission {
    $taskProofLines = & $taskPython -I -B -m laicai.market.monitor_runtime retire-check --root $taskRoot
    if ($LASTEXITCODE -ne 0) { throw 'Original orphan ownership was not confirmed.' }
    $taskProofText = $taskProofLines -join "`n"
    $taskProof = ConvertFrom-Json -InputObject $taskProofText
    if ($taskProof.contract -cne 'monitor-task-retire-admission/v1' -or
        $taskProof.task -cne $taskName -or $taskProof.diagnosis.state -cne 'orphaned' -or
        $taskProof.diagnosis.original_run_outcome -cne 'unknown') {
        throw 'Retirement admission was not closed.'
    }
    return [pscustomobject]@{ Text=$taskProofText; Value=$taskProof }
}

function Assert-MonitorRetireAdmissionSame([string]$Before, [string]$After) {
    # PowerShell may turn ISO strings into local DateTime objects. Preserve the
    # original JSON texts, including UTC clocks and native integer identities.
    $taskProofComparison = @{before=$Before; after=$After} | ConvertTo-Json -Compress
    $taskProofComparison | & $taskPython -I -B -c 'import json,sys; from laicai.market.monitor_runtime_host import same_retire_admission; d=json.load(sys.stdin); sys.exit(0 if same_retire_admission(json.loads(d["before"]),json.loads(d["after"])) else 2)'
    if ($LASTEXITCODE -ne 0) { throw 'Original retirement bindings changed.' }
}

function Assert-MonitorOnlyDisabled([string]$After, [string]$Before) {
    $taskDisabledComparison = @{actual=$After; before=$Before} | ConvertTo-Json -Compress
    $taskDisabledComparison | & $taskPython -I -B -c 'import json,sys; from laicai.market.monitor_runtime import only_task_disabled; d=json.load(sys.stdin); sys.exit(0 if only_task_disabled(d["actual"],d["before"]) else 2)'
    if ($LASTEXITCODE -ne 0) { throw 'Task changed beyond its enabled flag.' }
}

function Invoke-MonitorTaskRetirement([object]$Task, [object]$Service, [object]$Folder, [string]$Name) {
    # This operation preserves all runtime controls and databases. It neither
    # stops an instance nor grants permission to start the old profile again.
    Assert-MonitorTaskNoInstances $Task $Service $Name 3
    if (-not [bool]$Task.Enabled) { throw 'Task was already disabled; inspect the original retirement.' }
    Assert-MonitorTaskXml $Task.Xml
    $taskProof = Get-MonitorRetireAdmission
    $taskOriginalExpected = [IO.File]::ReadAllText((Join-Path $taskRoot 'task-expected.xml'))
    $taskOriginalRegistered = [IO.File]::ReadAllText((Join-Path $taskRoot 'task-registered.xml'))
    Assert-MonitorTaskXml $taskOriginalExpected
    Assert-MonitorTaskXml $taskOriginalRegistered
    $taskBefore = [string]$Task.Xml
    Assert-MonitorTaskXml $taskBefore
    $taskRequestId = [guid]::NewGuid().ToString('N')
    $taskStem = Join-Path $taskRoot ('task-retire-' + $taskRequestId)
    Write-MonitorTaskOnce ($taskStem + '.before.xml') $taskBefore
    Write-MonitorTaskOnce ($taskStem + '.original-unknown.json') $taskProof.Text
    $taskIntent = @{contract='monitor-task-retire-intent/v1'; request_id=$taskRequestId;
        task=$Name; root=$taskRoot; sid=$taskProof.Value.diagnosis.owner_sid;
        original_run_outcome='unknown'; operation='disable_only'; status='outcome_unconfirmed';
        admission_sha256=(Get-FileHash -LiteralPath ($taskStem + '.original-unknown.json') -Algorithm SHA256).Hash;
        before_xml_sha256=(Get-FileHash -LiteralPath ($taskStem + '.before.xml') -Algorithm SHA256).Hash;
        recorded_at_utc=[DateTime]::UtcNow.ToString('o')}
    Write-MonitorTaskOnce ($taskStem + '.intent.json') ($taskIntent | ConvertTo-Json -Depth 8)

    $taskFresh = Get-MonitorTask $Folder $Name
    if ($null -eq $taskFresh) { throw 'Original task disappeared before retirement.' }
    Assert-MonitorTaskNoInstances $taskFresh $Service $Name 3
    if (-not [bool]$taskFresh.Enabled) { throw 'Original task changed before retirement.' }
    Assert-MonitorTaskXml $taskFresh.Xml
    if ([string]$taskFresh.Xml -cne $taskBefore) { throw 'Original task bytes changed before retirement.' }
    $taskFreshProof = Get-MonitorRetireAdmission
    Assert-MonitorRetireAdmissionSame $taskProof.Text $taskFreshProof.Text
    # The sole scheduler mutation; no RegisterTask update, DeleteTask, Run, or Stop.
    $taskFresh.Enabled = $false

    $taskAfter = Get-MonitorTask $Folder $Name
    if ($null -eq $taskAfter) { throw 'Disabled task was not independently observed.' }
    Write-MonitorTaskOnce ($taskStem + '.after.xml') ([string]$taskAfter.Xml)
    if ([bool]$taskAfter.Enabled) { throw 'Task disabling was not confirmed.' }
    Assert-MonitorTaskNoInstances $taskAfter $Service $Name 1
    Assert-MonitorOnlyDisabled ([string]$taskAfter.Xml) $taskBefore
    $taskAfterProof = Get-MonitorRetireAdmission
    Assert-MonitorRetireAdmissionSame $taskProof.Text $taskAfterProof.Text
    Write-MonitorTaskOnce ($taskStem + '.after-observation.json') $taskAfterProof.Text
    $taskConfirmation = @{contract='monitor-task-retire-confirmation/v1'; request_id=$taskRequestId;
        status='task_disabled'; task=$Name; original_run_outcome='unknown';
        runtime_controls_preserved=$true; database_untouched=$true;
        before_xml_sha256=$taskIntent.before_xml_sha256;
        after_xml_sha256=(Get-FileHash -LiteralPath ($taskStem + '.after.xml') -Algorithm SHA256).Hash;
        admission_sha256=$taskIntent.admission_sha256;
        recorded_at_utc=[DateTime]::UtcNow.ToString('o')}
    Write-MonitorTaskOnce ($taskStem + '.confirmed.json') ($taskConfirmation | ConvertTo-Json -Depth 8)
    return [pscustomobject]$taskConfirmation
}

if ($Operation -eq 'install') {
    if ($null -ne $taskExisting) { throw 'Task already exists; it was not replaced.' }
    $taskIntentPath = Join-Path $taskRoot 'task-install-intent.json'
    if (Test-Path -LiteralPath $taskIntentPath) { throw 'Prior task creation outcome requires inspection.' }
    $taskXmlPath = Join-Path $taskRoot 'task-expected.xml'
    if (Test-Path -LiteralPath $taskXmlPath) { throw 'Prior expected task XML was preserved.' }
    Write-MonitorTaskOnce $taskXmlPath $taskExpectedXml
    $taskSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $taskIntent = @{contract='monitor-task-install/v1'; task=$taskName; root=$taskRoot;
        sid=$taskSid; expected_xml_sha256=(Get-FileHash -LiteralPath $taskXmlPath -Algorithm SHA256).Hash;
        status='outcome_unconfirmed'; recorded_at_utc=[DateTime]::UtcNow.ToString('o')}
    Write-MonitorTaskOnce $taskIntentPath ($taskIntent | ConvertTo-Json)
    # TASK_CREATE (2), InteractiveToken (3), no password, no elevation or update.
    $taskExisting = $taskFolder.RegisterTask($taskName, $taskExpectedXml, 2, $taskSid, $null, 3, $null)
    Write-MonitorTaskOnce (Join-Path $taskRoot 'task-registered.xml') $taskExisting.Xml
    Assert-MonitorTaskXml $taskExisting.Xml
    $taskConfirmation = @{contract='monitor-task-install-confirmation/v1'; task=$taskName; status='registered';
      trigger='current_user_logon'; recorded_at_utc=[DateTime]::UtcNow.ToString('o')} | ConvertTo-Json
    Write-MonitorTaskOnce (Join-Path $taskRoot 'task-install-confirmed.json') $taskConfirmation
}

if ($null -eq $taskExisting) { throw 'Owned monitor task does not exist.' }
Assert-MonitorTaskXml $taskExisting.Xml

if ($Operation -eq 'retire') {
    Invoke-MonitorTaskRetirement $taskExisting $taskService $taskFolder $taskName | ConvertTo-Json -Compress
    exit 0
}

if ($Operation -eq 'run') {
    Assert-MonitorTaskIdle $taskExisting
    $taskRequestId = [guid]::NewGuid().ToString('N')
    $taskRequest = @{contract='monitor-task-request/v1'; request_id=$taskRequestId;
        operation='run'; task=$taskName; root=$taskRoot; status='outcome_unconfirmed';
        recorded_at_utc=[DateTime]::UtcNow.ToString('o')} | ConvertTo-Json
    Write-MonitorTaskOnce (Join-Path $taskRoot ('task-run-' + $taskRequestId + '.intent.json')) $taskRequest
    $taskRun = $taskExisting.Run($null)
    $taskRunConfirmation = @{contract='monitor-task-run-confirmation/v1'; request_id=$taskRequestId;
        task=$taskName; status='run_requested'; instance_guid=$taskRun.InstanceGuid;
        recorded_at_utc=[DateTime]::UtcNow.ToString('o')}
    Write-MonitorTaskOnce (Join-Path $taskRoot ('task-run-' + $taskRequestId + '.confirmed.json')) ($taskRunConfirmation | ConvertTo-Json)
    [pscustomobject]$taskRunConfirmation | ConvertTo-Json -Compress
    exit 0
}

if ($Operation -eq 'remove') {
    Assert-MonitorTaskIdle $taskExisting
    $taskRequestId = [guid]::NewGuid().ToString('N')
    $taskRequest = @{contract='monitor-task-request/v1'; request_id=$taskRequestId;
        operation='remove'; task=$taskName; root=$taskRoot; status='outcome_unconfirmed';
        recorded_at_utc=[DateTime]::UtcNow.ToString('o')} | ConvertTo-Json
    Write-MonitorTaskOnce (Join-Path $taskRoot ('task-remove-' + $taskRequestId + '.intent.json')) $taskRequest
    $taskFolder.DeleteTask($taskName, 0)
    if ($null -ne (Get-MonitorTask $taskFolder $taskName)) { throw 'Task removal was not independently confirmed.' }
    $taskRemoveConfirmation = @{contract='monitor-task-remove-confirmation/v1'; request_id=$taskRequestId;
        status='removed'; task=$taskName; recorded_at_utc=[DateTime]::UtcNow.ToString('o')}
    Write-MonitorTaskOnce (Join-Path $taskRoot ('task-remove-' + $taskRequestId + '.confirmed.json')) ($taskRemoveConfirmation | ConvertTo-Json)
    [pscustomobject]$taskRemoveConfirmation | ConvertTo-Json -Compress
    exit 0
}

[pscustomobject]@{status='task_observed'; task=$taskName; state=[int]$taskExisting.State;
    last_task_result=[long]$taskExisting.LastTaskResult; enabled=[bool]$taskExisting.Enabled} | ConvertTo-Json -Compress
