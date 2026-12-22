"""The explorer sessions of this API process (15.8).

A session is a live connection to a team's MCP server, so it lives in the memory of the process
that opened it: with several replicas the explorer's path needs session affinity, and any other
process answers `session_gone`. A session closes 60 s after its last event stream and request,
after 30 minutes in any case, when its connection's secret is replaced, when the server drops it
and when the API shuts down."""

import asyncio
import contextlib
import logging
import secrets
import time
from collections import Counter
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from agentic_runtime.custom_tools import CONNECTION_NOT_USABLE
from agentic_tools.custom import CallError, ExplorerSession

log = logging.getLogger(__name__)

IDLE_S = 60.0
LIFETIME_S = 30 * 60.0
PER_WORKSPACE = 10
PER_PROCESS = 20
SWEEP_S = 1.0

type CloseReason = Literal[
    "closed", "idle", "expired", "secret_replaced", "connection_lost", "shutdown"
]


class TooManySessionsError(Exception):
    pass


class SessionGoneError(Exception):
    pass


@dataclass
class Entry:
    session_id: str
    workspace_id: UUID
    connection_id: str
    host: str
    session: ExplorerSession
    expires_at: datetime
    deadline: float
    last_activity: float = field(default_factory=time.monotonic)
    streams: int = 0
    busy: int = 0
    closed: CloseReason | None = None


class ExplorerRegistry:
    """The process's open sessions and their limits."""

    def __init__(
        self,
        *,
        idle_s: float = IDLE_S,
        lifetime_s: float = LIFETIME_S,
        per_workspace: int = PER_WORKSPACE,
        per_process: int = PER_PROCESS,
        sweep_s: float = SWEEP_S,
    ) -> None:
        self.idle_s = idle_s
        self.lifetime_s = lifetime_s
        self.per_workspace = per_workspace
        self.per_process = per_process
        self.sweep_s = sweep_s
        self._entries: dict[str, Entry] = {}
        self._opening: Counter[UUID] = Counter()
        self._generation: Counter[tuple[UUID, str]] = Counter()
        self._closing: set[asyncio.Task[None]] = set()
        self._shut = False

    def __len__(self) -> int:
        return len(self._entries)

    def _room(self, workspace_id: UUID) -> None:
        here = sum(1 for e in self._entries.values() if e.workspace_id == workspace_id)
        if (
            len(self._entries) + self._opening.total() >= self.per_process
            or here + self._opening[workspace_id] >= self.per_workspace
        ):
            raise TooManySessionsError

    def generation(self, workspace_id: UUID, connection_id: str) -> int:
        """Take it before reading the secret: `open` refuses a session whose secret was
        replaced while it connected."""
        return self._generation[(workspace_id, connection_id)]

    async def open(
        self,
        workspace_id: UUID,
        connection_id: str,
        host: str,
        session: ExplorerSession,
        *,
        generation: int,
    ) -> Entry:
        """Connect `session` and keep it. Raises `TooManySessionsError` before anything is sent,
        and `CallError` when the server cannot be reached."""
        if self._shut:
            raise SessionGoneError
        self._room(workspace_id)
        self._opening[workspace_id] += 1
        try:
            await session.open()
        except BaseException:
            await session.aclose()
            raise
        finally:
            self._opening[workspace_id] -= 1
        if self._shut or generation != self.generation(workspace_id, connection_id):
            await session.aclose()
            raise CallError(CONNECTION_NOT_USABLE)
        entry = Entry(
            session_id=secrets.token_urlsafe(24),
            workspace_id=workspace_id,
            connection_id=connection_id,
            host=host,
            session=session,
            expires_at=datetime.now(UTC) + timedelta(seconds=self.lifetime_s),
            deadline=time.monotonic() + self.lifetime_s,
        )
        self._entries[entry.session_id] = entry
        session.on_lost = lambda: self.close(entry, "connection_lost")
        return entry

    def get(self, workspace_id: UUID, connection_id: str, session_id: str) -> Entry:
        entry = self._entries.get(session_id)
        if (
            entry is None
            or entry.workspace_id != workspace_id
            or entry.connection_id != connection_id
        ):
            raise SessionGoneError
        return entry

    @contextlib.contextmanager
    def using(self, entry: Entry) -> Generator[None]:
        """A request on the session: it is not idle while one runs."""
        entry.busy += 1
        try:
            yield
        finally:
            entry.busy -= 1
            entry.last_activity = time.monotonic()

    @contextlib.contextmanager
    def streaming(self, entry: Entry) -> Generator[None]:
        entry.streams += 1
        try:
            yield
        finally:
            entry.streams -= 1
            entry.last_activity = time.monotonic()

    def close(self, entry: Entry, reason: CloseReason) -> None:
        """Forget the session at once, wake its streams and close it on the server."""
        if self._entries.pop(entry.session_id, None) is None:
            return
        entry.closed = reason
        entry.session.log.bump()
        task = asyncio.create_task(self._aclose(entry.session))
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    async def _aclose(self, session: ExplorerSession) -> None:
        try:
            await session.aclose()
        except Exception:
            log.warning("closing an explorer session failed", exc_info=True)

    def close_connection(self, workspace_id: UUID, connection_id: str) -> None:
        """The connection's secret was replaced: its sessions hold the old one."""
        self._generation[(workspace_id, connection_id)] += 1
        for entry in list(self._entries.values()):
            if entry.workspace_id == workspace_id and entry.connection_id == connection_id:
                self.close(entry, "secret_replaced")

    def sweep(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        for entry in list(self._entries.values()):
            if now >= entry.deadline:
                self.close(entry, "expired")
            elif not entry.streams and not entry.busy and now - entry.last_activity >= self.idle_s:
                self.close(entry, "idle")

    async def run(self, on_sweep: Callable[[], None] | None = None) -> None:
        while True:
            await asyncio.sleep(self.sweep_s)
            self.sweep()
            if on_sweep is not None:
                on_sweep()

    async def aclose(self) -> None:
        self._shut = True
        for entry in list(self._entries.values()):
            self.close(entry, "shutdown")
        while self._closing:
            await asyncio.gather(*list(self._closing), return_exceptions=True)
