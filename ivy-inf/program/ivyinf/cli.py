"""Command line for IVY INF: gateway, app window, exits, checks."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import socketserver
import subprocess
import re
import sys
import threading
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


def _warm_seed(store: "ExitStore") -> list:
    """Adopt the last validated batch so a restart starts with live exits.

    The validator writes proxies_rotating.json next to the pool file with the
    egress IP and latency of every exit it accepted.  Seeding from it means the
    first request after a launch does not wait for a probe sweep.
    """
    base = os.path.dirname(os.path.abspath(store.file_path))
    meta_path = os.path.join(base, "proxies_rotating.json")
    try:
        if time.time() - os.path.getmtime(meta_path) > 3600:
            return []
        with open(meta_path, "r", encoding="utf-8") as handle:
            meta = json.load(handle)
    except (OSError, ValueError):
        return []
    entries = meta.get("entries") or []
    return [
        entry
        for entry in entries
        if entry.get("proxy") and entry.get("egress_ip")
    ]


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


def _exit_now(code: int = 0) -> int:
    """Leave without waiting for threads that were never started."""
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(code)
    return code


def _instance_lock(store: "ExitStore", address: Tuple[str, int]):
    """One gateway per config directory, enforced by an OS file lock.

    The desktop app can spawn a second gateway while the first is still alive;
    both bind under SO_REUSEADDR and then fight over the pool files.  The first
    process writes its listen address into the lock file; a second process reads
    it and serves as a relay, so the port the app was handed still answers.
    """
    base = os.path.dirname(os.path.abspath(store.file_path))
    path = os.path.join(base, "gateway.lock")
    live_path = os.path.join(base, "gateway.live")
    handle = open(path, "a+b")
    try:
        import msvcrt

        # Lock a byte past any content so the file stays readable elsewhere.
        handle.seek(64)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except (OSError, ImportError):
        handle.close()
        live = ""
        try:
            with open(live_path, "rb") as reader:
                live = reader.read(64).decode("ascii", "ignore").strip()
        except OSError:
            live = ""
        return None, live or None
    try:
        tmp = live_path + ".tmp"
        with open(tmp, "w", encoding="ascii") as writer:
            writer.write(f"{address[0]}:{address[1]}")
        os.replace(tmp, live_path)
    except OSError:
        pass
    return handle, None


def _relay(host: str, port: int, live: str) -> int:
    """Serve the address the app asked for by forwarding to the live gateway."""
    target_host, target_port = parse_listen(live)

    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            try:
                upstream = socket.create_connection((target_host, target_port), timeout=5.0)
            except OSError:
                return
            client = self.request

            def pump(source, sink) -> None:
                try:
                    while True:
                        chunk = source.recv(65536)
                        if not chunk:
                            break
                        sink.sendall(chunk)
                except OSError:
                    pass
                finally:
                    try:
                        sink.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass

            worker = threading.Thread(target=pump, args=(client, upstream), daemon=True)
            worker.start()
            pump(upstream, client)
            try:
                upstream.close()
            except OSError:
                pass

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    with Server((host, port), Handler) as server:
        print(f"[ivyinf] relay {host}:{port} -> {live}")
        server.serve_forever(poll_interval=0.25)
    return 0


def serve(cfg: Dict[str, object], listen_override: Optional[str], open_window: bool) -> int:
    listen = listen_override or str(cfg["listen"])
    host, port = parse_listen(listen)

    if _gateway_running(host, port):
        print(f"[ivyinf] gateway already running at {host}:{port}")
        if open_window:
            open_app_window(_app_url(host, port))
        return _exit_now(0)

    store = ExitStore(cfg)
    lock, live = _instance_lock(store, (host, port))
    if lock is None:
        if live and live != f"{host}:{port}":
            try:
                live_host, live_port = parse_listen(live)
            except ValueError:
                live_host, live_port = "", 0
            if live_host and _gateway_running(live_host, live_port):
                return _relay(host, port, live)
        print("[ivyinf] another gateway holds this config; exiting")
        return _exit_now(0)
    pool = build_pool(cfg)
    warm = _warm_seed(store)
    if warm:
        adopted = pool.seed(warm)
        print(f"[ivyinf] warm start: {adopted} exits adopted from the last validation")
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
        retry_attempts=int(cfg.get("retry_attempts") or 4),
        replay_limit=int(cfg.get("replay_max_bytes") or 8 * 1024 * 1024),
        max_requests_per_exit=int(cfg.get("max_requests_per_exit") or 0),
        first_byte_timeout=float(cfg.get("first_byte_timeout_seconds") or 15.0),
        version=__version__,
    )
    try:
        server = GatewayServer((host, port), ctx)
    except OSError:
        if _gateway_running(host, port):
            print(f"[ivyinf] port {host}:{port} is already served")
            return _exit_now(0)
        raise
    bound_host, bound_port = server.server_address
    ctx.proxy_endpoint = f"{bound_host}:{bound_port}"
    pool.start()
    ctx.start_watcher()
    refresh_seconds = float(cfg.get("pool_refresh_seconds") or 0)
    if refresh_seconds > 0:
        threading.Thread(
            target=_pool_refresher,
            args=(ctx, refresh_seconds),
            name="pool-refresh",
            daemon=True,
        ).start()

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


def _pool_refresher(ctx: GatewayContext, seconds: float) -> None:
    """Heal a dead pool without touching one that still has a live exit."""
    from .gateway import refresh_pool

    interval = 60.0
    last = 0.0
    time.sleep(min(15.0, interval))
    while True:
        try:
            pairs = list(ctx.pool.candidates())
            alive = sum(1 for _proxy, health in pairs if health.alive)
            low = len(pairs) > 20 and alive < max(3, int(len(pairs) * 0.40))
            due = (time.monotonic() - last) >= seconds
            print(f"[ivyinf] refresh check: alive={alive}/{len(pairs)} low={low} due={due}", flush=True)
            if (alive == 0 or low) and due:
                refresh_pool(ctx)
                last = time.monotonic()
        except Exception as exc:  # noqa: BLE001 - the loop is the product
            ctx.events.add("error", f"pool refresh failed: {exc}")
        time.sleep(interval)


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


def cmd_bench(args: argparse.Namespace) -> int:
    """Measure the running gateway: success rate, distinct exits, latency."""
    cfg = load_config(args.config)
    host, port = parse_listen(str(args.listen or cfg["listen"]))
    endpoint = f"http://{host}:{port}"
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": endpoint, "https": endpoint})
    )
    count = max(1, int(args.count))
    ok = 0
    failures = 0
    ips = []
    times = []
    for index in range(count):
        started = time.time()
        try:
            with opener.open(args.url, timeout=float(args.timeout)) as response:
                body = response.read(4096).decode("utf-8", "replace")
            match = re.search(r"(?:\d{1,3}\.){3}\d{1,3}", body)
            if match:
                ips.append(match.group(0))
                ok += 1
            else:
                failures += 1
        except Exception as exc:  # noqa: BLE001 - a bench counts, it does not raise
            failures += 1
            print(f"{index + 1:>2} fail {type(exc).__name__}")
        times.append(round(time.time() - started, 2))
    distinct = len(set(ips))
    print(f"requests {count}  ok {ok}  fail {failures}  distinct {distinct}")
    if times:
        print(f"latency  min {min(times):.2f}s  max {max(times):.2f}s  "
              f"avg {sum(times) / len(times):.2f}s")
    if ips:
        print("exits    " + ", ".join(sorted(set(ips))[:12]))
    return 0 if ok else 1


def cmd_doctor(args: argparse.Namespace) -> int:
    """Check the parts the gateway needs before a launch."""
    cfg = load_config(args.config)
    failures = 0

    def check(name: str, ok: bool, detail: str = "") -> None:
        nonlocal failures
        print(("PASS " if ok else "FAIL ") + name + (" - " + detail if detail else ""))
        if not ok:
            failures += 1

    check("config", True, str(cfg.get("_config_path")))
    try:
        store = ExitStore(cfg)
        entries = store.load()
        check("pool file", len(entries) > 0, f"{len(entries)} exits in {store.file_path}")
    except Exception as exc:  # noqa: BLE001 - a doctor reports, it does not raise
        check("pool file", False, str(exc)[:120])
    host, port = parse_listen(str(args.listen or cfg["listen"]))
    running = _gateway_running(host, port)
    check("gateway", running, f"{host}:{port}")
    if running:
        try:
            data = _local_json(host, port, "/healthz")
            check("healthz", bool(data.get("ok")), json.dumps(data)[:140])
        except Exception as exc:  # noqa: BLE001
            check("healthz", False, str(exc)[:100])
    print(f"{failures} failure(s)")
    return 0 if failures == 0 else 1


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


def cmd_rotator(args: argparse.Namespace) -> int:
    from .net import rotator

    argv = ["--list", args.list, "--socks", args.socks, "--http", args.http, "--mode", args.mode]
    if args.reload:
        argv += ["--reload", str(args.reload)]
    if args.verbose:
        argv.append("--verbose")
    return rotator.main(argv)


def cmd_refresh(args: argparse.Namespace) -> int:
    path = os.path.abspath(args.config or default_config_path())
    os.environ["IVYINF_POOL_DIR"] = os.path.dirname(path)
    from .net import pool_refresh

    if args.once:
        pool_refresh.main(["--once"])
        cfg = load_config(args.config)
        host, port = parse_listen(str(cfg["listen"]))
        if _gateway_running(host, port):
            try:
                _local_json(host, port, "/reload", "POST", {})
                print("[ivyinf] running gateway reloaded")
            except Exception as exc:
                _warn(f"gateway reload failed: {exc}")
        return 0
    return pool_refresh.main(["--interval", str(args.interval)])


def cmd_ipv6(args: argparse.Namespace) -> int:
    from .net import ipv6_rotator

    argv = ["--socks", args.socks, "--http", args.http, "--pool", str(args.pool)]
    if args.status:
        argv.append("--status")
    if args.no_ephemeral:
        argv.append("--no-ephemeral")
    if args.verbose:
        argv.append("--verbose")
    return ipv6_rotator.main(argv)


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

    bench_parser = sub.add_parser("bench", parents=[common], help="measure success rate and distinct exits")
    bench_parser.add_argument("--listen", default=None)
    bench_parser.add_argument("--url", default="https://api.ipify.org?format=json")
    bench_parser.add_argument("--count", type=int, default=10)
    bench_parser.add_argument("--timeout", type=float, default=30.0)
    bench_parser.set_defaults(func=cmd_bench)

    doctor_parser = sub.add_parser("doctor", parents=[common], help="check config, pool and gateway")
    doctor_parser.add_argument("--listen", default=None, help="gateway address to check")
    doctor_parser.set_defaults(func=cmd_doctor)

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

    rotator_parser = sub.add_parser(
        "rotator", parents=[common], help="rotating SOCKS5/HTTP proxy over a validated pool"
    )
    rotator_parser.add_argument(
        "--list",
        default=os.path.join(os.path.dirname(default_config_path()), "proxies_rotating_fast.txt"),
    )
    rotator_parser.add_argument("--socks", default="127.0.0.1:9051")
    rotator_parser.add_argument("--http", default="127.0.0.1:9052")
    rotator_parser.add_argument("--mode", default="rr", help="rr, random or sticky:N")
    rotator_parser.add_argument("--reload", type=int, default=60)
    rotator_parser.add_argument("--verbose", action="store_true")
    rotator_parser.set_defaults(func=cmd_rotator)

    refresh_parser = sub.add_parser(
        "refresh", parents=[common], help="download and validate the rotating pool"
    )
    refresh_parser.add_argument("--once", action="store_true")
    refresh_parser.add_argument("--interval", type=int, default=1800)
    refresh_parser.set_defaults(func=cmd_refresh)

    ipv6_parser = sub.add_parser(
        "ipv6", parents=[common], help="IPv6 source-address rotator"
    )
    ipv6_parser.add_argument("--status", action="store_true")
    ipv6_parser.add_argument("--socks", default="127.0.0.1:1080")
    ipv6_parser.add_argument("--http", default="127.0.0.1:1081")
    ipv6_parser.add_argument("--pool", type=int, default=256)
    ipv6_parser.add_argument("--no-ephemeral", action="store_true")
    ipv6_parser.add_argument("--verbose", action="store_true")
    ipv6_parser.set_defaults(func=cmd_ipv6)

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
