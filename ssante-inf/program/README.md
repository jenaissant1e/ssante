# ssanteinf

Local egress gateway for SSANTE INF. It listens on one port, accepts HTTP `CONNECT`
tunnels and plain HTTP requests, and forwards each one through a rotating exit
from a pool of proxies. The desktop app points its network layer at this port.

## Layout

```
ssanteinf/
  gateway.py       HTTP server: CONNECT tunnel, verbatim forward, control API
  pool.py          exit list, health, rotation, recency window, success rates
  router.py        selection policy on top of the pool (rotate/smart/sticky)
  upstream.py      HTTP CONNECT and SOCKS5 handshakes, proxy parsing
  config.py        defaults, config load, ExitStore (the writable exit file)
  cli.py           serve, doctor, refresh, check, add/remove, rotator
  net/
    proxy_check.py   async validator: reachability, egress IP, TLS, anonymity
    pool_refresh.py  feed gather -> chunk -> validate -> write the pool
    rotator.py       standalone rotator helper
    ipv6_rotator.py  IPv6 rotation helper
```

## Control API

The same port serves the proxy and the control surface. Localhost only.

| Method | Path | Purpose |
|---|---|---|
| GET | `/healthz` | liveness plus exits, alive, rotation count, refresh state |
| GET | `/status` | full state: exits, stats, retry policy, refresh, events |
| GET | `/metrics` | Prometheus text: exits, alive, rotation count, stats |
| GET | `/exits` | every exit with health, latency, success rate |
| GET | `/events?since=N` | event log |
| GET | `/check` | probe the active exit; `?all=1` probes the pool |
| POST | `/rotate` | force a rotation |
| POST | `/refresh` | rebuild the pool from the public feeds |
| POST | `/config` | change strategy, sticky seconds, rotation, enabled |
| POST | `/exits` | add an exit `{"url": "..."}` |
| DELETE | `/exits` | remove an exit `{"url": "..."}` |

`state.json` next to `proxies.txt` is rewritten every 30 s so the numbers
survive the process.

## Pool file

`proxies.txt` carries two marked blocks:

```
# operator
socks5://user:pass@host:1080
# generated
http://host:8080
```

A rebuild keeps the operator block and replaces the generated block. Operator
exits are never dropped, so a paid pool resumes working when its balance does.

## Warm start

On launch the gateway adopts the last validated batch from
proxies_rotating.json when it is under an hour old, so the first request
leaves through a live exit instead of waiting for a probe sweep. The probe
thread still re-checks everything in the background.

## Rotation

An exit is selectable only after a probe returns a real egress IP over a
verified TLS session. The last few picks are remembered; a burst of requests
fans out over distinct addresses instead of revisiting the same three exits.

Health is per exit: failures, cooldown, latency, attempts and successes. The
router scores by latency, failures and success rate, and falls back to a cooling
exit rather than answering `502` when nothing healthy remains.

## Self-heal

A daemon thread checks every 60 s. When live exits fall below 30% of the pool
and at least `pool_refresh_seconds` have passed since the last rebuild, it runs
a full cycle: gather feeds, validate in parallel, rewrite the pool, seed health.
Only one cycle runs at a time.

## Concurrency

The desktop app can hold more than one gateway on the same config while it
replaces a daemon. Each process binds its own port, and the listening socket is
exclusive, so a second process cannot steal a port. Pool writes are atomic. The
refresh cycle is guarded across processes: one gateway rebuilds, the others
adopt the verified batch from `proxies_rotating.json` on their next tick.

## Commands

```
python -m ssanteinf gateway --listen 127.0.0.1:8899 --config config.json
python -m ssanteinf doctor --config config.json --listen 127.0.0.1:8899
python -m ssanteinf bench --count 12 --listen 127.0.0.1:8899
python -m ssanteinf status --config config.json
python -m ssanteinf refresh --once --config config.json
python -m ssanteinf check proxies.txt out.jsonl 200 5
python -m ssanteinf add socks5://host:1080 --config config.json
python -m ssanteinf remove socks5://host:1080 --config config.json
```

## Tests

```
python -m unittest discover -s tests -v
```

Covers proxy parsing (including the socks4 and prose lines public feeds carry),
pool eligibility, the recency window, cooldown return, router fallback, the
gateway API (`/healthz`, `/metrics`, `/status`) against a live in-process
server, and the app's replacement order: a second gateway on another port stays
up after the first one is killed.

## Build

Windows:

```
powershell -File build.ps1
```

macOS and Linux:

```bash
./build.sh
./build.sh --no-install
```

Produces `dist/ssanteinf.exe` on Windows and `dist/ssanteinf` elsewhere. The
desktop app launches it with the `gateway` subcommand and a config path.
