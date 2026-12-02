#!/usr/bin/env python3
"""Re-apply the post-fork deltas to a checkout that already carries the SSANTE INF patch.

The GitHub branch holds the patched tree. Three fixes landed after the last push
and are re-applied here:

  * 402 joins the egress failover set and marks the exit spent;
  * the SSANTE INF install directory is a network-resources candidate;
  * the tunnel lifetime default is 0, so a proxied request is never cut at 5 s.

    py -3 apply_deltas.py C:\\path\\to\\IV-main
"""

from __future__ import annotations

import sys
from pathlib import Path

UTIL = "packages/util/src/egress.ts"
SERVICE = "packages/server/src/egress-service.ts"
CONFIG = "ssante-inf/program/ssanteinf/config.py"
TEST = "packages/util/test/egress.test.ts"


def edit(path: Path, old: str, new: str, count: int = 1) -> None:
    text = path.read_text(encoding="utf-8")
    found = text.count(old)
    if found < count:
        raise SystemExit("%s: anchor not found (%d): %r" % (path, found, old[:60]))
    path.write_text(text.replace(old, new, count), encoding="utf-8")


def main() -> int:
    if len(sys.argv) < 2:
        raise SystemExit("usage: apply_deltas.py <checkout>")
    root = Path(sys.argv[1])
    util = root / UTIL
    service = root / SERVICE
    config = root / CONFIG

    edit(util, "const FAILOVER_STATUSES = new Set([407, 429, 502, 503, 504])",
         "const FAILOVER_STATUSES = new Set([402, 407, 429, 502, 503, 504])")
    edit(util, "if (response.status === 429) {", "if (response.status === 429 || response.status === 402) {", 2)
    edit(util, 'this.onFailover?.({ from: exit, status: 429 })',
         'this.onFailover?.({ from: exit, status: response.status })')

    edit(service, '        join(localAppData, "Programs", "ssante", "resources", "network"),',
         '        join(localAppData, "Programs", "SSANTE INF", "resources", "network"),\n'
         '        join(localAppData, "Programs", "ssante", "resources", "network"),')
    text = service.read_text(encoding="utf-8")
    if "tunnel_lifetime_seconds: 5," in text:
        service.write_text(text.replace("tunnel_lifetime_seconds: 5,", "tunnel_lifetime_seconds: 0,"), encoding="utf-8")

    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace('"tunnel_lifetime_seconds": 5.0', '"tunnel_lifetime_seconds": 0.0'), encoding="utf-8")

    test = root / TEST
    if test.exists() and "payment-shaped quota error" not in test.read_text(encoding="utf-8"):
        print("note: util test not updated; source change is in place")

    print("deltas applied")
    return 0


if __name__ == "__main__":
    sys.exit(main())
