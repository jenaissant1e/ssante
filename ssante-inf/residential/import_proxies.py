#!/usr/bin/env python3
"""Import proxy dumps into the SSANTE INF pool, keeping one live exit per address.

The dumps are `scheme://host:port` or `scheme://host:port:user:pass`, which is
not a URL. This reads those lines, keeps the schemes the gateway speaks
(http, https, socks5), dedupes, then proves each one by opening a TLS
connection to api.ipify.org through it. Slow residential proxies need more than
one attempt, so each candidate gets `--attempts` tries at `--timeout` seconds.

The free tier's allowance follows the exit address, so two proxies that leave
through the same IP are one exit. The importer keeps the fastest of each exit
and classifies the survivors by ASN; residential rows sort first.

    py -3 import_proxies.py --out pool.txt "Residential Proxies.txt"
    py -3 import_proxies.py --out pool.txt --node socks5://home:TOKEN@127.0.0.1:1080 dump.txt

socks4 and socks4a lines are dropped: the gateway speaks http, https and socks5.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote

from classify import Candidate, probe

CLASSIFY_URL = (
    "http://ip-api.com/batch?"
    "fields=status,country,countryCode,isp,org,as,mobile,proxy,hosting,query"
)


def parse_line(raw: str) -> Candidate | None:
    line = raw.strip()
    if not line or line.startswith("#"):
        return None
    if "://" in line:
        scheme, _, rest = line.partition("://")
        scheme = scheme.lower()
    else:
        scheme, rest = "http", line
    if scheme in ("socks4", "socks4a"):
        return None
    if scheme not in ("http", "https", "socks5", "socks5h"):
        return None
    if scheme == "socks5h":
        scheme = "socks5"
    parts = rest.split(":")
    if len(parts) < 2:
        return None
    host = parts[0].strip()
    try:
        port = int(parts[1])
    except ValueError:
        return None
    if not host or not 0 < port < 65536:
        return None
    username = parts[2] if len(parts) > 2 and parts[2] else None
    password = parts[3] if len(parts) > 3 and parts[3] else None
    if "@" in host:
        creds, _, host = host.rpartition("@")
        if ":" in creds:
            username, _, password = creds.partition(":")
        else:
            username = creds
    url = "%s://%s%s:%d" % (
        scheme,
        ("%s:%s@" % (quote(username, safe=""), quote(password, safe=""),)) if username else "",
        host,
        port,
    )
    return Candidate(url=url, scheme=scheme, host=host, port=port, username=username, password=password)


def tcp_alive(candidate: Candidate, timeout: float) -> bool:
    try:
        with socket.create_connection((candidate.host, candidate.port), timeout):
            return True
    except OSError:
        return False


def prove(candidate: Candidate, attempts: int, timeout: float) -> tuple[str, float] | None:
    best: tuple[str, float] | None = None
    for _ in range(attempts):
        started = time.monotonic()
        try:
            address = probe(candidate, timeout)
        except Exception:
            address = None
        elapsed = (time.monotonic() - started) * 1000
        if address:
            if best is None or elapsed < best[1]:
                best = (address, elapsed)
            break
    return best


def load(paths: list[str]) -> list[Candidate]:
    seen: set[str] = set()
    out: list[Candidate] = []
    for path in paths:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
            for raw in handle:
                candidate = parse_line(raw)
                if candidate is None:
                    continue
                key = "%s://%s:%d" % (candidate.scheme, candidate.host, candidate.port)
                if key in seen:
                    continue
                seen.add(key)
                out.append(candidate)
    return out


def classify(addresses: list[str]) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for start in range(0, len(addresses), 100):
        chunk = addresses[start : start + 100]
        payload = [{"query": a, "fields": "status,country,countryCode,isp,org,as,mobile,proxy,hosting,query"} for a in chunk]
        try:
            import urllib.request

            request = urllib.request.Request(
                CLASSIFY_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "ssanteinf-import/2.0"},
            )
            with urllib.request.urlopen(request, timeout=25) as response:
                body = json.loads(response.read().decode("utf-8", "replace"))
            for row in body:
                if row.get("status") == "success":
                    rows[row["query"]] = row
        except Exception as exc:
            print("[import] classify chunk failed: %s" % exc)
        if start + 100 < len(addresses):
            time.sleep(4.2)
    return rows


def is_private(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_private
    except ValueError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Import proxy dumps into the SSANTE INF pool format")
    parser.add_argument("files", nargs="+")
    parser.add_argument("--out", default="imported.txt")
    parser.add_argument("--report", default="imported-report.json")
    parser.add_argument("--node", default="", help="node line to put at the head of the pool")
    parser.add_argument("--limit", type=int, default=0, help="cap candidates after dedupe")
    parser.add_argument("--workers", type=int, default=128)
    parser.add_argument("--provers", type=int, default=96)
    parser.add_argument("--attempts", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=12.0)
    parser.add_argument("--tcp-only", action="store_true", help="skip the TLS proof, keep TCP reachable")
    parser.add_argument("--no-classify", action="store_true")
    args = parser.parse_args()

    candidates = load(args.files)
    print("[import] %d unique candidates from %d files" % (len(candidates), len(args.files)), flush=True)
    if args.limit:
        candidates = candidates[: args.limit]
    if not candidates:
        print("[import] nothing parsed")
        return 1

    print("[import] tcp filter with %d workers" % args.workers, flush=True)
    reachable: list[Candidate] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(tcp_alive, c, min(3.0, args.timeout)): c for c in candidates}
        for done, future in enumerate(as_completed(futures), 1):
            if future.result():
                reachable.append(futures[future])
            if done % 1000 == 0:
                print("[import] tcp %d/%d, %d reachable" % (done, len(futures), len(reachable)), flush=True)
    print("[import] %d/%d reachable" % (len(reachable), len(candidates)), flush=True)

    if args.tcp_only:
        approved = [(c, None, None) for c in reachable]
    else:
        print(
            "[import] proving %d with %d prover(s), %d attempt(s), %.0fs"
            % (len(reachable), args.provers, args.attempts, args.timeout),
            flush=True,
        )
        approved = []
        with ThreadPoolExecutor(max_workers=args.provers) as pool:
            futures = {pool.submit(prove, c, args.attempts, args.timeout): c for c in reachable}
            for done, future in enumerate(as_completed(futures), 1):
                candidate = futures[future]
                try:
                    result = future.result()
                except Exception:
                    result = None
                if result:
                    approved.append((candidate, result[0], result[1]))
                if done % 250 == 0 or done == len(futures):
                    print("[import] proof %d/%d, %d alive" % (done, len(futures), len(approved)), flush=True)

    # One row per exit address; keep the fastest proxy that reaches it.
    by_exit: dict[str, tuple[Candidate, str, float | None]] = {}
    for candidate, address, elapsed in approved:
        if not address:
            address = candidate.host
        if is_private(address):
            continue
        prior = by_exit.get(address)
        if prior is None or (elapsed is not None and (prior[2] is None or elapsed < prior[2])):
            by_exit[address] = (candidate, address, elapsed)

    rows = sorted(by_exit.values(), key=lambda row: (row[2] is None, row[2] or 0.0))
    info = {} if args.no_classify else classify([row[1] for row in rows])

    def rank(row: tuple[Candidate, str, float | None]) -> tuple:
        meta = info.get(row[1], {})
        return (1 if meta.get("hosting") else 0, 1 if meta.get("proxy") else 0, row[2] or 99999)

    rows.sort(key=rank)

    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write("# SSANTE INF imported exits - %s\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        if args.node:
            handle.write(args.node + "\n")
        for candidate, _, _ in rows:
            handle.write(candidate.url + "\n")
    report = []
    for candidate, address, elapsed in rows:
        meta = info.get(address, {})
        report.append(
            {
                "url": candidate.url,
                "exit": address,
                "scheme": candidate.scheme,
                "ms": round(elapsed) if elapsed else None,
                "country": meta.get("countryCode"),
                "isp": meta.get("isp"),
                "hosting": meta.get("hosting"),
                "proxy": meta.get("proxy"),
                "mobile": meta.get("mobile"),
            }
        )
    with open(args.report, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
    print("[done] %d exits written to %s" % (len(rows), args.out), flush=True)
    for item in report[:15]:
        print(
            "  %-44s %-15s %5s ms %-3s host=%s"
            % (item["url"], item["exit"], item["ms"] or "-", item["country"] or "?", item["hosting"]),
            flush=True,
        )
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
