param([switch]$Check)

$ErrorActionPreference = 'Stop'
$connectorRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\ai-connector'))
if (-not (Test-Path -LiteralPath (Join-Path $connectorRoot 'node_modules\smol-toml\package.json'))) {
    Write-Error 'Please run npm --prefix ai-connector ci once from the repository root.'
    exit 1
}
if ($Check) {
    & node (Join-Path $connectorRoot 'src\cli.mjs') --check
} else {
    & node (Join-Path $connectorRoot 'src\cli.mjs')
}
exit $LASTEXITCODE
