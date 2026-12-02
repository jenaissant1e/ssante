#!/usr/bin/env python3
"""IVY residential exit node.

Run this on a machine whose connection you want to lend to the pool - a home PC,
a laptop on hotel Wi-Fi, a phone hotspot. It dials the coordinator over one
control connection and opens targets from that machine's network when asked.

    py -3 node.py --coord vps.example.net --token <secret> --tag home

Every SOCKS session through the coordinator can land on this node, and the
target sees this machine's public address. Nothing listens inbound here.
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import socket
import ssl
import sys

from protocol import ACK, CLOSE, DATA, OPEN, PING, FrameWriter, ProtocolError, read_frame, write_handshake


class Upstream:
    __slots__ = ("reader", "writer", "task")

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.task: asyncio.Task | None = None


class Agent:
    def __init__(
        self,
        host: str,
        port: int,
        token: str,
        tag: str,
        tls: ssl.SSLContext | None = None,
        allow_private: bool = False,
        allow_ports: set[int] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.token = token
        self.tag = tag
        self.tls = tls
        self.allow_private = allow_private
        self.allow_ports = allow_ports
        self.upstreams: dict[int, Upstream] = {}
        self.connected = asyncio.Event()
        self.stopping = False

    async def run(self) -> None:
        delay = 1.0
        while not self.stopping:
            try:
                await self._connect_once()
                delay = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print("[node] %s; retrying in %.0fs" % (exc, delay))
                await asyncio.sleep(delay)
                delay = min(delay * 2.0, 60.0)

    async def _connect_once(self) -> None:
        reader, writer = await asyncio.open_connection(
            self.host,
            self.port,
            ssl=self.tls,
            server_hostname=self.host if self.tls is not None else None,
        )
        try:
            await write_handshake(writer, self.token, self.tag)
            line = await asyncio.wait_for(reader.readline(), 10)
            if not line.startswith(b"OK "):
                raise RuntimeError(line.decode("utf-8", "replace").strip() or "coordinator refused the node")
        except Exception:
            writer.close()
            raise
        frames = FrameWriter(writer)
        self.upstreams = {}
        self.connected.set()
        print("[node] connected as %r to %s:%d" % (self.tag, self.host, self.port))
        heartbeat = asyncio.create_task(self._heartbeat(frames))
        try:
            await self._read_loop(reader, frames)
        finally:
            self.connected.clear()
            heartbeat.cancel()
            for upstream in list(self.upstreams.values()):
                self._close(upstream)
            self.upstreams.clear()
            writer.close()

    async def _heartbeat(self, frames: FrameWriter) -> None:
        try:
            while True:
                await asyncio.sleep(15)
                await frames.send(PING)
        except (ConnectionError, ProtocolError, asyncio.CancelledError):
            pass

    async def _read_loop(self, reader: asyncio.StreamReader, frames: FrameWriter) -> None:
        while True:
            kind, sid, payload = await read_frame(reader)
            if kind == OPEN:
                asyncio.create_task(self._open(sid, payload, frames))
            elif kind == DATA:
                upstream = self.upstreams.get(sid)
                if upstream is not None:
                    upstream.writer.write(payload)
                    await upstream.writer.drain()
            elif kind == CLOSE:
                upstream = self.upstreams.pop(sid, None)
                if upstream is not None:
                    self._close(upstream)
            else:
                raise ProtocolError("unexpected frame %r" % kind)

    async def _open(self, sid: int, payload: bytes, frames: FrameWriter) -> None:
        try:
            request = json.loads(payload)
            host = str(request["host"])
            port = int(request["port"])
        except Exception:
            await self._refuse(frames, sid, "bad open frame")
            return
        if self.allow_ports and port not in self.allow_ports:
            await self._refuse(frames, sid, "port %d not allowed on this node" % port)
            return
        try:
            address = await self._resolve(host, port)
            reader, writer = await asyncio.wait_for(asyncio.open_connection(address, port), 10)
        except Exception as exc:
            await self._refuse(frames, sid, str(exc) or exc.__class__.__name__)
            return
        upstream = Upstream(reader, writer)
        self.upstreams[sid] = upstream
        try:
            await frames.send(ACK, sid, b'{"ok":true}')
        except Exception:
            self.upstreams.pop(sid, None)
            self._close(upstream)
            return
        upstream.task = asyncio.create_task(self._pump(sid, upstream, frames))

    async def _pump(self, sid: int, upstream: Upstream, frames: FrameWriter) -> None:
        try:
            while True:
                chunk = await upstream.reader.read(65536)
                if not chunk:
                    break
                await frames.send(DATA, sid, chunk)
        except (ConnectionError, ProtocolError, asyncio.CancelledError):
            pass
        finally:
            try:
                await frames.send(CLOSE, sid)
            except Exception:
                pass
            self.upstreams.pop(sid, None)
            self._close(upstream)

    async def _refuse(self, frames: FrameWriter, sid: int, reason: str) -> None:
        try:
            await frames.send(ACK, sid, json.dumps({"ok": False, "error": reason}).encode())
        except (ConnectionError, ProtocolError):
            pass

    async def _resolve(self, host: str, port: int) -> str:
        loop = asyncio.get_running_loop()
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        for info in infos:
            candidate = info[4][0]
            try:
                address = ipaddress.ip_address(candidate)
            except ValueError:
                continue
            if not self.allow_private and (
                address.is_loopback
                or address.is_private
                or address.is_link_local
                or address.is_reserved
                or address.is_multicast
                or address.is_unspecified
            ):
                continue
            return candidate
        raise OSError("no permitted address for %s" % host)

    @staticmethod
    def _close(upstream: Upstream) -> None:
        if upstream.task is not None:
            upstream.task.cancel()
        try:
            upstream.writer.close()
        except Exception:
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="IVY residential exit node")
    parser.add_argument("--coord", required=True, help="coordinator host or IP")
    parser.add_argument("--node-port", type=int, default=1081)
    parser.add_argument("--token", required=True)
    parser.add_argument("--tag", default="home", help="region label the gateway can select")
    parser.add_argument("--tls", action="store_true", help="speak TLS to the coordinator")
    parser.add_argument("--tls-insecure", action="store_true", help="skip certificate verification")
    parser.add_argument("--tls-ca", default=None, help="CA bundle for a private certificate")
    parser.add_argument("--allow-private", action="store_true", help="permit targets on private and loopback ranges")
    parser.add_argument("--allow-port", type=int, action="append", default=None, help="restrict reachable ports; repeatable")
    return parser


def tls_context(args: argparse.Namespace) -> ssl.SSLContext | None:
    if not args.tls:
        return None
    if args.tls_insecure:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context
    return ssl.create_default_context(cafile=args.tls_ca)


def main() -> None:
    args = build_parser().parse_args()
    agent = Agent(
        host=args.coord,
        port=args.node_port,
        token=args.token,
        tag=args.tag,
        tls=tls_context(args),
        allow_private=args.allow_private,
        allow_ports=set(args.allow_port) if args.allow_port else None,
    )
    try:
        asyncio.run(agent.run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
