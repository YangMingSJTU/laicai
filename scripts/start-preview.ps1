param(
    [ValidateRange(1024, 65535)] [int]$Port = 5173
)

$ErrorActionPreference = 'Stop'
$taskRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$taskFrontend = Join-Path $taskRoot 'frontend'
$taskVite = Join-Path $taskFrontend 'node_modules\vite\bin\vite.js'
$taskArtifacts = Join-Path $taskRoot 'artifacts'

if (-not (Test-Path -LiteralPath $taskVite)) {
    throw 'Install frontend dependencies first: npm --prefix frontend ci'
}

$taskListener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($taskListener) {
    $taskProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($taskListener[0].OwningProcess)"
    if ($taskProcess.CommandLine -notlike "*$taskVite*") {
        throw "Port $Port is already in use by another process. Nothing was stopped."
    }
    Write-Output "Preview already running: http://127.0.0.1:$Port"
    exit 0
}

if (-not (Test-Path -LiteralPath $taskArtifacts)) {
    New-Item -ItemType Directory -Path $taskArtifacts | Out-Null
}

$taskNode = (Get-Command node -ErrorAction Stop).Source
$taskPreviewProcess = Start-Process -FilePath $taskNode `
    -ArgumentList @("`"$taskVite`"", '--host', '127.0.0.1', '--port', "$Port", '--strictPort') `
    -WorkingDirectory $taskFrontend -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $taskArtifacts 'preview.stdout.log') `
    -RedirectStandardError (Join-Path $taskArtifacts 'preview.stderr.log')

for ($attempt = 0; $attempt -lt 30; $attempt++) {
    $taskPreviewProcess.Refresh()
    if ($taskPreviewProcess.HasExited) {
        throw 'Preview exited. Inspect artifacts/preview.stderr.log.'
    }
    try {
        $taskResponse = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$Port" -TimeoutSec 2
        if ($taskResponse.StatusCode -eq 200) {
            Write-Output "Preview running: http://127.0.0.1:$Port (PID $($taskPreviewProcess.Id))"
            Write-Output 'The page reads the local API. Demonstration mode can be selected explicitly in preview settings.'
            exit 0
        }
    } catch {
        Start-Sleep -Milliseconds 500
    }
}

throw 'Preview startup timed out. Inspect artifacts/preview.stderr.log.'
