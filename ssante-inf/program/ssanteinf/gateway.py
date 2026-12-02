"""SSANTE INF gateway: local HTTP proxy, smart routing, and the app API.

Applications point their proxy settings at ``127.0.0.1:8899``.  New connections
select an exit through the router; tunnels live at most ``tunnel_lifetime``
seconds so a persistent client re-exits at the rotation boundary.

Admin/app routes (origin-form requests to the listener itself):
    GET  /              dashboard app
    GET  /status        JSON state (pool, counters, events)
    POST /connect       enable proxying through the pool
    POST /disconnect    send traffic direct
    GET  /rotate        rotate the active exit
    POST /rotate        same
    GET  /exits         exit list as JSON
    POST /exits         add {"url": "..."} and reload the pool
    DELETE /exits       remove {"url": "..."} and reload
    POST /reload        re-read the proxies file
    POST /config        rotation_seconds, strategy, smart_tunneling, enabled
    GET  /check         probe the active exit now
    GET  /events?since=0 event log
    GET  /healthz       liveness
"""

from __future__ import annotations

import collections
import json
import os
import select
import socket
import socketserver
import threading
import time
from typing import Deque, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import parse_qs, urlsplit

from . import upstream
from .config import ExitStore
from .resilience import RetryPolicy, classify, read_response_head
from .pool import ProxyPool
from .router import TunnelRouter

__all__ = ["GatewayContext", "GatewayServer"]

MAX_HEAD = 65536
MAX_BODY = 65536
CHUNK = 65536
IDLE_TIMEOUT = 120.0

_REASONS = {
    200: "OK",
    400: "Bad Request",
    404: "Not Found",
    405: "Method Not Allowed",
    413: "Payload Too Large",
    500: "Internal Server Error",
    502: "Bad Gateway",
}


def _recv_head(sock: socket.socket, limit: int = MAX_HEAD) -> Optional[bytes]:
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            return None
        buf.extend(chunk)
        if len(buf) > limit:
            raise ValueError("request head too large")
    return bytes(buf)


def _parse_head(head: bytes) -> Tuple[str, str, str, List[str], bytes]:
    head_part, _, rest = head.partition(b"\r\n\r\n")
    lines = head_part.decode("latin-1").split("\r\n")
    pieces = lines[0].split(" ")
    if len(pieces) != 3:
        raise ValueError("malformed request line")
    method, target, version = pieces
    return method, target, version, lines[1:], rest


def _send(
    sock: socket.socket,
    status: int,
    body: str,
    content_type: str = "text/plain; charset=utf-8",
) -> None:
    data = body.encode("utf-8", "replace")
    head = (
        f"HTTP/1.1 {status} {_REASONS.get(status, 'Status')}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(data)}\r\n"
        "Cache-Control: no-store\r\n"
        "Connection: close\r\n"
        "\r\n"
    ).encode("ascii")
    try:
        sock.sendall(head + data)
    except OSError:
        pass


def _send_json(sock: socket.socket, status: int, payload: object) -> None:
    _send(sock, status, json.dumps(payload, indent=2) + "\n", "application/json")


def _split_authority(target: str, default_port: int) -> Tuple[str, int]:
    if target.startswith("["):
        host, _, rest = target[1:].partition("]")
        if not host:
            raise ValueError("empty IPv6 host")
        port = int(rest.lstrip(":") or default_port)
        return host, port
    if target.count(":") == 1:
        host, port_text = target.split(":", 1)
        if not host:
            raise ValueError("empty host")
        return host, int(port_text)
    if not target:
        raise ValueError("empty target")
    return target, default_port


def _origin_form(parts) -> str:
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return path


def _origin_headers(header_lines: Iterable[str]) -> List[str]:
    out: List[str] = []
    for line in header_lines:
        if not line.strip():
            continue
        name = line.split(":", 1)[0].strip().lower()
        if name in ("proxy-connection", "proxy-authorization", "connection"):
            continue
        out.append(line)
    out.append("Connection: close")
    return out


def _compose(method: str, target: str, version: str, header_lines: Iterable[str]) -> bytes:
    lines = [f"{method} {target} {version}"]
    lines.extend(header_lines)
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace")


def _relay(a: socket.socket, b: socket.socket, idle_timeout: Optional[float] = None) -> None:
    """Pump both directions until either side closes.

    idle_timeout limits silence, not lifetime: every byte through the pair
    restarts the clock, so a live stream is never cut at a rotation
    boundary, while a dead idle tunnel is still reclaimed.
    """
    sockets = [a, b]
    try:
        while True:
            timeout = IDLE_TIMEOUT if idle_timeout is None else min(IDLE_TIMEOUT, idle_timeout)
            try:
                ready, _, _ = select.select(sockets, [], [], timeout)
            except (OSError, ValueError):
                break
            if not ready:
                break
            for src in ready:
                dst = b if src is a else a
                try:
                    data = src.recv(CHUNK)
                except OSError:
                    return
                if not data:
                    return
                try:
                    dst.sendall(data)
                except OSError:
                    return
    finally:
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass


def _drain(sock: socket.socket, limit: int = 65536, timeout: float = 1.0) -> bytes:
    """Read a bounded remainder of a response we are about to throw away."""
    buf = bytearray()
    try:
        sock.settimeout(timeout)
        while len(buf) < limit:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf.extend(chunk)
    except OSError:
        pass
    finally:
        try:
            sock.settimeout(None)
        except OSError:
            pass
    return bytes(buf)


class EventLog:
    def __init__(self, limit: int = 200) -> None:
        self._items: Deque[Dict[str, object]] = collections.deque(maxlen=limit)
        self._lock = threading.Lock()
        self._next = 1

    def add(self, kind: str, text: str) -> None:
        with self._lock:
            self._items.append(
                {"id": self._next, "at": round(time.time(), 3), "kind": kind, "text": text}
            )
            self._next += 1

    def since(self, since: int = 0) -> List[Dict[str, object]]:
        with self._lock:
            return [item for item in self._items if int(item["id"]) > since]


class GatewayContext:
    def __init__(
        self,
        pool: ProxyPool,
        store: ExitStore,
        router: Optional[TunnelRouter] = None,
        connect_timeout: float = 8.0,
        head_timeout: float = 15.0,
        tunnel_lifetime: float = 5.0,
        direct_fallback: bool = False,
        enabled: bool = True,
        smart_tunneling: bool = True,
        strategy: str = "smart",
        sticky_seconds: float = 60.0,
        rotate_on_status: Iterable[int] = (429,),
        retry_attempts: int = 4,
        retry_statuses: Optional[Iterable[int]] = None,
        replay_limit: int = 8 * 1024 * 1024,
        max_requests_per_exit: int = 0,
        first_byte_timeout: float = 15.0,
        fork_url: str = "https://github.com/justvoiden/IV",
        version: str = "1.1.0",
    ) -> None:
        self.pool = pool
        self.store = store
        self.router = router or TunnelRouter(
            pool, strategy=strategy, sticky_seconds=sticky_seconds, rotate_on_status=rotate_on_status
        )
        self.connect_timeout = float(connect_timeout)
        self.head_timeout = float(head_timeout)
        self.tunnel_lifetime = float(tunnel_lifetime)
        self.direct_fallback = bool(direct_fallback)
        self.enabled = bool(enabled)
        self.smart_tunneling = bool(smart_tunneling)
        self.rotate_on_status = {int(value) for value in rotate_on_status}
        self.retry = RetryPolicy(
            attempts=max(1, int(retry_attempts)),
            retry_statuses=set(int(value) for value in (retry_statuses or ()))
            | set(self.rotate_on_status)
            | {403, 407, 408, 425, 500, 502, 503, 504, 520, 522, 524},
            replay_limit=max(0, int(replay_limit)),
            max_requests_per_exit=max(0, int(max_requests_per_exit)),
        )
        self.first_byte_timeout = float(first_byte_timeout)
        self._exit_counts: Dict[str, int] = {}
        self.fork_url = fork_url
        self.version = version
        self.started = time.time()
        self.stats = {
            "connections": 0,
            "proxied": 0,
            "direct": 0,
            "errors": 0,
            "retries": 0,
            "replays": 0,
            "limit_rotations": 0,
            "budget_rotations": 0,
            "early_resets": 0,
        }
        self.lock = threading.Lock()
        self.events = EventLog()

        pool.on_event = self._pool_event

    # -- events ------------------------------------------------------------

    def _pool_event(self, kind: str, **fields: object) -> None:
        if kind == "rotate":
            self.events.add("rotate", f"{fields.get('previous')} -> {fields.get('current')}")
        elif kind == "proxy_fail":
            self.events.add("error", f"exit down {fields.get('proxy')}: {fields.get('error')}")
        elif kind == "probe_ok":
            self.events.add("probe", f"{fields.get('proxy')} exit {fields.get('exit_ip') or 'unknown'}")
        elif kind == "reload":
            self.events.add("reload", f"pool reloaded: {fields.get('count')} exits")

    def count(self, key: str) -> None:
        with self.lock:
            self.stats[key] = self.stats.get(key, 0) + 1

    # -- routing -----------------------------------------------------------

    def pick(self, host: str, tried: Set[str]) -> Optional[upstream.Proxy]:
        if not self.enabled:
            return None
        return self.router.pick(host, tried)

    def note_failure(self, proxy: upstream.Proxy, error: Optional[str]) -> None:
        self.router.note_failure(proxy, error)

    def note_success(self, proxy: upstream.Proxy) -> None:
        self.router.note_success(proxy)
        self.pool.note_used(proxy)

    def note_status(self, proxy: upstream.Proxy, status: int) -> None:
        if status in self.rotate_on_status:
            # Bench the exit that produced the limit. Rotating alone is not
            # enough: smart routing can hand the next request back to the same
            # address while its health still reads alive.
            self.note_failure(proxy, f"http {status}")
            with self.lock:
                self.stats["limit_rotations"] = self.stats.get("limit_rotations", 0) + 1
            self.router.rotate(f"http {status}")
            self.events.add("rotate", f"auto-rotate after HTTP {status} from {proxy.masked_url}")

    def note_request(self, proxy: upstream.Proxy) -> None:
        """Count requests per exit and rotate out before the quota wall."""
        limit = self.retry.max_requests_per_exit
        if limit <= 0:
            return
        with self.lock:
            count = self._exit_counts.get(proxy.key, 0) + 1
            self._exit_counts[proxy.key] = count
        if count < limit:
            return
        with self.lock:
            self._exit_counts[proxy.key] = 0
            self.stats["budget_rotations"] = self.stats.get("budget_rotations", 0) + 1
        self.router.rotate(f"budget {limit}")

    # -- app state ---------------------------------------------------------

    def status_payload(self) -> Dict[str, object]:
        snapshot = self.pool.snapshot()
        current_key = snapshot.get("current_key")
        active = None
        for row in snapshot["exits"]:  # type: ignore[index]
            if row.get("active"):
                active = row
                break
        with self.lock:
            stats = dict(self.stats)
        return {
            "app": "SSANTE INF",
            "version": self.version,
            "ok": True,
            "enabled": self.enabled,
            "uptime_seconds": round(time.time() - self.started, 3),
            "proxy_endpoint": self.proxy_endpoint or "",
            "fork_url": self.fork_url,
            "smart_tunneling": self.smart_tunneling,
            "strategy": self.router.strategy,
            "sticky_seconds": self.router.sticky_seconds,
            "rotate_on_status": sorted(self.rotate_on_status),
            "tunnel_lifetime_seconds": self.tunnel_lifetime,
            "direct_fallback": self.direct_fallback,
            "active_exit_ip": active.get("exit_ip") if active else None,
            "active_latency_ms": active.get("latency_ms") if active else None,
            "current": snapshot.get("current"),
            "current_key": current_key,
            "rotation_seconds": snapshot.get("rotation_seconds"),
            "rotation_count": snapshot.get("rotation_count"),
            "exits": snapshot.get("exits"),
            "stats": stats,
            "retry": {
                "attempts": self.retry.attempts,
                "statuses": sorted(self.retry.retry_statuses),
                "replay_max_bytes": self.retry.replay_limit,
                "max_requests_per_exit": self.retry.max_requests_per_exit,
            },
            "exits_file": self.store.file_path,
            "refresh": getattr(self, "refresh_state", None),
            "events": self.events.since(0),
        }

    proxy_endpoint: str = ""

    def metrics_text(self) -> str:
        """Prometheus text for the numbers that matter to an operator."""
        snapshot = self.pool.snapshot()
        rows = snapshot["exits"]  # type: ignore[index]
        alive = sum(1 for row in rows if row.get("alive"))  # type: ignore[union-attr]
        with self.lock:
            stats = dict(self.stats)
        refresh = getattr(self, "refresh_state", None) or {}
        lines = [
            "# TYPE ssanteinf_up gauge",
            "ssanteinf_up 1",
            "# TYPE ssanteinf_exits gauge",
            f"ssanteinf_exits {len(rows)}",
            "ssanteinf_exits_alive " + str(alive),
            "ssanteinf_rotation_count " + str(snapshot["rotation_count"]),
            "ssanteinf_uptime_seconds " + str(int(time.time() - self.started)),
            "ssanteinf_refresh_running " + ("1" if refresh.get("running") else "0"),
        ]
        if refresh.get("result") is not None:
            lines.append("ssanteinf_refresh_last_result " + str(refresh["result"]))
        for key, value in stats.items():
            lines.append(f'ssanteinf_stat{{name="{key}"}} {value}')
        return "\n".join(lines) + "\n"

    def persist_state(self) -> None:
        """Write the numbers to disk so they survive the process."""
        snapshot = self.pool.snapshot()
        rows = snapshot["exits"]  # type: ignore[index]
        active = next((row for row in rows if row.get("active")), {})  # type: ignore[union-attr]
        with self.lock:
            stats = dict(self.stats)
        payload = {
            "written_at": time.time(),
            "uptime_seconds": round(time.time() - self.started, 1),
            "rotation_count": self.pool.rotation_count,
            "exits": len(rows),
            "alive": sum(1 for row in rows if row.get("alive")),  # type: ignore[union-attr]
            "active_exit_ip": active.get("exit_ip"),
            "stats": stats,
            "refresh": getattr(self, "refresh_state", None),
        }
        path = os.path.join(os.path.dirname(os.path.abspath(self.store.file_path)), "state.json")
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=1)
            os.replace(tmp, path)
        except OSError:
            pass

    def watcher(self) -> None:
        """Reload the exit file when it changes on disk; keep state.json fresh."""
        last = self.store.mtime()
        last_save = 0.0
        while not self._stop.is_set():
            self._stop.wait(2.0)
            current = self.store.mtime()
            if current and current != last:
                last = current
                try:
                    self.pool.replace(self.store.load())
                    self.events.add("reload", "proxies.txt changed on disk")
                except Exception as exc:  # pragma: no cover - defensive
                    self.events.add("error", f"reload failed: {exc}")
            now = time.monotonic()
            if now - last_save >= 30.0:
                last_save = now
                self.persist_state()

    _stop = threading.Event()

    def start_watcher(self) -> None:
        thread = threading.Thread(target=self.watcher, name="exit-watch", daemon=True)
        thread.start()


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        ctx: GatewayContext = self.server.ctx  # type: ignore[attr-defined]
        client = self.request
        ctx.count("connections")
        try:
            client.settimeout(ctx.head_timeout)
            head = _recv_head(client)
        except (OSError, ValueError):
            return
        if not head:
            return
        try:
            method, target, version, header_lines, remainder = _parse_head(head)
        except ValueError:
            _send(client, 400, "malformed request\n")
            return

        if target.startswith("/") and not target.startswith("//"):
            self._app(client, method.upper(), target, header_lines, remainder)
            return
        if method.upper() == "CONNECT":
            try:
                host, port = _split_authority(target, 443)
            except ValueError:
                _send(client, 400, "bad CONNECT target\n")
                return
            self._tunnel(client, host, port, remainder)
            return
        if target.lower().startswith(("http://", "https://")):
            self._forward(client, method, target, version, header_lines, remainder)
            return
        _send(client, 400, "absolute-form URL or CONNECT required\n")

    # -- app routes --------------------------------------------------------

    def _app(
        self,
        client: socket.socket,
        method: str,
        target: str,
        header_lines: List[str],
        remainder: bytes = b"",
    ) -> None:
        ctx: GatewayContext = self.server.ctx  # type: ignore[attr-defined]
        parts = urlsplit(target)
        path = parts.path
        query = parse_qs(parts.query)
        body = b""
        if method in ("POST", "PATCH", "DELETE"):
            try:
                body = self._body(client, header_lines, remainder)
            except ValueError as exc:
                _send_json(client, 400, {"error": str(exc)})
                return

        if method == "GET" and path in ("/", "/app"):
            from .ui import HTML

            _send(client, 200, HTML, "text/html; charset=utf-8")
            return
        if method == "GET" and path == "/healthz":
            snapshot = ctx.pool.snapshot()
            rows = snapshot["exits"]
            refresh = getattr(ctx, "refresh_state", None) or {}
            _send_json(client, 200, {
                "ok": True,
                "version": ctx.version,
                "uptime_seconds": round(time.time() - ctx.started, 1),
                "exits": len(rows),
                "alive": sum(1 for row in rows if row.get("alive")),
                "rotation_count": snapshot["rotation_count"],
                "refresh_running": bool(refresh.get("running")),
            })
            return
        if method == "GET" and path == "/metrics":
            _send(client, 200, ctx.metrics_text(), "text/plain; version=0.0.4")
            return
        if method == "GET" and path == "/status":
            _send_json(client, 200, ctx.status_payload())
            return
        if method == "GET" and path == "/events":
            since = 0
            try:
                since = int((query.get("since") or ["0"])[0])
            except ValueError:
                pass
            _send_json(client, 200, {"events": ctx.events.since(since)})
            return
        if method == "GET" and path == "/exits":
            _send_json(client, 200, ctx.pool.snapshot())
            return
        if path == "/exits" and method == "POST":
            payload = self._json(body)
            url = str(payload.get("url", "")).strip()
            if not url:
                _send_json(client, 400, {"error": "url required"})
                return
            try:
                proxy = ctx.store.add(url)
                ctx.pool.replace(ctx.store.load())
                ctx.events.add("exits", f"added {proxy.masked_url}")
            except ValueError as exc:
                _send_json(client, 400, {"error": str(exc)})
                return
            _send_json(client, 200, ctx.pool.snapshot())
            return
        if path == "/exits" and method == "DELETE":
            payload = self._json(body)
            url = str(payload.get("url", "")).strip()
            if not url:
                _send_json(client, 400, {"error": "url required"})
                return
            removed = ctx.store.remove(url)
            ctx.pool.replace(ctx.store.load())
            ctx.events.add("exits", f"removed {url}" if removed else f"not found {url}")
            _send_json(client, 200, ctx.pool.snapshot())
            return
        if path == "/reload" and method == "POST":
            ctx.pool.replace(ctx.store.load())
            _send_json(client, 200, ctx.pool.snapshot())
            return
        if path == "/refresh" and method == "POST":
            threading.Thread(target=refresh_pool, args=(ctx,), daemon=True).start()
            _send_json(client, 202, {"started": True})
            return
        if path == "/rotate" and method in ("GET", "POST"):
            proxy = ctx.enabled and ctx.router.rotate("api") or None
            name = proxy.masked_url if proxy else "none"
            _send(client, 200, f"rotated: {name}\n")
            return
        if path == "/connect" and method == "POST":
            ctx.enabled = True
            ctx.events.add("app", "connected")
            _send_json(client, 200, ctx.status_payload())
            return
        if path == "/disconnect" and method == "POST":
            ctx.enabled = False
            ctx.events.add("app", "disconnected (direct)")
            _send_json(client, 200, ctx.status_payload())
            return
        if path == "/config" and method == "POST":
            payload = self._json(body)
            if "rotation_seconds" in payload:
                try:
                    value = max(1.0, min(3600.0, float(payload["rotation_seconds"])))
                    ctx.pool.interval = value
                except (TypeError, ValueError):
                    _send_json(client, 400, {"error": "rotation_seconds must be a number"})
                    return
            if "strategy" in payload:
                strategy = str(payload["strategy"])
                if strategy not in ("smart", "rotate", "sticky"):
                    _send_json(client, 400, {"error": "strategy must be smart, rotate, or sticky"})
                    return
                ctx.router.strategy = strategy
            if "sticky_seconds" in payload:
                try:
                    ctx.router.sticky_seconds = max(0.0, float(payload["sticky_seconds"]))
                except (TypeError, ValueError):
                    _send_json(client, 400, {"error": "sticky_seconds must be a number"})
                    return
            if "enabled" in payload:
                ctx.enabled = bool(payload["enabled"])
            if "smart_tunneling" in payload:
                ctx.smart_tunneling = bool(payload["smart_tunneling"])
                if not ctx.smart_tunneling:
                    ctx.router.strategy = "rotate"
                elif ctx.router.strategy == "rotate":
                    ctx.router.strategy = "smart"
            ctx.events.add("config", "settings updated")
            _send_json(client, 200, ctx.status_payload())
            return
        if path == "/check" and method == "GET":
            all_exits = (query.get("all") or ["0"])[0] in ("1", "true")
            if all_exits:
                exits = ctx.pool.probe_all(force=True)
            else:
                exit_row = ctx.pool.probe_active()
                exits = [exit_row] if exit_row else []
            _send_json(client, 200, {"exits": exits})
            return
        _send(client, 404, "not found\n")

    def _body(self, client: socket.socket, header_lines: List[str], remainder: bytes = b"") -> bytes:
        length = 0
        for line in header_lines:
            name, _, value = line.partition(":")
            if name.strip().lower() == "content-length":
                try:
                    length = int(value.strip())
                except ValueError:
                    length = 0
        if length <= 0:
            return b""
        if length > MAX_BODY:
            raise ValueError("body too large")
        buf = bytearray(remainder[:length])
        client.settimeout(5.0)
        while len(buf) < length:
            chunk = client.recv(length - len(buf))
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)

    @staticmethod
    def _json(body: bytes) -> Dict[str, object]:
        if not body:
            return {}
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    # -- proxy paths -------------------------------------------------------

    def _tunnel(self, client: socket.socket, host: str, port: int, initial: bytes = b"") -> None:
        """CONNECT tunnel.

        An exit that accepts the handshake and then drops before answering a
        byte is not a normal failure: the client is already past the 200. The
        client's first bytes are buffered and replayed through the next exit,
        so a dead exit costs latency instead of an interruption.
        """
        ctx: GatewayContext = self.server.ctx  # type: ignore[attr-defined]
        tried: Set[str] = set()
        buffered = bytearray(initial or b"")
        established = False
        last_error = ""
        attempts = ctx.retry.attempts

        for attempt in range(1, attempts + 1):
            proxy: Optional[upstream.Proxy] = None
            sock: Optional[socket.socket] = None
            if ctx.enabled:
                proxy = ctx.pick(host, tried)
            if proxy is not None:
                try:
                    sock = upstream.tunnel(proxy, host, port, ctx.connect_timeout)
                    ctx.note_success(proxy)
                    ctx.note_request(proxy)
                except upstream.UpstreamError as exc:
                    ctx.note_failure(proxy, str(exc))
                    ctx.count("errors")
                    last_error = str(exc)
                    tried.add(proxy.key)
                    continue
            elif not ctx.enabled or ctx.direct_fallback:
                try:
                    sock = socket.create_connection((host, port), timeout=ctx.connect_timeout)
                    ctx.count("direct")
                except OSError as exc:
                    last_error = str(exc)
                    continue
            else:
                break

            if not established:
                try:
                    client.sendall(b"HTTP/1.1 200 Connection Established\r\nProxy-Agent: ssanteinf\r\n\r\n")
                except OSError:
                    sock.close()
                    return
                established = True

            try:
                if buffered:
                    sock.sendall(bytes(buffered))
            except OSError as exc:
                ctx.count("errors")
                with ctx.lock:
                    ctx.stats["early_resets"] = ctx.stats.get("early_resets", 0) + 1
                if proxy is not None:
                    ctx.note_failure(proxy, f"write {classify(exc)}")
                    tried.add(proxy.key)
                sock.close()
                last_error = str(exc)
                continue

            if proxy is not None:
                ctx.count("proxied")

            state = {"client_spoke": bool(buffered), "server_spoke": False}
            outcome = self._tunnel_relay(client, sock, ctx, state)
            if outcome == "retry" and attempt < attempts:
                # The exit took the handshake and dropped us before either side
                # said anything. The client cannot tell: re-dial and keep the
                # same 200.
                ctx.count("errors")
                with ctx.lock:
                    ctx.stats["early_resets"] = ctx.stats.get("early_resets", 0) + 1
                if proxy is not None:
                    ctx.note_failure(proxy, "closed before first byte")
                    tried.add(proxy.key)
                sock.close()
                last_error = "closed before first byte"
                continue
            return

        detail = f": {last_error}" if last_error else ""
        _send(client, 502, f"no upstream exit available{detail}\n")

    # -- tunnel relay ------------------------------------------------------

    def _tunnel_relay(
        self, client: socket.socket, upstream_sock: socket.socket, ctx: GatewayContext, state: Dict[str, bool]
    ) -> Optional[str]:
        """Pump a CONNECT tunnel.

        Returns "retry" when the exit died while neither side had spoken yet:
        at that point a fresh exit is indistinguishable from the original, so
        the caller may re-dial without the client ever noticing.
        """
        idle = ctx.tunnel_lifetime or None
        while True:
            timeout = IDLE_TIMEOUT if idle is None else min(IDLE_TIMEOUT, idle)
            try:
                ready, _, _ = select.select([client, upstream_sock], [], [], timeout)
            except (OSError, ValueError):
                return None
            if not ready:
                return None
            for src in ready:
                dst = upstream_sock if src is client else client
                try:
                    data = src.recv(CHUNK)
                except OSError:
                    return None
                if not data:
                    if src is upstream_sock and not state["client_spoke"] and not state["server_spoke"]:
                        return "retry"
                    return None
                if src is client:
                    state["client_spoke"] = True
                else:
                    state["server_spoke"] = True
                try:
                    dst.sendall(data)
                except OSError:
                    return None

    # -- plain HTTP --------------------------------------------------------

    def _request_body(
        self, client: socket.socket, header_lines: List[str], remainder: bytes
    ) -> Tuple[bytes, bool]:
        """Return (body, replayable). Replayable means the whole body is held."""
        ctx: GatewayContext = self.server.ctx  # type: ignore[attr-defined]
        length = 0
        chunked = False
        for line in header_lines:
            name, _, value = line.partition(":")
            lowered = name.strip().lower()
            if lowered == "content-length":
                try:
                    length = int(value.strip())
                except ValueError:
                    length = 0
            elif lowered == "transfer-encoding" and "chunked" in value.lower():
                chunked = True
        if chunked or length > ctx.retry.replay_limit:
            return remainder, False
        if length <= 0:
            return b"", True
        buf = bytearray(remainder[:length])
        client.settimeout(ctx.head_timeout)
        while len(buf) < length:
            chunk = client.recv(length - len(buf))
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf), True

    def _forward(
        self,
        client: socket.socket,
        method: str,
        target: str,
        version: str,
        header_lines: List[str],
        remainder: bytes = b"",
    ) -> None:
        """Absolute-URI HTTP, with transparent replay on a failed exit."""
        ctx: GatewayContext = self.server.ctx  # type: ignore[attr-defined]
        parts = urlsplit(target)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https") or not parts.hostname:
            _send(client, 400, "bad absolute URL\n")
            return
        host = parts.hostname
        port = parts.port or (443 if scheme == "https" else 80)

        body, replayable = self._request_body(client, header_lines, remainder)
        attempts = ctx.retry.attempts if replayable else 1
        tried: Set[str] = set()
        last_error = ""
        last_response: Optional[bytes] = None

        for attempt in range(1, attempts + 1):
            proxy: Optional[upstream.Proxy] = None
            sock: Optional[socket.socket] = None
            if ctx.enabled:
                proxy = ctx.pick(host, tried)
            if proxy is not None:
                try:
                    if proxy.scheme in ("http", "https"):
                        sock = upstream.connect_proxy(proxy, ctx.connect_timeout)
                    else:
                        sock = upstream.tunnel(proxy, host, port, ctx.connect_timeout)
                    ctx.note_success(proxy)
                except upstream.UpstreamError as exc:
                    ctx.note_failure(proxy, str(exc))
                    ctx.count("errors")
                    last_error = str(exc)
                    tried.add(proxy.key)
                    continue
            elif not ctx.enabled or ctx.direct_fallback:
                try:
                    sock = socket.create_connection((host, port), timeout=ctx.connect_timeout)
                    ctx.count("direct")
                except OSError as exc:
                    last_error = str(exc)
                    continue
            else:
                break

            if proxy is not None and proxy.scheme in ("http", "https"):
                request_head = _compose(method, target, version, header_lines)
            else:
                request_head = _compose(
                    method, _origin_form(parts), version, _origin_headers(header_lines)
                )

            if not replayable:
                # Streaming body: one attempt only, those bytes are not ours.
                try:
                    sock.sendall(request_head)
                    if remainder:
                        sock.sendall(remainder)
                except OSError as exc:
                    sock.close()
                    ctx.count("errors")
                    if proxy is not None:
                        ctx.note_failure(proxy, classify(exc))
                    last_error = str(exc)
                    continue
                if proxy is not None:
                    ctx.count("proxied")
                    ctx.note_request(proxy)
                _relay(client, sock, idle_timeout=ctx.tunnel_lifetime or None)
                return

            try:
                sock.sendall(request_head)
                if body:
                    sock.sendall(body)
            except OSError as exc:
                sock.close()
                ctx.count("errors")
                if proxy is not None:
                    ctx.note_failure(proxy, f"write {classify(exc)}")
                    tried.add(proxy.key)
                last_error = str(exc)
                continue

            if proxy is not None:
                ctx.count("proxied")
                ctx.note_request(proxy)

            try:
                status, head, leftover = read_response_head(sock, ctx.head_timeout)
            except OSError as exc:
                sock.close()
                ctx.count("errors")
                if proxy is not None:
                    ctx.note_failure(proxy, classify(exc))
                    tried.add(proxy.key)
                last_error = str(exc)
                continue

            if not head:
                # The exit accepted the connection and closed without a byte.
                sock.close()
                ctx.count("errors")
                with ctx.lock:
                    ctx.stats["early_resets"] = ctx.stats.get("early_resets", 0) + 1
                if proxy is not None:
                    ctx.note_failure(proxy, "closed without response")
                    tried.add(proxy.key)
                last_error = "closed without response"
                continue

            if (
                status
                and ctx.retry.wants_status(status)
                and attempt < attempts
                and ctx.retry.may_replay(method, status)
            ):
                with ctx.lock:
                    ctx.stats["retries"] = ctx.stats.get("retries", 0) + 1
                    ctx.stats["replays"] = ctx.stats.get("replays", 0) + 1
                # Keep the response we are discarding: if every exit refuses,
                # the client gets the provider's real error, not a 502.
                last_response = head + leftover + _drain(sock)
                if proxy is not None:
                    if status in ctx.rotate_on_status:
                        ctx.note_status(proxy, status)
                    else:
                        ctx.note_failure(proxy, f"http {status}")
                sock.close()
                continue

            try:
                client.sendall(head)
                if leftover:
                    client.sendall(leftover)
            except OSError:
                sock.close()
                return
            _relay(client, sock, idle_timeout=ctx.tunnel_lifetime or None)
            return

        if last_response:
            try:
                client.sendall(last_response)
            except OSError:
                pass
            return
        detail = f": {last_error}" if last_error else ""
        _send(client, 502, f"no upstream exit available{detail}\n")


_refresh_lock = threading.Lock()


def _adopt_verified(ctx: "GatewayContext") -> int:
    """Take the batch another process just validated.

    Only one gateway may rebuild the pool at a time.  The others read the
    validator's JSON instead of repeating the sweep, so every app-spawned
    gateway rotates over the same fresh exits.
    """
    base = os.path.dirname(os.path.abspath(ctx.store.file_path))
    try:
        with open(os.path.join(base, "proxies_rotating.json"), "r", encoding="utf-8") as handle:
            meta = json.load(handle)
    except (OSError, ValueError):
        return 0
    entries = [
        item
        for item in meta.get("entries") or []
        if item.get("proxy") and item.get("egress_ip")
    ]
    return ctx.pool.seed(entries) if entries else 0


def refresh_pool(ctx: "GatewayContext") -> int:
    """Run one rebuild at a time.

    Two cycles share the chunk filenames under .pool_chunks and the three pool
    output files; overlapping runs fail with WinError 32 and return half a pool.
    """
    if not _refresh_lock.acquire(blocking=False):
        ctx.events.add("refresh", "refresh already running; skipped")
        return 0
    # The in-process lock does not cover a second gateway on the same config.
    base_dir = os.path.dirname(os.path.abspath(ctx.store.file_path))
    guard = None
    try:
        guard = open(os.path.join(base_dir, "refresh.lock"), "a+b")
        guard.seek(64)
        import msvcrt

        msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
    except (OSError, ImportError):
        if guard is not None:
            guard.close()
        _refresh_lock.release()
        adopted = _adopt_verified(ctx)
        ctx.events.add("refresh", f"another process is refreshing; adopted {adopted}")
        return 0
    try:
        return _refresh_pool_locked(ctx)
    finally:
        _refresh_lock.release()
        if guard is not None:
            try:
                guard.close()
            except OSError:
                pass


def _refresh_pool_locked(ctx: "GatewayContext") -> int:
    """Rebuild the exit file from the public feeds, keeping operator entries.

    The validator runs offline in eight chunks and only exits that answer an
    HTTPS probe with a real egress IP reach the pool. Lines the operator typed
    survive the rebuild; lines the previous refresh generated do not.
    """
    from pathlib import Path

    base = os.path.dirname(os.path.abspath(ctx.store.file_path))
    os.environ["SSANTEINF_POOL_DIR"] = base
    from .net import pool_refresh

    pool_refresh.BASE = Path(base)
    pool_refresh.OUT_TXT = Path(base) / "proxies_rotating.txt"
    pool_refresh.OUT_FAST = Path(base) / "proxies_rotating_fast.txt"
    pool_refresh.OUT_JSON = Path(base) / "proxies_rotating.json"
    pool_refresh.CHUNK_DIR = Path(base) / ".pool_chunks"

    previous = set()
    try:
        for line in pool_refresh.OUT_TXT.read_text("utf-8", "ignore").splitlines():
            text = line.strip()
            if text and not text.startswith("#"):
                previous.add(text)
    except OSError:
        previous = set()

    started = time.time()
    ctx.refresh_state = {"running": True, "started": started, "result": None}
    ctx.events.add("refresh", "pool refresh started")
    try:
        count = pool_refresh.cycle(pool_refresh.SOURCES)
    except Exception as exc:  # noqa: BLE001 - the route must answer
        ctx.refresh_state = {"running": False, "started": started, "finished": time.time(), "result": 0, "error": str(exc)}
        ctx.events.add("error", f"pool refresh failed: {exc}")
        raise

    entries = []
    try:
        meta = json.loads(pool_refresh.OUT_JSON.read_text("utf-8"))
        entries = [item for item in meta.get("entries") or [] if item.get("proxy")]
    except (OSError, ValueError):
        entries = []

    if not entries:
        ctx.refresh_state = {"running": False, "started": started, "finished": time.time(), "result": 0, "candidates": count}
        ctx.events.add("refresh", f"no verified exit in {count} candidates; pool unchanged")
        return 0

    operator = []
    try:
        with open(ctx.store.file_path, "r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                text = line.strip()
                if text == "# generated":
                    break
                if not text or text.startswith("#"):
                    continue
                if text in previous:
                    continue
                operator.append(text)
    except OSError:
        operator = []

    verified = []
    seen = set()
    for item in entries:
        url = str(item["proxy"])
        scheme = url.split("://", 1)[0].lower() if "://" in url else "http"
        if scheme in ("socks", "socks5h"):
            scheme = "socks5"
        if scheme not in ("http", "https", "socks5"):
            # socks4 is valid on the wire but not an exit this gateway speaks.
            continue
        if url in seen:
            continue
        seen.add(url)
        verified.append(url)

    # Keep the still-live entries from the previous batch.  Each cycle then
    # adds to the pool instead of replacing a working set with a smaller one.
    alive_old = [
        proxy.url
        for proxy, health in ctx.pool.candidates()
        if health.alive and health.checked_at is not None
    ]
    merged = list(verified)
    known = set(operator) | set(merged)
    for url in alive_old:
        if len(merged) >= 2000:
            break
        if url not in known:
            known.add(url)
            merged.append(url)

    header = (
        "# SSANTE INF exit pool - operator exits first, validated free exits after\n"
        "# operator\n"
    )
    body = header + "\n".join(operator) + "\n# generated\n" + "\n".join(merged) + "\n"
    tmp_path = ctx.store.file_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(body)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp_path, ctx.store.file_path)

    ctx.pool.replace(ctx.store.load())
    adopted = ctx.pool.seed(entries)
    exits = len({str(item.get("egress_ip")) for item in entries if item.get("egress_ip")})
    ctx.refresh_state = {
        "running": False,
        "started": started,
        "finished": time.time(),
        "result": len(verified),
        "candidates": count,
        "exits": exits,
    }
    ctx.events.add(
        "refresh",
        f"pool rebuilt: {len(verified)} verified, {exits} exits, "
        f"{len(operator)} kept, {adopted} seeded, {time.time() - started:.1f}s",
    )
    return len(verified)


class GatewayServer(socketserver.ThreadingTCPServer):
    # No SO_REUSEADDR.  With it on, a second gateway binds the same port, the
    # last binder wins, and the first becomes a process that is alive but never
    # accepts -- the app then sees ECONNREFUSED against a port it owns.
    allow_reuse_address = False
    daemon_threads = True

    def __init__(self, address: Tuple[str, int], context: GatewayContext) -> None:
        self.ctx = context
        super().__init__(address, _Handler)

    def handle_error(self, request, client_address) -> None:
        try:
            self.ctx.count("errors")
        except Exception:
            pass
