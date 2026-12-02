# IVY residential exits

A free exit pool made of real home connections, plus a harvester for public
lists. Built for the SSANTE INF gateway: the gateway treats every SOCKS session as
one exit and rotates on a timer and on 429.

## Why a node network

A datacenter proxy is blocked first, and a public "free proxy" list is mostly
datacenter, dead, or rewrites your request headers. A home connection is a
residential address by definition. `node.py` lends one to the pool; `coord.py`
stitches many of them behind a single SOCKS5 endpoint.

```
gateway (your PC) --SOCKS5--> coordinator (public host) <--control-- node A (home 1)
                                                        <--control-- node B (home 2)
                                                        <--control-- node C (phone hotspot)
```

The target sees the node's address. Nothing listens on the node; it dials out.
Traffic is not decrypted at the coordinator: CONNECT carries TLS end to end, and
the node splices bytes.

## Quick start, single machine

```
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```

That creates a token, starts the coordinator on `127.0.0.1:1080` (SOCKS) and
`127.0.0.1:1081` (nodes), starts a node tagged `home`, and puts
`socks5://home:<token>@127.0.0.1:1080` at the top of the gateway pool.

Select **SSANTE INF** in the app's Network Exits panel, or restart the gateway:

```
ssanteinf.exe gateway --config %LOCALAPPDATA%\Ivy\network\ssanteinf\config.json
```

Test:

```
curl.exe -x http://127.0.0.1:8899 https://api.ipify.org?format=json
```

With one node the address is your own. Add nodes to rotate.

## Adding exits

On any other connection - a second home, a phone hotspot, a friend's PC - run:

```
py -3 node.py --coord <coordinator-host> --node-port 1081 --token <token> --tag home
```

Tags are free-form (`home`, `ph`, `mobile`). The gateway selects a tag with the
SOCKS username: `socks5://ph:<token>@host:1080`. Empty or `any` uses the first
available node.

Each node is one address. Rotation needs at least two.

## Public coordinator

On a VPS with a public address:

```
py -3 coord.py --token <token> --socks-host 127.0.0.1 --socks-port 1080 --node-host 0.0.0.0 --node-port 1081 --socks-pass <token>
```

Keep the SOCKS port on loopback and reach it over SSH, or open it with the
password set. The node port must be reachable by the nodes. TLS:

```
py -3 coord.py --token <token> --tls-cert cert.pem --tls-key key.pem ...
py -3 node.py --coord host --token <token> --tls
```

## Free list harvester

`classify.py` pulls public lists, proves each proxy with a TLS connection through
it (`CONNECT api.ipify.org:443`), and keeps only exit IPs that ip-api classifies
as non-hosting. Proxies that rewrite headers cannot fake the exit address inside
TLS.

```
py -3 classify.py --out residential.txt --limit 300
powershell -File .\refresh.ps1
```

`refresh.ps1` runs the harvest and merges the approved lines into the gateway
pool without touching the node line.

Free-list exits are shared, slow and short-lived. The node network is the durable
source; the list is a stopgap.

## Files

| file | role |
|---|---|
| `protocol.py` | framing and handshake |
| `coord.py` | SOCKS5 front, node registry, stream splice |
| `node.py` | volunteer agent, dials targets from its own network |
| `classify.py` | harvest, TLS-prove, ASN-classify |
| `start.ps1` | coordinator + node + pool line, one command |
| `refresh.ps1` | harvest and merge free exits |
| `stop.ps1` | stop coordinator and node |
| `install.ps1` | run `start.ps1` at every logon |
| `selftest.py` | end-to-end test of the coordinator and node |

## Limits and failure modes

- One node is one IP. No rotation without a second node.
- A node that blocks private targets refuses loopback and LAN addresses by
  default (`--allow-private` turns that off for tests).
- The coordinator refuses a SOCKS session when no node matches the tag; the
  gateway sees `502` and benches the exit.
- A node that dies is dropped after 60 s of silence; sessions on it fail and the
  gateway retries the next exit.
- The token is the only credential. Treat it like a password.

## Test

```
py -3 selftest.py
```

Starts an origin, a coordinator and two nodes on loopback and checks the tunnel,
five concurrent streams, tag routing, private-address blocking, a bad password
and a bad token.
