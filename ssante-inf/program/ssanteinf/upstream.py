"""Upstream connection layer: HTTP CONNECT and SOCKS5 tunnels.

Every outbound request leaves through an exit from the pool.  This module owns
the two handshakes (HTTP CONNECT, SOCKS5 with optional user/pass auth) and the
exit descriptor the rest of the package moves around.
"""

from __future__ import annotations

import base64
import ipaddress
import re
import socket
import ssl
import struct
from dataclasses import dataclass
from typing import Iterable, List, Optional
from urllib.parse import quote, unquote, urlsplit

_HOST_RE = re.compile(r"^[A-Za-z0-9._:-]+$")

__all__ = [
    "Proxy",
    "UpstreamError",
    "parse_proxy",
    "parse_proxy_lines",
    "connect_proxy",
    "tunnel",
]

DEFAULT_PORTS = {"http": 8080, "https": 8080, "socks5": 1080}

_SOCKS5_ERRORS = {
    0x01: "general SOCKS server failure",
    0x02: "connection not allowed by ruleset",
    0x03: "network unreachable",
    0x04: "host unreachable",
    0x05: "connection refused",
    0x06: "TTL expired",
    0x07: "command not supported",
    0x08: "address type not supported",
}


class UpstreamError(Exception):
    """Raised when an exit cannot be reached or its handshake fails."""


@dataclass(frozen=True)
class Proxy:
    scheme: str
    host: str
    port: int
    username: Optional[str] = None
    password: Optional[str] = None

    @property
    def key(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}"

    @property
    def authority(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"

    @property
    def url(self) -> str:
        auth = ""
        if self.username is not None:
            auth = quote(self.username, safe="")
            if self.password is not None:
                auth += ":" + quote(self.password, safe="")
            auth += "@"
        return f"{self.scheme}://{auth}{self.authority}"

    @property
    def masked_url(self) -> str:
        """URL with the password replaced, safe for logs and /status."""
        if self.username is None:
            return self.url
        token = quote(self.username, safe="") + ":***@"
        return f"{self.scheme}://{token}{self.authority}"

    def requests_url(self) -> str:
        """URL form for requests/PySocks; socks5 means remote DNS."""
        if self.scheme == "socks5":
            return "socks5h" + self.url[len("socks5"):]
        return self.url


def parse_proxy(raw: str) -> Proxy:
    """Parse one exit line.

    Accepted: ``host:port``, ``http://host:port``,
    ``http://user:pass@host:port``, ``https://...``, ``socks5://...``,
    ``socks5h://...``.  Credentials are URL-decoded.
    """
    line = raw.strip()
    if not line:
        raise ValueError("empty proxy line")
    if "://" not in line:
        line = "http://" + line
    parts = urlsplit(line)
    scheme = parts.scheme.lower()
    if scheme in ("socks", "socks5", "socks5h"):
        scheme = "socks5"
    elif scheme not in ("http", "https"):
        raise ValueError(f"unsupported proxy scheme: {parts.scheme}")
    host = parts.hostname
    if not host:
        raise ValueError(f"missing proxy host: {raw.strip()}")
    # Feed lines carry prose, tags and HTML fragments.  A host that contains a
    # space or a character outside the host alphabet is not an exit.
    if not _HOST_RE.match(host):
        raise ValueError(f"bad proxy host: {raw.strip()}")
    try:
        port = parts.port or DEFAULT_PORTS[scheme]
    except ValueError as exc:
        raise ValueError(f"bad proxy port: {raw.strip()}") from exc
    if not 0 < port < 65536:
        raise ValueError(f"bad proxy port: {raw.strip()}")
    username = unquote(parts.username) if parts.username is not None else None
    password = unquote(parts.password) if parts.password is not None else None
    return Proxy(scheme=scheme, host=host, port=port, username=username, password=password)


def parse_proxy_lines(lines: Iterable[str]) -> List[Proxy]:
    """Parse a whole file, skipping blank lines and ``#`` comments."""
    out: List[Proxy] = []
    for raw in lines:
        # A UTF-8 BOM from a Windows editor turns the first comment into a host.
        line = raw.lstrip("\ufeff").strip()
        if not line or line.startswith("#"):
            continue
        try:
            out.append(parse_proxy(line))
        except ValueError:
            # One unsupported line (socks4 from a public feed, a typo) must not
            # take the whole pool file down with it.
            continue
    return out


def _authority(host: str, port: int) -> str:
    bracketed = f"[{host}]" if ":" in host else host
    return f"{bracketed}:{port}"


def _recv_exact(sock: socket.socket, count: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < count:
        chunk = sock.recv(count - len(chunks))
        if not chunk:
            raise UpstreamError("proxy closed the connection during handshake")
        chunks.extend(chunk)
    return bytes(chunks)


def _recv_head(sock: socket.socket, limit: int = 65536) -> bytes:
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise UpstreamError("proxy closed the connection during handshake")
        buf.extend(chunk)
        if len(buf) > limit:
            raise UpstreamError("proxy handshake exceeded size limit")
    return bytes(buf)


def _http_connect(sock: socket.socket, proxy: Proxy, dst_host: str, dst_port: int) -> None:
    target = _authority(dst_host, dst_port)
    lines = [
        f"CONNECT {target} HTTP/1.1",
        f"Host: {target}",
        "Proxy-Connection: keep-alive",
    ]
    if proxy.username is not None:
        token = f"{proxy.username}:{proxy.password or ''}".encode("utf-8")
        lines.append("Proxy-Authorization: Basic " + base64.b64encode(token).decode("ascii"))
    sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
    head = _recv_head(sock)
    status_line = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
    parts = status_line.split(" ", 2)
    if len(parts) < 2 or not parts[0].startswith("HTTP/"):
        raise UpstreamError(f"bad proxy response: {status_line!r}")
    try:
        status = int(parts[1])
    except ValueError:
        raise UpstreamError(f"bad proxy status: {status_line!r}") from None
    if status != 200:
        raise UpstreamError(f"proxy CONNECT failed: {status_line}")


def _socks5_connect(sock: socket.socket, proxy: Proxy, dst_host: str, dst_port: int) -> None:
    methods = [0x00]
    if proxy.username is not None:
        methods.append(0x02)
    sock.sendall(b"\x05" + bytes([len(methods)]) + bytes(methods))
    version, method = _recv_exact(sock, 2)
    if version != 5:
        raise UpstreamError(f"socks5: bad version byte {version}")
    if method == 0x02:
        if proxy.username is None:
            raise UpstreamError("socks5: proxy requires username/password")
        user = proxy.username.encode("utf-8")
        password = (proxy.password or "").encode("utf-8")
        if len(user) > 255 or len(password) > 255:
            raise UpstreamError("socks5: credentials too long")
        sock.sendall(b"\x01" + bytes([len(user)]) + user + bytes([len(password)]) + password)
        _, auth_status = _recv_exact(sock, 2)
        if auth_status != 0:
            raise UpstreamError("socks5: authentication rejected")
    elif method != 0x00:
        raise UpstreamError(f"socks5: no acceptable auth method (0x{method:02x})")

    try:
        packed = ipaddress.ip_address(dst_host).packed
        address = (b"\x01" if len(packed) == 4 else b"\x04") + packed
    except ValueError:
        name = dst_host.encode("idna")
        if len(name) > 255:
            raise UpstreamError("socks5: hostname too long") from None
        address = b"\x03" + bytes([len(name)]) + name

    sock.sendall(b"\x05\x01\x00" + address + struct.pack("!H", dst_port))
    version, reply, _, atyp = _recv_exact(sock, 4)
    if version != 5:
        raise UpstreamError("socks5: bad reply version")
    if atyp == 0x01:
        _recv_exact(sock, 4)
    elif atyp == 0x04:
        _recv_exact(sock, 16)
    elif atyp == 0x03:
        (length,) = _recv_exact(sock, 1)
        _recv_exact(sock, length)
    else:
        raise UpstreamError(f"socks5: bad address type 0x{atyp:02x}")
    _recv_exact(sock, 2)
    if reply != 0x00:
        label = _SOCKS5_ERRORS.get(reply, f"error 0x{reply:02x}")
        raise UpstreamError(f"socks5 CONNECT failed: {label}")


def _connect_tcp(proxy: Proxy, timeout: float) -> socket.socket:
    try:
        sock = socket.create_connection((proxy.host, proxy.port), timeout=timeout)
    except OSError as exc:
        raise UpstreamError(f"connect to {proxy.authority} failed: {exc}") from exc
    if proxy.scheme == "https":
        try:
            context = ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=proxy.host)
        except (OSError, ssl.SSLError) as exc:
            try:
                sock.close()
            except OSError:
                pass
            raise UpstreamError(f"TLS to proxy {proxy.authority} failed: {exc}") from exc
    return sock


def connect_proxy(proxy: Proxy, timeout: float = 10.0) -> socket.socket:
    """Open a bare connection to the exit itself (TLS for https:// exits)."""
    sock = _connect_tcp(proxy, timeout)
    sock.settimeout(None)
    return sock


def tunnel(proxy: Proxy, dst_host: str, dst_port: int, timeout: float = 10.0) -> socket.socket:
    """Return a connected socket to ``dst_host:dst_port`` through ``proxy``."""
    sock = _connect_tcp(proxy, timeout)
    try:
        if proxy.scheme in ("http", "https"):
            _http_connect(sock, proxy, dst_host, dst_port)
        else:
            _socks5_connect(sock, proxy, dst_host, dst_port)
    except UpstreamError:
        try:
            sock.close()
        except OSError:
            pass
        raise
    except OSError as exc:
        try:
            sock.close()
        except OSError:
            pass
        raise UpstreamError(f"proxy handshake failed: {exc}") from exc
    sock.settimeout(None)
    return sock
