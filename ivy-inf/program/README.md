# IVY INF

Rotating exit gateway with smart tunneling, a local HTTP proxy, and a dashboard.
Standard library only. Windows, macOS, Linux.

IVY INF sits between an application and a pool of upstream proxies. It accepts
plain HTTP requests and `CONNECT` tunnels on `127.0.0.1`, picks an exit, and
rewrites the hop. The exit changes on a timer and immediately when an upstream
answers `429`.

The fork's Network Exits panel spawns this binary in `gateway` mode and points
the app's egress router at the local port. Nothing else is required.

## Install

```powershell
cd ivy-inf\program
py -3 -m pip install -e .
```

Or run it straight from the tree:

```powershell
$env:PYTHONPATH = (Get-Location).Path
py -3 -m ivyinf --help
```

## Commands

```
ivyinf init                     write config.json and an empty proxies.txt
ivyinf add <url> [label]        append an exit (http, https, socks5, socks5h)
ivyinf remove <id|label|url>    drop an exit
ivyinf status                   pool, strategy, counters
ivyinf check                    fetch the exit IP through the active tunnel
ivyinf gateway                  run the proxy (this is what the fork calls)
ivyinf ui                       gateway + dashboard window
ivyinf fetch <url>              request a URL through the tunnel
ivyinf selftest                 loopback checks, no credentials needed
```

`gateway` flags: `--config <path>`, `--listen <host:port>`, `--log <path>`.

## Exit list

`proxies.txt`, one per line:

```
# label optional
socks5://user:pass@ams.socks.ipvanish.com:1080  ams
http://203.0.113.10:8080                        dc-1
```

Blank lines and `#` comments are ignored. The file is watched; edits apply
without a restart. Duplicate URLs collapse to the first entry.

## Config

`config.json` (written by `init`, seeded by the fork on first run):

| key | default | meaning |
|---|---|---|
| `listen` | `127.0.0.1:8899` | proxy + dashboard bind |
| `rotation_seconds` | `5` | timer between exit changes |
| `tunnel_lifetime_seconds` | `5` | max life of one tunnel before re-pick |
| `strategy` | `smart` | `smart`, `sticky`, `rotate` |
| `smart_tunneling` | `true` | keep one exit per destination while healthy |
| `sticky_seconds` | `60` | destination affinity window in `smart` |
| `rotate_on_status` | `[429]` | statuses that force an immediate rotation |
| `health_check_seconds` | `60` | background probe interval |
| `dead_cooldown_seconds` | `60` | benched time after consecutive failures |
| `connect_timeout_seconds` | `8` | upstream connect budget |
| `check_host` / `check_port` | `api.ipify.org` / `443` | health probe target |
| `direct_fallback` | `false` | fall back to a direct connection when the pool is empty |
| `enabled` | `true` | master switch |

Environment overrides: `IVYINF_CONFIG`, `IVYINF_LISTEN`, `IVYINF_PROXIES`.

## Dashboard

`http://127.0.0.1:8899/` — orb state, pool table with health and cooldown,
rotation timer, live request log, limit-shield counters, and a rotate button.
`ivyinf ui` opens it in a native window when `pywebview` is present, otherwise
the default browser.

Local API used by the dashboard and by the fork:

```
GET  /status      pool, active exit, counters, config
GET  /exits       exit list with health
POST /rotate      rotate now
POST /reload      re-read proxies.txt
POST /config      patch config keys
GET  /log         recent requests (JSON)
```

## Smart tunneling

`smart` keeps a destination pointed at one exit while that exit stays healthy
and inside `sticky_seconds`. New destinations spread across the pool by lowest
in-flight count. A failure or a rotated-away exit releases the affinity.
`rotate` ignores affinity. `sticky` pins everything to the current exit until
the lifetime expires.

## Limit shield

When an upstream answers with a status in `rotate_on_status`, IVY INF drops that
exit, picks the next healthy one, and replays no application data — the client
sees the upstream response and retries on its own. This is what makes the fork's
free-limit recovery land on a different address each attempt.

## Build

Windows:

```powershell
.\build.ps1                       # -> dist\ivyinf.exe
.\build.ps1 -NoInstall            # skip the PyInstaller install
```

macOS and Linux:

```bash
./build.sh                        # -> dist/ivyinf
./build.sh --no-install           # skip the PyInstaller install
```

The fork's desktop packaging reads `IVYINF_BINARY` and copies the host binary into
`packages/desktop/resources/network/ivyinf/ivyinf` (`ivyinf.exe` on Windows).

## Failure modes

- **Empty pool** — the gateway answers `502` with `no exits configured` unless
  `direct_fallback` is on. The fork shows the panel error; the request is not
  silently sent direct.
- **All exits dead** — each is benched for `dead_cooldown_seconds`; the gateway
  keeps serving the last good exit until the cooldown expires.
- **Upstream auth failure** — the `407` is passed through unchanged and the exit
  is benched after three consecutive failures.
- **Config parse error** — the gateway refuses to start and prints the offending
  key. It never falls back to defaults on a malformed file.
- **Port in use** — bind fails, exit code `2`. The fork allocates a free port
  before spawning, so this means something else took it in between.

`required: IPVanish SOCKS5 endpoint and account credentials` for the IPVanish
exit; IVY INF itself needs no credentials.
