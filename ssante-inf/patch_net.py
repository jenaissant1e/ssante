import re
from pathlib import Path

ROOT = Path(r"C:\Users\Administrator\Downloads\Universal\SSANTE-INF\program\ssanteinf")
NET = ROOT / "net"


def sub_once(path: Path, pattern: str, replacement: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    repl = replacement if callable(replacement) else (lambda m: replacement)
    new, count = re.subn(pattern, repl, text, count=1, flags=re.M)
    if count != 1:
        raise SystemExit(f"{label}: matched {count} times in {path}")
    path.write_text(new, encoding="utf-8")
    print(f"{label}: ok")


# ---------------------------------------------------------------- pool_refresh
pr = NET / "pool_refresh.py"
sub_once(
    pr,
    r"^import argparse\r?\nimport json\r?\nimport re\r?\nimport shutil\r?\nimport subprocess\r?\nimport sys\r?\nimport time\r?\n",
    "import argparse\nimport asyncio\nimport json\nimport os\nimport re\nimport shutil\nimport subprocess\nimport sys\nimport time\n",
    "pool_refresh imports",
)
sub_once(
    pr,
    r"^HERE = Path\(__file__\)\.resolve\(\)\.parent\r?\nCHECKER = HERE / \"proxy_check\.py\"\r?\nOUT_TXT = HERE / \"proxies_rotating\.txt\"\r?\nOUT_FAST = HERE / \"proxies_rotating_fast\.txt\"\r?\nOUT_JSON = HERE / \"proxies_rotating\.json\"\r?\nCHUNK_DIR = HERE / \"\.pool_chunks\"\r?\n",
    'HERE = Path(__file__).resolve().parent\n'
    'BASE = Path(os.environ.get("SSANTEINF_POOL_DIR") or HERE)\n'
    'CHECKER = HERE / "proxy_check.py"\n'
    'OUT_TXT = BASE / "proxies_rotating.txt"\n'
    'OUT_FAST = BASE / "proxies_rotating_fast.txt"\n'
    'OUT_JSON = BASE / "proxies_rotating.json"\n'
    'CHUNK_DIR = BASE / ".pool_chunks"\n',
    "pool_refresh paths",
)

NEW_RUN_CHUNK = '''def run_chunk(index: int, lines: list[str]) -> list[dict]:
    CHUNK_DIR.mkdir(parents=True, exist_ok=True)
    src = CHUNK_DIR / f"chunk{index}.txt"
    dst = CHUNK_DIR / f"chunk{index}.jsonl"
    src.write_text("\\n".join(lines) + "\\n", encoding="utf-8")
    if dst.exists():
        dst.unlink()

    if getattr(sys, "frozen", False) or not CHECKER.exists():
        # The packaged ssanteinf.exe has no python.exe to spawn; run the checker
        # in-process on this chunk.
        try:
            import proxy_check

            ns = argparse.Namespace(input=str(src), output=str(dst), concurrency=300, timeout=5.0)
            asyncio.run(proxy_check.run(ns))
        except Exception as exc:  # noqa: BLE001 - one chunk must not stop the cycle
            log(f"chunk {index}: in-process checker failed: {exc}")
            return []
    else:
        cmd = [sys.executable, str(CHECKER), str(src), str(dst), "300", "5"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
            if proc.returncode != 0:
                log(f"chunk {index}: checker exit {proc.returncode}")
                tail = (proc.stderr or "").strip().splitlines()[-3:]
                for line in tail:
                    log(f"  {line}")
        except subprocess.TimeoutExpired:
            log(f"chunk {index}: checker timed out")
            return []

    entries = []
    if dst.exists():
        for line in dst.read_text("utf-8", "ignore").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if item.get("ok") and item.get("egress_ip"):
                entries.append(item)
    return entries
'''

text = pr.read_text(encoding="utf-8")
new, count = re.subn(
    r"def run_chunk\(index: int, lines: list\[str\]\) -> list\[dict\]:.*?(?=\r?\ndef validate\()",
    NEW_RUN_CHUNK,
    text,
    count=1,
    flags=re.S,
)
if count != 1:
    raise SystemExit(f"run_chunk: matched {count} times")
pr.write_text(new, encoding="utf-8")
print("run_chunk: ok")

# ------------------------------------------------------------------------ cli
cli = ROOT / "cli.py"
CLI_FUNCS = '''def cmd_rotator(args: argparse.Namespace) -> int:
    from .net import rotator

    argv = ["--list", args.list, "--socks", args.socks, "--http", args.http, "--mode", args.mode]
    if args.reload:
        argv += ["--reload", str(args.reload)]
    if args.verbose:
        argv.append("--verbose")
    return rotator.main(argv)


def cmd_refresh(args: argparse.Namespace) -> int:
    path = os.path.abspath(args.config or default_config_path())
    os.environ["SSANTEINF_POOL_DIR"] = os.path.dirname(path)
    from .net import pool_refresh

    if args.once:
        pool_refresh.main(["--once"])
        cfg = load_config(args.config)
        host, port = parse_listen(str(cfg["listen"]))
        if _gateway_running(host, port):
            try:
                _local_json(host, port, "/reload", "POST", {})
                print("[ssanteinf] running gateway reloaded")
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


def cmd_init'''
sub_once(cli, r"def cmd_init", CLI_FUNCS, "cli functions")

CLI_PARSERS = '''    rotator_parser = sub.add_parser(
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

    init_parser = sub.add_parser("init", parents=[common], help="write a default config and exit file")'''
sub_once(cli, r"    init_parser = sub\.add_parser\(\"init\", parents=\[common\], help=\"write a default config and exit file\"\)", CLI_PARSERS, "cli parsers")

# -------------------------------------------------------------------- gateway
gw = ROOT / "gateway.py"
REFRESH = '''        if path == "/refresh" and method == "POST":
            base = os.path.dirname(os.path.abspath(ctx.store.file_path))
            os.environ["SSANTEINF_POOL_DIR"] = base

            def refresh_job() -> None:
                try:
                    from .net import pool_refresh

                    count = pool_refresh.cycle(pool_refresh.SOURCES)
                    fast_file = os.path.join(base, "proxies_rotating_fast.txt")
                    fresh: List[str] = []
                    if os.path.exists(fast_file):
                        with open(fast_file, "r", encoding="utf-8", errors="ignore") as handle:
                            fresh = [
                                line.strip()
                                for line in handle
                                if line.strip() and not line.lstrip().startswith("#")
                            ]
                    current: List[str] = []
                    try:
                        with open(ctx.store.file_path, "r", encoding="utf-8", errors="ignore") as handle:
                            current = [line.rstrip("\\n") for line in handle]
                    except OSError:
                        current = []
                    merged: List[str] = []
                    seen: Set[str] = set()
                    for line in current + fresh:
                        text = line.strip()
                        if not text:
                            continue
                        if text.startswith("#"):
                            if not merged:
                                merged.append(text)
                            continue
                        key = text.lower()
                        if key in seen:
                            continue
                        seen.add(key)
                        merged.append(text)
                        if len(merged) >= 500:
                            break
                    with open(ctx.store.file_path, "w", encoding="utf-8") as handle:
                        handle.write("\\n".join(merged) + "\\n")
                    ctx.pool.replace(ctx.store.load())
                    ctx.events.add("refresh", f"pool refreshed: {count} working, {len(merged)} merged")
                except Exception as exc:  # noqa: BLE001 - background job
                    ctx.events.add("error", f"refresh failed: {exc}")

            threading.Thread(target=refresh_job, daemon=True).start()
            _send_json(client, 202, {"started": True, "pool": os.path.join(base, "proxies_rotating.txt")})
            return
'''
sub_once(
    gw,
    r"        if path == \"/reload\" and method == \"POST\":\r?\n            ctx\.pool\.replace\(ctx\.store\.load\(\)\)\r?\n            _send_json\(client, 200, ctx\.pool\.snapshot\(\)\)\r?\n            return\r?\n",
    lambda m: m.group(0) + REFRESH if False else (
        '        if path == "/reload" and method == "POST":\n'
        '            ctx.pool.replace(ctx.store.load())\n'
        '            _send_json(client, 200, ctx.pool.snapshot())\n'
        '            return\n' + REFRESH
    ),
    "gateway refresh route",
)

print("all patches applied")
