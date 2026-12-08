param(
    [ValidateRange(1024, 65535)] [int]$Port = 5173
)

$ErrorActionPreference = 'Stop'
$taskRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$taskVite = Join-Path $taskRoot 'frontend\node_modules\vite\bin\vite.js'
$taskListener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $taskListener) {
    Write-Output "No preview is listening on port $Port."
    exit 0
}

$taskProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($taskListener[0].OwningProcess)"
if ($taskProcess.CommandLine -notlike "*$taskVite*") {
    throw "Port $Port belongs to another process. Nothing was stopped."
}
Stop-Process -Id $taskProcess.ProcessId
Write-Output 'This repository preview has stopped. No files or databases were deleted.'
