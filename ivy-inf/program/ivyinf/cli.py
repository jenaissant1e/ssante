"""Command line for IVY INF: gateway, app window, exits, checks."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from typing import Dict, List, Optional, Tuple

from . import __version__
from .config import DEFAULTS, ExitStore, default_config_path, load_config, write_default_config
from .gateway import GatewayContext, GatewayServer
from .pool import ProxyPool
from .router import TunnelRouter
from .spinner import Spinner

LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _warn(message: str) -> None:
    print(f"[ivyinf] {message}", file=sys.stderr)


def parse_listen(value: str) -> Tuple[str, int]:
    host, _, port_text = value.rpartition(":")
    if not host:
        raise SystemExit(f"bad listen address: {value}")
    try:
        port = int(port_text)
    except ValueError as exc:
        raise SystemExit(f"bad listen port: {value}") from exc
    return host, port


def build_pool(cfg: Dict[str, object], probe_enabled: bool = True) -> ProxyPool:
    return ProxyPool(
        cfg["_proxies"],  # type: ignore[arg-type]
        interval=float(cfg["rotation_seconds"]),
        probe_interval=float(cfg["health_check_seconds"]),
        cooldown=float(cfg["dead_cooldown_seconds"]),
        connect_timeout=float(cfg["connect_timeout_seconds"]),
        check_host=str(cfg["check_host"]),
        check_port=int(cfg["check_port"]),
        on_event=None,
        probe_enabled=probe_enabled,
    )


def _gateway_running(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.6) as sock:
            sock.sendall(f"GET /healthz HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n".encode())
            data = sock.recv(200)
        return b"200" in data.split(b"\r\n", 1)[0]
    except OSError:
        return False


def _app_url(host: str, port: int) -> str:
    display = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    return f"http://{display}:{port}/"


def open_app_window(url: str) -> bool:
    """Open the dashboard as a standalone window when Edge/Chrome is present."""
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for candidate in candidates:
        if not candidate or not os.path.exists(candidate):
            continue
        try:
            subprocess.Popen(
                [
                    candidate,
                    f"--app={url}",
                    "--window-size=1280,880",
                    "--no-first-run",
                    "--disable-features=Translate",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            continue
    webbrowser.open(url)
    return False


def serve(cfg: Dict[str, object], listen_override: Optional[str], open_window: bool) -> int:
    listen = listen_override or str(cfg["listen"])
    host, port = parse_listen(listen)

    if open_window and _gateway_running(host, port):
        print(f"[ivyinf] gateway already running at {host}:{port}")
        open_app_window(_app_url(host, port))
        return 0

    store = ExitStore(cfg)
    pool = build_pool(cfg)
    router = TunnelRouter(
        pool,
        strategy=str(cfg["strategy"]),
        sticky_seconds=float(cfg["sticky_seconds"]),
        rotate_on_status=cfg.get("rotate_on_status") or (429,),
    )
    ctx = GatewayContext(
        pool,
        store,
        router=router,
        connect_timeout=float(cfg["connect_timeout_seconds"]),
        head_timeout=float(cfg["client_head_timeout_seconds"]),
        tunnel_lifetime=float(cfg["tunnel_lifetime_seconds"]),
        direct_fallback=bool(cfg["direct_fallback"]),
        enabled=bool(cfg["enabled"]),
        smart_tunneling=bool(cfg["smart_tunneling"]),
        strategy=str(cfg["strategy"]),
        sticky_seconds=float(cfg["sticky_seconds"]),
        rotate_on_status=cfg.get("rotate_on_status") or (429,),
        version=__version__,
    )
    server = GatewayServer((host, port), ctx)
    bound_host, bound_port = server.server_address
    ctx.proxy_endpoint = f"{bound_host}:{bound_port}"
    pool.start()
    ctx.start_watcher()

    print(f"[ivyinf] IVY INF {__version__}")
    print(f"[ivyinf] app and proxy listening on {bound_host}:{bound_port}")
    print(f"[ivyinf] exits={len(pool)} rotation={pool.interval:g}s strategy={router.strategy} "
          f"lifetime={ctx.tunnel_lifetime:g}s")
    print(f"[ivyinf] pool file: {store.file_path}")
    if bool(cfg["direct_fallback"]):
        print("[ivyinf] direct fallback on")
    if open_window:
        open_app_window(_app_url(bound_host, bound_port))
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("[ivyinf] stopping")
    finally:
        pool.stop()
        server.shutdown()
        server.server_close()
    return 0


def _local_json(host: str, port: int, path: str, method: str = "GET", payload: Optional[object] = None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        f"http://{host}:{port}{path}", data=data, method=method, headers=headers
    )
    with LOCAL_OPENER.open(request, timeout=6) as response:
        return json.loads(response.read().decode())


def cmd_gateway(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    return serve(cfg, args.listen, open_window=False)


def cmd_ui(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    return serve(cfg, args.listen, open_window=True)


def cmd_check(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if not cfg["_proxies"]:
        raise SystemExit("no exits configured; add one to proxies.txt or config.json")
    pool = build_pool(cfg, probe_enabled=False)
    rows = pool.probe_all(force=True)
    if args.json:
        print(json.dumps(pool.snapshot(), indent=2))
        return 0
    header = f"{'exit':44} {'alive':5} {'exit_ip':15} {'latency_ms':10} error"
    print(header)
    print("-" * len(header))
    for row in rows:
        print(
            f"{str(row['proxy']):44} "
            f"{'yes' if row['alive'] else 'no':5} "
            f"{str(row['exit_ip'] or '-'):15} "
            f"{str(row['latency_ms'] if row['latency_ms'] is not None else '-'):10} "
            f"{row['last_error'] or ''}"
        )
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if not cfg["_proxies"]:
        raise SystemExit("no exits configured; add one to proxies.txt or config.json")
    pool = build_pool(cfg)
    pool.start()
    client = Spinner(
        pool,
        attempts=int(cfg["fetch_attempts"]),
        timeout=float(cfg["fetch_timeout_seconds"]),
    )
    try:
        for index in range(max(1, args.count)):
            if index:
                time.sleep(pool.interval)
            try:
                result = client.fetch(args.url)
            except Exception as exc:
                print(f"req={index + 1} failed: {exc}")
                continue
            body = result["body"]
            text = body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)
            text = text.strip().replace("\n", " ")[:120]
            print(f"req={index + 1} status={result['status']} exit={result['proxy']} body={text}")
    finally:
        pool.stop()
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    host, port = parse_listen(str(cfg["listen"]))
    try:
        state = _local_json(host, port, "/status")
    except Exception as exc:
        raise SystemExit(f"gateway is not reachable at {host}:{port}: {exc}")
    print(f"IVY INF {state.get('version')}  uptime {state.get('uptime_seconds')}s")
    print(f"enabled={state.get('enabled')} strategy={state.get('strategy')} rotation={state.get('rotation_seconds')}s")
    print(f"current={state.get('current')} ip={state.get('active_exit_ip')} latency={state.get('active_latency_ms')}ms")
    print(f"exits={len(state.get('exits') or [])} rotations={state.get('rotation_count')} stats={state.get('stats')}")
    return 0


def _poke(args: argparse.Namespace, method: str, path: str, payload: object) -> None:
    cfg = load_config(args.config)
    host, port = parse_listen(str(cfg["listen"]))
    if not _gateway_running(host, port):
        return
    try:
        _local_json(host, port, path, method, payload)
        print(f"[ivyinf] running gateway updated via {path}")
    except Exception as exc:
        _warn(f"gateway update failed: {exc}")


def cmd_add(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    store = ExitStore(cfg)
    try:
        proxy = store.add(args.url)
    except ValueError as exc:
        raise SystemExit(str(exc))
    print(f"[ivyinf] added {proxy.masked_url}")
    _poke(args, "POST", "/exits", {"url": args.url})
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    store = ExitStore(cfg)
    removed = store.remove(args.url)
    print(f"[ivyinf] {'removed' if removed else 'not found'}: {args.url}")
    _poke(args, "DELETE", "/exits", {"url": args.url})
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    path = args.config or default_config_path()
    write_default_config(path)
    print(f"[ivyinf] config: {path}")
    print(f"[ivyinf] exits:  {os.path.join(os.path.dirname(path), 'proxies.txt')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=None, help="path to config.json")
    parser = argparse.ArgumentParser(
        prog="ivyinf",
        description="IVY INF: rotating exit gateway with smart tunneling and a local app.",
    )
    parser.add_argument("--config", dest="config_global", default=None)
    parser.add_argument("--version", action="version", version=f"IVY INF {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    gateway_parser = sub.add_parser("gateway", parents=[common], help="run the proxy and app server")
    gateway_parser.add_argument("--listen", default=None, help="host:port override")
    gateway_parser.set_defaults(func=cmd_gateway)

    ui_parser = sub.add_parser("ui", parents=[common], help="run the gateway and open the app window")
    ui_parser.add_argument("--listen", default=None, help="host:port override")
    ui_parser.set_defaults(func=cmd_ui)

    check_parser = sub.add_parser("check", parents=[common], help="probe every exit once")
    check_parser.add_argument("--json", action="store_true")
    check_parser.set_defaults(func=cmd_check)

    fetch_parser = sub.add_parser("fetch", parents=[common], help="request a URL through rotating exits")
    fetch_parser.add_argument("url")
    fetch_parser.add_argument("--count", type=int, default=1)
    fetch_parser.set_defaults(func=cmd_fetch)

    status_parser = sub.add_parser("status", parents=[common], help="read the running gateway state")
    status_parser.set_defaults(func=cmd_status)

    add_parser = sub.add_parser("add", parents=[common], help="add an exit and update a running gateway")
    add_parser.add_argument("url")
    add_parser.set_defaults(func=cmd_add)

    remove_parser = sub.add_parser("remove", parents=[common], help="remove an exit")
    remove_parser.add_argument("url")
    remove_parser.set_defaults(func=cmd_remove)

    init_parser = sub.add_parser("init", parents=[common], help="write a default config and exit file")
    init_parser.set_defaults(func=cmd_init)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "config", None) is None:
        args.config = args.config_global
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
