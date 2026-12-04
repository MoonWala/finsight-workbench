param(
    [Parameter(Mandatory)] [string] $Makensis,
    [string] $Output = 'dist/phase9'
)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$compiler = (Resolve-Path -LiteralPath $Makensis).Path
Push-Location -LiteralPath $project
try {
    $build = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
    [void][IO.Directory]::CreateDirectory($build)
    $app = Join-Path $build 'FinSight'
    if (Test-Path -LiteralPath $app) { throw '请用新的输出目录构建，避免覆盖现有版本。' }
    $python = Join-Path $project '.venv/Scripts/python.exe'
    & $python -m PyInstaller --noconfirm --distpath $build --workpath (Join-Path $build 'freeze-work') 'apps/desktop/FinSight.spec'
    if ($LASTEXITCODE -ne 0) { throw "应用冻结失败（$LASTEXITCODE）" }
    & $python 'scripts/collect_desktop_notices.py' $app 'apps/web' $compiler
    if ($LASTEXITCODE -ne 0) { throw "第三方声明收集失败（$LASTEXITCODE）" }
    $setup = Join-Path $build 'FinSight-Workbench-0.2.0-Windows-x64-Setup.exe'
    & $compiler /INPUTCHARSET UTF8 /V2 "/DAPPDIR=$app" "/DOUTPUT=$setup" (Join-Path $project 'apps/desktop/installer.nsi')
    if ($LASTEXITCODE -ne 0) { throw "安装包编译失败（$LASTEXITCODE）" }
    Write-Output $setup
} finally {
    Pop-Location
}
