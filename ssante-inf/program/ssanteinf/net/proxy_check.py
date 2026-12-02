#!/usr/bin/env python3
"""proxy_check.py — dependency-free open-proxy validator.

Usage:
    py proxy_check.py proxies.txt out.jsonl [concurrency] [timeout]

Reads `scheme://host:port` (or bare `host:port`) lines, checks each proxy over
raw asyncio sockets, and writes one JSON object per proxy:

    {proxy, scheme, host, port, ok, latency_ms, egress_ip, status, anon, error}

Correctness rules that matter more than reachability:
  * ok is true only when the echo body is exactly a bare IP address. A router
    login page that embeds an IP in HTML is rejected.
  * A candidate whose egress equals this host's own public IP is a passthrough
    (Cloudflare/anycast boxes serve the echo site themselves), not a proxy.
  * latency_ms is request write -> first response byte.

Phase 2 classifies working proxies with httpbin.org/headers:
  X-Forwarded-For -> transparent, Via -> anonymous, neither -> elite.

No pip packages. Python 3.10+.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import ipaddress
import json
import ssl
import sys
import time
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

ECHO_HOSTS = ("api.ipify.org", "ifconfig.me", "icanhazip.com")
PHASE2_HOST = "httpbin.org"
PHASE2_PATH = "/headers"
OWN_IP_URL = "https://api.ipify.org"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HEAD_LIMIT = 64 * 1024
BODY_LIMIT = 64 * 1024


# --------------------------------------------------------------------------- #
# parsing
# --------------------------------------------------------------------------- #

def split_hostport(text: str) -> tuple[str, int]:
    """Split host:port without breaking bare hosts or [v6]:port forms."""
    s = text.strip()
    if not s:
        raise ValueError("empty host")
    if s.startswith("["):
        host, _, tail = s[1:].partition("]")
        port = 80
        if tail.startswith(":") and tail[1:].isdigit():
            port = int(tail[1:])
        return host, port
    # Only split when the suffix after the last colon is decimal. This is the
    # rpartition(":") guard: "example.com" yields an empty host otherwise.
    if ":" in s:
        head, _, tail = s.rpartition(":")
        if tail.isdigit() and head:
            return head, int(tail)
    return s, 80


def parse_proxy(line: str):
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if "://" not in line:
        line = "http://" + line
    try:
        u = urlsplit(line)
        scheme = (u.scheme or "").lower()
        if scheme not in ("http", "https", "socks4", "socks4a", "socks5", "socks5h"):
            return None
        host = u.hostname
        if not host:
            return None
        port = u.port
        if not port:
            port = 1080 if scheme.startswith("socks") else 80
        return {
            "proxy": f"{scheme}://{host}:{port}",
            "scheme": scheme,
            "host": host,
            "port": int(port),
            "user": u.username,
            "pass": u.password,
        }
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# HTTP response reader
# --------------------------------------------------------------------------- #

class Stream:
    """Small buffered reader that records time-to-first-byte."""

    def __init__(self, reader: asyncio.StreamReader, timeout: float):
        self.reader = reader
        self.timeout = timeout
        self.buf = b""
        self.first_ms: float | None = None
        self.started = time.perf_counter()

    async def _fill(self) -> bytes:
        chunk = await asyncio.wait_for(self.reader.read(4096), self.timeout)
        if chunk and self.first_ms is None:
            self.first_ms = (time.perf_counter() - self.started) * 1000.0
        self.buf += chunk
        return chunk

    async def until(self, sep: bytes, limit: int = HEAD_LIMIT) -> bytes:
        while sep not in self.buf:
            if len(self.buf) > limit:
                raise ValueError("response head too large")
            if not await self._fill():
                break
        i = self.buf.find(sep)
        if i < 0:
            out, self.buf = self.buf, b""
            return out
        out = self.buf[: i + len(sep)]
        self.buf = self.buf[i + len(sep):]
        return out

    async def exact(self, n: int, limit: int = BODY_LIMIT) -> bytes:
        if n > limit:
            n = limit
        while len(self.buf) < n:
            if not await self._fill():
                break
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    async def eof(self, limit: int = BODY_LIMIT) -> bytes:
        while len(self.buf) < limit:
            if not await self._fill():
                break
        out, self.buf = self.buf[:limit], self.buf[limit:]
        return out


async def read_http(stream: Stream):
    head = await stream.until(b"\r\n\r\n")
    if not head.endswith(b"\r\n\r\n"):
        raise ValueError("short HTTP head")
    lines = head.decode("latin1").split("\r\n")
    if not lines or len(lines[0].split(" ")) < 2:
        raise ValueError("bad status line")
    status = int(lines[0].split(" ")[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()

    body = b""
    if headers.get("transfer-encoding", "").lower() == "chunked":
        chunks = []
        while True:
            size_line = (await stream.until(b"\r\n", limit=4096)).strip()
            if not size_line:
                break
            size = int(size_line.split(b";")[0], 16)
            if size == 0:
                await stream.until(b"\r\n", limit=4096)
                break
            chunks.append(await stream.exact(size))
            await stream.exact(2)
        body = b"".join(chunks)
    elif "content-length" in headers:
        try:
            body = await stream.exact(int(headers["content-length"]))
        except ValueError:
            body = b""
    else:
        body = await stream.eof()
    return status, headers, body


def bare_ip(body: bytes) -> str | None:
    """Return the body only when it is exactly one bare IP address."""
    try:
        text = body.decode("ascii", "strict").strip()
    except UnicodeDecodeError:
        return None
    if not text or len(text) > 64:
        return None
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return None
    return text


# --------------------------------------------------------------------------- #
# transports
# --------------------------------------------------------------------------- #

def _auth_header(proxy: dict) -> str:
    if not proxy.get("user"):
        return ""
    token = base64.b64encode(
        f"{proxy['user']}:{proxy.get('pass') or ''}".encode()
    ).decode()
    return f"Proxy-Authorization: Basic {token}\r\n"


async def open_http_proxy(proxy: dict, timeout: float):
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(proxy["host"], proxy["port"]), timeout
    )
    return reader, writer


async def socks5_open(proxy: dict, host: str, port: int, timeout: float):
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(proxy["host"], proxy["port"]), timeout
    )
    has_creds = bool(proxy.get("user"))
    methods = b"\x00\x02" if has_creds else b"\x00"
    writer.write(b"\x05" + bytes([len(methods)]) + methods)
    await writer.drain()
    ver, method = await asyncio.wait_for(reader.readexactly(2), timeout)
    if ver != 5:
        raise ValueError("socks5 version")
    if method == 0x02:
        if not has_creds:
            raise ValueError("socks5 auth required")
        user = proxy["user"].encode()
        pwd = (proxy.get("pass") or "").encode()
        writer.write(b"\x01" + bytes([len(user)]) + user + bytes([len(pwd)]) + pwd)
        await writer.drain()
        _, status = await asyncio.wait_for(reader.readexactly(2), timeout)
        if status != 0:
            raise ValueError("socks5 auth rejected")
    elif method != 0x00:
        raise ValueError("socks5 no acceptable method")

    name = host.encode("idna") if not _is_ip(host) else host.encode()
    if _is_ip(host):
        addr = ipaddress.ip_address(host)
        if addr.version == 4:
            atyp = b"\x01" + addr.packed
        else:
            atyp = b"\x04" + addr.packed
    else:
        atyp = b"\x03" + bytes([len(name)]) + name
    writer.write(b"\x05\x01\x00" + atyp + port.to_bytes(2, "big"))
    await writer.drain()

    ver, rep, _, at = await asyncio.wait_for(reader.readexactly(4), timeout)
    if ver != 5 or rep != 0:
        raise ValueError(f"socks5 connect rc={rep}")
    if at == 0x01:
        await asyncio.wait_for(reader.readexactly(4 + 2), timeout)
    elif at == 0x04:
        await asyncio.wait_for(reader.readexactly(16 + 2), timeout)
    elif at == 0x03:
        n = (await asyncio.wait_for(reader.readexactly(1), timeout))[0]
        await asyncio.wait_for(reader.readexactly(n + 2), timeout)
    else:
        raise ValueError("socks5 bad atyp")
    return reader, writer


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


async def socks4_open(proxy: dict, host: str, port: int, timeout: float):
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(proxy["host"], proxy["port"]), timeout
    )
    name = host.encode("idna") if not _is_ip(host) else host.encode()
    # SOCKS4a: 0.0.0.1 marks that the hostname follows.
    req = b"\x04\x01" + port.to_bytes(2, "big") + b"\x00\x00\x00\x01" + b"\x00" + name + b"\x00"
    writer.write(req)
    await writer.drain()
    reply = await asyncio.wait_for(reader.readexactly(8), timeout)
    if len(reply) < 8 or reply[1] != 0x5A:
        raise ValueError(f"socks4 connect rc={reply[1] if len(reply) > 1 else None}")
    return reader, writer


async def tunnel(proxy: dict, host: str, port: int, timeout: float):
    scheme = proxy["scheme"]
    if scheme in ("http", "https"):
        reader, writer = await open_http_proxy(proxy, timeout)
        req = (
            f"CONNECT {host}:{port} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            + _auth_header(proxy)
            + "Proxy-Connection: close\r\n\r\n"
        )
        writer.write(req.encode())
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
        if not head.startswith(b"HTTP/1."):
            raise ValueError("proxy CONNECT bad reply")
        status = int(head.split(b" ")[1])
        if status != 200:
            raise ValueError(f"proxy CONNECT {status}")
        return reader, writer
    if scheme in ("socks5", "socks5h"):
        return await socks5_open(proxy, host, port, timeout)
    if scheme in ("socks4", "socks4a"):
        return await socks4_open(proxy, host, port, timeout)
    raise ValueError("unsupported scheme")


def _origin_request(host: str, path: str, port: int = 80) -> bytes:
    hdr = host if port == 80 else f"{host}:{port}"
    return (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {hdr}\r\n"
        f"User-Agent: {UA}\r\n"
        "Accept: */*\r\n"
        "Connection: close\r\n\r\n"
    ).encode()


async def fetch_echo(proxy: dict, host: str, timeout: float):
    """Try HTTP-proxy and tunnel forms; return (status, body, latency)."""
    scheme = proxy["scheme"]
    if scheme in ("http", "https"):
        reader, writer = await open_http_proxy(proxy, timeout)
        req = (
            f"GET http://{host}/ HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            f"User-Agent: {UA}\r\n"
            "Accept: */*\r\n"
            + _auth_header(proxy)
            + "Proxy-Connection: close\r\n"
            "Connection: close\r\n\r\n"
        )
        writer.write(req.encode())
        await writer.drain()
        stream = Stream(reader, timeout)
        try:
            status, _, body = await read_http(stream)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        return status, body, stream.first_ms
    reader, writer = await tunnel(proxy, host, 80, timeout)
    writer.write(_origin_request(host, "/"))
    await writer.drain()
    stream = Stream(reader, timeout)
    try:
        status, _, body = await read_http(stream)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
    return status, body, stream.first_ms


async def tls_probe(proxy: dict, host: str, timeout: float) -> bool:
    """Verify the exit carries a real TLS session to the echo host.

    Free proxies that answer plain HTTP are frequently MITM boxes: they return
    an egress IP over port 80 and present their own certificate on 443.  A
    chain that does not validate is not an exit for anything that matters.
    """
    try:
        reader, writer = await tunnel(proxy, host, 443, timeout)
    except Exception:
        return False
    loop = asyncio.get_running_loop()
    ctx = ssl.create_default_context()
    transport = writer.transport
    protocol = transport.get_protocol()
    upgraded = None
    try:
        upgraded = await asyncio.wait_for(
            loop.start_tls(transport, protocol, ctx, server_hostname=host), timeout
        )
        if upgraded is None:
            return False
        req = (
            f"GET /?format=json HTTP/1.1\r\nHost: {host}\r\nUser-Agent: {UA}\r\n"
            "Accept: application/json\r\nConnection: close\r\n\r\n"
        ).encode()
        upgraded.write(req)
        data = await asyncio.wait_for(reader.read(4096), timeout)
        return bool(data) and data.startswith(b"HTTP/1.1 200")
    except Exception:
        return False
    finally:
        try:
            if upgraded is not None:
                upgraded.close()
        except Exception:
            pass
        try:
            writer.close()
        except Exception:
            pass


async def phase2(proxy: dict, timeout: float) -> str:
    try:
        scheme = proxy["scheme"]
        if scheme in ("http", "https"):
            reader, writer = await open_http_proxy(proxy, timeout)
            req = (
                f"GET http://{PHASE2_HOST}{PHASE2_PATH} HTTP/1.1\r\n"
                f"Host: {PHASE2_HOST}\r\n"
                f"User-Agent: {UA}\r\n"
                "Accept: application/json\r\n"
                + _auth_header(proxy)
                + "Proxy-Connection: close\r\n"
                "Connection: close\r\n\r\n"
            )
            writer.write(req.encode())
        else:
            reader, writer = await tunnel(proxy, PHASE2_HOST, 80, timeout)
            writer.write(_origin_request(PHASE2_HOST, PHASE2_PATH))
        await writer.drain()
        stream = Stream(reader, timeout)
        try:
            _, _, body = await read_http(stream)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        data = json.loads(body.decode("utf-8", "replace"))
        headers = {str(k).lower(): v for k, v in (data.get("headers") or {}).items()}
        if "x-forwarded-for" in headers:
            return "transparent"
        if "via" in headers:
            return "anonymous"
        return "elite"
    except Exception:
        return "unknown"


# --------------------------------------------------------------------------- #
# driver
# --------------------------------------------------------------------------- #

async def check_one(proxy: dict, own_ip: str | None, timeout: float) -> dict:
    result = {
        "proxy": proxy["proxy"],
        "scheme": proxy["scheme"],
        "host": proxy["host"],
        "port": proxy["port"],
        "ok": False,
        "latency_ms": None,
        "egress_ip": None,
        "status": None,
        "anon": None,
        "error": None,
    }
    last = None
    for host in ECHO_HOSTS:
        try:
            status, body, latency = await fetch_echo(proxy, host, timeout)
            result["status"] = status
            result["latency_ms"] = round(latency, 1) if latency is not None else None
            ip = bare_ip(body)
            if ip is None:
                last = f"bad-body ({len(body)} bytes)"
                continue
            result["egress_ip"] = ip
            if own_ip and ip == own_ip:
                result["error"] = "passthrough"
                result["ok"] = False
                return result
            if not await tls_probe(proxy, host, timeout):
                last = "tls-mitm"
                continue
            result["ok"] = True
            result["error"] = None
            result["anon"] = await phase2(proxy, timeout)
            return result
        except Exception as exc:  # noqa: BLE001 - one proxy must not kill the run
            last = type(exc).__name__ + (f": {exc}" if str(exc) else "")
    result["error"] = last or "no-egress"
    return result


def fetch_own_ip() -> str | None:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(OWN_IP_URL, headers={"User-Agent": UA})
        with opener.open(req, timeout=10) as resp:
            text = resp.read(128).decode("ascii", "ignore").strip()
        ipaddress.ip_address(text)
        return text
    except Exception:
        return None


async def run(args) -> int:
    if sys.platform == "win32":
        # The proactor loop raises on connection_lost under a reset storm and
        # start_tls is unstable there; the selector loop carries 300 sockets
        # and a clean TLS upgrade.
        try:
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        except Exception:
            pass
    try:
        with open(args.input, "r", encoding="utf-8", errors="ignore") as fh:
            lines = fh.readlines()
    except OSError as exc:
        print(f"input: {exc}", file=sys.stderr)
        return 2

    seen: set[str] = set()
    proxies = []
    for line in lines:
        parsed = parse_proxy(line)
        if not parsed:
            continue
        key = parsed["proxy"]
        if key in seen:
            continue
        seen.add(key)
        proxies.append(parsed)

    own_ip = fetch_own_ip()
    print(f"checking {len(proxies)} proxies | own_ip={own_ip or 'unknown'} | "
          f"concurrency={args.concurrency} timeout={args.timeout}s", file=sys.stderr)

    sem = asyncio.Semaphore(args.concurrency)
    queue: asyncio.Queue = asyncio.Queue()
    stats = {"ok": 0, "passthrough": 0, "no-egress": 0, "bad-body": 0}

    async def worker(proxy):
        async with sem:
            item = await check_one(proxy, own_ip, args.timeout)
            await queue.put(item)

    async def writer():
        with open(args.output, "w", encoding="utf-8") as out:
            done = 0
            while done < len(proxies):
                item = await queue.get()
                out.write(json.dumps(item, ensure_ascii=False) + "\n")
                out.flush()
                done += 1
                if item["ok"]:
                    stats["ok"] += 1
                elif item["error"] == "passthrough":
                    stats["passthrough"] += 1
                elif item["error"] == "bad-body":
                    stats["bad-body"] += 1
                else:
                    stats["no-egress"] += 1
                if done % 25 == 0 or done == len(proxies):
                    print(f"  {done}/{len(proxies)} ok={stats['ok']} "
                          f"passthrough={stats['passthrough']} "
                          f"bad-body={stats['bad-body']} "
                          f"no-egress={stats['no-egress']}", file=sys.stderr)

    write_task = asyncio.create_task(writer())
    tasks = [asyncio.create_task(worker(p)) for p in proxies]
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    await queue.join() if False else None
    await write_task
    print(f"done: ok={stats['ok']} passthrough={stats['passthrough']} "
          f"bad-body={stats['bad-body']} no-egress={stats['no-egress']} -> {args.output}",
          file=sys.stderr)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Validate open proxies.")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("concurrency", nargs="?", type=int, default=300)
    ap.add_argument("timeout", nargs="?", type=float, default=5.0)
    args = ap.parse_args(argv)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
