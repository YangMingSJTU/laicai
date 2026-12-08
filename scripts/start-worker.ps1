param([switch]$FullQueues)

$ErrorActionPreference = 'Stop'
$taskRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$taskBackend = Join-Path $taskRoot 'backend'
$taskPython = Join-Path $taskBackend '.venv\Scripts\python.exe'
$taskArtifacts = Join-Path $taskRoot 'artifacts'
. (Join-Path $PSScriptRoot 'worker-local-control.ps1')
if (-not (Test-Path -LiteralPath $taskPython)) {
    throw 'Install backend dependencies first: uv sync --project backend --frozen'
}
if ([string]::IsNullOrWhiteSpace($env:LAICAI_DATABASE_URL)) {
    throw 'Set LAICAI_DATABASE_URL explicitly. This script neither saves the URL nor migrates a database.'
}
$taskResearchOnly = -not $FullQueues
$taskPrepareArguments = if ($taskResearchOnly) { @('prepare', '--research-only') } else { @('prepare', '--full') }
$taskStartupClock = [Diagnostics.Stopwatch]::StartNew()
$taskWorkerProcess = $taskControl = $null
try {
    $taskControl = Invoke-LaicaiWorkerControlCommand -Python $taskPython -Backend $taskBackend `
        -Arguments $taskPrepareArguments -TimeoutSeconds 5
    Assert-LaicaiWorkerPrepared $taskControl
    Write-Output "Worker control directory: $($taskControl['control_directory'])"
    if ($taskStartupClock.Elapsed.TotalSeconds -ge 30) { Stop-LaicaiWorkerControlCheck }
    if (-not (Test-Path -LiteralPath $taskArtifacts)) { New-Item -ItemType Directory -Path $taskArtifacts | Out-Null }
    $taskChildArguments = @('-m', 'laicai.worker', '--control-directory', ('"' + $taskControl['control_directory'] + '"'))
    if ($taskResearchOnly) { $taskChildArguments += '--research-only' }
    $taskWorkerProcess = Start-Process -FilePath $taskPython -ArgumentList $taskChildArguments `
        -WorkingDirectory $taskBackend -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $taskArtifacts "worker-$($taskControl['launch_id']).stdout.log") `
        -RedirectStandardError (Join-Path $taskArtifacts "worker-$($taskControl['launch_id']).stderr.log")
    $null = $taskWorkerProcess.SafeHandle
    $taskStarted = Get-CimInstance Win32_Process -Filter "ProcessId = $($taskWorkerProcess.Id)" -OperationTimeoutSec 2
    Assert-LaicaiWorkerLauncher $taskStarted $taskWorkerProcess $taskPython
    while ($taskStartupClock.Elapsed.TotalSeconds -lt 30) {
        $taskWorkerProcess.Refresh()
        if ($taskWorkerProcess.HasExited) { Stop-LaicaiWorkerControlCheck }
        try {
            $taskRemaining = [Math]::Min(3.0, 30 - $taskStartupClock.Elapsed.TotalSeconds)
            if ($taskRemaining -lt 0.001) { Stop-LaicaiWorkerControlCheck }
            $taskBefore = Invoke-LaicaiWorkerControlCommand -Python $taskPython -Backend $taskBackend `
                -Arguments @('ready', '--control-directory', $taskControl['control_directory']) `
                -TimeoutSeconds $taskRemaining -AllowNotReady
            if ($null -eq $taskBefore) { Stop-LaicaiWorkerControlCheck }
            Assert-LaicaiWorkerNative $taskBefore['worker']
            $taskWorkerBefore = Get-CimInstance Win32_Process -Filter "ProcessId = $($taskBefore['worker']['pid'])" -OperationTimeoutSec 2
            $taskLauncherBefore = Get-CimInstance Win32_Process -Filter "ProcessId = $($taskWorkerProcess.Id)" -OperationTimeoutSec 2
            Assert-LaicaiWorkerLauncher $taskLauncherBefore $taskWorkerProcess $taskPython
            Assert-LaicaiWorkerReady $taskBefore $taskControl $taskWorkerBefore $taskLauncherBefore $taskResearchOnly
            $taskRemaining = [Math]::Min(3.0, 30 - $taskStartupClock.Elapsed.TotalSeconds)
            if ($taskRemaining -lt 0.001) { Stop-LaicaiWorkerControlCheck }
            $taskAfter = Invoke-LaicaiWorkerControlCommand -Python $taskPython -Backend $taskBackend `
                -Arguments @('ready', '--control-directory', $taskControl['control_directory']) `
                -TimeoutSeconds $taskRemaining -AllowNotReady
            if ($null -eq $taskAfter) { Stop-LaicaiWorkerControlCheck }
            Assert-LaicaiWorkerNative $taskAfter['worker']
            $taskWorkerAfter = Get-CimInstance Win32_Process -Filter "ProcessId = $($taskAfter['worker']['pid'])" -OperationTimeoutSec 2
            $taskLauncherAfter = Get-CimInstance Win32_Process -Filter "ProcessId = $($taskWorkerProcess.Id)" -OperationTimeoutSec 2
            Assert-LaicaiWorkerLauncher $taskLauncherAfter $taskWorkerProcess $taskPython
            Assert-LaicaiWorkerReady $taskAfter $taskControl $taskWorkerAfter $taskLauncherAfter $taskResearchOnly
            Assert-LaicaiWorkerReadyPair $taskBefore $taskAfter
            Assert-LaicaiWorkerNativeSnapshot $taskBefore['launcher'] $taskStarted
            $taskWorkerProcess.Refresh()
            if ($taskWorkerProcess.HasExited -or $taskStartupClock.Elapsed.TotalSeconds -ge 30) {
                Stop-LaicaiWorkerControlCheck
            }
            $taskMode = if ($taskResearchOnly) { 'research-only' } else { 'full queues, original Worker safety guard passed' }
            Write-Output "Worker ready ($taskMode); registered consumer and original presence verified."
            Write-Output 'Stop this instance with scripts/stop-worker.ps1 -ControlDirectory followed by the exact directory above.'
            exit 0
        } catch {
            $taskRemaining = 30 - $taskStartupClock.Elapsed.TotalSeconds
            if ($taskRemaining -gt 0) {
                Start-Sleep -Milliseconds ([Math]::Min(300, [Math]::Floor($taskRemaining * 1000)))
            }
        }
    }
} catch {
    # No ready control means no authority to send STOP; preserve the unknown launch.
} finally { if ($null -ne $taskWorkerProcess) { $taskWorkerProcess.Dispose() } }
throw 'Worker startup was not confirmed within the original budget. The process, logs and private control evidence were preserved. Use only its exact control directory for a cooperative stop; no migration or forced termination was performed.'
