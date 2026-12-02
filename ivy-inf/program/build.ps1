param(
  [string]$Python = "py -3",
  [switch]$NoInstall,
  [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not $NoInstall) {
  & py -3 -m pip install --upgrade pyinstaller
  if ($LASTEXITCODE -ne 0) { throw "pyinstaller install failed" }
}

if (-not $SkipTests) {
  & py -3 -m unittest discover -s tests
  if ($LASTEXITCODE -ne 0) { throw "tests failed" }
}

& py -3 -m PyInstaller --clean --noconfirm ivyinf.spec
if ($LASTEXITCODE -ne 0) { throw "build failed" }

$exe = Join-Path $PSScriptRoot "dist\ivyinf.exe"
if (-not (Test-Path $exe)) { throw "dist\ivyinf.exe missing" }
Write-Host "built $exe"
Write-Host "run: $exe ui"
