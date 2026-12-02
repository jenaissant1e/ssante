# network-shims

`tor.exe` / `ptc.exe` wrappers installed at
`%LOCALAPPDATA%\Programs\IV\resources\network\{tor,psiphon}` to make the
desktop app's start-new-before-stop-old order safe.

## Why

The app writes a fixed `DataDirectory` for Tor
(`%LOCALAPPDATA%\Ivy\network\tor-data`). On every reconnect it writes a
new `torrc` and launches a new Tor BEFORE stopping the previous one. The
previous Tor still holds `tor-data\lock`, so the new one exits
immediately, and the app surfaces "Tor did not establish a circuit
within 45 seconds" while the old Tor keeps serving the old ports.

Psiphon uses per-launch `run-*` directories and has no lock bug, but the
app leaks `ptc.exe` on provider switch.

## What the shims do

- On start, parse `-f <torrc>` / `-config <path>`.
- Scan WMI for prior `tor.exe`/`tor-real.exe` (resp. `ptc.exe`/
  `ptc-real.exe`/`psiphon-tunnel-core.exe`) whose command line names the
  same torrc or data directory. Kill them. Exclude the shim's own PID
  (and, for ptc, scan all psiphon tunnel processes since each run uses a
  unique config dir anyway).
- Wait up to 10 s for `<DataDirectory>\lock` to become openable; delete
  it if the prior process did not clean up.
- Spawn the renamed real binary (`tor-real.exe` / `ptc-real.exe`) with
  the original argument vector, redirecting stdout/stderr through the
  shim.
- Assign the child to a Windows Job Object with
  `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` so that when the app kills the
  shim, the real binary dies with it.
- Append one line per step to `tor-shim.log` next to the torrc, or
  `ptc-shim.log` next to the psiphon config.

## Install

```powershell
$torDir = "$env:LOCALAPPDATA\Programs\IV\resources\network\tor"
Copy-Item "$torDir\tor.exe" "$torDir\tor-original.exe.bak" -Force
Move-Item "$torDir\tor.exe" "$torDir\tor-real.exe" -Force
Copy-Item .\tor.exe "$torDir\tor.exe" -Force

$psiDir = "$env:LOCALAPPDATA\Programs\IV\resources\network\psiphon"
Copy-Item "$psiDir\ptc.exe" "$psiDir\ptc-original.exe.bak" -Force
Move-Item "$psiDir\ptc.exe" "$psiDir\ptc-real.exe" -Force
Copy-Item .\ptc.exe "$psiDir\ptc.exe" -Force
```

## Rebuild

.NET Framework 4.x compatible. CSC is bundled with Windows.

```powershell
$csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $csc /nologo /target:exe /platform:x64 /out:tor.exe /reference:System.Management.dll tor_shim.cs
& $csc /nologo /target:exe /platform:x64 /out:ptc.exe /reference:System.Management.dll ptc_shim.cs
```

## Scope

- Does not touch `opencode-cli.exe` or the app bundle.
- Does not touch a Tor Browser instance: the WMI filter requires the
  same torrc path or data directory in the victim's command line.
- The installer still ships the older Tor binary; this shim must be
  reapplied after an SSANTE INF reinstall.
