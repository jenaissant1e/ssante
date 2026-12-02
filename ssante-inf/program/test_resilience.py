#!/usr/bin/env python3
"""Behavioural tests for the gateway's retry / replay / limit layer.

Two fake exits on loopback answer with a scripted behaviour; the client talks
to the gateway. What matters is what the client sees.

    py test_resilience.py
"""
from __future__ import annotations

import os
import socket
import socketserver
import tempfile
import threading
import time

from ssanteinf.config import ExitStore
from ssanteinf.gateway import GatewayContext, GatewayServer
from ssanteinf.pool import ProxyPool
from ssanteinf.router import TunnelRouter
from ssanteinf.upstream import parse_proxy


class _Exit(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, mode, counts):
        self.mode = mode
        self.counts = counts
        super().__init__(("127.0.0.1", 0), _ExitHandler)


class _ExitHandler(socketserver.BaseRequestHandler):
    def handle(self):
        server: _Exit = self.server
        server.counts[server.mode] = server.counts.get(server.mode, 0) + 1
        sock = self.request
        sock.settimeout(3.0)
        try:
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = sock.recv(4096)
                if not chunk:
                    return
                head += chunk
        except OSError:
            return

        first = head.split(b"\r\n", 1)[0]
        is_connect = first.startswith(b"CONNECT")

        if server.mode == "reset":
            return
        if server.mode == "connect_reset":
            return
        if server.mode == "limit":
            body = b"FreeUsageLimitError"
            sock.sendall(b"HTTP/1.1 429 Too Many Requests\r\nContent-Length: " +
                         str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
            return
        if server.mode == "connect_ok" or is_connect:
            sock.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            try:
                while True:
                    data = sock.recv(4096)
                    if not data:
                        return
                    sock.sendall(b"echo:" + data)
            except OSError:
                return
        body = b"ok"
        sock.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n" + body)


def make_gateway(modes):
    counts = {}
    exits = []
    for mode in modes:
        server = _Exit(mode, counts)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        exits.append(("http://127.0.0.1:%d" % server.server_address[1], server))

    tmp = tempfile.mkdtemp(prefix="ssanteinf-test-")
    cfg = {
        "_config_path": os.path.join(tmp, "config.json"),
        "_base_dir": tmp,
        "proxies_file": "proxies.txt",
        "proxies": [],
    }
    store = ExitStore(cfg)
    proxies = [parse_proxy(url) for url, _ in exits]
    pool = ProxyPool(proxies, interval=0.05, probe_enabled=False)
    router = TunnelRouter(pool, strategy="rotate", sticky_seconds=0)
    ctx = GatewayContext(
        pool,
        store,
        router=router,
        connect_timeout=2.0,
        head_timeout=3.0,
        tunnel_lifetime=0.0,
        enabled=True,
        rotate_on_status=(429,),
        retry_attempts=4,
    )
    gateway = GatewayServer(("127.0.0.1", 0), ctx)
    threading.Thread(target=gateway.serve_forever, daemon=True).start()
    return gateway, counts, exits


def call(port):
    sock = socket.create_connection(("127.0.0.1", port), 5)
    sock.settimeout(6)
    sock.sendall(b"GET http://example.test/ HTTP/1.1\r\nHost: example.test\r\nConnection: close\r\n\r\n")
    data = b""
    while True:
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            break
        if not chunk:
            break
        data += chunk
    sock.close()
    head, _, body = data.partition(b"\r\n\r\n")
    try:
        status = int(head.split(b" ")[1])
    except (IndexError, ValueError):
        status = 0
    return status, body


def tunnel_call(port, payload=b"hello"):
    sock = socket.create_connection(("127.0.0.1", port), 5)
    sock.settimeout(6)
    sock.sendall(b"CONNECT example.test:443 HTTP/1.1\r\nHost: example.test:443\r\n\r\n")
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = sock.recv(1024)
        if not chunk:
            sock.close()
            return 0, b""
        head += chunk
    try:
        status = int(head.split(b" ")[1])
    except (IndexError, ValueError):
        status = 0
    time.sleep(0.25)
    try:
        sock.sendall(payload)
        data = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
    except OSError:
        data = b""
    sock.close()
    return status, data


def run(name, modes, func, expect_status, expect_body=None):
    gateway, counts, exits = make_gateway(modes)
    port = gateway.server_address[1]
    try:
        status, body = func(port)
    finally:
        gateway.shutdown()
        gateway.server_close()
        for _, server in exits:
            server.shutdown()
            server.server_close()
    ok = status == expect_status and (expect_body is None or expect_body in body)
    print("%-32s status=%s body=%-20r counts=%-28s %s"
          % (name, status, body[:18], counts, "PASS" if ok else "FAIL"))
    return ok


def main():
    results = [
        run("http: limit then good", ["ok", "limit"], call, 200, b"ok"),
        run("http: reset then good", ["ok", "reset"], call, 200, b"ok"),
        run("http: both limit", ["limit", "limit"], call, 429, b"FreeUsageLimitError"),
        run("http: reset then limit", ["reset", "limit"], call, 429, b"FreeUsageLimitError"),
        run("connect: reset then good", ["connect_ok", "connect_reset"], tunnel_call, 200, b"echo:hello"),
        run("connect: good exit", ["connect_ok"], tunnel_call, 200, b"echo:hello"),
    ]
    print()
    print("RESULT:", "PASS" if all(results) else "FAIL")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
