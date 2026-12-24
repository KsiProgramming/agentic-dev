"""Definitions drafted from a Markdown file (15.5): stored, queued, leased and cancellable like a
run question, in their own tables.

A draft's cost is on its row (`usage`) and nowhere else. The file is stored already redacted: the
text a person uploaded is never kept. Every read and write takes the workspace, and a worker's
writes name the worker, so one that lost its lease writes nothing. Nothing here creates a tool, a
skill, a template or a connection: `mark_saved` only records, in the caller's transaction, what a
person's save made of a drafted item."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import Update, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_store.audit import audit
from agentic_store.models import DefinitionDraftEventRow, DefinitionDraftRow

LIVE_DEFINITION_STATUSES: Final = ("queued", "running")
FINISHED_DEFINITION_STATUSES: Final = ("ready", "nothing_found", "failed")
MAX_DEFINITION_ATTEMPTS: Final = 2
"""A draft has no checkpoint and costs cents: a lapsed lease queues it once more, then it ends
`worker_lost`."""
MAX_LISTED_DRAFTS: Final = 50


class DefinitionDraftError(Exception):
    """Base of what the draft store refuses."""


class DefinitionDraftNotFoundError(DefinitionDraftError):
    """No such draft in this workspace."""


class DefinitionDraftFinishedError(DefinitionDraftError):
    """The draft has already finished."""


@dataclass(frozen=True)
class StoredDefinitionDraft:
    id: UUID
    workspace_id: UUID
    kind: str
    file: dict[str, JsonValue]
    note: str
    workflow_id: str | None
    workflow_version: int | None
    provider: str
    model: str | None
    copilot_connection_id: UUID | None
    status: str
    failure: str | None
    result: dict[str, JsonValue] | None
    saved: dict[str, JsonValue]
    usage: dict[str, JsonValue] | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    attempt: int
    cancel_requested_at: datetime | None


@dataclass(frozen=True)
class StoredDefinitionEvent:
    seq: int
    type: str
    payload: dict[str, JsonValue]
    created_at: datetime


def _stored(row: DefinitionDraftRow) -> StoredDefinitionDraft:
    return StoredDefinitionDraft(
        id=row.id,
        workspace_id=row.workspace_id,
        kind=row.kind,
        file=row.file,
        note=row.note,
        workflow_id=row.workflow_id,
        workflow_version=row.workflow_version,
        provider=row.provider,
        model=row.model,
        copilot_connection_id=row.copilot_connection_id,
        status=row.status,
        failure=row.failure,
        result=row.result,
        saved=dict(row.saved or {}),
        usage=row.usage,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        attempt=row.attempt,
        cancel_requested_at=row.cancel_requested_at,
    )


# --- the API's side ----------------------------------------------------------------------------


async def create_definition_draft(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    *,
    kind: str,
    file: dict[str, JsonValue],
    note: str,
    workflow_id: str | None,
    workflow_version: int | None,
    provider: str,
    model: str | None,
    copilot_connection_id: UUID | None,
) -> StoredDefinitionDraft:
    """Store a queued draft, with an audit entry `definition_draft.created` (the kind, where the
    file came from, its size and how many values were redacted, never its text) in the same
    transaction. `file` holds the redacted text."""
    async with sessions.begin() as session:
        row = DefinitionDraftRow(
            id=uuid4(),
            workspace_id=workspace_id,
            kind=kind,
            file=file,
            note=note,
            workflow_id=workflow_id,
            workflow_version=workflow_version,
            provider=provider,
            model=model,
            copilot_connection_id=copilot_connection_id,
            status="queued",
            saved={},
        )
        session.add(row)
        audit(
            session,
            workspace_id,
            "definition_draft.created",
            details={
                "draft_id": str(row.id),
                "kind": kind,
                "source": file.get("source"),
                "size": file.get("size"),
                "redactions": file.get("redactions"),
                "provider": provider,
            },
        )
        await session.flush()
        await session.refresh(row)
        return _stored(row)


def _one(workspace_id: UUID, draft_id: UUID):
    return select(DefinitionDraftRow).where(
        DefinitionDraftRow.id == draft_id, DefinitionDraftRow.workspace_id == workspace_id
    )


async def get_definition_draft(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, draft_id: UUID
) -> StoredDefinitionDraft | None:
    async with sessions() as session:
        row = await session.scalar(_one(workspace_id, draft_id))
        return _stored(row) if row else None


async def list_definition_drafts(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, kind: str | None, limit: int
) -> list[StoredDefinitionDraft]:
    """The workspace's drafts, newest first."""
    query = select(DefinitionDraftRow).where(DefinitionDraftRow.workspace_id == workspace_id)
    if kind is not None:
        query = query.where(DefinitionDraftRow.kind == kind)
    query = query.order_by(DefinitionDraftRow.created_at.desc()).limit(limit)
    async with sessions() as session:
        return [_stored(r) for r in await session.scalars(query)]


async def list_definition_events(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    *,
    after_seq: int = 0,
) -> list[StoredDefinitionEvent]:
    """The draft's events with `seq > after_seq`, in order; none for another workspace's."""
    async with sessions() as session:
        rows = await session.scalars(
            select(DefinitionDraftEventRow)
            .join(DefinitionDraftRow, DefinitionDraftRow.id == DefinitionDraftEventRow.draft_id)
            .where(
                DefinitionDraftRow.workspace_id == workspace_id,
                DefinitionDraftEventRow.draft_id == draft_id,
                DefinitionDraftEventRow.seq > after_seq,
            )
            .order_by(DefinitionDraftEventRow.seq)
        )
        return [StoredDefinitionEvent(r.seq, r.type, r.payload, r.created_at) for r in rows]


async def request_definition_cancel(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, draft_id: UUID
) -> None:
    """Record that the draft should be cancelled: the worker ends it `failed` with `cancelled`
    within its poll (one that claims a cancelled draft ends it at once). Asking again is
    harmless. Raises `DefinitionDraftNotFoundError` or `DefinitionDraftFinishedError`."""
    async with sessions.begin() as session:
        row = await session.scalar(_one(workspace_id, draft_id).with_for_update())
        if row is None:
            raise DefinitionDraftNotFoundError(f"definition draft {draft_id} not found")
        if row.status not in LIVE_DEFINITION_STATUSES:
            raise DefinitionDraftFinishedError(f"definition draft {draft_id} has already finished")
        if row.cancel_requested_at is None:
            row.cancel_requested_at = func.now()


@dataclass(frozen=True)
class FromDraft:
    """The drafted item a save comes from: a tool's drafted id, `skill` or `template`."""

    draft_id: UUID
    item: str


async def mark_definition_saved(
    session: AsyncSession,
    workspace_id: UUID,
    source: FromDraft,
    kind: str,
    became: dict[str, JsonValue],
    *,
    workflow_id: str | None = None,
) -> None:
    """Record in the caller's transaction what a drafted item became. Raises
    `DefinitionDraftNotFoundError` for a draft that is not the workspace's or not of this `kind`
    (or, for a template, of another workflow), or an item it did not draft."""
    row = await session.scalar(_one(workspace_id, source.draft_id).with_for_update())
    if (
        row is None
        or row.kind != kind
        or source.item not in _items(row)
        or (workflow_id is not None and row.workflow_id != workflow_id)
    ):
        raise DefinitionDraftNotFoundError(
            f"definition draft {source.draft_id} has no {kind} item {source.item!r}"
        )
    row.saved = {**(row.saved or {}), source.item: became}


def _items(row: DefinitionDraftRow) -> set[str]:
    result = row.result or {}
    if row.kind == "tool":
        tools = result.get("tools")
        return {
            str(t["id"])
            for t in (tools if isinstance(tools, list) else [])
            if isinstance(t, dict) and "id" in t
        }
    return {row.kind} if result.get(row.kind) is not None else set()


async def definition_cancel_requested(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, draft_id: UUID
) -> bool:
    async with sessions() as session:
        at = await session.scalar(
            select(DefinitionDraftRow.cancel_requested_at).where(
                DefinitionDraftRow.id == draft_id,
                DefinitionDraftRow.workspace_id == workspace_id,
            )
        )
    return at is not None


# --- the worker's side -------------------------------------------------------------------------


def _claim(worker_id: str, ttl_s: float) -> Update:
    return update(DefinitionDraftRow).values(
        status="running",
        worker_id=worker_id,
        lease_expires_at=func.now() + timedelta(seconds=ttl_s),
        attempt=DefinitionDraftRow.attempt + 1,
        started_at=func.coalesce(DefinitionDraftRow.started_at, func.now()),
    )


async def claim_definition_draft(
    sessions: async_sessionmaker[AsyncSession], draft_id: UUID, worker_id: str, ttl_s: float
) -> StoredDefinitionDraft | None:
    """Take a newly queued draft; `None` if it is not queued or another worker has it."""
    claim = _claim(worker_id, ttl_s).where(
        DefinitionDraftRow.id == draft_id,
        DefinitionDraftRow.status == "queued",
        DefinitionDraftRow.lease_expires_at.is_(None),
    )
    async with sessions.begin() as session:
        row = await session.scalar(claim.returning(DefinitionDraftRow))
        return _stored(row) if row else None


def _held(workspace_id: UUID, draft_id: UUID, worker_id: str):
    return (
        DefinitionDraftRow.id == draft_id,
        DefinitionDraftRow.workspace_id == workspace_id,
        DefinitionDraftRow.worker_id == worker_id,
        DefinitionDraftRow.status == "running",
    )


async def renew_definition_lease(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    worker_id: str,
    ttl_s: float,
) -> bool:
    """Extend `worker_id`'s lease on the draft; `False` if it no longer holds it."""
    async with sessions.begin() as session:
        renewed = await session.scalar(
            update(DefinitionDraftRow)
            .where(*_held(workspace_id, draft_id, worker_id))
            .values(lease_expires_at=func.now() + timedelta(seconds=ttl_s))
            .returning(DefinitionDraftRow.id)
        )
    return renewed is not None


async def append_definition_event(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    worker_id: str,
    type: str,
    payload: dict[str, JsonValue],
) -> int | None:
    """Add an event after the draft's last one and return its `seq` (from 1, with no gaps), or
    `None` when `worker_id` does not hold the draft."""
    async with sessions.begin() as session:
        locked = await session.scalar(
            select(DefinitionDraftRow.id)
            .where(*_held(workspace_id, draft_id, worker_id))
            .with_for_update()
        )
        if locked is None:
            return None
        last = await session.scalar(
            select(func.max(DefinitionDraftEventRow.seq)).where(
                DefinitionDraftEventRow.draft_id == draft_id
            )
        )
        seq = (last or 0) + 1
        session.add(DefinitionDraftEventRow(draft_id=draft_id, seq=seq, type=type, payload=payload))
        return seq


async def finish_definition_draft(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    worker_id: str,
    *,
    status: str,
    failure: str | None = None,
    result: dict[str, JsonValue] | None = None,
    usage: dict[str, JsonValue] | None = None,
) -> bool:
    """End a running draft with its outcome and release its lease; `False` when `worker_id` does
    not hold it."""
    if status not in FINISHED_DEFINITION_STATUSES:
        raise ValueError(f"{status!r} is not a final draft status")
    async with sessions.begin() as session:
        done = await session.scalar(
            update(DefinitionDraftRow)
            .where(*_held(workspace_id, draft_id, worker_id))
            .values(
                status=status,
                failure=failure,
                **({"result": result} if result is not None else {}),
                usage=usage,
                finished_at=func.now(),
                worker_id=None,
                lease_expires_at=None,
            )
            .returning(DefinitionDraftRow.id)
        )
    return done is not None


async def release_definition_draft(
    sessions: async_sessionmaker[AsyncSession], draft_id: UUID, worker_id: str
) -> None:
    """Give the draft up (a drain): its lease is expired now, so the sweep queues it again."""
    async with sessions.begin() as session:
        await session.execute(
            update(DefinitionDraftRow)
            .where(
                DefinitionDraftRow.id == draft_id,
                DefinitionDraftRow.worker_id == worker_id,
                DefinitionDraftRow.status == "running",
            )
            .values(lease_expires_at=func.now())
        )
