param(
    [ValidateRange(1024, 65535)] [int]$Port = 8000
)

$ErrorActionPreference = 'Stop'
$taskRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$taskBackend = Join-Path $taskRoot 'backend'
$taskPython = Join-Path $taskBackend '.venv\Scripts\python.exe'
$taskArtifacts = Join-Path $taskRoot 'artifacts'
. (Join-Path $PSScriptRoot 'backend-runtime-check.ps1')
. (Join-Path $PSScriptRoot 'backend-local-control.ps1')

function Get-LaicaiListenerAnchor {
    $listeners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    if ($listeners.Count -eq 0) { return $null }
    if ($listeners.Count -ne 1) { Stop-LaicaiRuntimeCheck }
    $owners = @($listeners.OwningProcess | Sort-Object -Unique)
    if ($owners.Count -ne 1) { Stop-LaicaiRuntimeCheck }
    $listener = Get-CimInstance Win32_Process -Filter "ProcessId = $($owners[0])" -OperationTimeoutSec 2
    $parent = $null
    if ($null -ne $listener -and $listener.ExecutablePath -ine $taskPython) {
        $parent = Get-CimInstance Win32_Process -Filter "ProcessId = $($listener.ParentProcessId)" -OperationTimeoutSec 2
    }
    return Get-LaicaiProcessAnchor $listener $parent $taskPython
}

if (-not (Test-Path -LiteralPath $taskPython)) {
    throw 'Install backend dependencies first: uv sync --project backend --frozen'
}
if ([string]::IsNullOrWhiteSpace($env:LAICAI_DATABASE_URL)) {
    throw 'Set LAICAI_DATABASE_URL to your local PostgreSQL connection URL, then run the documented migration command. The URL is never saved by this script.'
}
try {
    # This fixed CLI hashes current sources and configured target without opening a DB.
    $taskExpected = Get-LaicaiExpectedRuntime $taskPython $taskBackend
} catch {
    throw 'Cannot verify the current backend configuration. Check the documented explicit PostgreSQL URL and environment; no service was started or stopped.'
}

$taskListener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($taskListener) {
    try {
        $taskReuseClock = [Diagnostics.Stopwatch]::StartNew()
        $taskBefore = Get-LaicaiListenerAnchor
        if ($null -eq $taskBefore) { Stop-LaicaiRuntimeCheck }
        $taskRemaining = [Math]::Min(9.0, 30 - $taskReuseClock.Elapsed.TotalSeconds)
        if ($taskRemaining -lt 0.001) { Stop-LaicaiControlCheck }
        $taskReady = Invoke-LaicaiControlCommand -Python $taskPython -Backend $taskBackend `
            -Arguments @('probe', '--port', "$Port") -TimeoutSeconds $taskRemaining -AllowNotReady
        if ($null -eq $taskReady) { Stop-LaicaiControlCheck }
        $taskExistingControl = Assert-LaicaiControlProbe $taskReady $taskBefore $taskExpected
        $taskAfter = Get-LaicaiListenerAnchor
        if ($null -eq $taskAfter) { Stop-LaicaiRuntimeCheck }
        Assert-LaicaiProcessAnchorPair $taskBefore $taskAfter
        $taskRemaining = [Math]::Min(9.0, 30 - $taskReuseClock.Elapsed.TotalSeconds)
        if ($taskRemaining -lt 0.001) { Stop-LaicaiControlCheck }
        $taskReadyAfter = Invoke-LaicaiControlCommand -Python $taskPython -Backend $taskBackend `
            -Arguments @('probe', '--port', "$Port") -TimeoutSeconds $taskRemaining -AllowNotReady
        $null = Assert-LaicaiControlProbe $taskReadyAfter $taskAfter $taskExpected $taskExistingControl
        Assert-LaicaiRuntimePair $taskReady['runtime'] $taskReadyAfter['runtime'] $taskExpected
        if ($taskReuseClock.Elapsed.TotalSeconds -ge 30) { Stop-LaicaiControlCheck }
    } catch {
        throw "Port $Port is occupied, but its process, current source, database target and readiness could not all be verified. An old API may need an explicitly approved restart. Nothing was stopped."
    }
    Write-Output "Backend already ready with the current runtime: http://127.0.0.1:$Port/api/v1/health"
    exit 0
}

if (-not (Test-Path -LiteralPath $taskArtifacts)) {
    New-Item -ItemType Directory -Path $taskArtifacts | Out-Null
}

# Credentials stay out of arguments and public results; Python owns the private ticket.
# One30-second startup budget covers ticket preparation and original readiness checks.
$taskStartupClock = [Diagnostics.Stopwatch]::StartNew()
$taskApiProcess = $taskControl = $taskStarted = $null
try {
    $taskControl = Invoke-LaicaiControlCommand -Python $taskPython -Backend $taskBackend `
        -Arguments @('prepare', '--host', '127.0.0.1', '--port', "$Port") -TimeoutSeconds 5
    Assert-LaicaiControlPrepared $taskControl
    if ($taskStartupClock.Elapsed.TotalSeconds -ge 30) { Stop-LaicaiControlCheck }
    $taskControlArgument = '"' + $taskControl['control_directory'] + '"'
    $taskApiProcess = Start-Process -FilePath $taskPython `
        -ArgumentList @('-m', 'laicai.server', '--host', '127.0.0.1', '--port', "$Port", '--control-directory', $taskControlArgument) `
        -WorkingDirectory $taskBackend -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $taskArtifacts "backend-$Port.stdout.log") `
        -RedirectStandardError (Join-Path $taskArtifacts "backend-$Port.stderr.log")
    $null = $taskApiProcess.SafeHandle
    $taskStarted = Get-CimInstance Win32_Process -Filter "ProcessId = $($taskApiProcess.Id)" -OperationTimeoutSec 2
    while ($taskStartupClock.Elapsed.TotalSeconds -lt 30) {
        $taskApiProcess.Refresh()
        if ($taskApiProcess.HasExited) { Stop-LaicaiControlCheck }
        try {
            $taskBefore = Get-LaicaiListenerAnchor
            if ($null -eq $taskBefore -or $null -eq $taskStarted -or
                $taskBefore.root_pid -ne $taskApiProcess.Id -or
                $taskBefore.root_created_at -ne $taskStarted.CreationDate.ToUniversalTime().Ticks) {
                Stop-LaicaiRuntimeCheck
            }
            $taskRemaining = [Math]::Min(9.0, 30 - $taskStartupClock.Elapsed.TotalSeconds)
            if ($taskRemaining -lt 0.001) { Stop-LaicaiControlCheck }
            $taskReady = Invoke-LaicaiControlCommand -Python $taskPython -Backend $taskBackend `
                -Arguments @('probe', '--port', "$Port") `
                -TimeoutSeconds $taskRemaining -AllowNotReady
            if ($null -eq $taskReady) { Stop-LaicaiControlCheck }
            $null = Assert-LaicaiControlProbe $taskReady $taskBefore $taskExpected $taskControl
            $taskAfter = Get-LaicaiListenerAnchor
            if ($null -eq $taskAfter) { Stop-LaicaiRuntimeCheck }
            Assert-LaicaiProcessAnchorPair $taskBefore $taskAfter
            $taskRemaining = [Math]::Min(9.0, 30 - $taskStartupClock.Elapsed.TotalSeconds)
            if ($taskRemaining -lt 0.001) { Stop-LaicaiControlCheck }
            $taskReadyAfter = Invoke-LaicaiControlCommand -Python $taskPython -Backend $taskBackend `
                -Arguments @('probe', '--port', "$Port") `
                -TimeoutSeconds $taskRemaining -AllowNotReady
            if ($null -eq $taskReadyAfter) { Stop-LaicaiControlCheck }
            $null = Assert-LaicaiControlProbe $taskReadyAfter $taskAfter $taskExpected $taskControl
            Assert-LaicaiRuntimePair $taskReady['runtime'] $taskReadyAfter['runtime'] $taskExpected
            $taskApiProcess.Refresh()
            if ($taskApiProcess.HasExited -or $taskStartupClock.Elapsed.TotalSeconds -ge 30) {
                Stop-LaicaiControlCheck
            }
            Write-Output "Backend ready with the current runtime: http://127.0.0.1:$Port (PID $($taskApiProcess.Id))"
            Write-Output 'Cooperative API stop is available through scripts/stop-backend.ps1.'
            exit 0
        } catch {
            $taskRemaining = 30 - $taskStartupClock.Elapsed.TotalSeconds
            if ($taskRemaining -gt 0) {
                Start-Sleep -Milliseconds ([Math]::Min(300, [Math]::Floor($taskRemaining * 1000)))
            }
        }
    }
} catch {
    # Startup ownership/readiness is unknown. A missing ready checkpoint cannot
    # authorize STOP, and expiry must never become a blind termination fallback.
} finally {
    if ($null -ne $taskApiProcess) { $taskApiProcess.Dispose() }
}
throw "Backend startup was not confirmed within the original budget. Its process and private control evidence were preserved. Inspect artifacts/backend-$Port.stderr.log before another start or a cooperative stop."
