# Run the residential coordinator and node at every logon.
#
#   .\install.ps1
#   .\install.ps1 -Uninstall
#
# Per-user task, no admin prompt. The task runs start.ps1 hidden.

[CmdletBinding()]
param(
  [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$name = "IVY Residential Exits"

if ($Uninstall) {
  Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
  Write-Host "task removed"
  exit 0
}

$start = Join-Path $PSScriptRoot "start.ps1"
if (-not (Test-Path $start)) { throw "start.ps1 missing next to install.ps1" }

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
  -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$start`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
  -Description "SSANTE INF residential exit coordinator and local node" -Force | Out-Null
Write-Host "task '$name' registered"

Start-ScheduledTask -TaskName $name
Start-Sleep -Seconds 2
& $start
