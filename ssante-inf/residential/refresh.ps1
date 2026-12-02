# Harvest public residential exits and merge them into the gateway pool.
#
#   .\refresh.ps1
#   .\refresh.ps1 -Limit 400
#
# The node line and anything else already in the pool is preserved. Approved
# exits are appended once. Old entries are not removed; the gateway benches dead
# ones on its own.

[CmdletBinding()]
param(
  [int]$Limit = 300,
  [string]$Pool = (Join-Path $env:LOCALAPPDATA "Ivy\network\ssanteinf\proxies.txt")
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$state = Join-Path $env:LOCALAPPDATA "Ivy\residential"
New-Item -ItemType Directory -Force -Path $state | Out-Null
$out = Join-Path $state "residential.txt"
$report = Join-Path $state "residential-report.json"

Push-Location $here
try {
  py -3 classify.py --out $out --report $report --limit $Limit
  $code = $LASTEXITCODE
} finally {
  Pop-Location
}
if (-not (Test-Path $out)) {
  Write-Host "harvest produced no file (exit $code)"
  exit 1
}

$approved = @(Get-Content -Path $out | Where-Object { $_ -and -not $_.StartsWith("#") })
if ($approved.Count -eq 0) {
  Write-Host "no residential exits passed this round"
  exit 1
}

$lines = @()
if (Test-Path $Pool) { $lines = @(Get-Content -Path $Pool) }
$existing = @{}
foreach ($line in $lines) { $existing[$line.Trim()] = $true }
$added = 0
foreach ($proxy in $approved) {
  if (-not $existing.ContainsKey($proxy)) {
    $lines += $proxy
    $existing[$proxy] = $true
    $added++
  }
}
$lines | Set-Content -Path $Pool -Encoding ASCII
Write-Host ("pool: {0} new exits, {1} total" -f $added, ($lines | Where-Object { $_ -and -not $_.StartsWith("#") }).Count)

try {
  Invoke-RestMethod -Method Post "http://127.0.0.1:8899/reload" -TimeoutSec 8 | Out-Null
  Write-Host "gateway reloaded"
} catch {
  Write-Host "gateway not running; the pool applies on next start"
}
