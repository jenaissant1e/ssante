#!/usr/bin/env python3
"""Verify a large proxy dump in isolated chunks.

Large parallel probe runs on this host are killed partway through. Each chunk
of candidates therefore runs in its own `import_proxies.py` process; a chunk
that dies costs forty lines, not the whole dump. Survivors are merged and
deduped by exit address at the end.

    py -3 harvest_dump.py "Residential Proxies.txt" --out pool.txt --chunk 40

The output is the gateway pool format. The report is JSON, one row per exit.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("dump")
    parser.add_argument("--out", default="harvested.txt")
    parser.add_argument("--work", default="harvest-work")
    parser.add_argument("--chunk", type=int, default=40)
    parser.add_argument("--timeout", type=float, default=12.0)
    parser.add_argument("--attempts", type=int, default=2)
    parser.add_argument("--provers", type=int, default=12)
    parser.add_argument("--node", default="")
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--stop", type=int, default=0)
    args = parser.parse_args()

    here = Path(__file__).resolve().parent
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    lines = [line.rstrip("\n") for line in Path(args.dump).read_text(encoding="utf-8-sig", errors="replace").splitlines()]
    lines = [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
    stop = args.stop or len(lines)
    lines = lines[args.start : stop]
    total = (len(lines) + args.chunk - 1) // args.chunk
    print("[harvest] %d lines, %d chunks" % (len(lines), total), flush=True)

    by_exit: dict[str, dict] = {}
    for index in range(total):
        chunk = lines[index * args.chunk : (index + 1) * args.chunk]
        source = work / ("chunk-%03d.txt" % index)
        out = work / ("chunk-%03d-pool.txt" % index)
        report = work / ("chunk-%03d.json" % index)
        source.write_text("\n".join(chunk) + "\n", encoding="utf-8")
        command = [
            sys.executable,
            "-u",
            str(here / "import_proxies.py"),
            "--out",
            str(out),
            "--report",
            str(report),
            "--workers",
            "20",
            "--provers",
            str(args.provers),
            "--attempts",
            str(args.attempts),
            "--timeout",
            str(args.timeout),
            "--no-classify",
            str(source),
        ]
        started = time.monotonic()
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=420)
        except subprocess.TimeoutExpired:
            print("[harvest] chunk %d/%d timeout" % (index + 1, total), flush=True)
            continue
        found = 0
        if report.exists():
            try:
                rows = json.loads(report.read_text(encoding="utf-8"))
            except ValueError:
                rows = []
            for row in rows:
                address = row.get("exit")
                if not address:
                    continue
                prior = by_exit.get(address)
                if prior is None or (row.get("ms") or 99999) < (prior.get("ms") or 99999):
                    by_exit[address] = row
                found += 1
        elapsed = int(time.monotonic() - started)
        print(
            "[harvest] chunk %d/%d rc=%s %ds found=%d total-exits=%d"
            % (index + 1, total, result.returncode, elapsed, found, len(by_exit)),
            flush=True,
        )

    ordered = sorted(by_exit.values(), key=lambda row: row.get("ms") or 99999)
    out_path = Path(args.out)
    with out_path.open("w", encoding="utf-8") as handle:
        handle.write("# SSANTE INF harvested exits - %s\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        if args.node:
            handle.write(args.node + "\n")
        for row in ordered:
            handle.write(row["url"] + "\n")
    Path(out_path.with_suffix(".json")).write_text(json.dumps(ordered, indent=2), encoding="utf-8")
    print("[harvest] %d exits -> %s" % (len(ordered), out_path), flush=True)
    return 0 if ordered else 1


if __name__ == "__main__":
    sys.exit(main())
