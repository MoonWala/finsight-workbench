param(
    [ValidateRange(1024, 65535)] [int] $Port = 8765,
    [string] $ProjectData,
    [string] $Chromium
)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $project '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath (Join-Path $project 'apps/web/dist/index.html'))) {
    throw '请先按 docs/phase8_completion.md 构建 apps/web。'
}

if ($ProjectData) {
    $env:FINSIGHT_WORKBENCH_HOME = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ProjectData)
}
if (-not $Chromium -and -not $env:FINSIGHT_CHROME) {
    $Chromium = @(
        (Join-Path $env:ProgramFiles 'Google/Chrome/Application/chrome.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Microsoft/Edge/Application/msedge.exe')
    ) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if ($Chromium) { $env:FINSIGHT_CHROME = (Resolve-Path -LiteralPath $Chromium).Path }

Push-Location -LiteralPath $project
try {
    Write-Host "FinSight  http://127.0.0.1:$Port"
    & $python -m uvicorn apps.api.workbench:app --host 127.0.0.1 --port $Port --workers 1
    if ($LASTEXITCODE -ne 0) { throw "FinSight 启动失败（$LASTEXITCODE）" }
} finally {
    Pop-Location
}
