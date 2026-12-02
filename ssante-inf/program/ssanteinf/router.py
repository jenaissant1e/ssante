"""Smart tunnel selection.

The pool rotates on its own timer (5 s by default).  The router sits between the
gateway and the pool and adds four rules on top:

* a dead or cooling exit is never chosen;
* ``smart`` prefers the current exit unless another healthy exit is materially
  faster, so rotation still happens but a broken exit is skipped early;
* ``sticky`` pins a destination host to one exit for ``sticky_seconds``;
* a configured response status (429 by default) forces an immediate rotation,
  which is what the OpenCode free-limit path calls.
"""

from __future__ import annotations

import threading
import time
from typing import Dict, Optional, Sequence, Set

from .pool import Health, ProxyPool
from .upstream import Proxy

__all__ = ["TunnelRouter"]

STRATEGIES = ("smart", "rotate", "sticky")


class TunnelRouter:
    def __init__(
        self,
        pool: ProxyPool,
        strategy: str = "smart",
        sticky_seconds: float = 60.0,
        rotate_on_status: Sequence[int] = (429,),
    ) -> None:
        self.pool = pool
        self.strategy = strategy if strategy in STRATEGIES else "smart"
        self.sticky_seconds = max(0.0, float(sticky_seconds))
        self.rotate_on_status = {int(status) for status in rotate_on_status}
        self._lock = threading.RLock()
        self._sticky: Dict[str, tuple[str, float]] = {}
        self.rotation_reason: Optional[str] = None

    # -- selection ---------------------------------------------------------

    def pick(self, host: str, tried: Set[str]) -> Optional[Proxy]:
        with self._lock:
            now = time.monotonic()
            if self.strategy == "rotate":
                # One exit per tunnel. A long-lived pinned exit would keep the
                # same public address for every request in the session, which
                # is exactly what the free-limit wall keys on.
                for _ in range(max(len(self.pool), 1)):
                    candidate = self.pool.rotate()
                    if candidate is None:
                        break
                    if candidate.key not in tried and self._usable(candidate, now):
                        return candidate
                # Nothing healthy: a cooling exit still beats a 502.
                return self._fallback(tried)
            if self.strategy == "sticky":
                pinned = self._pinned(host, now, tried)
                if pinned is not None:
                    return pinned

            current = self.pool.current()
            if current is not None and current.key not in tried and self._usable(current, now):
                if self.strategy == "smart":
                    best = self._fastest(tried, now)
                    if best is not None and self._worth_switching(current, best, now):
                        self._pin(host, best, now)
                        return best
                self._pin(host, current, now)
                return current

            candidate = self._next(tried, now)
            if candidate is None:
                return None
            self._pin(host, candidate, now)
            return candidate

    def rotate(self, reason: str = "manual") -> Optional[Proxy]:
        with self._lock:
            self._sticky.clear()
            self.rotation_reason = reason
            return self.pool.rotate()

    def note_status(self, proxy: Proxy, status: int) -> None:
        if status in self.rotate_on_status:
            self.rotate(f"http {status} from {proxy.key}")

    def note_failure(self, proxy: Proxy, error: Optional[str] = None) -> None:
        with self._lock:
            self.pool.report_failure(proxy, error)
            stale = [host for host, (key, _) in self._sticky.items() if key == proxy.key]
            for host in stale:
                self._sticky.pop(host, None)

    def note_success(self, proxy: Proxy) -> None:
        self.pool.report_success(proxy)

    def sticky_hosts(self) -> int:
        with self._lock:
            return len(self._sticky)

    # -- internals ---------------------------------------------------------

    def _usable(self, proxy: Proxy, now: float) -> bool:
        health = self.pool.health_for(proxy)
        if health is None:
            return False
        if health.checked_at is None:
            # Unprobed exits are not exits while the health thread runs.
            return not self.pool.probe_enabled
        return health.alive or now >= health.dead_until

    def _pinned(self, host: str, now: float, tried: Set[str]) -> Optional[Proxy]:
        entry = self._sticky.get(host)
        if entry is None:
            return None
        key, expires_at = entry
        if expires_at <= now or key in tried:
            self._sticky.pop(host, None)
            return None
        for proxy, _health in self.pool.candidates():
            if proxy.key == key and self._usable(proxy, now):
                return proxy
        self._sticky.pop(host, None)
        return None

    def _pin(self, host: str, proxy: Proxy, now: float) -> None:
        if self.sticky_seconds <= 0:
            return
        self._sticky[host] = (proxy.key, now + self.sticky_seconds)

    def _fastest(self, tried: Set[str], now: float) -> Optional[Proxy]:
        best_proxy: Optional[Proxy] = None
        best_score = float("inf")
        for proxy, health in self.pool.candidates():
            if proxy.key in tried or not self._usable(proxy, now):
                continue
            score = self._score(health)
            if score < best_score:
                best_score = score
                best_proxy = proxy
        return best_proxy

    def _next(self, tried: Set[str], now: float) -> Optional[Proxy]:
        count = max(len(self.pool), 1)
        for _ in range(count):
            candidate = self.pool.rotate()
            if candidate is None:
                break
            if candidate.key not in tried and self._usable(candidate, now):
                return candidate
        return self._fallback(tried)

    def _fallback(self, tried: Set[str]) -> Optional[Proxy]:
        """Last resort: any exit not already tried, cooling or not."""
        for proxy, health in self.pool.candidates():
            if proxy.key in tried:
                continue
            if health.checked_at is None and self.pool.probe_enabled:
                continue
            return proxy
        return None

    def _score(self, health: Health) -> float:
        latency = health.latency_ms if health.latency_ms is not None else 900.0
        rate = (health.successes / health.attempts) if health.attempts else 1.0
        return (
            latency
            + health.fails * 750.0
            + (1.0 - rate) * 4000.0
            + (250.0 if not health.alive else 0.0)
        )

    def _worth_switching(self, current: Proxy, best: Proxy, now: float) -> bool:
        if best.key == current.key:
            return False
        current_health = self.pool.health_for(current)
        best_health = self.pool.health_for(best)
        if current_health is None or best_health is None:
            return False
        if not current_health.alive:
            return True
        if current_health.latency_ms is None:
            return False
        if best_health.latency_ms is None:
            return False
        return best_health.latency_ms + 150.0 < current_health.latency_ms
