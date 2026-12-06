# IVY INF â€” build the Windows x64 desktop installer and copy it to Downloads.
#
#   .\build-desktop.ps1
#   .\build-desktop.ps1 -Repo "$env:TEMP\iv-repo\IV-main" -SkipInstall
#
# Requires: bun on PATH (or -Bun <path>), Python 3 for the gateway binary.
# Produces: %USERPROFILE%\Downloads\IVY-INF-Setup-<version>-x64.exe

[CmdletBinding()]
param(
  [string]$Repo = (Join-Path $PSScriptRoot "..\..\iv-build\IV-main"),
  [string]$Downloads = (Join-Path $env:USERPROFILE "Downloads"),
  [string]$Bun,
  [string]$ProductName = "IVY INF",
  [string]$Channel = "dev",
  [switch]$SkipInstall,
  [switch]$SkipProgram,
  [switch]$SkipCli
)

$ErrorActionPreference = "Stop"

function Step([string]$Text) { Write-Host "`n== $Text" -ForegroundColor Cyan }
function Fail([string]$Text) { throw $Text }

Step "preflight"
if (-not $Bun) {
  $cmd = Get-Command bun -ErrorAction SilentlyContinue
  if ($cmd) { $Bun = $cmd.Source }
}
if (-not $Bun -or -not (Test-Path $Bun)) {
  $candidate = Get-ChildItem "$env:TEMP\bun" -Recurse -Filter bun.exe -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($candidate) { $Bun = $candidate.FullName }
}
if (-not $Bun) { Fail "bun not found. Install it (irm bun.sh/install.ps1 | iex) or pass -Bun." }
if (-not (Test-Path (Join-Path $Repo "packages\desktop"))) { Fail "not a checkout: $Repo" }

$env:PATH = "$(Split-Path $Bun);$env:PATH"
$env:OPENCODE_CHANNEL = $Channel
$env:CSC_IDENTITY_AUTO_DISCOVERY = "false"
$env:OPENCODE_EGRESS_NO_AUTOCONNECT = "1"

Step "ivyinf.exe"
if ($SkipProgram) {
  Write-Host "skipped"
} else {
  $program = Join-Path $PSScriptRoot "program"
  Push-Location $program
  try {
    py -3 -m pip install --quiet --upgrade pyinstaller
    py -3 -m PyInstaller --clean --noconfirm ivyinf.spec
  } finally { Pop-Location }
}
$exe = Join-Path $PSScriptRoot "program\dist\ivyinf.exe"
if (-not (Test-Path $exe)) { Fail "program\dist\ivyinf.exe missing" }
$dest = Join-Path $Repo "packages\desktop\resources\network\ivyinf"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item $exe (Join-Path $dest "ivyinf.exe") -Force
$destAlt = Join-Path $Repo "packages\desktop\resources\network\ssanteinf"
New-Item -ItemType Directory -Force -Path $destAlt | Out-Null
Copy-Item $exe (Join-Path $destAlt "ssanteinf.exe") -Force
Write-Host "bundled $(Get-Item $exe | Select-Object -ExpandProperty Length) bytes"

if (-not $SkipInstall) {
  Step "bun install"
  Push-Location $Repo
  try { & $Bun install --frozen-lockfile } finally { Pop-Location }
  if ($LASTEXITCODE -ne 0) { Fail "bun install failed" }
}

# The desktop bundles a CLI binary, and the server, egress service and retry loop live in that binary.
# A published CLI carries none of this fork's changes, so it is built from source once per checkout.
$cliDist = Join-Path $Repo "packages\cli\dist\cli-windows-x64-baseline"
if ($SkipCli) {
  Write-Host "CLI build skipped; the bundled CLI will be downloaded from npm"
} elseif (Test-Path (Join-Path $cliDist "bin\opencode.exe")) {
  Write-Host "CLI already built at $cliDist"
} else {
  Step "CLI build (patched server + core)"
  Push-Location (Join-Path $Repo "packages\cli")
  try {
    & $Bun run script/build.ts --single --baseline --skip-install
    if ($LASTEXITCODE -ne 0) { Fail "CLI build failed" }
  } finally { Pop-Location }
}

Step "electron-vite build"
Push-Location (Join-Path $Repo "packages\desktop")
try {
  & $Bun run build
  if ($LASTEXITCODE -ne 0) { Fail "desktop build failed" }

  Step "electron-builder nsis x64"
  $ico = Join-Path $Repo "packages\desktop\resources\icons\icon.ico"
  $iconArgs = @()
  if (Test-Path $ico) {
    $iconArgs = @(
      "-c.win.icon=$ico",
      "-c.nsis.installerIcon=$ico",
      "-c.nsis.installerHeaderIcon=$ico"
    )
  }
  & $Bun x electron-builder --win --x64 --publish never --config electron-builder.config.ts "-c.productName=$ProductName" @iconArgs
  if ($LASTEXITCODE -ne 0) { Fail "electron-builder failed" }
} finally { Pop-Location }

Step "collect"
$dist = Join-Path $Repo "packages\desktop\dist"
$artifact = Get-ChildItem $dist -Filter "*.exe" -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $artifact) { Fail "no installer in $dist" }
New-Item -ItemType Directory -Force -Path $Downloads | Out-Null
$version = (Get-Content (Join-Path $Repo "packages\desktop\package.json") | ConvertFrom-Json).version
$target = Join-Path $Downloads ("IVY-INF-Setup-{0}-x64.exe" -f $version)
Copy-Item $artifact.FullName $target -Force
Write-Host "`ninstaller: $target" -ForegroundColor Green
Write-Host ("size: {0:N1} MB" -f ((Get-Item $target).Length / 1MB))
