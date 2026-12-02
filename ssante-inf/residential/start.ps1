# IVY residential exits - start the coordinator and one local node.
#
#   .\start.ps1
#   .\start.ps1 -Tag home -SocksPort 1080 -NodePort 1081
#
# Idempotent: an already running coordinator or node is left alone. Writes the
# node line at the top of the gateway pool and sets the gateway to rotate.

[CmdletBinding()]
param(
  [string]$Token = "",
  [string]$Tag = "home",
  [int]$SocksPort = 1080,
  [int]$NodePort = 1081,
  [string]$Pool = (Join-Path $env:LOCALAPPDATA "Ivy\network\ssanteinf\proxies.txt"),
  [string]$Config = (Join-Path $env:LOCALAPPDATA "Ivy\network\ssanteinf\config.json")
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$state = Join-Path $env:LOCALAPPDATA "Ivy\residential"
New-Item -ItemType Directory -Force -Path $state | Out-Null

$tokenFile = Join-Path $state "token.txt"
if (-not $Token) {
  if (Test-Path $tokenFile) {
    $Token = (Get-Content $tokenFile -Raw).Trim()
  } else {
    $alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    $Token = -join (1..32 | ForEach-Object { $alphabet[(Get-Random -Maximum $alphabet.Length)] })
    Set-Content -Path $tokenFile -Value $Token -NoNewline -Encoding ASCII
  }
}
if (-not $Token) { throw "empty token" }

$python = (py -3 -c "import sys;print(sys.executable)").Trim()
if (-not $python -or -not (Test-Path $python)) { throw "python 3 not found (py -3)" }
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = $python }

function Test-Listening([int]$Port) {
  try {
    $client = New-Object Net.Sockets.TcpClient
    $client.Connect("127.0.0.1", $Port)
    $client.Close()
    return $true
  } catch {
    return $false
  }
}

if (-not (Test-Listening $SocksPort)) {
  Start-Process -FilePath $pythonw -WindowStyle Hidden -ArgumentList @(
    (Join-Path $here "coord.py"),
    "--token", $Token,
    "--socks-host", "127.0.0.1",
    "--socks-port", "$SocksPort",
    "--node-host", "0.0.0.0",
    "--node-port", "$NodePort",
    "--socks-pass", $Token
  )
  Start-Sleep -Seconds 1
  Write-Host "coordinator started on socks 127.0.0.1:$SocksPort, nodes 0.0.0.0:$NodePort"
} else {
  Write-Host "coordinator already listening on $SocksPort"
}

if (-not (Test-Listening $NodePort)) {
  Start-Process -FilePath $pythonw -WindowStyle Hidden -ArgumentList @(
    (Join-Path $here "node.py"),
    "--coord", "127.0.0.1",
    "--node-port", "$NodePort",
    "--token", $Token,
    "--tag", $Tag
  )
  Start-Sleep -Seconds 1
  Write-Host "node started, tag '$Tag'"
} else {
  Write-Host "node endpoint already listening on $NodePort"
}

$entry = "socks5://${Tag}:${Token}@127.0.0.1:${SocksPort}"
$lines = @()
if (Test-Path $Pool) { $lines = @(Get-Content -Path $Pool) }
$kept = @($lines | Where-Object { $_.Trim() -ne $entry })
$new = @("# SSANTE INF exits", $entry) + $kept
New-Item -ItemType Directory -Force -Path (Split-Path $Pool) | Out-Null
$new | Set-Content -Path $Pool -Encoding ASCII
Write-Host "pool updated: $Pool"

if (Test-Path $Config) {
  & $python -c "import io,json; p=r'$Config'; d=json.load(io.open(p,encoding='utf-8-sig')); d['strategy']='rotate'; d['sticky_seconds']=5; io.open(p,'w',encoding='utf-8',newline='\n').write(json.dumps(d,indent=2))"
  Write-Host "gateway config set to rotate, sticky 5"
  Write-Host "restart SSANTE INF or toggle SSANTE INF in Network Exits to apply"
}

try {
  $status = Invoke-RestMethod "http://127.0.0.1:8899/status" -TimeoutSec 3
  Write-Host ("gateway: {0} exits, active {1}" -f $status.exits.Count, $status.active_exit_ip)
} catch {
  Write-Host "gateway not running yet; start SSANTE INF and pick SSANTE INF in Network Exits"
}
