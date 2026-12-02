"""Retry, replay and error classification for the gateway.

The gateway's job is to make a dying exit invisible to the application. Three
mechanisms do that:

* **classify** — every failure becomes a kind (reset, refused, timeout, dns,
  limit) so the pool benches an exit for the right reason and /status shows it;
* **replay** — a request is buffered before it is sent, so a failure that
  happens before the first response byte is re-sent through the next exit
  instead of surfacing as an error;
* **budget** — an exit that has served N requests is rotated out *before* the
  provider's free-tier wall is hit, not after.

The retry matrix is deliberately conservative about request bodies: a status
that means "the origin rejected or never saw this request" is replayed for any
method; anything else is replayed only for safe methods.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass, field
from typing import Optional, Set, Tuple

__all__ = [
    "RETRY_STATUSES",
    "REJECTED_STATUSES",
    "SAFE_METHODS",
    "RetryPolicy",
    "classify",
    "read_response_head",
]

# Statuses worth another exit. 429 is the free-tier wall; 403/407 are the
# "your IP is blocked" family; the 5xx set is the proxy's own failure.
RETRY_STATUSES = frozenset({403, 407, 408, 425, 429, 500, 502, 503, 504, 520, 522, 524})

# Subset where the origin either rejected the request or never saw it, so a
# replay cannot double-submit anything.
REJECTED_STATUSES = frozenset({403, 407, 408, 425, 429, 502, 503, 504, 520, 522, 524})

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

_WIN_ERRORS = {
    10051: "unreachable",
    10053: "aborted",
    10054: "reset",
    10060: "timeout",
    10061: "refused",
    10065: "unreachable",
    11001: "dns",
}

_TEXT_ERRORS = (
    ("reset", "reset"),
    ("aborted", "aborted"),
    ("refused", "refused"),
    ("timed out", "timeout"),
    ("timeout", "timeout"),
    ("unreachable", "unreachable"),
    ("closed", "closed"),
    ("handshake", "handshake"),
)


def classify(exc: BaseException) -> str:
    """Map an exception to a short failure kind."""
    if isinstance(exc, socket.gaierror):
        return "dns"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "timeout"
    if isinstance(exc, ConnectionResetError):
        return "reset"
    if isinstance(exc, ConnectionRefusedError):
        return "refused"
    if isinstance(exc, ConnectionAbortedError):
        return "aborted"
    code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
    if code in _WIN_ERRORS:
        return _WIN_ERRORS[code]
    text = str(exc).lower()
    for needle, kind in _TEXT_ERRORS:
        if needle in text:
            return kind
    return "error"


@dataclass
class RetryPolicy:
    attempts: int = 4
    retry_statuses: Set[int] = field(default_factory=lambda: set(RETRY_STATUSES))
    replay_limit: int = 8 * 1024 * 1024
    max_requests_per_exit: int = 0
    backoff: float = 0.12

    def wants_status(self, status: int) -> bool:
        return status in self.retry_statuses

    def may_replay(self, method: str, status: int) -> bool:
        upper = method.upper()
        if upper in SAFE_METHODS:
            return True
        return status in REJECTED_STATUSES

    def wants_error(self, kind: str) -> bool:
        # Every transport failure is retryable: nothing reached the origin
        # far enough to produce a response.
        return kind not in ("payload",)


def read_response_head(
    sock: socket.socket, timeout: float, limit: int = 65536
) -> Tuple[int, bytes, bytes]:
    """Read up to the end of the response head; return (status, head, leftover)."""
    sock.settimeout(timeout)
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > limit:
            break
    sock.settimeout(None)
    head = bytes(buf)
    if not head:
        # Nothing at all: the exit closed without answering.
        return 0, b"", b""
    head_part, _, leftover = head.partition(b"\r\n\r\n")
    status = 0
    first = head_part.split(b"\r\n", 1)[0].decode("latin-1", "replace")
    pieces = first.split(" ")
    if len(pieces) >= 2:
        try:
            status = int(pieces[1])
        except ValueError:
            status = 0
    if b"\r\n\r\n" not in head:
        # Truncated head: hand back what arrived, the caller treats status 0
        # as a dead exit.
        return status, head, b""
    return status, head_part + b"\r\n\r\n", leftover
