"""Wire format for the IVY residential exit network.

A node dials the coordinator, states its token and tag on one text line, and then
speaks length-prefixed frames. Every frame carries a one-byte kind and a 32-bit
stream id, so a single control connection multiplexes any number of tunnels.

    kind  direction      payload
    O     coord -> node  JSON {"host": "...", "port": 443}   open a target
    A     node -> coord  JSON {"ok": true} | {"ok": false, "error": "..."}
    D     both           raw bytes for that stream
    C     both           stream closed, payload empty
    P     node -> coord  heartbeat, payload empty
"""

from __future__ import annotations

import asyncio
import struct

MAGIC = "IVYNODE/1"
HEADER = struct.Struct("!cII")
MAX_FRAME = 1 << 20

OPEN = b"O"
ACK = b"A"
DATA = b"D"
CLOSE = b"C"
PING = b"P"


class ProtocolError(Exception):
    """The peer sent something the format does not allow."""


def encode(kind: bytes, sid: int = 0, payload: bytes = b"") -> bytes:
    if len(payload) > MAX_FRAME:
        raise ProtocolError("frame too large: %d" % len(payload))
    return HEADER.pack(kind[:1], sid & 0xFFFFFFFF, len(payload)) + payload


async def read_frame(reader: asyncio.StreamReader):
    try:
        head = await reader.readexactly(HEADER.size)
    except asyncio.IncompleteReadError as exc:
        raise ConnectionError("peer closed the control channel") from exc
    kind, sid, length = HEADER.unpack(head)
    if length > MAX_FRAME:
        raise ProtocolError("frame too large: %d" % length)
    payload = await reader.readexactly(length) if length else b""
    return kind, sid, payload


class FrameWriter:
    """Serializes frames from several tasks onto one connection."""

    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self._writer = writer
        self._lock = asyncio.Lock()

    async def send(self, kind: bytes, sid: int = 0, payload: bytes = b"") -> None:
        frame = encode(kind, sid, payload)
        async with self._lock:
            self._writer.write(frame)
            await self._writer.drain()

    def close(self) -> None:
        self._writer.close()


async def write_handshake(writer: asyncio.StreamWriter, token: str, tag: str) -> None:
    writer.write(("%s %s %s\n" % (MAGIC, token, tag)).encode("utf-8"))
    await writer.drain()


async def read_handshake(reader: asyncio.StreamReader):
    try:
        line = await asyncio.wait_for(reader.readline(), 10)
    except asyncio.TimeoutError as exc:
        raise ProtocolError("handshake timed out") from exc
    if not line or len(line) > 512:
        raise ProtocolError("bad handshake")
    parts = line.decode("utf-8", "replace").strip().split(" ")
    if len(parts) != 3 or parts[0] != MAGIC:
        raise ProtocolError("bad handshake")
    return parts[1], parts[2]
