# Idempotent installer for the tor/ptc shims.
#
# Usage:
#   .\install.ps1              # install (skips if already installed)
#   .\install.ps1 -Reinstall   # force reinstall even if already in place
#   .\install.ps1 -Uninstall   # restore the real binaries
#
# Resolves the installed IV app's network directory and the dev-app bundle;
# installs into both so a future code change that flips which copy the dev
# app resolves to doesn't reintroduce the stale-helper lock.

[CmdletBinding()]
param(
  [switch]$Reinstall,
  [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

$targets = @(
  @{ Dir = "$env:LOCALAPPDATA\Programs\IV\resources\network"; Label = "installed IV" },
  @{ Dir = "$env:LOCALAPPDATA\Programs\ai.opencode.desktop.dev\resources\network"; Label = "dev bundle" }
)

function Test-Busy([string]$path) {
  if (-not (Test-Path $path)) { return $false }
  try {
    $fs = [System.IO.File]::Open($path, "Open", "ReadWrite", "None")
    $fs.Close()
    return $false
  } catch { return $true }
}

# Returns a one-line "pid=X name=Y" string for every process whose module is
# the given exe, or "" when none found. Lets the operator see what to stop.
function Get-Holders([string]$path) {
  if (-not (Test-Path $path)) { return "" }
  try {
    $full = (Resolve-Path -LiteralPath $path).Path.ToLowerInvariant()
    $holders = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
      $_.ExecutablePath -and $_.ExecutablePath.ToLowerInvariant() -eq $full
    }
    if (-not $holders) { return "" }
    return ($holders | ForEach-Object { "pid=$($_.ProcessId) $($_.Name)" }) -join ", "
  } catch { return "" }
}

function Install-Shim([string]$dir, [string]$name, [string]$shimSrc) {
  $exe   = Join-Path $dir "$name.exe"
  $real  = Join-Path $dir "$name-real.exe"
  $bak   = Join-Path $dir "$name-original.exe.bak"

  if (-not (Test-Path $exe)) { Write-Host "  skip $name (no $exe)"; return }

  $alreadyShim = (Test-Path $real) -and ((Get-Item $exe).Length -lt 100KB)
  if ($alreadyShim -and -not $Reinstall) { Write-Host "  skip $name (shim already installed)"; return }

  if (Test-Busy $exe) {
    $who = Get-Holders $exe
    $tail = if ($who) { " (held by $who)" } else { "" }
    Write-Host "  skip $name (in use$tail)"
    return
  }
  if (Test-Busy $real) {
    $who = Get-Holders $real
    $tail = if ($who) { " (held by $who)" } else { "" }
    Write-Host "  skip $name ($name-real.exe in use$tail)"
    return
  }

  if (-not $alreadyShim) {
    if (-not (Test-Path $bak)) { Copy-Item $exe $bak -Force }
    Move-Item $exe $real -Force
  }
  Copy-Item (Join-Path $here "$name.exe") $exe -Force
  Write-Host "  installed $name shim -> $exe"
}

function Restore-Shim([string]$dir, [string]$name) {
  $exe  = Join-Path $dir "$name.exe"
  $real = Join-Path $dir "$name-real.exe"
  if (-not (Test-Path $real)) { Write-Host "  skip $name (no $real to restore)"; return }
  if (Test-Busy $exe)  { $who = Get-Holders $exe;  $t = if ($who) { " (held by $who)" } else { "" }; Write-Host "  skip $name ($exe in use$t)"; return }
  if (Test-Busy $real) { $who = Get-Holders $real; $t = if ($who) { " (held by $who)" } else { "" }; Write-Host "  skip $name ($real in use$t)"; return }
  Remove-Item $exe -Force -ErrorAction SilentlyContinue
  Move-Item $real $exe -Force
  Write-Host "  restored $name -> $exe"
}

foreach ($t in $targets) {
  $root = $t.Dir
  if (-not (Test-Path $root)) { Write-Host "skip $($t.Label): $root absent"; continue }
  Write-Host "== $($t.Label): $root"
  $torDir = Join-Path $root "tor"
  $psiDir = Join-Path $root "psiphon"
  if ($Uninstall) {
    if (Test-Path $torDir) { Restore-Shim $torDir "tor" }
    if (Test-Path $psiDir) { Restore-Shim $psiDir "ptc" }
    if (Test-Path $psiDir) { Restore-Shim $psiDir "psiphon-tunnel-core" }
  } else {
    if (Test-Path $torDir) { Install-Shim $torDir "tor" $here }
    # Psiphon binary is named ptc.exe in the installed IV bundle,
    # psiphon-tunnel-core.exe in the dev app bundle. Install whichever
    # name is present; both shims share the same bytes (ptc.exe).
    if (Test-Path (Join-Path $psiDir "ptc.exe")) {
      Install-Shim $psiDir "ptc" $here
    }
    if (Test-Path (Join-Path $psiDir "psiphon-tunnel-core.exe")) {
      $exe  = Join-Path $psiDir "psiphon-tunnel-core.exe"
      $real = Join-Path $psiDir "psiphon-tunnel-core-real.exe"
      $bak  = Join-Path $psiDir "psiphon-tunnel-core-original.exe.bak"
      $alreadyShim = (Test-Path $real) -and ((Get-Item $exe).Length -lt 100KB)
      if ($alreadyShim -and -not $Reinstall) {
        Write-Host "  skip psiphon-tunnel-core (shim already installed)"
      } elseif ((Test-Busy $exe) -or (Test-Busy $real)) {
        $who = (Get-Holders $exe), (Get-Holders $real) | Where-Object { $_ } | Select-Object -First 1
        $tail = if ($who) { " (held by $who)" } else { "" }
        Write-Host "  skip psiphon-tunnel-core (in use$tail)"
      } else {
        if (-not $alreadyShim) {
          if (-not (Test-Path $bak)) { Copy-Item $exe $bak -Force }
          Move-Item $exe $real -Force
        }
        Copy-Item (Join-Path $here "ptc.exe") $exe -Force
        Write-Host "  installed psiphon-tunnel-core shim -> $exe"
      }
    }
  }
}

Write-Host "`nDone."
