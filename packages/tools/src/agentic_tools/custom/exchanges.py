"""The explorer's History (15.8): every JSON-RPC message of one session, kept in memory.

An *exchange* is a request with its response, or a notification. The log is bounded (200
exchanges or 4 MB, oldest dropped first, and it counts what it dropped), each body is cut past
256 KB, and every message is redacted of the connection's secret before it is kept. Nothing here
is stored anywhere else."""

import asyncio
import json
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Literal, cast

from pydantic import BaseModel, Field, JsonValue

from agentic_secrets.redact import redact, redact_json

MAX_ENTRIES: Final = 200
MAX_BYTES: Final = 4 * 1024 * 1024
BODY_CAP: Final = 256 * 1024
"""The most bytes of one request or response that are kept."""

SERVER_REQUESTS: Final = frozenset({"sampling/createMessage", "elicitation/create", "roots/list"})
"""What a server may ask a client for; the platform answers none of them."""
MISSING_CAPABILITY: Final = -32021
"""`MissingRequiredClientCapability`: how a 2026-07-28 server says it needed one of those."""

_ACK = "notifications/subscriptions/acknowledged"
_CANCELLED = "notifications/cancelled"
_LISTEN = "subscriptions/listen"

type ExchangeDirection = Literal["client", "server"]
type ExchangeKind = Literal["request", "notification"]
type ExchangeStatus = Literal["pending", "ok", "error"]


class ExchangeSummary(BaseModel):
    """One exchange without its bodies."""

    seq: int
    direction: ExchangeDirection = Field(description="Who sent the first message.")
    kind: ExchangeKind
    method: str
    status: ExchangeStatus
    error_code: int | None = Field(default=None, description="The JSON-RPC error code.")
    ms: int | None = Field(default=None, description="Until the response; none for a notice.")
    request_bytes: int
    response_bytes: int = 0
    at: datetime


class ExchangeDetail(ExchangeSummary):
    """One exchange with its messages as sent and received, redacted. A message over 256 KB is
    cut to text and says so."""

    request: JsonValue
    request_cut: bool = False
    response: JsonValue = None
    response_cut: bool = False


@dataclass
class Entry:
    seq: int
    rev: int
    """The log's revision when the entry last changed: the event id a stream replays from."""
    direction: ExchangeDirection
    kind: ExchangeKind
    method: str
    status: ExchangeStatus
    request: JsonValue
    request_bytes: int
    request_cut: bool
    at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started: float = field(default_factory=time.monotonic)
    response: JsonValue = None
    response_bytes: int = 0
    response_cut: bool = False
    ms: int | None = None
    error_code: int | None = None
    request_id: str | None = None

    @property
    def size(self) -> int:
        return min(self.request_bytes, BODY_CAP) + min(self.response_bytes, BODY_CAP)

    def summary(self) -> ExchangeSummary:
        return ExchangeSummary(
            seq=self.seq,
            direction=self.direction,
            kind=self.kind,
            method=self.method,
            status=self.status,
            error_code=self.error_code,
            ms=self.ms,
            request_bytes=self.request_bytes,
            response_bytes=self.response_bytes,
            at=self.at,
        )

    def detail(self) -> ExchangeDetail:
        return ExchangeDetail(
            **self.summary().model_dump(),
            request=self.request,
            request_cut=self.request_cut,
            response=self.response,
            response_cut=self.response_cut,
        )


def _kept(message: dict[str, Any]) -> tuple[JsonValue, int, bool]:
    """`message` redacted, its size in bytes, and cut to text when it is over the cap."""
    redacted = redact_json(cast(JsonValue, message))
    text = json.dumps(redacted, ensure_ascii=False)
    data = text.encode()
    if len(data) <= BODY_CAP:
        return redacted, len(data), False
    return data[:BODY_CAP].decode(errors="ignore"), len(data), True


class ExchangeLog:
    """The exchanges of one session, in order. `changed` is replaced after every change: take it
    before reading, then wait on it."""

    def __init__(self, max_entries: int = MAX_ENTRIES, max_bytes: int = MAX_BYTES) -> None:
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._entries: OrderedDict[int, Entry] = OrderedDict()
        self._seq = 0
        self._bytes = 0
        self._pending: dict[tuple[ExchangeDirection, str], int] = {}
        self.rev = 0
        self.dropped = 0
        self.refusals = 0
        """How many times the server asked the client for something."""
        self.modern = False
        """A 2026-07-28 session: the client's cancellations are never sent."""
        self.changed = asyncio.Event()

    def __len__(self) -> int:
        return len(self._entries)

    def bump(self) -> int:
        self.rev += 1
        changed, self.changed = self.changed, asyncio.Event()
        changed.set()
        return self.rev

    def get(self, seq: int) -> Entry | None:
        return self._entries.get(seq)

    def since(self, rev: int) -> list[Entry]:
        """The entries that changed after revision `rev`, in the order they changed."""
        return sorted((e for e in self._entries.values() if e.rev > rev), key=lambda e: e.rev)

    def all(self) -> list[Entry]:
        return list(self._entries.values())

    def sent(self, message: dict[str, Any]) -> None:
        """A message the client writes to the server."""
        method = message.get("method")
        if method == _CANCELLED:
            params = cast(dict[str, Any], message.get("params") or {})
            self._abandon(str(params.get("requestId")))
            if self.modern:
                return
        self._record("client", message)

    def received(self, message: dict[str, Any]) -> None:
        """A message the server sent."""
        method = message.get("method")
        if method in SERVER_REQUESTS and "id" in message:
            self.refusals += 1
        error = message.get("error")
        if (
            isinstance(error, dict)
            and cast(dict[str, Any], error).get("code") == MISSING_CAPABILITY
        ):
            self.refusals += 1
        result = message.get("result")
        if isinstance(result, dict):
            body = cast(dict[str, Any], result)
            if body.get("resultType") == "input_required" and body.get("inputRequests"):
                self.refusals += 1
        if method != _ACK:
            self._record("server", message)

    def fail_pending(self) -> None:
        """Mark the requests still waiting for an answer as failed (the `listen` request waits for
        as long as the session)."""
        for key, seq in list(self._pending.items()):
            entry = self._entries.get(seq)
            if entry is not None and entry.method != _LISTEN and entry.direction == "client":
                self._finish(entry, "error")
                del self._pending[key]

    def _abandon(self, request_id: str) -> None:
        seq = self._pending.pop(("client", request_id), None)
        entry = self._entries.get(seq) if seq is not None else None
        if entry is not None and entry.method != _LISTEN:
            self._finish(entry, "error")

    def _finish(self, entry: Entry, status: ExchangeStatus) -> None:
        entry.status = status
        entry.ms = int((time.monotonic() - entry.started) * 1000)
        entry.rev = self.bump()

    def _record(self, direction: ExchangeDirection, message: dict[str, Any]) -> None:
        method = message.get("method")
        if method is None:
            self._respond(direction, message)
            return
        kind: ExchangeKind = "request" if "id" in message else "notification"
        request, size, cut = _kept(message)
        self._seq += 1
        entry = Entry(
            seq=self._seq,
            rev=0,
            direction=direction,
            kind=kind,
            method=redact(str(method)),
            status="pending" if kind == "request" else "ok",
            request=request,
            request_bytes=size,
            request_cut=cut,
        )
        if kind == "request":
            entry.request_id = str(message["id"])
            self._pending[(direction, entry.request_id)] = entry.seq
        self._entries[entry.seq] = entry
        self._bytes += entry.size
        entry.rev = self.bump()
        self._trim()

    def _respond(self, direction: ExchangeDirection, message: dict[str, Any]) -> None:
        asker: ExchangeDirection = "server" if direction == "client" else "client"
        seq = self._pending.pop((asker, str(message.get("id"))), None)
        entry = self._entries.get(seq) if seq is not None else None
        if entry is None:
            return
        self._bytes -= entry.size
        entry.response, entry.response_bytes, entry.response_cut = _kept(message)
        self._bytes += entry.size
        error = message.get("error")
        if isinstance(error, dict):
            code = cast(dict[str, Any], error).get("code")
            entry.error_code = code if isinstance(code, int) else None
            self._finish(entry, "error")
        else:
            self._finish(entry, "ok")
        self._trim()

    def _trim(self) -> None:
        while self._entries and (
            len(self._entries) > self._max_entries or self._bytes > self._max_bytes
        ):
            _, old = self._entries.popitem(last=False)
            self._bytes -= old.size
            self.dropped += 1
            if old.request_id is not None:
                self._pending.pop((old.direction, old.request_id), None)
