#!/usr/bin/env python3
"""Wire the Direct (IPv6) residential rotation mode into the IV fork.

Run AFTER patch_ssante_inf.py:

    python patch_ssante_inf.py <repo-root>
    python patch_ipv6_rotation.py <repo-root>          # apply
    python patch_ipv6_rotation.py <repo-root> --check  # verify anchors only

What changes
------------
The fork already declares the "ipv6" provider but dispatches it to the upstream
startIpv6(), which binds one existing global address and cannot rotate. This
patch dispatches it to startIpv6Rotator(), which spawns the bundled
`ssanteinf ipv6` daemon: an in-process SOCKS5 + HTTP proxy that binds each outbound
connection to a different ephemeral /128 of the adapter's routed prefix, falls
back to IPv4 per connection, and needs no external binary.

Files changed
-------------
packages/server/src/egress-service.ts

Anchors are the exact strings patch_ssante_inf.py writes, so this patch is a no-op
on an unpatched tree and aborts loudly instead of guessing.
"""
from __future__ import annotations

import os
import shutil
import sys

SERVICE = "packages/server/src/egress-service.ts"
UNDO = ".ssanteinf-undo"
ROOT = ""

SPAWN = '''async function startIpv6Rotator(signal?: AbortSignal): Promise<ManagedDaemon> {
  const resources = resolveNetworkResources()
  const name = process.platform === "win32" ? "ssanteinf.exe" : "ssanteinf"
  const binary =
    process.env.OPENCODE_SSANTEINF_BINARY ??
    [appNetworkDir("ssanteinf", name), ...(resources ? [join(resources, "ssanteinf", name)] : [])].find((p) =>
      existsSync(p),
    ) ??
    appNetworkDir("ssanteinf", name)
  if (!existsSync(binary)) {
    throw new Error(
      `SSANTE INF binary not found at ${binary}. Build the SSANTE INF program, or set OPENCODE_SSANTEINF_BINARY.`,
    )
  }

  const dataDir = appNetworkDir("ipv6")
  await mkdir(dataDir, { recursive: true })
  let socksPort = await allocatePort()
  let httpPort = await allocatePort()
  while (httpPort === socksPort) httpPort = await allocatePort()
  const child = await spawnAndWait(
    binary,
    ["ipv6", "--socks", `127.0.0.1:${socksPort}`, "--http", `127.0.0.1:${httpPort}`, "--pool", "256"],
    dataDir,
  )
  const deadline = Date.now() + 15_000
  while (Date.now() < deadline) {
    if (signal?.aborted || child.exitCode !== null) break
    if (await probeGatewayStatus(httpPort)) {
      if (signal?.aborted) break
      return { provider: "ipv6", child, url: `http://127.0.0.1:${httpPort}`, port: httpPort, dataDir }
    }
    await waitDelay(250, signal)
  }
  child.kill()
  if (signal?.aborted) throw new Error("Direct IPv6 connection cancelled.")
  throw new Error("Direct IPv6 rotator did not answer /status within 15 seconds.")
}

'''

EDITS = [
    (
        '    else if (provider === "ipv6") started = await startIpv6(this.ipv6RotateCursor++, forceRestart)',
        '    else if (provider === "ipv6") started = await startIpv6Rotator(signal)',
    ),
    (
        'tier: provider === "ssanteinf" ? "custom" : "encrypted",',
        'tier: provider === "ssanteinf" || provider === "ipv6" ? "custom" : "encrypted",',
    ),
    (
        'snap.activeProvider === "ssanteinf" ? "custom" : "encrypted",',
        'snap.activeProvider === "ssanteinf" || snap.activeProvider === "ipv6" ? "custom" : "encrypted",',
    ),
    (
        'const deliberateExit = activeProvider === "ssanteinf" || activeProvider === "ipvanish"',
        'const deliberateExit =\n      activeProvider === "ssanteinf" || activeProvider === "ipv6" || activeProvider === "ipvanish"',
    ),
    (
        'const label = activeProvider === "ssanteinf" ? "SSANTE INF rotating exit" : "IPVanish SOCKS5 exit"',
        'const label =\n        activeProvider === "ipv6"\n          ? "Direct IPv6 residential exit"\n          : activeProvider === "ssanteinf"\n            ? "SSANTE INF rotating exit"\n            : "IPVanish SOCKS5 exit"',
    ),
]

INSERT_ANCHOR = "async function startSsanteInf(signal?: AbortSignal): Promise<ManagedDaemon> {"


def path(rel):
    return os.path.join(ROOT, rel)


def read():
    with open(path(SERVICE), "r", encoding="utf-8", newline="") as f:
        return f.read()


def main(argv):
    global ROOT
    args = [a for a in argv if not a.startswith("-")]
    check = "--check" in argv
    if not args:
        print(__doc__)
        return 2
    ROOT = os.path.abspath(args[0])

    rel = path(SERVICE)
    if not os.path.exists(rel):
        print(f"missing {rel}")
        return 2
    text = read()
    problems = []

    for old, new in EDITS:
        n = text.count(old)
        if n != 1:
            problems.append(f"{n} match(es) for: {old[:90]}")
    if text.count(INSERT_ANCHOR) != 1:
        problems.append(f"{text.count(INSERT_ANCHOR)} match(es) for the spawn anchor")

    if problems:
        print("anchors not ready (run patch_ssante_inf.py first):")
        for p in problems:
            print("  -", p)
        return 1
    if check:
        print("anchors ok: 5 edits + 1 insertion available")
        return 0

    os.makedirs(os.path.join(ROOT, UNDO, os.path.dirname(SERVICE)), exist_ok=True)
    shutil.copy2(rel, os.path.join(ROOT, UNDO, SERVICE))

    for old, new in EDITS:
        text = text.replace(old, new, 1)
    text = text.replace(INSERT_ANCHOR, SPAWN + INSERT_ANCHOR, 1)

    with open(rel, "w", encoding="utf-8", newline="") as f:
        f.write(text)

    print(f"patched {SERVICE}")
    print("  ipv6 provider -> startIpv6Rotator (ssanteinf ipv6 daemon)")
    print("  tier custom, deliberate exit, label 'Direct IPv6 residential exit'")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
