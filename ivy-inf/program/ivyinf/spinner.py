"""Per-request client wrapper that draws a fresh exit from the pool."""

from __future__ import annotations

import urllib.error
import urllib.request
from typing import Dict, Optional, Tuple

from .pool import ProxyPool
from .upstream import Proxy

try:
    import requests as _requests
except ImportError:  # pragma: no cover - optional dependency
    _requests = None

try:
    import socks as _pysocks  # noqa: F401  (enables socks5 in requests)
    _HAS_PYSOCKS = True
except ImportError:  # pragma: no cover - optional dependency
    _HAS_PYSOCKS = False

__all__ = ["Spinner"]


class Spinner:
    def __init__(
        self,
        pool: ProxyPool,
        attempts: int = 3,
        timeout: float = 20.0,
        retry_statuses=(407, 429, 502, 503, 504),
    ) -> None:
        self.pool = pool
        self.attempts = max(1, int(attempts))
        self.timeout = float(timeout)
        self.retry_statuses = set(retry_statuses)

    def fetch(
        self,
        url: str,
        method: str = "GET",
        data: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, object]:
        """Perform one request through the best available exit."""
        last_error: Optional[BaseException] = None
        tried = set()
        for _ in range(self.attempts):
            proxy = self._next_proxy(tried)
            if proxy is None:
                break
            tried.add(proxy.key)
            try:
                status, body, response_headers = self._one(proxy, url, method, data, headers)
            except Exception as exc:
                last_error = exc
                self.pool.report_failure(proxy, str(exc))
                self.pool.rotate()
                continue
            if status in self.retry_statuses:
                last_error = RuntimeError(f"HTTP {status} from exit {proxy.masked_url}")
                self.pool.report_failure(proxy, f"HTTP {status}")
                self.pool.rotate()
                continue
            self.pool.report_success(proxy)
            return {
                "status": status,
                "body": body,
                "headers": response_headers,
                "proxy": proxy.key,
            }
        raise RuntimeError(f"all exit attempts failed: {last_error}")

    # -- internals ---------------------------------------------------------

    def _next_proxy(self, tried) -> Optional[Proxy]:
        proxy = self.pool.current()
        if proxy is not None and proxy.key not in tried:
            return proxy
        proxy = self.pool.rotate()
        if proxy is None or proxy.key in tried:
            return None
        return proxy

    def _one(
        self,
        proxy: Proxy,
        url: str,
        method: str,
        data: Optional[bytes],
        headers: Optional[Dict[str, str]],
    ) -> Tuple[int, bytes, Dict[str, str]]:
        if proxy.scheme == "socks5":
            if _requests is None or not _HAS_PYSOCKS:
                raise RuntimeError(
                    "socks5 exit needs requests with PySocks for the spinner; "
                    "use the gateway for socks exits"
                )
            response = _requests.request(
                method.upper(),
                url,
                data=data,
                headers=headers,
                proxies={"http": proxy.requests_url(), "https": proxy.requests_url()},
                timeout=self.timeout,
                allow_redirects=True,
            )
            return response.status_code, response.content, dict(response.headers)

        if _requests is not None:
            response = _requests.request(
                method.upper(),
                url,
                data=data,
                headers=headers,
                proxies={"http": proxy.url, "https": proxy.url},
                timeout=self.timeout,
                allow_redirects=True,
            )
            return response.status_code, response.content, dict(response.headers)

        handler = urllib.request.ProxyHandler({"http": proxy.url, "https": proxy.url})
        opener = urllib.request.build_opener(handler)
        request = urllib.request.Request(
            url, data=data, method=method.upper(), headers=headers or {}
        )
        try:
            with opener.open(request, timeout=self.timeout) as response:
                return (
                    getattr(response, "status", response.getcode()),
                    response.read(),
                    dict(response.headers),
                )
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), dict(exc.headers or {})
