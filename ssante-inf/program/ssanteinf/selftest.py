"""Self-contained checks. Run: py -3 -m ssanteinf.selftest

No external network is touched; a mock exit is started in-process.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import socketserver
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler
from typing import Iterator, List, Tuple

from . import upstream
from .config import ExitStore, load_config, write_default_config
from .gateway import GatewayContext, GatewayServer
from .pool import ProxyPool
from .router import TunnelRouter

FAILS: List[str] = []
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(name: str, fn) -> None:
    try:
        fn()
    except AssertionError as exc:
        FAILS.append(name)
        print(f"FAIL {name}: {exc}")
    except Exception as exc:  # noqa: BLE001 - report and continue
        FAILS.append(name)
        print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    else:
        print(f"PASS {name}")


class _MockExitHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):
        pass

    def do_GET(self) -> None:
        body = b"mock-exit 198.51.100.7\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Mock-Exit", "yes")
        self.end_headers()
        self.wfile.write(body)

    def do_CONNECT(self) -> None:
        self.send_response_only(200, "Connection Established")
        self.end_headers()
        self.close_connection = True
        while True:
            try:
                data = self.connection.recv(4096)
            except OSError:
                break
            if not data:
                break
            try:
                self.connection.sendall(data)
            except OSError:
                break


class _MockExit(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _config(directory: str) -> Tuple[dict, ExitStore]:
    path = os.path.join(directory, "config.json")
    write_default_config(path)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "listen": "127.0.0.1:0",
                "rotation_seconds": 0.4,
                "tunnel_lifetime_seconds": 0.4,
                "strategy": "rotate",
                "proxies_file": "proxies.txt",
                "check_host": "api.ipify.org",
                "check_port": 443,
            },
            handle,
        )
    cfg = load_config(path, create=False)
    return cfg, ExitStore(cfg)


@contextlib.contextmanager
def _stack() -> Iterator[Tuple[_MockExit, GatewayContext, GatewayServer, ExitStore]]:
    directory = tempfile.mkdtemp(prefix="ssanteinf-test-")
    cfg, store = _config(directory)
    mock = _MockExit(("127.0.0.1", 0), _MockExitHandler)
    threading.Thread(target=mock.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    store.add(f"http://127.0.0.1:{mock.server_address[1]}")
    pool = ProxyPool(
        store.load(),
        interval=0.4,
        probe_enabled=False,
    )
    pool.start()
    router = TunnelRouter(pool, strategy="rotate")
    ctx = GatewayContext(
        pool,
        store,
        router=router,
        connect_timeout=2.0,
        head_timeout=2.0,
        tunnel_lifetime=0.4,
        enabled=True,
    )
    server = GatewayServer(("127.0.0.1", 0), ctx)
    ctx.proxy_endpoint = "%s:%s" % server.server_address
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        yield mock, ctx, server, store
    finally:
        server.shutdown()
        server.server_close()
        pool.stop()
        mock.shutdown()
        mock.server_close()


def test_parse() -> None:
    first = upstream.parse_proxy("203.0.113.10:3128")
    assert (first.scheme, first.host, first.port) == ("http", "203.0.113.10", 3128), first
    second = upstream.parse_proxy("socks5://alice:s3cret@proxy.example:1080")
    assert second.scheme == "socks5" and second.port == 1080, second
    assert second.requests_url().startswith("socks5h://alice:"), second.requests_url()
    assert "***" in second.masked_url and "s3cret" not in second.masked_url, second.masked_url
    bare = upstream.parse_proxy("proxy.example")
    assert bare.scheme == "http" and bare.port == 8080, bare
    for bad in ("", "ftp://x:1", "http://"):
        try:
            upstream.parse_proxy(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted bad exit {bad!r}")


def test_rotation() -> None:
    proxies = [upstream.parse_proxy(f"127.0.0.1:{9101 + i}") for i in range(3)]
    pool = ProxyPool(proxies, interval=0.15, probe_enabled=False)
    pool.start()
    try:
        start_count = pool.rotation_count
        seen = set()
        deadline = time.time() + 0.75
        while time.time() < deadline:
            seen.add(pool.current().key)
            time.sleep(0.05)
        assert len(seen) >= 2, seen
        assert pool.rotation_count - start_count >= 2, pool.rotation_count
    finally:
        pool.stop()


def test_router() -> None:
    proxies = [upstream.parse_proxy(f"127.0.0.1:{9201 + i}") for i in range(3)]
    pool = ProxyPool(proxies, interval=60, probe_enabled=False)
    router = TunnelRouter(pool, strategy="smart", sticky_seconds=60, rotate_on_status=(429,))
    first = router.pick("example.com", set())
    assert first is not None
    again = router.pick("example.com", set())
    assert again is not None and again.key == first.key, (first, again)
    router.note_status(first, 429)
    after = router.pick("example.com", set())
    assert after is not None, "router produced no exit after 429"
    assert after.key != first.key, (first, after)
    router.note_failure(after, "boom")
    health = pool.health_for(after)
    assert health is not None and health.alive is False, health


def test_store() -> None:
    directory = tempfile.mkdtemp(prefix="ssanteinf-store-")
    cfg, store = _config(directory)
    proxy = store.add("socks5://user:pass@exit.example:1080")
    assert store.add("socks5://user:pass@exit.example:1080").key == proxy.key
    loaded = store.load()
    assert any(item.key == proxy.key for item in loaded), loaded
    assert store.remove("socks5://user:pass@exit.example:1080") is True
    assert not any(item.key == proxy.key for item in store.load())
    assert store.remove("http://missing.example:8080") is False


def test_gateway_plain() -> None:
    with _stack() as (_mock, _ctx, server, _store):
        host, port = server.server_address
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": f"http://{host}:{port}"})
        )
        with opener.open("http://example.test/page", timeout=5) as response:
            body = response.read().decode("utf-8", "replace")
            assert response.status == 200, response.status
            assert "mock-exit" in body, body
            assert response.headers.get("X-Mock-Exit") == "yes"


def test_gateway_connect() -> None:
    with _stack() as (_mock, _ctx, server, _store):
        host, port = server.server_address
        client = socket.create_connection((host, port), timeout=5)
        try:
            client.sendall(b"CONNECT example.test:443 HTTP/1.1\r\nHost: example.test:443\r\n\r\n")
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = client.recv(4096)
                if not chunk:
                    raise AssertionError("gateway closed before CONNECT reply")
                head += chunk
            assert b"200" in head.split(b"\r\n", 1)[0], head
            client.sendall(b"ping")
            data = b""
            while len(data) < 4:
                chunk = client.recv(4 - len(data))
                if not chunk:
                    raise AssertionError("tunnel closed before echo")
                data += chunk
            assert data == b"ping", data
        finally:
            client.close()


def test_app_api() -> None:
    with _stack() as (_mock, _ctx, server, store):
        host, port = server.server_address
        with LOCAL.open(f"http://{host}:{port}/status", timeout=5) as response:
            state = json.loads(response.read().decode())
        assert state["app"] == "SSANTE INF", state
        assert state["enabled"] is True, state
        assert state["exits"], state

        request = urllib.request.Request(
            f"http://{host}:{port}/exits",
            data=json.dumps({"url": "http://127.0.0.1:65530"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with LOCAL.open(request, timeout=5) as response:
            assert response.status == 200
        assert "65530" in repr(store.load()), store.load()

        with LOCAL.open(f"http://{host}:{port}/", timeout=5) as response:
            page = response.read().decode()
        assert "SSANTE INF" in page and "Limit shield" in page, page[:200]


def test_rotation_seconds_api() -> None:
    with _stack() as (_mock, ctx, server, _store):
        host, port = server.server_address
        request = urllib.request.Request(
            f"http://{host}:{port}/config",
            data=json.dumps({"rotation_seconds": 7}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with LOCAL.open(request, timeout=5) as response:
            assert response.status == 200
        assert ctx.pool.interval == 7.0, ctx.pool.interval


def main() -> int:
    check("exit parsing", test_parse)
    check("timed rotation", test_rotation)
    check("smart router", test_router)
    check("exit store", test_store)
    check("gateway plain http", test_gateway_plain)
    check("gateway connect tunnel", test_gateway_connect)
    check("app api", test_app_api)
    check("settings api", test_rotation_seconds_api)
    if FAILS:
        print(f"\n{len(FAILS)} check(s) failed: {', '.join(FAILS)}")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
