param([Parameter(Mandatory = $true)] [string]$ControlDirectory)

$ErrorActionPreference = 'Stop'
$taskRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$taskBackend = Join-Path $taskRoot 'backend'
$taskPython = Join-Path $taskBackend '.venv\Scripts\python.exe'
. (Join-Path $PSScriptRoot 'worker-local-control.ps1')
Assert-LaicaiWorkerDirectory $ControlDirectory
if (-not (Test-Path -LiteralPath $taskPython)) {
    throw 'Install backend dependencies first: uv sync --project backend --frozen'
}
# Select the original ticket explicitly; current environment/DB/source is irrelevant.
$taskStopped = Invoke-LaicaiWorkerControlCommand -Python $taskPython -Backend $taskBackend `
    -Arguments @('stop', '--control-directory', $ControlDirectory, '--timeout-seconds', '30') `
    -TimeoutSeconds 30 -AllowNotReady
if ($null -eq $taskStopped) {
    throw 'No verifiable cooperative Worker ticket is available. Stop is unconfirmed; the process and original evidence were preserved.'
}
Assert-LaicaiWorkerStopped $taskStopped $ControlDirectory
Write-Output 'This exact Worker has cooperatively stopped after draining its work. The API, frontend and database were not stopped; no data was deleted.'
