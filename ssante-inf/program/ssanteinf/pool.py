"""Exit pool with timed rotation, health probes, and live replacement."""

from __future__ import annotations

import ipaddress
import re
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .upstream import Proxy, UpstreamError, parse_proxy, tunnel as default_tunnel

__all__ = ["ProxyPool", "Health"]

_IPV4_RE = re.compile(rb"(?:\d{1,3}\.){3}\d{1,3}")


@dataclass
class Health:
    alive: bool = True
    fails: int = 0
    dead_until: float = 0.0
    latency_ms: Optional[float] = None
    exit_ip: Optional[str] = None
    checked_at: Optional[float] = None
    last_error: Optional[str] = None
    attempts: int = 0
    successes: int = 0


EventHook = Optional[Callable[..., None]]


class ProxyPool:
    """Thread-safe rotating pool.

    ``interval`` is the rotation period in seconds (the ticket value: 5).
    ``probe_enabled=False`` suppresses the health thread; health then stays in
    its default "alive" state until a user of the pool reports a failure.
    """

    def __init__(
        self,
        proxies: Sequence[Proxy],
        interval: float = 5.0,
        probe_interval: float = 60.0,
        cooldown: float = 60.0,
        connect_timeout: float = 8.0,
        check_host: str = "api.ipify.org",
        check_port: int = 443,
        tunnel_fn: Callable[..., object] = default_tunnel,
        on_event: EventHook = None,
        probe_enabled: bool = True,
    ) -> None:
        self._proxies: List[Proxy] = list(proxies)
        self._health: List[Health] = [Health() for _ in self._proxies]
        self.interval = max(0.05, float(interval))
        self.probe_interval = max(5.0, float(probe_interval))
        self.cooldown = max(0.0, float(cooldown))
        self.connect_timeout = max(0.5, float(connect_timeout))
        self.check_host = check_host
        self.check_port = int(check_port)
        self.on_event = on_event
        self.probe_enabled = probe_enabled

        self._tunnel = tunnel_fn
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._threads: List[threading.Thread] = []
        self._idx = 0
        self.rotation_count = 0
        self.started_at = time.time()
        # Exit keys used in the last few picks. A short window spreads a burst
        # of requests over distinct addresses instead of revisiting the same
        # three exits that happen to sit first in the file.
        self._recent: List[str] = []

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        with self._lock:
            if self._threads:
                return
            rotation = threading.Thread(
                target=self._rotation_loop, name="pool-rotate", daemon=True
            )
            self._threads.append(rotation)
            if self.probe_enabled and self._proxies:
                health = threading.Thread(
                    target=self._health_loop, name="pool-health", daemon=True
                )
                self._threads.append(health)
            for thread in self._threads:
                thread.start()

    def stop(self) -> None:
        self._stop.set()
        for thread in list(self._threads):
            thread.join(timeout=2.0)
        with self._lock:
            self._threads.clear()

    def __len__(self) -> int:
        return len(self._proxies)

    def replace(self, proxies: Sequence[Proxy]) -> None:
        """Swap the exit list, keeping health and the active exit where possible."""
        with self._lock:
            active = self._proxies[self._idx].key if self._proxies else None
            old_health = {proxy.key: health for proxy, health in zip(self._proxies, self._health)}
            self._proxies = list(proxies)
            self._health = [old_health.get(proxy.key, Health()) for proxy in self._proxies]
            self._idx = 0
            if active:
                for index, proxy in enumerate(self._proxies):
                    if proxy.key == active:
                        self._idx = index
                        break
        self._emit("reload", count=len(proxies))

    # -- selection ---------------------------------------------------------

    def current(self) -> Optional[Proxy]:
        with self._lock:
            if not self._proxies:
                return None
            return self._proxies[self._idx]

    def rotate(self) -> Optional[Proxy]:
        """Advance to the next eligible exit.  Returns the new active exit.

        Exits used in the last few picks are skipped while any alternative
        exists, so a burst of requests fans out over distinct addresses.
        """
        with self._lock:
            count = len(self._proxies)
            if count == 0:
                return None
            now = time.monotonic()
            start = self._idx
            eligible: List[int] = []
            for step in range(1, count + 1):
                index = (start + step) % count
                health = self._health[index]
                # An exit that has never answered a probe is not an exit yet.
                if health.checked_at is None:
                    ok = not self.probe_enabled
                else:
                    # An exit that has never once answered is not worth a retry
                    # slot, even after its cooldown expires.
                    proven_bad = health.attempts >= 4 and health.successes == 0
                    ok = (health.alive or now >= health.dead_until) and not proven_bad
                if ok:
                    eligible.append(index)
            if not eligible:
                return self._proxies[start] if not self.probe_enabled else None
            chosen = None
            for index in eligible:
                if self._proxies[index].key not in self._recent:
                    chosen = index
                    break
            if chosen is None:
                # Every eligible exit is in the window: take the one used
                # longest ago, which is the first in the window order.
                order = {key: i for i, key in enumerate(self._recent)}
                chosen = min(eligible, key=lambda i: order.get(self._proxies[i].key, -1))
            if chosen != start:
                self._idx = chosen
                self.rotation_count += 1
                self._emit(
                    "rotate",
                    previous=self._proxies[start].key,
                    current=self._proxies[chosen].key,
                    count=self.rotation_count,
                )
            return self._proxies[chosen]

    def _note_recent(self, key: str, pool_size: int) -> None:
        window = max(4, min(32, pool_size // 2))
        self._recent.append(key)
        if len(self._recent) > window:
            del self._recent[: len(self._recent) - window]

    def note_used(self, proxy: Proxy) -> None:
        """Record that traffic actually left through this exit.

        Selection alone is not use: the rotation timer and rejected picks would
        otherwise fill the recency window with exits that carried nothing.
        """
        with self._lock:
            self._note_recent(proxy.key, len(self._proxies))

    def candidates(self) -> List[Tuple[Proxy, Health]]:
        with self._lock:
            return [(proxy, self._health[index]) for index, proxy in enumerate(self._proxies)]

    def health_for(self, proxy: Proxy) -> Optional[Health]:
        with self._lock:
            index = self._find(proxy)
            return self._health[index] if index is not None else None

    # -- health ------------------------------------------------------------

    def report_failure(self, proxy: Proxy, error: Optional[str] = None) -> None:
        with self._lock:
            index = self._find(proxy)
            if index is None:
                return
            health = self._health[index]
            health.fails += 1
            health.attempts += 1
            health.alive = False
            health.dead_until = time.monotonic() + self.cooldown
            health.last_error = error
        self._emit("proxy_fail", proxy=proxy.key, error=error)

    def report_success(self, proxy: Proxy) -> None:
        with self._lock:
            index = self._find(proxy)
            if index is None:
                return
            health = self._health[index]
            health.alive = True
            health.fails = 0
            health.attempts += 1
            health.successes += 1
            health.dead_until = 0.0
            health.last_error = None

    def probe_all(self, force: bool = False) -> List[Dict[str, object]]:
        """Probe every due exit in parallel; a 500-exit pool must not take an hour."""
        now = time.time()
        due: List[Proxy] = []
        with self._lock:
            for index, proxy in enumerate(self._proxies):
                checked = self._health[index].checked_at
                if not force and checked is not None and now - checked < self.probe_interval:
                    continue
                due.append(proxy)
        if not due or self._stop.is_set():
            return self.snapshot()["exits"]  # type: ignore[index]
        workers = min(32, len(due))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="pool-probe") as pool:
            list(pool.map(self._probe, due))
        return self.snapshot()["exits"]  # type: ignore[index]

    def seed(self, entries) -> int:
        """Adopt results from the offline validator: no re-probe before use."""
        by_key = {}
        for entry in entries or []:
            try:
                proxy = parse_proxy(str(entry.get("proxy", "")))
            except ValueError:
                continue
            by_key[proxy.key] = entry
        adopted = 0
        with self._lock:
            for index, proxy in enumerate(self._proxies):
                entry = by_key.get(proxy.key)
                if entry is None:
                    continue
                health = self._health[index]
                health.alive = True
                health.fails = 0
                health.dead_until = 0.0
                health.exit_ip = entry.get("egress_ip")
                latency = entry.get("latency_ms")
                health.latency_ms = float(latency) if latency is not None else None
                health.checked_at = time.time()
                health.last_error = None
                adopted += 1
        return adopted

    def probe_active(self) -> Optional[Dict[str, object]]:
        proxy = self.current()
        if proxy is None:
            return None
        self._probe(proxy)
        return self._row(proxy)

    def snapshot(self) -> Dict[str, object]:
        with self._lock:
            now = time.monotonic()
            rows: List[Dict[str, object]] = [
                self._row(proxy, now) for proxy in self._proxies
            ]
            current = self._proxies[self._idx] if self._proxies else None
            return {
                "rotation_seconds": self.interval,
                "rotation_count": self.rotation_count,
                "uptime_seconds": round(time.time() - self.started_at, 3),
                "current": current.masked_url if current else None,
                "current_key": current.key if current else None,
                "exits": rows,
            }

    # -- internals ---------------------------------------------------------

    def _row(self, proxy: Proxy, now: Optional[float] = None) -> Dict[str, object]:
        with self._lock:
            index = self._find(proxy)
            if index is None:
                return {}
            health = self._health[index]
            if now is None:
                now = time.monotonic()
            return {
                "proxy": proxy.masked_url,
                "scheme": proxy.scheme,
                "active": index == self._idx,
                "alive": bool(health.alive),
                "exit_ip": health.exit_ip,
                "latency_ms": health.latency_ms,
                "fails": health.fails,
                "cooldown_remaining": (
                    None if health.alive else round(max(0.0, health.dead_until - now), 1)
                ),
                "last_error": health.last_error,
                "checked_at": health.checked_at,
                "success_rate": (
                    round(health.successes / health.attempts, 3)
                    if health.attempts
                    else None
                ),
                "attempts": health.attempts,
            }

    def _find(self, proxy: Proxy) -> Optional[int]:
        for index, candidate in enumerate(self._proxies):
            if candidate.key == proxy.key:
                return index
        return None

    def _emit(self, kind: str, **fields: object) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(kind, **fields)
        except Exception:
            pass

    def _rotation_loop(self) -> None:
        next_at = time.monotonic() + self.interval
        while not self._stop.is_set():
            now = time.monotonic()
            if now >= next_at:
                self.rotate()
                next_at = now + self.interval
            remaining = max(0.01, min(0.2, next_at - time.monotonic()))
            self._stop.wait(remaining)

    def _health_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.probe_all()
            except Exception:
                pass
            self._stop.wait(self.probe_interval)

    def _probe(self, proxy: Proxy) -> None:
        started = time.monotonic()
        try:
            sock = self._tunnel(
                proxy, self.check_host, self.check_port, self.connect_timeout
            )
        except UpstreamError as exc:
            self._set_health(proxy, alive=False, error=str(exc))
            self._emit("probe_fail", proxy=proxy.key, error=str(exc))
            return

        latency = (time.monotonic() - started) * 1000.0
        exit_ip: Optional[str] = None
        error: Optional[str] = None
        try:
            if proxy.scheme != "https":
                sock.settimeout(self.connect_timeout)
                context = ssl.create_default_context()
                tls = context.wrap_socket(sock, server_hostname=self.check_host)
                request = (
                    f"GET / HTTP/1.1\r\nHost: {self.check_host}\r\n"
                    "User-Agent: ssanteinf/1.1\r\nAccept: */*\r\nConnection: close\r\n\r\n"
                )
                tls.sendall(request.encode("ascii"))
                data = bytearray()
                while len(data) < 65536:
                    chunk = tls.recv(4096)
                    if not chunk:
                        break
                    data.extend(chunk)
                body = bytes(data).split(b"\r\n\r\n", 1)[-1]
                match = _IPV4_RE.search(body)
                if match:
                    try:
                        exit_ip = str(ipaddress.ip_address(match.group(0).decode("ascii")))
                    except ValueError:
                        exit_ip = None
                try:
                    tls.close()
                except OSError:
                    pass
            else:
                sock.close()
        except (OSError, ssl.SSLError) as exc:
            error = f"probe read failed: {exc}"
            try:
                sock.close()
            except OSError:
                pass

        if error is not None or exit_ip is None:
            reason = error or "probe returned no exit ip"
            self._set_health(proxy, alive=False, error=reason)
            self._emit("probe_fail", proxy=proxy.key, error=reason)
            return
        self._set_health(
            proxy,
            alive=True,
            exit_ip=exit_ip,
            latency_ms=round(latency, 1),
            error=None,
        )
        self._emit("probe_ok", proxy=proxy.key, exit_ip=exit_ip)

    def _set_health(
        self,
        proxy: Proxy,
        *,
        alive: bool,
        exit_ip: Optional[str] = None,
        latency_ms: Optional[float] = None,
        error: Optional[str] = None,
    ) -> None:
        with self._lock:
            index = self._find(proxy)
            if index is None:
                return
            health = self._health[index]
            health.alive = alive
            health.checked_at = time.time()
            health.attempts += 1
            if alive:
                health.successes += 1
            if alive:
                health.exit_ip = exit_ip
                health.latency_ms = latency_ms
                health.last_error = error
                if error is None:
                    health.fails = 0
                    health.dead_until = 0.0
            else:
                health.fails += 1
                health.dead_until = time.monotonic() + self.cooldown
                health.last_error = error
