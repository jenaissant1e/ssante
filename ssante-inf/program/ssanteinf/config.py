"""Configuration and exit-file handling for SSANTE INF."""

from __future__ import annotations

import json
import os
import sys
from typing import Dict, List, Optional

from .upstream import Proxy, parse_proxy, parse_proxy_lines

__all__ = [
    "DEFAULTS",
    "default_config_path",
    "load_config",
    "write_default_config",
    "ExitStore",
]

DEFAULTS: Dict[str, object] = {
    "listen": "127.0.0.1:8899",
    "rotation_seconds": 5.0,
    "tunnel_lifetime_seconds": 0.0,
    "smart_tunneling": True,
    "strategy": "rotate",
    "sticky_seconds": 5.0,
    "rotate_on_status": [429],
    "health_check_seconds": 60.0,
    "dead_cooldown_seconds": 60.0,
    "connect_timeout_seconds": 8.0,
    "client_head_timeout_seconds": 15.0,
    "check_host": "api.ipify.org",
    "check_port": 443,
    "direct_fallback": False,
    "enabled": True,
    "retry_attempts": 4,
    "replay_max_bytes": 8388608,
    "max_requests_per_exit": 0,
    "first_byte_timeout_seconds": 15.0,
    "fetch_attempts": 3,
    "fetch_timeout_seconds": 25.0,
    "proxies_file": "proxies.txt",
    "proxies": [],
    "pool_refresh_seconds": 1800.0,
}

PROXY_FILE_HEADER = """# SSANTE INF exit pool â€” one exit per line.
# http://host:port
# http://user:pass@host:port
# socks5://user:pass@host:port
# Changes are picked up automatically.
"""


def _app_dir() -> str:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "ssanteinf")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "ssanteinf")


def default_config_path() -> str:
    return os.path.join(_app_dir(), "config.json")


def _resolve_config_path(path: Optional[str]) -> str:
    if path:
        return os.path.abspath(path)
    for candidate in (os.path.join(os.getcwd(), "config.json"), default_config_path()):
        if os.path.exists(candidate):
            return candidate
    return default_config_path()


def write_default_config(path: str) -> str:
    """Create config.json and proxies.txt next to it when absent."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    proxies_path = os.path.join(directory, "proxies.txt")
    if not os.path.exists(proxies_path):
        with open(proxies_path, "w", encoding="utf-8") as handle:
            handle.write(PROXY_FILE_HEADER)
    if not os.path.exists(path):
        cfg = dict(DEFAULTS)
        cfg["proxies_file"] = "proxies.txt"
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(cfg, handle, indent=2)
            handle.write("\n")
    return path


def load_config(path: Optional[str] = None, create: bool = True) -> Dict[str, object]:
    config_path = _resolve_config_path(path)
    if create and not os.path.exists(config_path):
        write_default_config(config_path)
    cfg: Dict[str, object] = dict(DEFAULTS)
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise SystemExit("config root must be a JSON object")
        cfg.update(data)

    base = os.path.dirname(config_path)
    proxies: List[Proxy] = []
    for index, entry in enumerate(cfg.get("proxies") or [], 1):
        try:
            proxies.append(parse_proxy(str(entry)))
        except ValueError as exc:
            print(f"[ssanteinf] config proxies[{index}]: {exc}", file=sys.stderr)

    proxy_file = cfg.get("proxies_file")
    if proxy_file:
        file_path = str(proxy_file)
        if not os.path.isabs(file_path):
            file_path = os.path.join(base, file_path)
        if os.path.exists(file_path):
            with open(file_path, "r", encoding="utf-8") as handle:
                for line_no, raw in enumerate(handle, 1):
                    line = raw.lstrip("\ufeff").strip()
                    if not line or line.startswith("#"):
                        continue
                    try:
                        proxies.append(parse_proxy(line))
                    except ValueError as exc:
                        print(f"[ssanteinf] {file_path}:{line_no}: {exc}", file=sys.stderr)
    cfg["_config_path"] = config_path
    cfg["_base_dir"] = base
    cfg["_proxies"] = _dedupe(proxies)
    return cfg


def _dedupe(proxies: List[Proxy]) -> List[Proxy]:
    seen = set()
    out: List[Proxy] = []
    for proxy in proxies:
        if proxy.key in seen:
            continue
        seen.add(proxy.key)
        out.append(proxy)
    return out


class ExitStore:
    """The writable exit file plus the inline proxies from config.

    Add and remove operations rewrite only the file; inline config entries stay
    read-only so a generated config is never mutated behind the operator.
    """

    def __init__(self, config: Dict[str, object]) -> None:
        self.config_path = str(config["_config_path"])
        base = str(config["_base_dir"])
        raw_file = str(config.get("proxies_file") or "proxies.txt")
        self.file_path = raw_file if os.path.isabs(raw_file) else os.path.join(base, raw_file)
        self.inline: List[Proxy] = []
        for entry in config.get("proxies") or []:
            try:
                self.inline.append(parse_proxy(str(entry)))
            except ValueError:
                pass
        self.inline = _dedupe(self.inline)
        if not os.path.exists(self.file_path):
            os.makedirs(os.path.dirname(self.file_path), exist_ok=True)
            with open(self.file_path, "w", encoding="utf-8") as handle:
                handle.write(PROXY_FILE_HEADER)

    def load(self) -> List[Proxy]:
        file_proxies: List[Proxy] = []
        if os.path.exists(self.file_path):
            with open(self.file_path, "r", encoding="utf-8") as handle:
                file_proxies = parse_proxy_lines(handle)
        return _dedupe(file_proxies + self.inline)

    def add(self, raw: str) -> Proxy:
        proxy = parse_proxy(raw)
        current = {p.key for p in self.load()}
        if proxy.key in current:
            return proxy
        with open(self.file_path, "a", encoding="utf-8") as handle:
            handle.write(proxy.url + "\n")
        return proxy

    def remove(self, raw: str) -> bool:
        try:
            target = parse_proxy(raw).key
        except ValueError:
            return False
        if not os.path.exists(self.file_path):
            return False
        with open(self.file_path, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
        kept: List[str] = []
        removed = False
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                try:
                    if parse_proxy(stripped).key == target:
                        removed = True
                        continue
                except ValueError:
                    pass
            kept.append(line)
        if removed:
            with open(self.file_path, "w", encoding="utf-8") as handle:
                handle.writelines(kept)
        return removed

    def mtime(self) -> float:
        try:
            return os.path.getmtime(self.file_path)
        except OSError:
            return 0.0
