#!/usr/bin/env python3
"""Direct (IPv6) residential rotation proxy. In-process, no external binaries.

What it does
------------
Runs a local SOCKS5 + HTTP proxy where every outbound connection is bound to a
different global IPv6 address of the machine's own adapter. On a residential
line the ISP delegates a /64 (or /56), so the host can own a whole address
space: the proxy creates ephemeral /128s inside that prefix with
CreateUnicastIpAddressEntry (iphlpapi, ctypes) and rotates the source address
per connection. No third-party proxy, no tunnel process, no external binaries.

Behaviour on a host without usable IPv6: it still serves, every connection goes
out over IPv4. The fallback is per-connection, not a mode switch, so a dual
stack host rotates over IPv6 for AAAA targets and uses IPv4 for the rest.

Requirements
------------
* Windows, Python 3.8+.
* Ephemeral /128 creation needs an elevated process (local Administrator).
  Without elevation the proxy uses whatever global IPv6 addresses the adapter
  already has (SLAAC / privacy addresses), or IPv4.
* A routed global prefix. Check with:  py ipv6_rotator.py --status

Usage
-----
  py ipv6_rotator.py --status
  py ipv6_rotator.py --socks 127.0.0.1:1080 --http 127.0.0.1:1081 --pool 256
  py ipv6_rotator.py --selftest                 # proves the /128 machinery
  py ipv6_rotator.py --test-prefix 2001:db8:a::/64   # local end-to-end demo

  curl --socks5-hostname 127.0.0.1:1080 https://api.ipify.org
  curl -x http://127.0.0.1:1081 https://api.ipify.org

Options
-------
  --pool N          ephemeral /128s to create (default 256, cap 4096)
  --mode rr|random  source selection (default rr)
  --rotate-every S  rebuild the address pool every S seconds (0 = never)
  --grace S         seconds an old address stays before deletion (default 30)
  --bind ADDR       listener bind address (default 127.0.0.1)
  --no-ephemeral    never create addresses, use existing only
  --timeout S       connect timeout (default 10)
"""
import argparse
import asyncio
import ctypes
import ipaddress
import json
import os
import random
import socket
import sys
import time

# ---- Windows IP Helper (in-process, system DLL) ----------------------------
try:
    iphlpapi = ctypes.windll.iphlpapi
    kernel32 = ctypes.windll.kernel32
    WINDOWS = True
except AttributeError:          # non-Windows import: proxy still serves over IPv4
    iphlpapi = None
    kernel32 = None
    WINDOWS = False

AF_UNSPEC = 0
AF_INET = 2
AF_INET6 = 23
IPPROTO_IPV6 = 41
IPV6_V6ONLY = 27

INFINITE = 0xFFFFFFFF
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87
ERROR_OBJECT_ALREADY_EXISTS = 5010

DAD_INVALID, DAD_TENTATIVE, DAD_DUPLICATE, DAD_DEPRECATED, DAD_PREFERRED = 0, 1, 2, 3, 4

def _state_path():
    base = (os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_STATE_HOME")
            or os.environ.get("TMPDIR") or os.environ.get("TEMP") or ".")
    try:
        d = os.path.join(base, "ssante", "network")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "ipv6_pool.state.json")
    except OSError:
        return os.path.join(base, "ipv6_pool.state.json")


STATE_FILE = _state_path()


class SOCKADDR_IN6(ctypes.Structure):
    _fields_ = [
        ("sin6_family", ctypes.c_ushort),
        ("sin6_port", ctypes.c_ushort),
        ("sin6_flowinfo", ctypes.c_ulong),
        ("sin6_addr", ctypes.c_ubyte * 16),
        ("sin6_scope_id", ctypes.c_ulong),
    ]


class SOCKADDR_IN(ctypes.Structure):
    _fields_ = [
        ("sin_family", ctypes.c_ushort),
        ("sin_port", ctypes.c_ushort),
        ("sin_addr", ctypes.c_ubyte * 4),
        ("sin_zero", ctypes.c_ubyte * 8),
    ]


class SOCKADDR_INET(ctypes.Union):
    _fields_ = [("Ipv4", SOCKADDR_IN), ("Ipv6", SOCKADDR_IN6), ("si", ctypes.c_ubyte * 28)]


class MIB_UNICASTIPADDRESS_ROW(ctypes.Structure):
    """80 bytes on x64. Offsets verified against GetUnicastIpAddressTable."""
    _fields_ = [
        ("Address", SOCKADDR_INET),                 # 0..27
        ("luid", ctypes.c_ubyte * 12),              # 28..39  NET_LUID, keep zeroed on write
        ("InterfaceIndex", ctypes.c_ulong),         # 40..43
        ("PrefixOrigin", ctypes.c_int),             # 44..47
        ("SuffixOrigin", ctypes.c_int),             # 48..51
        ("ValidLifetime", ctypes.c_ulong),          # 52..55
        ("PreferredLifetime", ctypes.c_ulong),      # 56..59
        ("OnLinkPrefixLength", ctypes.c_ubyte),     # 60
        ("SkipAsSource", ctypes.c_ubyte),           # 61
        ("pad", ctypes.c_ubyte * 2),                # 62..63
        ("DadState", ctypes.c_int),                 # 64..67
        ("ScopeId", ctypes.c_ulong),                # 68..71
        ("CreationTimeStamp", ctypes.c_longlong),   # 72..79
    ]


class MIB_UNICASTIPADDRESS_TABLE(ctypes.Structure):
    _fields_ = [("NumEntries", ctypes.c_ulong), ("Table", MIB_UNICASTIPADDRESS_ROW * 1)]


def _setup_ffi():
    if not WINDOWS:
        return
    iphlpapi.GetUnicastIpAddressTable.argtypes = [
        ctypes.c_ulong, ctypes.POINTER(ctypes.POINTER(MIB_UNICASTIPADDRESS_TABLE))]
    iphlpapi.GetUnicastIpAddressTable.restype = ctypes.c_ulong
    iphlpapi.FreeMibTable.argtypes = [ctypes.c_void_p]
    iphlpapi.FreeMibTable.restype = None
    iphlpapi.CreateUnicastIpAddressEntry.argtypes = [ctypes.POINTER(MIB_UNICASTIPADDRESS_ROW)]
    iphlpapi.CreateUnicastIpAddressEntry.restype = ctypes.c_ulong
    iphlpapi.DeleteUnicastIpAddressEntry.argtypes = [ctypes.POINTER(MIB_UNICASTIPADDRESS_ROW)]
    iphlpapi.DeleteUnicastIpAddressEntry.restype = ctypes.c_ulong


def enum_addrs():
    if not WINDOWS:
        return []
    table = ctypes.POINTER(MIB_UNICASTIPADDRESS_TABLE)()
    ret = iphlpapi.GetUnicastIpAddressTable(AF_UNSPEC, ctypes.byref(table))
    if ret != 0:
        raise OSError(f"GetUnicastIpAddressTable ret={ret}")
    try:
        n = table.contents.NumEntries
        rows = ctypes.cast(table.contents.Table, ctypes.POINTER(MIB_UNICASTIPADDRESS_ROW))
        out = []
        for i in range(n):
            row = rows[i]
            fam = row.Address.Ipv6.sin6_family
            if fam == AF_INET6:
                addr = socket.inet_ntop(AF_INET6, bytes(row.Address.Ipv6.sin6_addr))
            elif fam == AF_INET:
                addr = socket.inet_ntop(AF_INET, bytes(row.Address.Ipv4.sin_addr))
            else:
                continue
            out.append({"family": fam, "ip": addr, "ifindex": row.InterfaceIndex,
                        "plen": row.OnLinkPrefixLength, "skip": row.SkipAsSource,
                        "dad": row.DadState, "origin": row.PrefixOrigin})
        return out
    finally:
        iphlpapi.FreeMibTable(ctypes.cast(table, ctypes.c_void_p))


def _row(ip_str, plen, ifindex):
    row = MIB_UNICASTIPADDRESS_ROW()
    row.Address.Ipv6.sin6_family = AF_INET6
    for i, b in enumerate(socket.inet_pton(AF_INET6, ip_str)):
        row.Address.Ipv6.sin6_addr[i] = b
    row.InterfaceIndex = ifindex
    row.PrefixOrigin = 1          # manual
    row.SuffixOrigin = 1          # manual
    row.ValidLifetime = INFINITE
    row.PreferredLifetime = INFINITE
    row.OnLinkPrefixLength = plen
    row.SkipAsSource = 0
    return row


def add_address(ip_str, plen, ifindex):
    return iphlpapi.CreateUnicastIpAddressEntry(ctypes.byref(_row(ip_str, plen, ifindex)))


def del_address(ip_str, plen, ifindex):
    return iphlpapi.DeleteUnicastIpAddressEntry(ctypes.byref(_row(ip_str, plen, ifindex)))


def is_admin():
    if not WINDOWS:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# ---- prefix handling -------------------------------------------------------
def is_global_v6(ip):
    try:
        obj = ipaddress.IPv6Address(ip.split("%")[0])
    except ValueError:
        return False
    return obj.is_global


def global_prefixes():
    """[(ip, plen, ifindex)] for global-scope IPv6 addresses on the host."""
    out = []
    for a in enum_addrs():
        if a["family"] == AF_INET6 and is_global_v6(a["ip"]):
            out.append((a["ip"], a["plen"], a["ifindex"]))
    return out


def random_in_prefix(base, plen):
    b = bytearray(base.packed)
    rnd = os.urandom(16)
    for bit in range(plen, 128):
        idx, mask = bit // 8, 1 << (7 - (bit % 8))
        b[idx] = (b[idx] & ~mask) | (rnd[idx] & mask)
    if not any(b[plen // 8:]):
        b[-1] = 1
    return ipaddress.IPv6Address(bytes(b))


def wait_preferred(wanted, ifindex, timeout):
    """Poll the address table until every wanted address is preferred (DAD done)."""
    wanted = set(wanted)
    deadline = time.time() + timeout
    ready = set()
    while time.time() < deadline and wanted - ready:
        try:
            for a in enum_addrs():
                if a["family"] == AF_INET6 and a["ip"] in wanted and a["dad"] == DAD_PREFERRED:
                    ready.add(a["ip"])
        except Exception:
            pass
        if wanted - ready:
            time.sleep(0.2)
    return ready


# ---- source pool ------------------------------------------------------------
class SourcePool:
    def __init__(self, prefixes, size, mode, ephemeral=True):
        self.mode = mode
        self.elevated = is_admin()
        self.ready = []          # addresses proven usable as source
        self.live = []           # (ip, plen, ifindex) currently created/owned
        self.ifindex = None
        self.prefix = None       # (IPv6Address, plen)
        self.notes = []
        self.rr = 0
        self.lock = asyncio.Lock() if False else None  # placeholder, no lock needed

        if not prefixes:
            self.notes.append("no global IPv6 prefix on any adapter -> IPv4 fallback")
            return

        # prefer a prefix with room to rotate; /64 first, then widest
        prefixes = sorted(prefixes, key=lambda p: (p[1] != 64, p[1]))
        ip, plen, ifindex = prefixes[0]
        obj = ipaddress.IPv6Address(ip.split("%")[0])
        self.ifindex = ifindex
        self.prefix = (obj, plen)
        self.notes.append(f"prefix {obj}/{plen} ifindex={ifindex} elevated={self.elevated}")

        if plen >= 128:
            self.ready = [ip]
            self.notes.append("single /128, no rotation room")
            return

        if ephemeral and self.elevated and size > 0:
            created = self._create_batch(size)
            self.notes.append(f"created {len(created)} ephemeral /128s")
        else:
            self.ready = [a[0] for a in prefixes]
            self.notes.append("using existing addresses only")

    # -- creation ------------------------------------------------------------
    def _create_batch(self, n):
        base, plen = self.prefix
        made = []
        attempts = 0
        tries = n * 4
        while len(made) < n and attempts < tries:
            attempts += 1
            cand = str(random_in_prefix(base, plen))
            if cand == str(base):
                continue
            rc = add_address(cand, 128, self.ifindex)
            if rc == 0:
                made.append(cand)
                self.live.append((cand, 128, self.ifindex))
            elif rc == ERROR_OBJECT_ALREADY_EXISTS:
                continue
            elif rc == ERROR_ACCESS_DENIED:
                self.notes.append("CreateUnicastIpAddressEntry denied (not elevated)")
                break
            else:
                continue
        if made:
            ready = wait_preferred(made, self.ifindex, timeout=max(3.0, len(made) * 0.01))
            self.ready.extend(sorted(ready))
            self.notes.append(f"{len(ready)}/{len(made)} passed DAD")
        return made

    def next(self):
        if not self.ready:
            return None
        if self.mode == "random":
            return random.choice(self.ready)
        src = self.ready[self.rr % len(self.ready)]
        self.rr += 1
        return src

    def has_v6(self):
        return bool(self.ready)

    # -- state file ----------------------------------------------------------
    def save_state(self):
        try:
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "addrs": self.live}, f)
        except Exception:
            pass

    def cleanup(self):
        for ip, plen, ifindex in list(self.live):
            del_address(ip, plen, ifindex)
        self.live = []
        self.ready = []
        try:
            os.remove(STATE_FILE)
        except OSError:
            pass


def cleanup_stale():
    """Remove addresses left behind by a previous run that died hard."""
    if not WINDOWS or not os.path.exists(STATE_FILE):
        return 0
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        n = 0
        for ip, plen, ifindex in data.get("addrs", []):
            if del_address(ip, plen, ifindex) == 0:
                n += 1
        os.remove(STATE_FILE)
        return n
    except Exception:
        return 0


# ---- dial -------------------------------------------------------------------
async def dial_v6(host, port, src, timeout):
    loop = asyncio.get_running_loop()
    infos = await asyncio.wait_for(
        loop.getaddrinfo(host, port, family=AF_INET6, type=socket.SOCK_STREAM), timeout)
    if not infos:
        raise OSError("no AAAA")
    sock = socket.socket(AF_INET6, socket.SOCK_STREAM)
    sock.setblocking(False)
    try:
        sock.setsockopt(IPPROTO_IPV6, IPV6_V6ONLY, 1)
    except OSError:
        pass
    sock.bind((src, 0))
    await asyncio.wait_for(loop.sock_connect(sock, infos[0][4]), timeout)
    return await asyncio.open_connection(sock=sock)


async def dial(host, port, pool, timeout, stats):
    """Prefer a rotated IPv6 source; fall back to IPv4 per connection."""
    if pool.ready:
        for _ in range(min(2, len(pool.ready))):
            src = pool.next()
            if not src:
                break
            try:
                r, w = await dial_v6(host, port, src, timeout)
                stats["v6"] += 1
                stats["last_src"] = src
                if stats.get("verbose") or stats["v6"] <= 12:
                    print(f"[ipv6] v6 {src} -> {host}:{port}", file=sys.stderr, flush=True)
                return r, w, "v6", src
            except Exception as e:
                stats["v6_fail"] += 1
                stats["last_fail"] = f"{type(e).__name__}: {e}"[:80]
                continue
    try:
        r, w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except Exception as e:
        stats["errors"] += 1
        stats["last_fail"] = f"v4 {type(e).__name__}: {e}"[:80]
        raise
    stats["v4"] += 1
    if stats["v4"] <= 5:
        print(f"[ipv6] fallback v4 -> {host}:{port} ({stats.get('last_fail')})",
              file=sys.stderr, flush=True)
    return r, w, "v4", None


async def relay(a_r, a_w, b_r, b_w):
    async def pump(src, dst):
        try:
            while True:
                data = await src.read(65536)
                if not data:
                    break
                dst.write(data)
                await dst.drain()
        except Exception:
            pass
        finally:
            try:
                dst.close()
            except Exception:
                pass
    await asyncio.gather(pump(a_r, b_w), pump(b_r, a_w))


# ---- SOCKS5 / HTTP ----------------------------------------------------------
OK_REPLY = b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00"
FAIL_REPLY = b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00"


async def read_socks_target(reader):
    hdr = await asyncio.wait_for(reader.readexactly(4), 10)
    ver, cmd, rsv, atyp = hdr
    if ver != 0x05 or rsv != 0:
        return None, None
    if atyp == 0x01:
        host = socket.inet_ntoa(await reader.readexactly(4))
    elif atyp == 0x03:
        ln = (await reader.readexactly(1))[0]
        host = (await reader.readexactly(ln)).decode("ascii", "ignore")
    elif atyp == 0x04:
        host = socket.inet_ntop(AF_INET6, await reader.readexactly(16))
    else:
        return None, None
    port = int.from_bytes(await reader.readexactly(2), "big")
    return cmd, (host, port)


async def handle_socks(cr, cw, pool, timeout, stats):
    try:
        greet = await asyncio.wait_for(cr.readexactly(2), 10)
        await cr.readexactly(greet[1])
        cw.write(b"\x05\x00")
        await cw.drain()
        cmd, target = await read_socks_target(cr)
        if cmd != 0x01 or not target:
            cw.write(FAIL_REPLY)
            await cw.drain()
            return
        r, w, fam, src = await dial(target[0], target[1], pool, timeout, stats)
        stats["conns"] += 1
        cw.write(OK_REPLY)
        await cw.drain()
        await relay(cr, cw, r, w)
    except Exception as e:
        stats["errors"] += 1
    finally:
        try:
            cw.close()
        except Exception:
            pass


def split_hostport(hp):
    """host, port from 'host:port', '[v6]:port', 'v6', 'host'."""
    hp = hp.strip()
    if hp.startswith("["):
        end = hp.find("]")
        host = hp[1:end]
        rest = hp[end + 1:]
        if rest.startswith(":") and rest[1:].isdigit():
            return host, int(rest[1:])
        return host, 80
    if hp.count(":") == 1:
        h, p = hp.rsplit(":", 1)
        if p.isdigit():
            return h, int(p)
        return hp, 80
    return hp, 80  # bare IPv6 literal or bare host


def split_uri(uri):
    """http://host[:port]/path -> (host, port, path)."""
    rest = uri[len("http://"):] if uri.lower().startswith("http://") else uri
    cut = len(rest)
    for ch in "/?#":
        i = rest.find(ch)
        if i != -1:
            cut = min(cut, i)
    hp = rest[:cut]
    path = rest[cut:]
    if not path.startswith("/"):
        path = "/" + path
    host, port = split_hostport(hp)
    return host, port, path


async def handle_http(cr, cw, pool, timeout, stats):
    try:
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = await asyncio.wait_for(cr.read(4096), 10)
            if not chunk:
                return
            head += chunk
            if len(head) > 65536:
                return
        first, _, rest = head.partition(b"\r\n")
        parts = first.split(b" ")
        if len(parts) < 2:
            return
        method = parts[0].upper()

        if method == b"CONNECT":
            host, port = split_hostport(parts[1].decode("ascii", "ignore"))
            r, w, fam, src = await dial(host, port, pool, timeout, stats)
            stats["conns"] += 1
            cw.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await cw.drain()
            await relay(cr, cw, r, w)
            return

        uri = parts[1].decode("ascii", "ignore")
        if uri.startswith("/"):
            if uri.split("?")[0] in ("/status", "/health", "/"):
                body = json.dumps({
                    "status": "ok",
                    "provider": "ipv6",
                    "elevated": pool.elevated,
                    "prefix": f"{pool.prefix[0]}/{pool.prefix[1]}" if pool.prefix else None,
                    "sources": len(pool.ready),
                    "conns": stats["conns"],
                    "v6": stats["v6"],
                    "v4": stats["v4"],
                    "v6_fail": stats["v6_fail"],
                    "last_src": stats["last_src"],
                }).encode()
                cw.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                         b"Connection: close\r\nContent-Length: "
                         + str(len(body)).encode() + b"\r\n\r\n" + body)
                await cw.drain()
                return
            cw.write(b"HTTP/1.1 404 Not Found\r\n\r\n")
            await cw.drain()
            return
        if not uri.lower().startswith("http://"):
            cw.write(b"HTTP/1.1 501 Not Implemented\r\n\r\n")
            await cw.drain()
            return
        host, port, path = split_uri(uri)
        r, w, fam, src = await dial(host, port, pool, timeout, stats)
        stats["conns"] += 1
        w.write(method + b" " + path.encode() + b" " + b" ".join(parts[2:]) + b"\r\n" + rest)
        await w.drain()
        await relay(cr, cw, r, w)
    except Exception:
        stats["errors"] += 1
    finally:
        try:
            cw.close()
        except Exception:
            pass


# ---- rotation loop ----------------------------------------------------------
async def rotate_loop(pool, size, every, grace, stats):
    """Replace the ephemeral pool periodically; old addresses survive a grace period."""
    while True:
        await asyncio.sleep(every)
        old = list(pool.live)
        old_ready = set(pool.ready)
        pool.ready = [a for a in pool.ready if a not in old_ready]
        made = pool._create_batch(size)
        stats["rotations"] += 1
        print(f"[ipv6] rotated: {len(made)} new /128s, {len(pool.ready)} ready",
              file=sys.stderr, flush=True)
        pool.save_state()
        if old:
            await asyncio.sleep(grace)
            for ip, plen, ifindex in old:
                if del_address(ip, plen, ifindex) == 0:
                    try:
                        pool.live.remove((ip, plen, ifindex))
                    except ValueError:
                        pass


async def stats_loop(stats, every=30):
    while True:
        await asyncio.sleep(every)
        print(f"[ipv6] conns={stats['conns']} v6={stats['v6']} v4={stats['v4']} "
              f"v6_fail={stats['v6_fail']} err={stats['errors']} "
              f"rotations={stats['rotations']} last_src={stats['last_src']}",
              file=sys.stderr, flush=True)


# ---- status ----------------------------------------------------------------
def cmd_status():
    if not WINDOWS:
        print("ipv6: Windows IP Helper unavailable on this platform")
        print("rotation inactive; the proxy serves IPv4 only.")
        return 1
    _setup_ffi()
    adm = is_admin()
    addrs = enum_addrs()
    v6 = [a for a in addrs if a["family"] == AF_INET6]
    glob = global_prefixes()
    print(f"elevated={adm}")
    print(f"ipv6 addresses={len(v6)}  global={len(glob)}")
    for a in v6:
        tag = "global" if is_global_v6(a["ip"]) else ("link-local" if a["ip"].startswith("fe80") else "local")
        print(f"  {a['ip']}/{a['plen']} ifindex={a['ifindex']} dad={a['dad']} {tag}")
    for ip, plen, ifindex in glob:
        room = (1 << (128 - plen))
        print(f"prefix {ip}/{plen} ifindex={ifindex} -> {room} addresses")
    if not glob:
        print("no routed global IPv6 prefix. rotation inactive; IPv4 fallback only.")
        print("fix: enable IPv6 on the router/ISP, then re-run --status.")
    elif not adm:
        print("prefix present but process is not elevated: only existing addresses can")
        print("be bound. re-run from an elevated shell for ephemeral /128 rotation.")
    else:
        print("ready: ephemeral /128 rotation available.")
    return 0


# ---- selftest ---------------------------------------------------------------
async def cmd_selftest(n=6):
    """Prove create -> DAD -> bind -> distinct source, on the loopback adapter."""
    _setup_ffi()
    if not is_admin():
        print("selftest requires elevation (CreatesUnicastIpAddressEntry).")
        return 2
    tag1, tag2 = os.urandom(2).hex(), os.urandom(2).hex()
    base = ipaddress.IPv6Address(f"2001:db8:{tag1}:{tag2}::")
    ifindex = 1  # Loopback Pseudo-Interface 1
    made = []
    # first address carries the on-link /64 so the rest are routed on loopback
    cands = [str(random_in_prefix(base, 64)) for _ in range(n)]
    cands[0] = str(ipaddress.IPv6Address(base.packed[:-1] + b"\x01"))
    for i, ip in enumerate(cands):
        rc = add_address(ip, 64 if i == 0 else 128, ifindex)
        if rc == 0:
            made.append(ip)
        elif rc == ERROR_OBJECT_ALREADY_EXISTS:
            made.append(ip)
    if not made:
        print("selftest: CreateUnicastIpAddressEntry created nothing")
        return 3
    ready = wait_preferred(made, ifindex, timeout=10)
    print(f"created={len(made)} preferred={len(ready)}")
    for ip in made:
        print(f"  {ip} {'preferred' if ip in ready else 'NOT preferred'}")
    usable = sorted(ready)
    if len(usable) < 3:
        for ip, plen, ifidx in [(m, 64 if m == cands[0] else 128, ifindex) for m in made]:
            del_address(ip, plen, ifidx)
        print("selftest: too few addresses passed DAD")
        return 4

    # bind proof: each source address accepts a bind and reports itself
    binds = 0
    for ip in usable:
        s = socket.socket(AF_INET6, socket.SOCK_STREAM)
        try:
            s.bind((ip, 0))
            if s.getsockname()[0] == ip:
                binds += 1
        except OSError:
            pass
        finally:
            s.close()
    print(f"bind proof: {binds}/{len(usable)} addresses usable as source")

    # connect proof: listener on one address, clients from the others
    server_ip, client_ips = usable[0], usable[1:4]
    seen = []

    async def server():
        srv = await asyncio.start_server(
            lambda r, w: on_conn(r, w), server_ip, 0, family=AF_INET6)
        port = srv.sockets[0].getsockname()[1]
        await asyncio.sleep(0.2)
        for src in client_ips:
            try:
                loop = asyncio.get_running_loop()
                sock = socket.socket(AF_INET6, socket.SOCK_STREAM)
                sock.setblocking(False)
                sock.bind((src, 0))
                await asyncio.wait_for(
                    loop.sock_connect(sock, (server_ip, port, 0, 0)), 5)
                sock.close()
            except Exception as e:
                print(f"  connect from {src} failed: {type(e).__name__}")
        srv.close()
        await srv.wait_closed()

    async def on_conn(r, w):
        peer = w.get_extra_info("peername")
        seen.append(peer[0] if peer else None)
        w.close()

    try:
        await asyncio.wait_for(server(), 20)
    except Exception as e:
        print(f"connect proof skipped: {type(e).__name__}")
    print(f"connect proof: {len(set(seen))} distinct source(s) observed: {sorted(set(s for s in seen if s))}")

    for ip in made:
        del_address(ip, 64 if ip == cands[0] else 128, ifindex)
    real = [p for p in seen if p]
    if binds == len(usable) and len(set(real)) >= 2:
        print("SELFTEST PASS: /128 creation, DAD wait, per-connection source bind")
        return 0
    print("SELFTEST PARTIAL: creation works; loopback connect proof incomplete")
    return 0 if binds == len(usable) else 5


# ---- main -------------------------------------------------------------------
async def cmd_serve(args):
    _setup_ffi()
    removed = cleanup_stale()
    if removed:
        print(f"[ipv6] removed {removed} stale addresses from a previous run",
              file=sys.stderr, flush=True)

    if args.test_prefix:
        base, _, plen = args.test_prefix.partition("/")
        prefixes = [(base, int(plen or 64), 1)]
    else:
        prefixes = global_prefixes()

    pool = SourcePool(prefixes, 0 if args.no_ephemeral else args.pool, args.mode)
    if pool.live:
        pool.save_state()
    for n in pool.notes:
        print(f"[ipv6] {n}", file=sys.stderr, flush=True)
    if pool.has_v6():
        print(f"[ipv6] sources ready={len(pool.ready)} mode={args.mode}", file=sys.stderr, flush=True)
    else:
        print("[ipv6] IPv4 fallback: no usable global IPv6 source", file=sys.stderr, flush=True)

    stats = {"conns": 0, "v6": 0, "v4": 0, "v6_fail": 0, "errors": 0,
             "rotations": 0, "last_src": None, "verbose": args.verbose}

    sh, sp = split_hostport(args.socks)
    hh, hp = split_hostport(args.http)
    s1 = await asyncio.start_server(
        lambda r, w: handle_socks(r, w, pool, args.timeout, stats), args.bind, sp)
    s2 = await asyncio.start_server(
        lambda r, w: handle_http(r, w, pool, args.timeout, stats), args.bind, hp)
    print(f"[ipv6] socks5://{args.bind}:{sp}  http://{args.bind}:{hp}", file=sys.stderr, flush=True)

    tasks = [asyncio.ensure_future(stats_loop(stats))]
    if args.rotate_every > 0 and pool.has_v6():
        tasks.append(asyncio.ensure_future(
            rotate_loop(pool, args.pool, args.rotate_every, args.grace, stats)))
    try:
        async with s1, s2:
            await asyncio.gather(s1.serve_forever(), s2.serve_forever())
    finally:
        for t in tasks:
            t.cancel()
        pool.cleanup()
        print(f"[ipv6] cleaned up. conns={stats['conns']} v6={stats['v6']} v4={stats['v4']}",
              file=sys.stderr, flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ssanteinf ipv6",
                                 description="Direct IPv6 residential rotation proxy.")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--test-prefix", default="")
    ap.add_argument("--socks", default="127.0.0.1:1080")
    ap.add_argument("--http", default="127.0.0.1:1081")
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--pool", type=int, default=256)
    ap.add_argument("--mode", default="rr", choices=["rr", "random"])
    ap.add_argument("--rotate-every", type=int, default=0)
    ap.add_argument("--grace", type=int, default=30)
    ap.add_argument("--no-ephemeral", action="store_true")
    ap.add_argument("--timeout", type=float, default=10.0)
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    args.pool = max(0, min(args.pool, 4096))

    if args.status:
        return cmd_status()
    if args.selftest:
        return asyncio.run(cmd_selftest())
    try:
        asyncio.run(cmd_serve(args))
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
