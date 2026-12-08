param([switch]$Check, [string]$CodexPath, [string]$AntigravityPath, [string]$QoderPath)

$ErrorActionPreference = 'Stop'
$connectorRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\ai-connector'))
if (-not (Test-Path -LiteralPath (Join-Path $connectorRoot 'node_modules\smol-toml\package.json'))) {
    Write-Error 'Please run npm --prefix ai-connector ci once from the repository root.'
    exit 1
}
$connectorArgs = @((Join-Path $connectorRoot 'src\cli.mjs'))
if ($Check) { $connectorArgs += '--check' }
if ($CodexPath) { $connectorArgs += @('--codex-path', $CodexPath) }
if ($AntigravityPath) { $connectorArgs += @('--antigravity-path', $AntigravityPath) }
if ($QoderPath) { $connectorArgs += @('--qoder-path', $QoderPath) }
& node @connectorArgs
exit $LASTEXITCODE
