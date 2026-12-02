#!/usr/bin/env python3
"""End-to-end test for the residential coordinator and node.

Starts an origin HTTP server, a coordinator, and two nodes on loopback, then
drives real SOCKS5 sessions through each path:

  * a tunneled GET reaches the origin and returns its body
  * five concurrent sessions share one node without interleaving
  * a tag with no node is refused
  * a node that blocks private addresses refuses a loopback target
  * a bad password and a bad token are rejected

    py -3 selftest.py
"""

from __future__ import annotations

import asyncio
import struct
import sys

from coord import Coordinator
from node import Agent
from protocol import read_handshake

BODY = b"IVY-ORIGIN"

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print("PASS  %s" % name)
    else:
        failures.append(name)
        print("FAIL  %s %s" % (name, detail))


async def origin_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    except Exception:
        pass
    writer.write(
        b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s"
        % (len(BODY), BODY)
    )
    await writer.drain()
    writer.close()


async def socks_connect(reader, writer, host: str, port: int, user: str = "", password: str = "") -> bool:
    writer.write(b"\x05\x01\x02")
    await writer.drain()
    version, method = await reader.readexactly(2)
    if version != 5 or method != 2:
        return False
    username = user.encode()
    secret = password.encode()
    writer.write(b"\x01" + bytes([len(username)]) + username + bytes([len(secret)]) + secret)
    await writer.drain()
    _, status = await reader.readexactly(2)
    if status != 0:
        return False
    encoded = host.encode()
    writer.write(b"\x05\x01\x00\x03" + bytes([len(encoded)]) + encoded + struct.pack("!H", port))
    await writer.drain()
    version, reply, _, atyp = await reader.readexactly(4)
    if version != 5:
        return False
    if atyp == 1:
        await reader.readexactly(4)
    elif atyp == 3:
        await reader.readexactly((await reader.readexactly(1))[0])
    elif atyp == 4:
        await reader.readexactly(16)
    await reader.readexactly(2)
    return reply == 0


async def request(coord_port: int, origin_port: int, user: str, password: str) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", coord_port)
    try:
        if not await socks_connect(reader, writer, "127.0.0.1", origin_port, user, password):
            return b""
        writer.write(b"GET / HTTP/1.0\r\nHost: origin\r\n\r\n")
        await writer.drain()
        return await asyncio.wait_for(reader.read(), 10)
    finally:
        writer.close()


async def main() -> int:
    origin = await asyncio.start_server(origin_handler, "127.0.0.1", 0)
    origin_port = origin.sockets[0].getsockname()[1]

    coordinator = Coordinator(token="t0ken", socks_port=0, node_port=0, socks_pass="pw")
    await coordinator.start()

    home = Agent("127.0.0.1", coordinator.node_port, "t0ken", "home", allow_private=True)
    public = Agent("127.0.0.1", coordinator.node_port, "t0ken", "public", allow_private=False)
    home_task = asyncio.create_task(home.run())
    public_task = asyncio.create_task(public.run())
    try:
        await asyncio.wait_for(home.connected.wait(), 5)
        await asyncio.wait_for(public.connected.wait(), 5)
        deadline = asyncio.get_running_loop().time() + 2
        while len(coordinator.nodes) < 2 and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.05)
        check("both nodes registered", len(coordinator.nodes) == 2, str(len(coordinator.nodes)))

        body = await request(coordinator.socks_port, origin_port, "home", "pw")
        check("tunnel returns origin body", BODY in body, body[:80].decode("latin-1", "replace"))

        results = await asyncio.gather(
            *[request(coordinator.socks_port, origin_port, "home", "pw") for _ in range(5)]
        )
        check("five concurrent tunnels", all(BODY in item for item in results), str([len(item) for item in results]))
        await asyncio.sleep(0.2)
        home_node = next(node for node in coordinator.nodes.values() if node.tag == "home")
        check("stream count returns to zero", home_node.load == 0, str(home_node.load))

        refused = await request(coordinator.socks_port, origin_port, "nowhere", "pw")
        check("unknown tag refused", refused == b"")

        blocked = await request(coordinator.socks_port, origin_port, "public", "pw")
        check("private target blocked on public node", blocked == b"")

        bad_password = await request(coordinator.socks_port, origin_port, "home", "wrong")
        check("bad password refused", bad_password == b"")

        reader, writer = await asyncio.open_connection("127.0.0.1", coordinator.node_port)
        writer.write(b"IVYNODE/1 nope home\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), 5)
        check("bad token rejected", line.startswith(b"ERR"), line.decode("latin-1", "replace").strip())
        writer.close()
    finally:
        home.stopping = True
        public.stopping = True
        home_task.cancel()
        public_task.cancel()
        await coordinator.close()
        origin.close()

    print("")
    if failures:
        print("%d failed: %s" % (len(failures), ", ".join(failures)))
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
