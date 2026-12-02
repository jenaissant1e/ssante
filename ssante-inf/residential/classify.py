#!/usr/bin/env python3
"""Harvest public proxy lists and keep only residential exits.

Free lists are mostly datacenter addresses, and the services that matter block
those first. This tool does three things:

  1. pulls candidates from several public lists,
  2. proves each one carries traffic by fetching the exit IP through it,
  3. classifies that exit IP by ASN and drops hosting and known-proxy ranges.

The survivors are written in the pool format the gateway reads. Output is a
snapshot; run it again to refresh.

    py -3 classify.py --out residential.txt --limit 300
    py -3 classify.py --out residential.txt --only http
    py -3 classify.py --dump

A residential exit from a list is shared by many people and may be slow or
short-lived. The node network in this directory is the durable source; this is
the free stopgap.
"""

from __future__ import annotations

import argparse
import json
import socket
import ssl
import struct
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

PROBE_HOST = "api.ipify.org"
PROBE_PATH = "/?format=json"
CLASSIFY_URL = (
    "http://ip-api.com/batch?"
    "fields=status,message,country,countryCode,isp,org,as,mobile,proxy,hosting,query"
)
USER_AGENT = "ssanteinf-residential/1.0"

SOURCES = [
    (
        "proxyscrape-http",
        "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=5000&country=all&ssl=all&anonymity=all",
    ),
    (
        "proxyscrape-socks5",
        "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=socks5&timeout=5000&country=all&ssl=all&anonymity=all",
    ),
    (
        "geonode",
        "https://proxylist.geonode.com/api/proxy-list?limit=200&page=1&sort_by=lastChecked&sort_type=desc&protocols=http,https,socks5",
    ),
    ("speedx-http", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt"),
    ("speedx-socks5", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt"),
]


@dataclass
class Candidate:
    url: str
    scheme: str
    host: str
    port: int
    username: str | None = None
    password: str | None = None


def parse_line(raw: str) -> Candidate | None:
    line = raw.strip()
    if not line or line.startswith("#"):
        return None
    if "://" not in line:
        line = "http://" + line
    parts = urlsplit(line)
    scheme = parts.scheme.lower()
    if scheme in ("socks", "socks5", "socks5h"):
        scheme = "socks5"
    elif scheme not in ("http", "https"):
        return None
    try:
        port = parts.port or (443 if scheme == "https" else 1080 if scheme == "socks5" else 80)
    except ValueError:
        return None
    if not parts.hostname or not 0 < port < 65536:
        return None
    return Candidate(
        url=line,
        scheme=scheme,
        host=parts.hostname,
        port=port,
        username=unquote(parts.username) if parts.username else None,
        password=unquote(parts.password) if parts.password else None,
    )


def fetch(url: str, timeout: float = 20.0) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace")


def collect(limit: int, only: str | None) -> list[Candidate]:
    seen: set[str] = set()
    out: list[Candidate] = []
    for name, url in SOURCES:
        try:
            body = fetch(url)
        except Exception as exc:
            print("[harvest] %-18s %s" % (name, exc))
            continue
        found = 0
        if name == "geonode":
            try:
                rows = json.loads(body).get("data", [])
            except ValueError:
                rows = []
            lines = []
            for row in rows:
                ip, port = row.get("ip"), row.get("port")
                if not ip or not port:
                    continue
                protocols = row.get("protocols") or ["http"]
                scheme = "socks5" if "socks5" in protocols else "https" if "https" in protocols else "http"
                lines.append("%s://%s:%s" % (scheme, ip, port))
        else:
            lines = [line.strip() for line in body.splitlines() if line.strip()]
        for line in lines:
            candidate = parse_line(line)
            if candidate is None:
                continue
            if only and candidate.scheme != only:
                continue
            key = "%s://%s:%d" % (candidate.scheme, candidate.host, candidate.port)
            if key in seen:
                continue
            seen.add(key)
            out.append(candidate)
            found += 1
            if len(out) >= limit:
                break
        print("[harvest] %-18s +%d" % (name, found))
        if len(out) >= limit:
            break
    return out


def recv_exact(sock: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise OSError("proxy closed early")
        data += chunk
    return data


def socks5_handshake(sock: socket.socket, host: str, port: int, candidate: Candidate) -> None:
    methods = b"\x00\x02" if candidate.username else b"\x00"
    sock.sendall(b"\x05" + bytes([len(methods)]) + methods)
    version, chosen = recv_exact(sock, 2)
    if version != 5:
        raise OSError("not socks5")
    if chosen == 2:
        if not candidate.username:
            raise OSError("socks5 auth demanded")
        user = candidate.username.encode()
        password = (candidate.password or "").encode()
        sock.sendall(b"\x01" + bytes([len(user)]) + user + bytes([len(password)]) + password)
        _, status = recv_exact(sock, 2)
        if status != 0:
            raise OSError("socks5 auth rejected")
    elif chosen != 0:
        raise OSError("socks5 method rejected")
    encoded = host.encode()
    sock.sendall(b"\x05\x01\x00\x03" + bytes([len(encoded)]) + encoded + struct.pack("!H", port))
    version, status, _, atyp = recv_exact(sock, 4)
    if version != 5 or status != 0:
        raise OSError("socks5 connect refused")
    if atyp == 1:
        recv_exact(sock, 4)
    elif atyp == 3:
        recv_exact(sock, recv_exact(sock, 1)[0])
    elif atyp == 4:
        recv_exact(sock, 16)
    else:
        raise OSError("socks5 bad address type")
    recv_exact(sock, 2)


def http_connect(sock: socket.socket, candidate: Candidate) -> None:
    """Open a CONNECT tunnel to the probe host on port 443."""
    target = "%s:443" % PROBE_HOST
    lines = ["CONNECT %s HTTP/1.1" % target, "Host: %s" % target, "User-Agent: %s" % USER_AGENT]
    if candidate.username:
        import base64

        token = base64.b64encode(("%s:%s" % (candidate.username, candidate.password or "")).encode()).decode()
        lines.append("Proxy-Authorization: Basic %s" % token)
    sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = sock.recv(4096)
        if not chunk:
            raise OSError("proxy closed during CONNECT")
        head += chunk
        if len(head) > 65536:
            raise OSError("CONNECT response too large")
    status = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
    if " 200 " not in status:
        raise OSError("CONNECT refused: %s" % status)


def probe(candidate: Candidate, timeout: float) -> str | None:
    """Return the exit IP as a TLS peer sees it.

    The probe rides CONNECT to api.ipify.org:443 and then TLS. A proxy that
    rewrites or injects headers cannot touch the request inside TLS, so the
    address is the one the destination actually observes.
    """
    sock = socket.create_connection((candidate.host, candidate.port), timeout)
    sock.settimeout(timeout)
    try:
        if candidate.scheme == "https":
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            sock = context.wrap_socket(sock, server_hostname=candidate.host)
            sock.settimeout(timeout)
        if candidate.scheme == "socks5":
            socks5_handshake(sock, PROBE_HOST, 443, candidate)
        else:
            http_connect(sock, candidate)
        context = ssl.create_default_context()
        tls = context.wrap_socket(sock, server_hostname=PROBE_HOST)
        tls.settimeout(timeout)
        tls.sendall(
            (
                (
                    "GET /?format=json HTTP/1.1\r\n"
                    "Host: %s\r\n"
                    "User-Agent: %s\r\n"
                    "Accept: application/json\r\n"
                    "Connection: close\r\n\r\n"
                )
                % (PROBE_HOST, USER_AGENT)
            ).encode("ascii")
        )
        chunks = []
        while True:
            chunk = tls.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
        response = b"".join(chunks).decode("latin-1", "replace")
    finally:
        try:
            sock.close()
        except OSError:
            pass
    head, _, body = response.partition("\r\n\r\n")
    if " 200 " not in head.split("\r\n", 1)[0]:
        return None
    try:
        payload = json.loads(body.strip())
        ip = payload.get("ip")
        return str(ip) if ip else None
    except ValueError:
        return None


def classify(addresses: list[str]) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for start in range(0, len(addresses), 100):
        chunk = addresses[start : start + 100]
        request = urllib.request.Request(
            CLASSIFY_URL,
            data=json.dumps(chunk).encode(),
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                rows = json.loads(response.read().decode("utf-8", "replace"))
        except Exception as exc:
            print("[classify] batch failed: %s" % exc)
            continue
        for row in rows:
            key = row.get("query")
            if key:
                result[key] = row
        if start + 100 < len(addresses):
            time.sleep(4.5)
    return result


def keep(row: dict | None, keep_hosting: bool) -> bool:
    if not row or row.get("status") != "success":
        return False
    if keep_hosting:
        return True
    if row.get("hosting"):
        return False
    if row.get("proxy"):
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Harvest residential exits from public lists")
    parser.add_argument("--out", default="residential.txt", help="approved exits, pool format")
    parser.add_argument("--report", default="residential-report.json")
    parser.add_argument("--limit", type=int, default=300)
    parser.add_argument("--workers", type=int, default=64)
    parser.add_argument("--timeout", type=float, default=6.0)
    parser.add_argument("--only", choices=["http", "https", "socks5"], default=None)
    parser.add_argument("--keep-hosting", action="store_true", help="also keep datacenter exits")
    parser.add_argument("--dump", action="store_true", help="print candidates and exit")
    args = parser.parse_args()

    print("[harvest] collecting up to %d candidates" % args.limit)
    candidates = collect(args.limit, args.only)
    print("[harvest] %d unique candidates" % len(candidates))
    if args.dump:
        for candidate in candidates:
            print(candidate.url)
        return 0
    if not candidates:
        print("[harvest] nothing to probe; sources may be blocking this network")
        return 1

    live: list[tuple[Candidate, str]] = []
    print("[probe] testing %d exits with %d workers" % (len(candidates), args.workers))
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(probe, candidate, args.timeout): candidate for candidate in candidates}
        for done, future in enumerate(as_completed(futures), 1):
            candidate = futures[future]
            try:
                address = future.result()
            except Exception:
                address = None
            if address:
                live.append((candidate, address))
            if done % 25 == 0 or done == len(futures):
                print("[probe] %d/%d checked, %d live" % (done, len(futures), len(live)))

    unique = sorted({address for _, address in live})
    print("[classify] %d unique exit IPs" % len(unique))
    rows = classify(unique)
    approved = [(candidate, address, rows[address]) for candidate, address in live if keep(rows.get(address), args.keep_hosting)]

    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write("# SSANTE INF residential exits - generated by classify.py\n")
        handle.write("# %s\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        for candidate, address, _ in approved:
            handle.write(candidate.url + "\n")

    report = [
        {
            "url": candidate.url,
            "exit": address,
            "country": rows[address].get("countryCode"),
            "isp": rows[address].get("isp"),
            "as": rows[address].get("as"),
            "mobile": rows[address].get("mobile"),
            "hosting": rows[address].get("hosting"),
            "flagged_proxy": rows[address].get("proxy"),
        }
        for candidate, address, row in [(c, a, r) for c, a, r in approved]
    ]
    with open(args.report, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)

    print("[done] %d live, %d approved, wrote %s" % (len(live), len(approved), args.out))
    for entry in report[:10]:
        print("  %-40s %-16s %s" % (entry["url"], entry["exit"], entry["isp"]))
    if len(report) > 10:
        print("  ... %d more in %s" % (len(report) - 10, args.report))
    return 0 if approved else 1


if __name__ == "__main__":
    sys.exit(main())
