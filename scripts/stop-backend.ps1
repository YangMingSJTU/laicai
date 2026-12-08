param(
    [ValidateRange(1024, 65535)] [int]$Port = 8000
)

$ErrorActionPreference = 'Stop'
$taskRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$taskBackend = Join-Path $taskRoot 'backend'
$taskPython = Join-Path $taskBackend '.venv\Scripts\python.exe'
. (Join-Path $PSScriptRoot 'backend-runtime-check.ps1')
. (Join-Path $PSScriptRoot 'backend-local-control.ps1')

if (-not (Test-Path -LiteralPath $taskPython)) {
    throw 'Install backend dependencies first: uv sync --project backend --frozen'
}
# The CLI locates the original private per-port index and frozen startup manifest.
# It validates original native births, holds both handles and checks normal exit.
# No current source fingerprint, database readiness or current auth mode is read.
$taskStopped = Invoke-LaicaiControlCommand -Python $taskPython -Backend $taskBackend `
    -Arguments @('stop', '--port', "$Port", '--timeout-seconds', '30') `
    -TimeoutSeconds 30 -AllowNotReady
if ($null -eq $taskStopped) {
    throw 'No verifiable cooperative API control ticket is available. Stop was not confirmed; the existing process and evidence were preserved.'
}
Assert-LaicaiControlStopped $taskStopped
Write-Output 'This repository API has cooperatively stopped. The database, worker and frontend were not stopped; no data was deleted.'
