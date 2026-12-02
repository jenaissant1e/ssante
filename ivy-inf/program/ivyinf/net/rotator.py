#!/usr/bin/env python3
"""rotator.py — rotating SOCKS5 + HTTP proxy over an external backend pool.

    py rotator.py --list proxies_rotating_fast.txt \
        --socks 127.0.0.1:9051 --http 127.0.0.1:9052 \
        --mode rr --reload 60

Every inbound connection leaves through a different backend. The pool supports
http://, https:// (treated as http), socks4:// and socks5:// entries, with
optional user:pass credentials. Backends that fail five times are cooled down
for 60 seconds and retried after that. `--reload N` re-reads the list every N
seconds without dropping failure counters for surviving entries.

Both listeners are full proxies:
  * SOCKS5 CONNECT
  * HTTP CONNECT and plain absolute-URI HTTP

Plain HTTP going through a SOCKS backend is rewritten to origin-form before it
is handed to the tunnel. host:port parsing only splits on a decimal suffix, so
`example.com` never becomes an empty host.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import ipaddress
import random
import sys
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

HEAD_LIMIT = 64 * 1024
CONNECT_TIMEOUT = 10.0
COOLDOWN_SECONDS = 60.0
FAILS_BEFORE_COOLDOWN = 5


# --------------------------------------------------------------------------- #
# pool
# --------------------------------------------------------------------------- #

@dataclass
class Backend:
    url: str
    scheme: str
    host: str
    port: int
    user: str | None = None
    password: str | None = None
    fails: int = 0
    cooldown_until: float = 0.0
    successes: int = 0
    latency_ms: float = 0.0


def split_authority(text: str) -> tuple[str, int]:
    text = text.strip()
    if text.startswith("["):
        host, _, tail = text[1:].partition("]")
        port = 80
        if tail.startswith(":") and tail[1:].isdigit():
            port = int(tail[1:])
        return host, port
    if ":" in text:
        head, _, tail = text.rpartition(":")
        if tail.isdigit() and head:
            return head, int(tail)
    return text, 80


def parse_backend(line: str) -> Backend | None:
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
        if not u.hostname:
            return None
        port = u.port or (1080 if scheme.startswith("socks") else 80)
        return Backend(
            url=f"{scheme}://{u.hostname}:{port}",
            scheme=scheme,
            host=u.hostname,
            port=int(port),
            user=u.username,
            password=u.password,
        )
    except Exception:
        return None


class Pool:
    def __init__(self, path: str, mode: str):
        self.path = path
        self.mode = mode
        self.backends: list[Backend] = []
        self.cursor = 0
        self.sticky: dict[str, tuple[Backend, float]] = {}
        self.reload_count = 0
        self._read(initial=True)

    def _read(self, initial: bool = False) -> None:
        try:
            with open(self.path, "r", encoding="utf-8", errors="ignore") as fh:
                lines = fh.readlines()
        except OSError as exc:
            print(f"pool: {exc}", file=sys.stderr)
            return
        incoming: dict[str, Backend] = {}
        for line in lines:
            b = parse_backend(line)
            if b:
                incoming[b.url] = b
        if initial or not self.backends:
            self.backends = list(incoming.values())
        else:
            old = {b.url: b for b in self.backends}
            merged = []
            for url, fresh in incoming.items():
                merged.append(old.get(url, fresh))
            self.backends = merged
        self.reload_count += 1

    def reload(self) -> None:
        self._read(initial=False)

    def pick(self, client: str, exclude: set[str]) -> Backend | None:
        now = time.time()
        alive = [
            b for b in self.backends
            if b.url not in exclude and b.cooldown_until <= now
        ]
        if not alive:
            return None
        if self.mode.startswith("sticky:"):
            ttl = float(self.mode.split(":", 1)[1] or 30)
            entry = self.sticky.get(client)
            if entry and entry[1] > now and entry[0] in alive:
                return entry[0]
            chosen = random.choice(alive)
            self.sticky[client] = (chosen, now + ttl)
            return chosen
        if self.mode == "random":
            return random.choice(alive)
        chosen = alive[self.cursor % len(alive)]
        self.cursor = (self.cursor + 1) % max(1, len(alive))
        return chosen

    def note_ok(self, backend: Backend, latency_ms: float) -> None:
        backend.fails = 0
        backend.cooldown_until = 0.0
        backend.successes += 1
        backend.latency_ms = round(latency_ms, 1)

    def note_fail(self, backend: Backend) -> None:
        backend.fails += 1
        if backend.fails >= FAILS_BEFORE_COOLDOWN:
            backend.cooldown_until = time.time() + COOLDOWN_SECONDS
            backend.fails = 0


# --------------------------------------------------------------------------- #
# backend dialing
# --------------------------------------------------------------------------- #

def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _proxy_auth(backend: Backend) -> str:
    if not backend.user:
        return ""
    token = base64.b64encode(
        f"{backend.user}:{backend.password or ''}".encode()
    ).decode()
    return f"Proxy-Authorization: Basic {token}\r\n"


async def open_tunnel(backend: Backend, host: str, port: int, timeout: float):
    scheme = backend.scheme
    if scheme in ("http", "https"):
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(backend.host, backend.port), timeout
        )
        req = (
            f"CONNECT {host}:{port} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            + _proxy_auth(backend)
            + "Proxy-Connection: keep-alive\r\n\r\n"
        )
        writer.write(req.encode())
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
        if not head.startswith(b"HTTP/1."):
            raise ConnectionError("backend CONNECT: bad reply")
        status = int(head.split(b" ")[1])
        if status != 200:
            raise ConnectionError(f"backend CONNECT: {status}")
        return reader, writer

    if scheme in ("socks5", "socks5h"):
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(backend.host, backend.port), timeout
        )
        has_creds = bool(backend.user)
        methods = b"\x00\x02" if has_creds else b"\x00"
        writer.write(b"\x05" + bytes([len(methods)]) + methods)
        await writer.drain()
        ver, method = await asyncio.wait_for(reader.readexactly(2), timeout)
        if ver != 5:
            raise ConnectionError("socks5: version")
        if method == 0x02:
            if not has_creds:
                raise ConnectionError("socks5: auth required")
            u = backend.user.encode()
            p = (backend.password or "").encode()
            writer.write(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
            await writer.drain()
            _, status = await asyncio.wait_for(reader.readexactly(2), timeout)
            if status != 0:
                raise ConnectionError("socks5: auth rejected")
        elif method != 0x00:
            raise ConnectionError("socks5: no method")

        if _is_ip(host):
            addr = ipaddress.ip_address(host)
            atyp = (b"\x01" + addr.packed) if addr.version == 4 else (b"\x04" + addr.packed)
        else:
            name = host.encode("idna")
            atyp = b"\x03" + bytes([len(name)]) + name
        writer.write(b"\x05\x01\x00" + atyp + port.to_bytes(2, "big"))
        await writer.drain()
        ver, rep, _, at = await asyncio.wait_for(reader.readexactly(4), timeout)
        if ver != 5 or rep != 0:
            raise ConnectionError(f"socks5: connect rc={rep}")
        if at == 0x01:
            await asyncio.wait_for(reader.readexactly(6), timeout)
        elif at == 0x04:
            await asyncio.wait_for(reader.readexactly(18), timeout)
        elif at == 0x03:
            n = (await asyncio.wait_for(reader.readexactly(1), timeout))[0]
            await asyncio.wait_for(reader.readexactly(n + 2), timeout)
        else:
            raise ConnectionError("socks5: bad atyp")
        return reader, writer

    if scheme in ("socks4", "socks4a"):
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(backend.host, backend.port), timeout
        )
        name = host.encode("idna") if not _is_ip(host) else host.encode()
        req = (
            b"\x04\x01" + port.to_bytes(2, "big") + b"\x00\x00\x00\x01"
            + b"\x00" + name + b"\x00"
        )
        writer.write(req)
        await writer.drain()
        reply = await asyncio.wait_for(reader.readexactly(8), timeout)
        if len(reply) < 8 or reply[1] != 0x5A:
            raise ConnectionError(f"socks4: connect rc={reply[1] if len(reply) > 1 else None}")
        return reader, writer

    raise ConnectionError(f"unsupported backend {scheme}")


async def dial(pool: Pool, host: str, port: int, client: str, timeout: float):
    """Pick backends with failover. Returns (backend, reader, writer) or (None,)."""
    exclude: set[str] = set()
    attempts = max(1, min(len(pool.backends), 8))
    for _ in range(attempts):
        backend = pool.pick(client, exclude)
        if backend is None:
            break
        try:
            started = time.perf_counter()
            reader, writer = await open_tunnel(backend, host, port, timeout)
            pool.note_ok(backend, (time.perf_counter() - started) * 1000.0)
            return backend, reader, writer
        except Exception:
            pool.note_fail(backend)
            exclude.add(backend.url)
    return None, None, None


# --------------------------------------------------------------------------- #
# pipes
# --------------------------------------------------------------------------- #

async def pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            if writer.can_write_eof():
                writer.write_eof()
        except Exception:
            pass


async def pipe_both(a_reader, a_writer, b_reader, b_writer) -> None:
    await asyncio.gather(
        pump(a_reader, b_writer),
        pump(b_reader, a_writer),
        return_exceptions=True,
    )
    for w in (a_writer, b_writer):
        try:
            w.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# listeners
# --------------------------------------------------------------------------- #

def client_key(writer: asyncio.StreamWriter) -> str:
    try:
        peer = writer.get_extra_info("peername")
        return str(peer[0]) if peer else "unknown"
    except Exception:
        return "unknown"


async def handle_socks(reader, writer, pool: Pool, verbose: bool) -> None:
    try:
        ver, n = await asyncio.wait_for(reader.readexactly(2), 15)
        methods = await asyncio.wait_for(reader.readexactly(n), 15)
        if ver != 5:
            return
        if 0x00 not in methods:
            writer.write(b"\x05\xff")
            await writer.drain()
            return
        writer.write(b"\x05\x00")
        await writer.drain()

        ver, cmd, _, atyp = await asyncio.wait_for(reader.readexactly(4), 15)
        if ver != 5:
            return
        if atyp == 0x01:
            raw = await asyncio.wait_for(reader.readexactly(4), 15)
            host = str(ipaddress.IPv4Address(raw))
        elif atyp == 0x04:
            raw = await asyncio.wait_for(reader.readexactly(16), 15)
            host = str(ipaddress.IPv6Address(raw))
        elif atyp == 0x03:
            n = (await asyncio.wait_for(reader.readexactly(1), 15))[0]
            host = (await asyncio.wait_for(reader.readexactly(n), 15)).decode("idna")
        else:
            writer.write(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00")
            await writer.drain()
            return
        port = int.from_bytes(await asyncio.wait_for(reader.readexactly(2), 15), "big")
        if cmd != 0x01:
            writer.write(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
            await writer.drain()
            return

        backend, r2, w2 = await dial(pool, host, port, client_key(writer), CONNECT_TIMEOUT)
        if r2 is None:
            writer.write(b"\x05\x01\x00\x01\x00\x00\x00\x00\x00\x00")
            await writer.drain()
            return
        if verbose:
            print(f"socks5 {host}:{port} -> {backend.url}", file=sys.stderr)
        writer.write(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
        await writer.drain()
        await pipe_both(reader, writer, r2, w2)
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


def parse_headers(head: bytes) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in head.split(b"\r\n")[1:]:
        if b":" in line:
            k, v = line.split(b":", 1)
            headers[k.decode("latin1").strip().lower()] = v.decode("latin1").strip()
    return headers


def rewrite_origin(head: bytes, path: str, extra_auth: str = "") -> bytes:
    lines = head.split(b"\r\n")
    first = lines[0].decode("latin1").split(" ")
    request_line = f"{first[0]} {path} {first[2] if len(first) > 2 else 'HTTP/1.1'}"
    out = [request_line]
    for line in lines[1:]:
        if not line:
            continue
        key = line.split(b":", 1)[0].strip().lower()
        if key in (b"proxy-connection", b"proxy-authorization", b"connection"):
            continue
        out.append(line.decode("latin1"))
    out.append("Connection: close")
    text = "\r\n".join(out) + "\r\n"
    if extra_auth:
        text += extra_auth
    return (text + "\r\n").encode("latin1")


async def handle_http(reader, writer, pool: Pool, verbose: bool) -> None:
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
        if len(head) > HEAD_LIMIT:
            raise ValueError("head too large")
        first = head.split(b"\r\n", 1)[0].decode("latin1").split(" ")
        if len(first) < 3:
            writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await writer.drain()
            return
        method, target, version = first[0], first[1], first[2]
        headers = parse_headers(head)

        if method.upper() == "CONNECT":
            host, port = split_authority(target)
            backend, r2, w2 = await dial(pool, host, port, client_key(writer), CONNECT_TIMEOUT)
            if r2 is None:
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                return
            if verbose:
                print(f"connect {host}:{port} -> {backend.url}", file=sys.stderr)
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await pipe_both(reader, writer, r2, w2)
            return

        if not target.lower().startswith("http://"):
            writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return
        u = urlsplit(target)
        host = u.hostname
        if not host:
            writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return
        port = u.port or 80
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        length = int(headers.get("content-length", "0") or 0)
        body = await asyncio.wait_for(reader.readexactly(length), 15) if length else b""

        backend, r2, w2 = await dial(pool, host, port, client_key(writer), CONNECT_TIMEOUT)
        if r2 is None:
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return
        if verbose:
            print(f"http {host}:{port}{path} -> {backend.url}", file=sys.stderr)

        if backend.scheme in ("http", "https"):
            # Absolute-URI request, verbatim as a proxy expects it. The backend
            # receives the absolute target and resolves it itself.
            lines = head.split(b"\r\n")
            out = [lines[0].decode("latin1")]
            for line in lines[1:]:
                if not line:
                    continue
                key = line.split(b":", 1)[0].strip().lower()
                if key in (b"proxy-connection", b"proxy-authorization", b"connection"):
                    continue
                out.append(line.decode("latin1"))
            out.append("Connection: close")
            text = "\r\n".join(out) + "\r\n" + _proxy_auth(backend) + "\r\n"
            w2.write(text.encode("latin1") + body)
        else:
            w2.write(rewrite_origin(head, path) + body)
        await w2.drain()

        while True:
            chunk = await r2.read(65536)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def parse_listen(text: str) -> tuple[str, int]:
    host, port = split_authority(text)
    return host, int(port)


async def serve(args) -> int:
    pool = Pool(args.list, args.mode)
    if not pool.backends:
        print(f"pool is empty: {args.list}", file=sys.stderr)
        return 2

    socks_host, socks_port = parse_listen(args.socks)
    http_host, http_port = parse_listen(args.http)

    socks_server = await asyncio.start_server(
        lambda r, w: handle_socks(r, w, pool, args.verbose), socks_host, socks_port
    )
    http_server = await asyncio.start_server(
        lambda r, w: handle_http(r, w, pool, args.verbose), http_host, http_port
    )
    print(
        f"rotator: {len(pool.backends)} backends mode={args.mode} "
        f"socks={socks_host}:{socks_port} http={http_host}:{http_port}",
        file=sys.stderr,
    )

    async def reload_loop():
        while True:
            await asyncio.sleep(args.reload)
            try:
                pool.reload()
                print(f"reloaded: {len(pool.backends)} backends", file=sys.stderr)
            except Exception as exc:
                print(f"reload failed: {exc}", file=sys.stderr)

    tasks = [asyncio.create_task(reload_loop())] if args.reload and args.reload > 0 else []
    try:
        await asyncio.gather(socks_server.serve_forever(), http_server.serve_forever(), *tasks)
    except asyncio.CancelledError:
        pass
    finally:
        socks_server.close()
        http_server.close()
        for t in tasks:
            t.cancel()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Rotating proxy over a backend pool.")
    ap.add_argument("--list", required=True)
    ap.add_argument("--socks", default="127.0.0.1:9051")
    ap.add_argument("--http", default="127.0.0.1:9052")
    ap.add_argument("--mode", default="rr",
                    help="rr, random, or sticky:<seconds>")
    ap.add_argument("--reload", type=int, default=0)
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    if args.mode not in ("rr", "random") and not args.mode.startswith("sticky:"):
        ap.error("--mode must be rr, random or sticky:N")
    try:
        return asyncio.run(serve(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
