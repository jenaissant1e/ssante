#!/usr/bin/env python3
"""pool_refresh.py — self-healing rotating-proxy pool.

One cycle:
  1. download every public list below (urllib, browser UA)
  2. combine + dedupe, bare host:port gets the source's protocol
  3. validate everything with proxy_check.py in 8 parallel subprocesses
  4. write proxies_rotating.txt (working, latency-ranked),
     proxies_rotating_fast.txt (<1.2 s) and proxies_rotating.json

    py pool_refresh.py --once
    py pool_refresh.py --interval 1800

The previous working pool is fed back into the candidate set, so a source that
is down for one cycle does not erase the pool.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = Path(os.environ.get("IVYINF_POOL_DIR") or HERE)
CHECKER = HERE / "proxy_check.py"
OUT_TXT = BASE / "proxies_rotating.txt"
OUT_FAST = BASE / "proxies_rotating_fast.txt"
OUT_JSON = BASE / "proxies_rotating.json"
CHUNK_DIR = BASE / ".pool_chunks"
CHUNKS = 8

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

RAW = "https://raw.githubusercontent.com"
SOURCES: list[tuple[str, str]] = [
    (f"{RAW}/TheSpeedX/PROXY-List/master/http.txt", "http"),
    (f"{RAW}/TheSpeedX/PROXY-List/master/socks4.txt", "socks4"),
    (f"{RAW}/TheSpeedX/PROXY-List/master/socks5.txt", "socks5"),
    (f"{RAW}/monosans/proxy-list/main/proxies/http.txt", "http"),
    (f"{RAW}/monosans/proxy-list/main/proxies/socks4.txt", "socks4"),
    (f"{RAW}/monosans/proxy-list/main/proxies/socks5.txt", "socks5"),
    (f"{RAW}/proxifly/free-proxy-list/main/proxies/all/data.txt", "http"),
    (f"{RAW}/proxifly/free-proxy-list/main/proxies/http/data.txt", "http"),
    (f"{RAW}/proxifly/free-proxy-list/main/proxies/socks4/data.txt", "socks4"),
    (f"{RAW}/proxifly/free-proxy-list/main/proxies/socks5/data.txt", "socks5"),
    (f"{RAW}/roosterkid/openproxylist/main/HTTPS_RAW.txt", "http"),
    (f"{RAW}/roosterkid/openproxylist/main/SOCKS4_RAW.txt", "socks4"),
    (f"{RAW}/roosterkid/openproxylist/main/SOCKS5_RAW.txt", "socks5"),
    (f"{RAW}/clarketm/proxy-list/master/proxy-list-raw.txt", "http"),
    (f"{RAW}/hookzof/socks5_list/master/proxy.txt", "socks5"),
    (f"{RAW}/jetkai/proxy-list/main/online-proxies/txt/proxies.txt", "http"),
    (f"{RAW}/sunny9577/proxy-scraper/master/proxies.txt", "http"),
    (f"{RAW}/ShiftyTR/Proxy-List/master/http.txt", "http"),
    (f"{RAW}/ShiftyTR/Proxy-List/master/socks4.txt", "socks4"),
    (f"{RAW}/ShiftyTR/Proxy-List/master/socks5.txt", "socks5"),
    ("https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http", "http"),
    ("https://api.proxyscrape.com/v2/?request=displayproxies&protocol=socks4", "socks4"),
    ("https://api.proxyscrape.com/v2/?request=displayproxies&protocol=socks5", "socks5"),
    (
        "https://api.proxyscrape.com/v3/free-proxy-list/get"
        "?request=displayproxies&protocol=http&proxy_format=ipport&format=text",
        "http",
    ),
    (
        "https://api.proxyscrape.com/v3/free-proxy-list/get"
        "?request=displayproxies&protocol=socks4&proxy_format=ipport&format=text",
        "socks4",
    ),
    (
        "https://api.proxyscrape.com/v3/free-proxy-list/get"
        "?request=displayproxies&protocol=socks5&proxy_format=ipport&format=text",
        "socks5",
    ),
    ("https://www.proxy-list.download/api/v1/get?type=http", "http"),
    ("https://www.proxy-list.download/api/v1/get?type=socks4", "socks4"),
    ("https://www.proxy-list.download/api/v1/get?type=socks5", "socks5"),
]

SCHEMES = ("http", "https", "socks4", "socks4a", "socks5", "socks5h")
LINE_RE = re.compile(r"^[a-z0-9+.-]+://", re.IGNORECASE)


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def fetch(url: str, timeout: float = 30.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(8 * 1024 * 1024)
    return raw.decode("utf-8", "ignore")


def normalize(line: str, proto: str) -> str | None:
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if not LINE_RE.match(line):
        line = f"{proto}://{line}"
    scheme = line.split("://", 1)[0].lower()
    if scheme not in SCHEMES:
        return None
    if scheme == "https":
        line = "http://" + line.split("://", 1)[1]
    # A scheme change can produce duplicate separators; normalise the URL shell.
    try:
        u = urllib.parse.urlsplit(line)
        if not u.hostname:
            return None
        port = u.port or (1080 if u.scheme.startswith("socks") else 80)
        auth = ""
        if u.username:
            auth = u.username
            if u.password is not None:
                auth += ":" + u.password
            auth += "@"
        return f"{u.scheme}://{auth}{u.hostname}:{int(port)}"
    except Exception:
        return None


def previous_pool() -> list[str]:
    if not OUT_TXT.exists():
        return []
    out = []
    for line in OUT_TXT.read_text("utf-8", "ignore").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def gather(sources: list[tuple[str, str]]) -> dict[str, str]:
    candidates: dict[str, str] = {}
    for url, proto in sources:
        try:
            body = fetch(url)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            log(f"source failed: {url} ({exc})")
            continue
        added = 0
        for line in body.splitlines():
            item = normalize(line, proto)
            if item and item not in candidates:
                candidates[item] = item
                added += 1
        log(f"source ok: {url} (+{added})")
    for item in previous_pool():
        item = normalize(item, "http")
        if item and item not in candidates:
            candidates[item] = item
    return candidates


def run_chunk(index: int, lines: list[str]) -> list[dict]:
    CHUNK_DIR.mkdir(parents=True, exist_ok=True)
    src = CHUNK_DIR / f"chunk{index}.txt"
    dst = CHUNK_DIR / f"chunk{index}.jsonl"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if dst.exists():
        dst.unlink()

    if getattr(sys, "frozen", False) or not CHECKER.exists():
        # The packaged ivyinf.exe has no python.exe to spawn; run the checker
        # in-process on this chunk.
        try:
            try:
                from . import proxy_check
            except ImportError:
                import proxy_check

            ns = argparse.Namespace(input=str(src), output=str(dst), concurrency=300, timeout=5.0)
            asyncio.run(proxy_check.run(ns))
        except Exception as exc:  # noqa: BLE001 - one chunk must not stop the cycle
            log(f"chunk {index}: in-process checker failed: {exc}")
            return []
    else:
        cmd = [sys.executable, str(CHECKER), str(src), str(dst), "300", "5"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
            if proc.returncode != 0:
                log(f"chunk {index}: checker exit {proc.returncode}")
                tail = (proc.stderr or "").strip().splitlines()[-3:]
                for line in tail:
                    log(f"  {line}")
        except subprocess.TimeoutExpired:
            log(f"chunk {index}: checker timed out")
            return []

    entries = []
    if dst.exists():
        for line in dst.read_text("utf-8", "ignore").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if item.get("ok") and item.get("egress_ip"):
                entries.append(item)
    return entries

def validate(candidates: dict[str, str]) -> list[dict]:
    lines = list(candidates.values())
    if not lines:
        return []
    size = max(1, (len(lines) + CHUNKS - 1) // CHUNKS)
    chunks = [lines[i:i + size] for i in range(0, len(lines), size)]
    log(f"validating {len(lines)} candidates in {len(chunks)} chunks")
    entries: list[dict] = []
    with ThreadPoolExecutor(max_workers=CHUNKS) as pool:
        futures = [pool.submit(run_chunk, i, chunk) for i, chunk in enumerate(chunks)]
        for i, future in enumerate(futures):
            try:
                part = future.result()
            except Exception as exc:  # noqa: BLE001
                log(f"chunk {i}: {exc}")
                continue
            entries.extend(part)
            log(f"chunk {i}: {len(part)} ok")
    return entries


def write_pool(entries: list[dict]) -> None:
    entries.sort(key=lambda e: (e.get("latency_ms") is None, e.get("latency_ms") or 1e9))
    fast = [e for e in entries if (e.get("latency_ms") or 1e9) < 1200]

    OUT_TXT.write_text(
        "# validated rotating pool - generated by pool_refresh.py\n"
        + "\n".join(e["proxy"] for e in entries)
        + ("\n" if entries else ""),
        encoding="utf-8",
    )
    OUT_FAST.write_text(
        "# fast subset (<1.2s)\n"
        + "\n".join(e["proxy"] for e in fast)
        + ("\n" if fast else ""),
        encoding="utf-8",
    )
    meta = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "count": len(entries),
        "fast": len(fast),
        "exits": len({e.get("egress_ip") for e in entries if e.get("egress_ip")}),
        "entries": entries,
    }
    OUT_JSON.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def cycle(sources: list[tuple[str, str]]) -> int:
    started = time.time()
    candidates = gather(sources)
    log(f"candidates: {len(candidates)}")
    entries = validate(candidates)
    if not entries:
        log("no working proxies; keeping the previous pool")
        return 0
    write_pool(entries)
    fast = sum(1 for e in entries if (e.get("latency_ms") or 1e9) < 1200)
    exits = len({e.get("egress_ip") for e in entries if e.get("egress_ip")})
    log(
        f"pool: {len(entries)} working, {fast} fast, {exits} distinct exits, "
        f"{time.time() - started:.1f}s -> {OUT_TXT.name}"
    )
    return len(entries)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Refresh and validate the rotating proxy pool.")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--interval", type=int, default=1800)
    ap.add_argument("--sources", type=int, default=0,
                    help="limit the number of sources (debug)")
    args = ap.parse_args(argv)

    sources = SOURCES[: args.sources] if args.sources else SOURCES
    try:
        if args.once:
            cycle(sources)
            return 0
        while True:
            try:
                cycle(sources)
            except Exception as exc:  # noqa: BLE001 - the loop is the product
                log(f"cycle failed: {exc}")
            time.sleep(max(60, args.interval))
    except KeyboardInterrupt:
        return 130
    finally:
        shutil.rmtree(CHUNK_DIR, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
