# Residential exits

IVY INF ships two ways to leave from a residential address without a paid VPN.

## 1. Node network (clean, free, needs hosts)

`IV-INF/residential/` holds a coordinator and a node agent. A node runs on any
home connection, dials out to the coordinator, and opens targets from its own
network. The target sees the node's address; no header is added, because bytes
are spliced, not proxied at the HTTP layer.

```
gateway --SOCKS5--> coordinator <--control-- node (home)
```

Start a local coordinator and node:

```
powershell -ExecutionPolicy Bypass -File IV-INF\residential\start.ps1
```

Add exits by running `node.py` on other connections with the same token:

```
py -3 node.py --coord <host> --node-port 1081 --token <token> --tag home
```

One node is one address. Rotation needs two or more.

## 2. Public list harvest (instant, shared)

`classify.py` pulls public proxy lists, proves each exit with a TLS connection
through it, and keeps only non-hosting ASNs. Proxies that rewrite headers cannot
fake the exit address inside TLS.

```
py -3 classify.py --out residential.txt --limit 400
powershell -File IV-INF\residential\refresh.ps1
```

Approved exits are appended to the gateway pool. The gateway benches dead ones
after repeated failures.

## Rotation settings

The gateway defaults are `strategy: "rotate"` and `sticky_seconds: 5`, matching
the 5-second pool timer. Smart selection is still available by setting
`strategy: "smart"`, but it prefers the fastest exit and will keep returning to
the same one.

## Limit shield

- The step retries a `FreeUsageLimitError` in place, so no wall is rendered and
  no "Continue where you left off" message appears.
- The egress failover rotates the exit on 429 or 402 before the next attempt.
- The composer revives the session and re-prompts up to 12 cycles if the step
  retry budget is exhausted.

The shield buys attempts. Whether the cap follows the exit address or the
account is the provider's rule, not the gateway's; rotation only helps when the
address is what is counted.
