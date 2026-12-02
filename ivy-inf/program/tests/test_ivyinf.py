"""Tests for ivyinf: parsing, pool eligibility, routing, gateway API.

Run from the program directory:

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import unittest
import urllib.request

from ivyinf.config import load_config
from ivyinf.gateway import GatewayContext, GatewayServer
from ivyinf.pool import ProxyPool
from ivyinf.router import TunnelRouter
from ivyinf.upstream import parse_proxy, parse_proxy_lines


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
        self.tmp = tempfile.mkdtemp(prefix="ivyinf-test-")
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
        from ivyinf.pool import ProxyPool as _Pool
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
        self.assertIn("ivyinf_up 1", body)
        self.assertIn("ivyinf_exits 3", body)
        self.assertIn("ivyinf_exits_alive 2", body)

    def test_status_carries_refresh_slot(self):
        payload = json.loads(self.get("/status"))
        self.assertIn("refresh", payload)
        self.assertIn("exits", payload)


if __name__ == "__main__":
    unittest.main()
