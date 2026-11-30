# Stop the residential coordinator and node started by start.ps1.

[CmdletBinding()]
param()

$here = $PSScriptRoot
$stopped = 0
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" | ForEach-Object {
  $cmd = $_.CommandLine
  if ($cmd -and ($cmd.Contains((Join-Path $here "coord.py")) -or $cmd.Contains((Join-Path $here "node.py")))) {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    Write-Host "stopped $($_.Name) $($_.ProcessId)"
    $stopped++
  }
}
if ($stopped -eq 0) { Write-Host "nothing to stop" }
