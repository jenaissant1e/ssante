#!/usr/bin/env python3
"""IVY residential coordinator.

A SOCKS5 front end whose exits are volunteer home connections. Nodes dial in over
a token-authenticated control channel; every CONNECT is handed to a node, which
opens the target from its own network and splices the bytes back.

    py -3 coord.py --token <secret> --socks-port 1080 --node-port 1081

Point the gateway at socks5h://<host>:1080. Each SOCKS session becomes one exit.
If --socks-pass is set, the SOCKS username selects a node tag and the password
must match: socks5h://home:secret@host:1080.

Put this on a host with a public address (a VPS). Nodes run at home; the
coordinator never opens the target itself.
"""

from __future__ import annotations

import argparse
import asyncio
import hmac
import ipaddress
import json
import re
import ssl
import struct
import sys
import time

from protocol import ACK, CLOSE, DATA, OPEN, PING, FrameWriter, ProtocolError, read_frame, read_handshake

MAX_STREAMS = 256
MAX_OPEN_RETRIES = 3
OPEN_TIMEOUT = 12.0
NODE_SILENCE = 60.0

_TAG_RE = re.compile(r"[^A-Za-z0-9._-]")


def socks_reply(code: int) -> bytes:
    return bytes([5, code, 0, 1, 0, 0, 0, 0, 0, 0])


def sanitize_tag(tag: str) -> str:
    clean = _TAG_RE.sub("", tag)[:32]
    return clean or "home"


class Node:
    """One volunteer connection and the streams it carries."""

    def __init__(self, node_id: int, tag: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.id = node_id
        self.tag = tag
        self.reader = reader
        self.writer = FrameWriter(writer)
        self.created = time.monotonic()
        self.last_seen = self.created
        self.load = 0
        self.alive = True
        self.pending: dict[int, asyncio.Future] = {}
        self.streams: dict[int, "Session"] = {}

    async def read_loop(self) -> None:
        while True:
            kind, sid, payload = await read_frame(self.reader)
            self.last_seen = time.monotonic()
            if kind == ACK:
                future = self.pending.pop(sid, None)
                if future is not None and not future.done():
                    try:
                        future.set_result(json.loads(payload or b"{}"))
                    except ValueError:
                        future.set_exception(ProtocolError("bad ack"))
            elif kind == DATA:
                session = self.streams.get(sid)
                if session is not None:
                    session.feed(payload)
            elif kind == CLOSE:
                session = self.streams.get(sid)
                if session is not None:
                    session.close_from_node()
            elif kind == PING:
                pass
            else:
                raise ProtocolError("unexpected frame %r" % kind)

    def fail(self, reason: str) -> None:
        self.alive = False
        for future in list(self.pending.values()):
            if not future.done():
                future.set_exception(ConnectionError(reason))
        self.pending.clear()
        for session in list(self.streams.values()):
            session.close_from_node()
        self.streams.clear()
        self.writer.close()


class Session:
    """One client connection bridged to one node stream."""

    def __init__(self, node: Node, sid: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.node = node
        self.sid = sid
        self.reader = reader
        self.writer = writer
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=256)
        self.done = False
        self.finished = False
        self.tasks: list[asyncio.Task] = []

    def start(self) -> None:
        self.tasks = [
            asyncio.create_task(self._client_to_node()),
            asyncio.create_task(self._node_to_client()),
        ]

    def feed(self, data: bytes) -> None:
        if self.done:
            return
        try:
            self.queue.put_nowait(data)
        except asyncio.QueueFull:
            self.close_from_node()

    def close_from_node(self) -> None:
        if self.done:
            return
        self.done = True
        try:
            self.queue.put_nowait(None)
        except asyncio.QueueFull:
            pass

    async def _client_to_node(self) -> None:
        try:
            while True:
                data = await self.reader.read(65536)
                if not data:
                    break
                await self.node.writer.send(DATA, self.sid, data)
        except (ConnectionError, ProtocolError, asyncio.CancelledError):
            pass
        finally:
            try:
                await self.node.writer.send(CLOSE, self.sid)
            except Exception:
                pass
            self._finish()

    async def _node_to_client(self) -> None:
        try:
            while True:
                data = await self.queue.get()
                if data is None:
                    break
                self.writer.write(data)
                await self.writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            self._finish()

    def _finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        self.done = True
        for task in self.tasks:
            if task is not asyncio.current_task():
                task.cancel()
        self.node.streams.pop(self.sid, None)
        self.node.load = max(0, self.node.load - 1)
        try:
            self.writer.close()
        except Exception:
            pass


class Coordinator:
    def __init__(
        self,
        token: str,
        socks_host: str = "127.0.0.1",
        socks_port: int = 1080,
        node_host: str = "127.0.0.1",
        node_port: int = 1081,
        socks_pass: str | None = None,
        default_tag: str | None = None,
        tls: ssl.SSLContext | None = None,
    ) -> None:
        self.token = token
        self.socks_host = socks_host
        self.socks_port = socks_port
        self.node_host = node_host
        self.node_port = node_port
        self.socks_pass = socks_pass
        self.default_tag = default_tag
        self.tls = tls
        self.nodes: dict[int, Node] = {}
        self._next_id = 1
        self._sid = 0
        self._servers: list[asyncio.AbstractServer] = []
        self._reaper: asyncio.Task | None = None

    async def start(self) -> None:
        socks = await asyncio.start_server(self.handle_socks, self.socks_host, self.socks_port)
        nodes = await asyncio.start_server(self.handle_node, self.node_host, self.node_port, ssl=self.tls)
        self._servers = [socks, nodes]
        self.socks_port = socks.sockets[0].getsockname()[1]
        self.node_port = nodes.sockets[0].getsockname()[1]
        self._reaper = asyncio.create_task(self._reap())

    async def close(self) -> None:
        if self._reaper is not None:
            self._reaper.cancel()
        for server in self._servers:
            server.close()
        for node in list(self.nodes.values()):
            self.remove(node)

    # -- registry ---------------------------------------------------------

    def add(self, node: Node) -> None:
        self.nodes[node.id] = node

    def remove(self, node: Node) -> None:
        self.nodes.pop(node.id, None)
        node.fail("exit left")

    def pick(self, tag: str | None, tried: set[int]) -> Node | None:
        wanted = self.default_tag if tag in (None, "", "any", "*") else tag
        candidates = [
            node
            for node in self.nodes.values()
            if node.alive and node.load < MAX_STREAMS and node.id not in tried
        ]
        if wanted:
            candidates = [node for node in candidates if node.tag == wanted]
        if not candidates:
            return None
        return min(candidates, key=lambda node: (node.load, node.created))

    def next_sid(self) -> int:
        self._sid = (self._sid + 1) & 0xFFFFFFFF
        if self._sid == 0:
            self._sid = 1
        return self._sid

    async def _reap(self) -> None:
        while True:
            await asyncio.sleep(20)
            now = time.monotonic()
            for node in list(self.nodes.values()):
                if now - node.last_seen > NODE_SILENCE:
                    self.remove(node)

    # -- node control -----------------------------------------------------

    async def handle_node(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            token, tag = await read_handshake(reader)
        except Exception:
            writer.close()
            return
        if not hmac.compare_digest(token, self.token):
            try:
                writer.write(b"ERR auth\n")
                await writer.drain()
            except Exception:
                pass
            writer.close()
            return
        node = Node(self._next_id, sanitize_tag(tag), reader, writer)
        self._next_id += 1
        self.add(node)
        try:
            writer.write(("OK %d\n" % node.id).encode())
            await writer.drain()
            await node.read_loop()
        except (ConnectionError, ProtocolError, asyncio.CancelledError):
            pass
        finally:
            self.remove(node)

    # -- SOCKS5 front -----------------------------------------------------

    async def handle_socks(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            tag = await self._greet(reader, writer)
            if tag is False:
                return
            host, port = await self._request(reader)
            node, sid = await self.open_stream(host, port, tag)  # type: ignore[arg-type]
        except Exception:
            try:
                writer.write(socks_reply(1))
                await writer.drain()
            except Exception:
                pass
            writer.close()
            return
        writer.write(socks_reply(0))
        await writer.drain()
        session = Session(node, sid, reader, writer)
        node.streams[sid] = session
        session.start()

    async def _greet(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            version, count = await reader.readexactly(2)
            methods = await reader.readexactly(count)
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()
            return False
        if version != 5:
            writer.close()
            return False
        if self.socks_pass is None:
            if 0 not in methods:
                writer.write(b"\x05\xff")
                await writer.drain()
                writer.close()
                return False
            writer.write(b"\x05\x00")
            await writer.drain()
            return None
        if 2 not in methods:
            writer.write(b"\x05\xff")
            await writer.drain()
            writer.close()
            return False
        writer.write(b"\x05\x02")
        await writer.drain()
        try:
            _, ulen = await reader.readexactly(2)
            user = (await reader.readexactly(ulen)).decode("utf-8", "replace")
            (plen,) = await reader.readexactly(1)
            password = (await reader.readexactly(plen)).decode("utf-8", "replace")
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()
            return False
        if not hmac.compare_digest(password, self.socks_pass):
            writer.write(b"\x01\x01")
            await writer.drain()
            writer.close()
            return False
        writer.write(b"\x01\x00")
        await writer.drain()
        return user or None

    async def _request(self, reader: asyncio.StreamReader):
        version, command, _, atyp = await reader.readexactly(4)
        if version != 5 or command != 1:
            raise ValueError("only CONNECT is supported")
        if atyp == 1:
            host = str(ipaddress.IPv4Address(await reader.readexactly(4)))
        elif atyp == 3:
            length = (await reader.readexactly(1))[0]
            host = (await reader.readexactly(length)).decode("ascii", "replace")
        elif atyp == 4:
            host = str(ipaddress.IPv6Address(await reader.readexactly(16)))
        else:
            raise ValueError("bad address type")
        port = struct.unpack("!H", await reader.readexactly(2))[0]
        return host, port

    async def open_stream(self, host: str, port: int, tag: str | None):
        tried: set[int] = set()
        last_error = "no residential exit available"
        for _ in range(MAX_OPEN_RETRIES):
            node = self.pick(tag, tried)
            if node is None:
                raise ConnectionError(last_error)
            tried.add(node.id)
            sid = self.next_sid()
            future: asyncio.Future = asyncio.get_running_loop().create_future()
            node.pending[sid] = future
            node.load += 1
            try:
                await node.writer.send(OPEN, sid, json.dumps({"host": host, "port": port}).encode())
                result = await asyncio.wait_for(future, OPEN_TIMEOUT)
            except Exception as exc:
                node.pending.pop(sid, None)
                node.load = max(0, node.load - 1)
                last_error = str(exc) or last_error
                continue
            if result.get("ok"):
                return node, sid
            node.load = max(0, node.load - 1)
            last_error = result.get("error") or "exit refused the target"
        raise ConnectionError(last_error)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="IVY residential exit coordinator")
    parser.add_argument("--token", required=True, help="shared secret the nodes present")
    parser.add_argument("--socks-host", default="127.0.0.1")
    parser.add_argument("--socks-port", type=int, default=1080)
    parser.add_argument("--node-host", default="127.0.0.1", help="0.0.0.0 on a public host")
    parser.add_argument("--node-port", type=int, default=1081)
    parser.add_argument("--socks-pass", default=None, help="require RFC1929 auth; username selects the tag")
    parser.add_argument("--default-tag", default=None, help="use nodes with this tag when the username is empty")
    parser.add_argument("--tls-cert", default=None)
    parser.add_argument("--tls-key", default=None)
    return parser


async def run(args: argparse.Namespace) -> None:
    tls = None
    if args.tls_cert or args.tls_key:
        if not (args.tls_cert and args.tls_key):
            raise SystemExit("--tls-cert and --tls-key go together")
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(args.tls_cert, args.tls_key)
    coordinator = Coordinator(
        token=args.token,
        socks_host=args.socks_host,
        socks_port=args.socks_port,
        node_host=args.node_host,
        node_port=args.node_port,
        socks_pass=args.socks_pass,
        default_tag=args.default_tag,
        tls=tls,
    )
    await coordinator.start()
    print("[coord] socks5 on %s:%d" % (args.socks_host, coordinator.socks_port))
    print("[coord] nodes  on %s:%d%s" % (args.node_host, coordinator.node_port, " (tls)" if tls else ""))
    print("[coord] gateway: socks5h://%s:%d" % (args.socks_host, coordinator.socks_port))
    stop = asyncio.Event()
    try:
        loop = asyncio.get_running_loop()
        for sig in ("SIGINT", "SIGTERM"):
            handler = getattr(__import__("signal"), sig, None)
            if handler is not None:
                try:
                    loop.add_signal_handler(handler, stop.set)
                except (NotImplementedError, RuntimeError):
                    pass
    except Exception:
        pass
    try:
        await stop.wait() if sys.platform != "win32" else await asyncio.Future()
    finally:
        await coordinator.close()


def main() -> None:
    args = build_parser().parse_args()
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
