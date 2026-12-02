"""Tests for ssanteinf: parsing, pool eligibility, routing, gateway API.

Run from the program directory:

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import http.server
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import threading
import unittest
import urllib.request

from ssanteinf.cli import _warm_seed
from ssanteinf.config import load_config
from ssanteinf.gateway import GatewayContext, GatewayServer
from ssanteinf.pool import ProxyPool
from ssanteinf.router import TunnelRouter
from ssanteinf.upstream import parse_proxy, parse_proxy_lines
from urllib.parse import urlsplit


class ParsingTests(unittest.TestCase):
    def test_bare_host_port_defaults_to_http(self):
        proxy = parse_proxy("203.0.113.9:8080")
        self.assertEqual(proxy.scheme, "http")
        self.assertEqual(proxy.port, 8080)
        self.assertEqual(proxy.key, "http://203.0.113.9:8080")

    def test_socks5_scheme_and_auth(self):
        proxy = parse_proxy("socks5://user:pass@198.51.100.4:1080")
        self.assertEqual(proxy.scheme, "socks5")
        self.assertEqual(proxy.host, "198.51.100.4")
        self.assertIn("pass", proxy.url)
        self.assertNotIn("pass", proxy.masked_url)

    def test_dedupe_key_ignores_trailing_slash(self):
        first = parse_proxy("http://203.0.113.9:8080")
        second = parse_proxy("http://203.0.113.9:8080/")
        self.assertEqual(first.key, second.key)

    def test_utf8_bom_is_not_a_host(self):
        body = io.StringIO("\ufeff# operator\nhttp://203.0.113.7:8080\n")
        proxies = parse_proxy_lines(body)
        self.assertEqual(len(proxies), 1)
        self.assertEqual(proxies[0].host, "203.0.113.7")

    def test_lines_skip_socks4_and_garbage(self):
        body = io.StringIO(
            "# comment\n"
            "socks4://203.0.113.1:1080\n"
            "not a proxy\n"
            "http://203.0.113.2:3128\n"
            "\n"
            "socks5://203.0.113.3:1080\n"
        )
        proxies = parse_proxy_lines(body)
        self.assertEqual(len(proxies), 2)
        self.assertEqual([p.scheme for p in proxies], ["http", "socks5"])


class PoolTests(unittest.TestCase):
    def make_pool(self, count=6):
        proxies = [parse_proxy(f"http://127.0.0.1:{9000 + i}") for i in range(count)]
        pool = ProxyPool(proxies, probe_enabled=True, probe_interval=3600.0)
        return pool, proxies

    def seed_all(self, pool, proxies):
        entries = [
            {"proxy": proxy.url, "egress_ip": f"203.0.113.{i + 1}", "latency_ms": 120.0}
            for i, proxy in enumerate(proxies)
        ]
        return pool.seed(entries)

    def test_unprobed_exit_is_not_selectable(self):
        pool, _ = self.make_pool(4)
        self.assertIsNone(pool.rotate())

    def test_seeded_exit_is_selectable(self):
        pool, proxies = self.make_pool(4)
        self.assertEqual(self.seed_all(pool, proxies), 4)
        self.assertIsNotNone(pool.rotate())

    def test_recent_window_spreads_picks(self):
        pool, proxies = self.make_pool(8)
        self.seed_all(pool, proxies)
        picked = [pool.rotate().key for _ in range(6)]
        self.assertEqual(len(set(picked)), 6)

    def test_failed_exit_is_skipped_then_returns_after_cooldown(self):
        pool, proxies = self.make_pool(3)
        self.seed_all(pool, proxies)
        first = pool.rotate()
        pool.report_failure(first, "reset")
        for _ in range(6):
            self.assertNotEqual(pool.rotate().key, first.key)
        for proxy, health in pool.candidates():
            health.dead_until = 0.0
        seen = {pool.rotate().key for _ in range(6)}
        self.assertIn(first.key, seen)

    def test_never_working_exit_is_excluded(self):
        pool, proxies = self.make_pool(3)
        self.seed_all(pool, proxies)
        bad = proxies[0]
        for _ in range(4):
            pool.report_failure(bad, "down")
        for _proxy, health in pool.candidates():
            health.dead_until = 0.0
        picks = {pool.rotate().key for _ in range(9)}
        self.assertNotIn(bad.key, picks)
        pool._set_health(bad, alive=True, exit_ip="198.51.100.7", latency_ms=50.0)
        picks = {pool.rotate().key for _ in range(9)}
        self.assertIn(bad.key, picks)

    def test_rotate_returns_none_when_nothing_is_alive(self):
        pool, proxies = self.make_pool(3)
        self.seed_all(pool, proxies)
        for proxy in proxies:
            pool.report_failure(proxy, "down")
        self.assertIsNone(pool.rotate())

    def test_snapshot_exposes_success_rate(self):
        pool, proxies = self.make_pool(2)
        self.seed_all(pool, proxies)
        pool.report_success(proxies[0])
        pool.report_failure(proxies[0], "reset")
        row = next(r for r in pool.snapshot()["exits"] if r["fails"] == 1)
        self.assertEqual(row["attempts"], 2)
        self.assertEqual(row["success_rate"], 0.5)


class RouterTests(unittest.TestCase):
    def make_router(self):
        proxies = [parse_proxy(f"http://127.0.0.1:{9100 + i}") for i in range(3)]
        pool = ProxyPool(proxies, probe_enabled=True, probe_interval=3600.0)
        pool.seed([
            {"proxy": p.url, "egress_ip": f"203.0.113.{i + 1}", "latency_ms": 100.0}
            for i, p in enumerate(proxies)
        ])
        return TunnelRouter(pool, strategy="rotate", sticky_seconds=0.0), pool, proxies

    def test_rotate_strategy_returns_distinct_exits(self):
        router, _pool, proxies = self.make_router()
        picks = {router.pick("api.example", set()).key for _ in range(3)}
        self.assertEqual(len(picks), 3)

    def test_unprobed_pool_yields_no_pick(self):
        proxies = [parse_proxy("http://127.0.0.1:9200")]
        pool = ProxyPool(proxies, probe_enabled=True, probe_interval=3600.0)
        router = TunnelRouter(pool, strategy="rotate", sticky_seconds=0.0)
        self.assertIsNone(router.pick("api.example", set()))

    def test_cooling_exit_is_used_instead_of_none(self):
        router, _pool, proxies = self.make_router()
        for proxy in proxies:
            router.note_failure(proxy, "reset")
        pick = router.pick("api.example", set())
        self.assertIsNotNone(pick)
        self.assertIn(pick.key, {proxy.key for proxy in proxies})


class GatewayApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ssanteinf-test-")
        pool_file = os.path.join(self.tmp, "proxies.txt")
        with open(pool_file, "w", encoding="utf-8") as handle:
            handle.write(
                "# operator\n"
                "http://203.0.113.10:8080\n"
                "# generated\n"
                "http://203.0.113.11:8080\n"
                "http://203.0.113.12:8080\n"
            )
        config_path = os.path.join(self.tmp, "config.json")
        with open(config_path, "w", encoding="utf-8") as handle:
            json.dump({"proxies_file": pool_file, "strategy": "rotate"}, handle)
        cfg = load_config(config_path)
        store = type("Store", (), {"file_path": pool_file, "mtime": lambda self: 0.0, "load": lambda self: []})()
        from ssanteinf.pool import ProxyPool as _Pool
        with open(pool_file, encoding="utf-8") as handle:
            proxies = parse_proxy_lines(handle)
        self.pool = _Pool(proxies, probe_enabled=False)
        self.pool.seed([
            {"proxy": "http://203.0.113.11:8080", "egress_ip": "198.51.100.1", "latency_ms": 90.0},
            {"proxy": "http://203.0.113.12:8080", "egress_ip": "198.51.100.2", "latency_ms": 95.0},
        ])
        # One dead exit so alive and total are not the same number.
        self.pool.report_failure(parse_proxy("http://203.0.113.10:8080"), "test")
        self.ctx = GatewayContext(self.pool, store, strategy="rotate", sticky_seconds=0.0)
        self.server = GatewayServer(("127.0.0.1", 0), self.ctx)
        self.ctx.proxy_endpoint = "127.0.0.1:%d" % self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def get(self, path):
        base = "http://127.0.0.1:%d" % self.server.server_address[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(base + path, timeout=5) as response:
            return response.read().decode()

    def test_healthz_reports_pool_size(self):
        payload = json.loads(self.get("/healthz"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["exits"], 3)
        self.assertEqual(payload["alive"], 2)

    def test_metrics_exposes_counters(self):
        body = self.get("/metrics")
        self.assertIn("ssanteinf_up 1", body)
        self.assertIn("ssanteinf_exits 3", body)
        self.assertIn("ssanteinf_exits_alive 2", body)

    def test_status_carries_refresh_slot(self):
        payload = json.loads(self.get("/status"))
        self.assertIn("refresh", payload)
        self.assertIn("exits", payload)


class _OriginHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"origin-ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _FakeHttpProxy(threading.Thread):
    """Minimal absolute-form HTTP proxy: connect to the target and relay."""

    def __init__(self):
        super().__init__(daemon=True)
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self.requests = 0

    def run(self):
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                data += chunk
            head = data.split(b"\r\n\r\n", 1)[0].decode("latin-1")
            method, target, _version = head.split("\r\n", 1)[0].split(" ")
            if method != "GET":
                conn.close()
                return
            self.requests += 1
            parts = urlsplit(target)
            upstream = socket.create_connection((parts.hostname, parts.port or 80), timeout=5)
            path = parts.path or "/"
            if parts.query:
                path += "?" + parts.query
            request = (
                "GET " + path + " HTTP/1.1\r\nHost: " + parts.netloc + "\r\n"
                "Connection: close\r\n\r\n"
            )
            upstream.sendall(request.encode())
            while True:
                chunk = upstream.recv(4096)
                if not chunk:
                    break
                conn.sendall(chunk)
            upstream.close()
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def shutdown(self):
        try:
            self._sock.close()
        except OSError:
            pass


class TunnelTests(unittest.TestCase):
    """The data path: gateway -> exit -> origin, over a real socket."""

    def setUp(self):
        self.origin = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _OriginHandler)
        self.origin_port = self.origin.server_address[1]
        threading.Thread(target=self.origin.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

        self.exit = _FakeHttpProxy()
        self.exit.start()

        pool = ProxyPool([parse_proxy("http://127.0.0.1:%d" % self.exit.port)], probe_enabled=False)
        pool.seed([{"proxy": "http://127.0.0.1:%d" % self.exit.port,
                    "egress_ip": "198.51.100.9", "latency_ms": 12.0}])
        store = type("Store", (), {"file_path": os.path.join(tempfile.mkdtemp(), "p.txt"),
                                   "mtime": lambda self: 0.0, "load": lambda self: []})()
        self.ctx = GatewayContext(pool, store, strategy="rotate", sticky_seconds=0.0)
        self.server = GatewayServer(("127.0.0.1", 0), self.ctx)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.origin.shutdown()
        self.exit.shutdown()

    def test_absolute_uri_is_forwarded_through_the_exit(self):
        client = socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=10)
        target = "http://127.0.0.1:%d/check" % self.origin_port
        request = (
            "GET " + target + " HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
            "Connection: close\r\n\r\n" % self.origin_port
        )
        client.sendall(request.encode())
        data = b""
        while True:
            chunk = client.recv(4096)
            if not chunk:
                break
            data += chunk
        client.close()
        self.assertIn(b"200", data.split(b"\r\n", 1)[0])
        self.assertIn(b"origin-ok", data)
        self.assertEqual(self.exit.requests, 1)

    def test_exit_failure_is_retried_then_502(self):
        self.exit.shutdown()
        client = socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=20)
        target = "http://127.0.0.1:%d/check" % self.origin_port
        request = (
            "GET " + target + " HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
            "Connection: close\r\n\r\n" % self.origin_port
        )
        client.sendall(request.encode())
        data = client.recv(4096)
        client.close()
        self.assertTrue(data.startswith(b"HTTP/1."))
        self.assertIn(b"502", data.split(b"\r\n", 1)[0])


class WarmSeedTests(unittest.TestCase):
    def make_store(self, age_seconds=0):
        tmp = tempfile.mkdtemp(prefix="ssanteinf-warm-")
        pool_file = os.path.join(tmp, "proxies.txt")
        with open(pool_file, "w", encoding="utf-8") as handle:
            handle.write("# empty\n")
        meta = {
            "generated_at": "2026-12-02T00:00:00Z",
            "entries": [
                {"proxy": "http://203.0.113.1:8080", "egress_ip": "198.51.100.1", "latency_ms": 80.0},
                {"proxy": "http://203.0.113.2:8080", "egress_ip": None},
            ],
        }
        meta_path = os.path.join(tmp, "proxies_rotating.json")
        with open(meta_path, "w", encoding="utf-8") as handle:
            json.dump(meta, handle)
        if age_seconds:
            stamp = time.time() - age_seconds
            os.utime(meta_path, (stamp, stamp))
        return type("Store", (), {"file_path": pool_file})()

    def test_recent_batch_is_adopted(self):
        entries = _warm_seed(self.make_store())
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["proxy"], "http://203.0.113.1:8080")

    def test_stale_batch_is_ignored(self):
        self.assertEqual(_warm_seed(self.make_store(age_seconds=7200)), [])


class GatewayProcessTests(unittest.TestCase):
    """The app starts a replacement before it stops the old daemon."""

    def _free_port(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            return probe.getsockname()[1]

    def _wait(self, port, seconds=20):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.time() + seconds
        last = None
        while time.time() < deadline:
            try:
                data = json.loads(opener.open(f"http://127.0.0.1:{port}/healthz", timeout=1).read())
                if data.get("ok"):
                    return data
            except Exception as exc:  # noqa: BLE001 - poll until the socket is up
                last = exc
            time.sleep(0.2)
        raise AssertionError(f"gateway on {port} never answered: {last}")

    def test_second_gateway_survives_the_first(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        work = tempfile.mkdtemp(prefix="ssanteinf-proc-")
        config_path = os.path.join(work, "config.json")
        pool_path = os.path.join(work, "proxies.txt")
        with open(pool_path, "w", encoding="utf-8") as handle:
            handle.write("# empty\n")
        with open(config_path, "w", encoding="utf-8") as handle:
            json.dump({"listen": "127.0.0.1:0", "proxies_file": pool_path}, handle)

        ports = [self._free_port(), self._free_port()]
        procs = []
        try:
            for port in ports:
                procs.append(
                    subprocess.Popen(
                        [
                            sys.executable,
                            "-m",
                            "ssanteinf",
                            "gateway",
                            "--config",
                            config_path,
                            "--listen",
                            f"127.0.0.1:{port}",
                        ],
                        cwd=root,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                )
            self._wait(ports[0])
            self._wait(ports[1])
            procs[0].terminate()
            procs[0].wait(timeout=10)
            time.sleep(0.5)
            self._wait(ports[1], seconds=5)
        finally:
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()


if __name__ == "__main__":
    unittest.main()
