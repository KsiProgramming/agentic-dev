"""Architect drafts (9.4): a goal the Flow Architect drafts a workflow for, as a queued job.

The API stores a `queued` draft and announces its id (`agentic_store.queue`); a worker claims it
with a lease, appends the agent's events as they arrive, records each round as its `propose_ops`
answer returns, and finishes it. Postgres is the source of truth: a draft that was never claimed
is announced again, and a `running` one whose lease lapsed starts over once, then fails with
`worker_lost` (`requeue_stale_drafts`). Nothing here runs a draft or saves a workflow: accepting
one only records what it became (`mark_draft_accepted`), in the transaction that created it.

Every read and write takes the workspace, so another workspace's draft is "not found". The
worker's writes also name the worker, so a worker that lost its lease writes nothing.
"""

import base64
import binascii
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, cast
from uuid import UUID, uuid4

from pydantic import JsonValue, ValidationError
from sqlalchemy import Update, func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.nodes import blank_spec
from agentic_engine.spec import GraphOp, WorkflowSpec, subflow_refs
from agentic_engine.templates import get_template
from agentic_engine.templates.parameters import ParameterValueError, TemplateParameter, bind
from agentic_sandbox import RepoSource
from agentic_store.models import (
    ArchitectDraftEventRow,
    ArchitectDraftRow,
    ArchitectThreadRow,
    GithubUserConnection,
    WorkflowVersion,
)
from agentic_store.runs import create_run_in
from agentic_store.workflows import (
    StoredWorkflowVersion,
    create_workflow_in,
    update_workflow_in,
)

LIVE_DRAFT_STATUSES: Final = ("queued", "running")
FINISHED_DRAFT_STATUSES: Final = ("valid", "invalid", "no_proposal", "answered", "failed")
MAX_RUN_SPEC_FILE_BYTES: Final = 256 * 1024
"""The most of a spec file a run takes (7.7); a draft's goal file (at most 64 KB) is rechecked
against it when it becomes a run's spec file."""
MAX_DRAFT_ATTEMPTS: Final = 2
"""A draft is claimed at most this many times: one start and one more after a lost worker."""


class DraftNotFoundError(LookupError):
    """No draft with that id in the workspace."""


class DraftEndedError(Exception):
    """The draft has already finished; there is nothing to cancel."""


class DraftNotValidError(Exception):
    """Only a `valid` draft is accepted; `status` is what this one is."""

    def __init__(self, status: str) -> None:
        super().__init__(f"the draft is {status}, not valid")
        self.status = status


class DraftAlreadyAcceptedError(Exception):
    """The draft was accepted already; `workflow_id` and `version` are what it became."""

    def __init__(self, workflow_id: str, version: int | None) -> None:
        super().__init__(f"the draft became {workflow_id} version {version}")
        self.workflow_id = workflow_id
        self.version = version


class InvalidDraftCursorError(ValueError):
    """A page cursor that `list_drafts` did not hand out."""


class ThreadNotFoundError(LookupError):
    """No thread with that id in the workspace."""


class TurnInProgressError(Exception):
    """The thread's last turn is still `queued` or `running`; one turn runs at a time."""


class ThreadOtherWorkflowError(Exception):
    """The thread is bound to another workflow than the turn's base."""

    def __init__(self, workflow_id: str) -> None:
        super().__init__(f"the thread is bound to {workflow_id}")
        self.workflow_id = workflow_id


class DecisionRecordedError(Exception):
    """The turn's proposal already has a decision."""


class NoProposalError(Exception):
    """The turn has no ops to decide on (or has not finished)."""


@dataclass(frozen=True)
class StoredDraft:
    id: UUID
    workspace_id: UUID
    goal: str
    repo: str
    base_name: str | None
    base_workflow_id: str | None
    base_version: int | None
    mode: str
    provider: str
    model: str | None
    copilot_connection_id: UUID | None
    status: str
    failure: str | None
    result: dict[str, JsonValue] | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    attempt: int
    cancel_requested_at: datetime | None
    accepted_workflow_id: str | None
    accepted_version: int | None
    accepted_at: datetime | None
    thread_id: UUID
    kind: str
    pending_ops: list[JsonValue] | None
    decision: dict[str, JsonValue] | None
    decided_at: datetime | None
    budget_usd: Decimal | None = None
    launch: dict[str, JsonValue] | None = None
    run_id: UUID | None = None
    run_id_adapted: UUID | None = None
    checkpoint: dict[str, JsonValue] | None = None
    goal_file: dict[str, JsonValue] | None = None


@dataclass(frozen=True)
class StoredThread:
    id: UUID
    workspace_id: UUID
    workflow_id: str | None
    repo: str
    provider: str
    model: str | None
    copilot_connection_id: UUID | None
    created_at: datetime
    mode: str = "assisted"


@dataclass(frozen=True)
class ThreadSummary:
    """A thread with what a list needs: its first text and how many turns it has."""

    thread: StoredThread
    first_message: str
    turns: int
    last_status: str


@dataclass(frozen=True)
class StoredDraftEvent:
    seq: int
    type: str
    payload: dict[str, JsonValue]
    created_at: datetime


def _stored(row: ArchitectDraftRow) -> StoredDraft:
    return StoredDraft(
        id=row.id,
        workspace_id=row.workspace_id,
        goal=row.goal,
        repo=row.repo,
        base_name=row.base_name,
        base_workflow_id=row.base_workflow_id,
        base_version=row.base_version,
        mode=row.mode,
        provider=row.provider,
        model=row.model,
        copilot_connection_id=row.copilot_connection_id,
        status=row.status,
        failure=row.failure,
        result=row.result,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        attempt=row.attempt,
        cancel_requested_at=row.cancel_requested_at,
        accepted_workflow_id=row.accepted_workflow_id,
        accepted_version=row.accepted_version,
        accepted_at=row.accepted_at,
        thread_id=row.thread_id,
        kind=row.kind,
        pending_ops=row.pending_ops,
        decision=row.decision,
        decided_at=row.decided_at,
        budget_usd=row.budget_usd,
        launch=row.launch,
        run_id=row.run_id,
        run_id_adapted=row.run_id_adapted,
        checkpoint=row.checkpoint,
        goal_file=row.goal_file,
    )


def _stored_thread(row: ArchitectThreadRow) -> StoredThread:
    return StoredThread(
        id=row.id,
        workspace_id=row.workspace_id,
        workflow_id=row.workflow_id,
        repo=row.repo,
        provider=row.provider,
        model=row.model,
        copilot_connection_id=row.copilot_connection_id,
        created_at=row.created_at,
        mode=row.mode,
    )


async def create_draft(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    *,
    goal: str,
    repo: str,
    base_name: str | None,
    base_workflow_id: str | None,
    base_version: int | None,
    provider: str,
    model: str | None = None,
    copilot_connection_id: UUID | None = None,
    mode: str = "assisted",
    thread_id: UUID | None = None,
    kind: str = "goal",
    pending_ops: Sequence[JsonValue] | None = None,
    budget_usd: Decimal | None = None,
    goal_file: dict[str, JsonValue] | None = None,
) -> StoredDraft:
    """Store a `queued` draft; the caller announces its id (`enqueue_draft`). Without a
    `thread_id` the draft starts a thread of its own (bound to the workflow it edits, if any); a
    `manual` draft's thread is `manual`, any other's `assisted` (an Autonomous draft never edits a
    thread's workflow). `budget_usd` (9.7) is the budget of an Autonomous draft's run."""
    row = ArchitectDraftRow(
        id=uuid4(),
        workspace_id=workspace_id,
        goal=goal,
        repo=repo,
        base_name=base_name,
        base_workflow_id=base_workflow_id,
        base_version=base_version,
        mode=mode,
        provider=provider,
        model=model,
        copilot_connection_id=copilot_connection_id,
        status="queued",
        kind=kind,
        pending_ops=list(pending_ops) if pending_ops is not None else None,
        budget_usd=budget_usd,
        **({"goal_file": goal_file} if goal_file is not None else {}),  # SQL NULL, not JSON null
    )
    async with sessions.begin() as session:
        if thread_id is None:
            thread_id = uuid4()
            session.add(
                ArchitectThreadRow(
                    id=thread_id,
                    workspace_id=workspace_id,
                    workflow_id=base_workflow_id,
                    repo=repo,
                    provider=provider,
                    model=model,
                    copilot_connection_id=copilot_connection_id,
                    mode="manual" if mode == "manual" else "assisted",
                )
            )
            await session.flush()
        row.thread_id = thread_id
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return _stored(row)


async def create_adaptation_draft(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    *,
    run_id: UUID,
    run_name: str,
    goal: str,
    repo: str,
    checkpoint: dict[str, JsonValue],
    provider: str,
    model: str | None,
    copilot_connection_id: UUID | None,
    worker_id: str,
    ttl_s: float,
) -> StoredDraft:
    """The Architect's proposal at a checkpoint of `run_id` (9.8), started by the worker that holds
    the run and so already `running` under it: `goal` is the checkpoint's sentence, `checkpoint`
    holds `{kind, node_id, details, open, progress}`. It has a thread of its own and is created on
    its last attempt, so a lapsed lease ends it `worker_lost` and never starts it again (the
    adaptation is one the run's worker makes, not a queued job)."""
    thread_id = uuid4()
    row = ArchitectDraftRow(
        id=uuid4(),
        workspace_id=workspace_id,
        goal=goal,
        repo=repo,
        base_name=run_name,
        mode="assisted",
        provider=provider,
        model=model,
        copilot_connection_id=copilot_connection_id,
        status="running",
        kind="adaptation",
        thread_id=thread_id,
        run_id_adapted=run_id,
        checkpoint=checkpoint,
        worker_id=worker_id,
        lease_expires_at=func.now() + timedelta(seconds=ttl_s),
        attempt=MAX_DRAFT_ATTEMPTS,
        started_at=func.now(),
    )
    async with sessions.begin() as session:
        session.add(
            ArchitectThreadRow(
                id=thread_id,
                workspace_id=workspace_id,
                workflow_id=None,
                repo=repo,
                provider=provider,
                model=model,
                copilot_connection_id=copilot_connection_id,
                mode="assisted",
            )
        )
        await session.flush()
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return _stored(row)


# --- threads and chat turns (9.5) --------------------------------------------------------------


def _thread(workspace_id: UUID, thread_id: UUID):
    return select(ArchitectThreadRow).where(
        ArchitectThreadRow.id == thread_id, ArchitectThreadRow.workspace_id == workspace_id
    )


async def create_thread(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    *,
    repo: str,
    provider: str,
    model: str | None = None,
    copilot_connection_id: UUID | None = None,
    workflow_id: str | None = None,
    mode: str = "assisted",
) -> StoredThread:
    """A thread with no turns yet. `mode` is `assisted` or `manual` (9.7)."""
    row = ArchitectThreadRow(
        id=uuid4(),
        workspace_id=workspace_id,
        workflow_id=workflow_id,
        repo=repo,
        provider=provider,
        model=model,
        copilot_connection_id=copilot_connection_id,
        mode=mode,
    )
    async with sessions.begin() as session:
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return _stored_thread(row)


async def get_thread(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, thread_id: UUID
) -> tuple[StoredThread, list[StoredDraft]] | None:
    """The thread and its turns, oldest first; `None` for another workspace's thread."""
    async with sessions() as session:
        thread = await session.scalar(_thread(workspace_id, thread_id))
        if thread is None:
            return None
        turns = await session.scalars(
            select(ArchitectDraftRow)
            .where(
                ArchitectDraftRow.thread_id == thread_id,
                ArchitectDraftRow.workspace_id == workspace_id,
            )
            .order_by(ArchitectDraftRow.created_at, ArchitectDraftRow.id)
        )
        return _stored_thread(thread), [_stored(t) for t in turns]


async def list_threads(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    *,
    workflow_id: str,
    limit: int = 25,
) -> list[ThreadSummary]:
    """The workflow's threads, newest first."""
    async with sessions() as session:
        threads = list(
            await session.scalars(
                select(ArchitectThreadRow)
                .where(
                    ArchitectThreadRow.workspace_id == workspace_id,
                    ArchitectThreadRow.workflow_id == workflow_id,
                )
                .order_by(ArchitectThreadRow.created_at.desc(), ArchitectThreadRow.id.desc())
                .limit(limit)
            )
        )
        summaries: list[ThreadSummary] = []
        for thread in threads:
            turns = list(
                await session.scalars(
                    select(ArchitectDraftRow)
                    .where(ArchitectDraftRow.thread_id == thread.id)
                    .order_by(ArchitectDraftRow.created_at, ArchitectDraftRow.id)
                )
            )
            summaries.append(
                ThreadSummary(
                    thread=_stored_thread(thread),
                    first_message=turns[0].goal if turns else "",
                    turns=len(turns),
                    last_status=turns[-1].status if turns else "queued",
                )
            )
        return summaries


def _bind(thread: ArchitectThreadRow, workflow_id: str) -> None:
    if thread.workflow_id is None:
        thread.workflow_id = workflow_id
    elif thread.workflow_id != workflow_id:
        raise ThreadOtherWorkflowError(thread.workflow_id)


async def bind_thread(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    thread_id: UUID,
    workflow_id: str,
) -> None:
    """Bind an unbound thread to a workflow. Raises `ThreadNotFoundError`, or
    `ThreadOtherWorkflowError` when it is bound to another one."""
    async with sessions.begin() as session:
        thread = await session.scalar(_thread(workspace_id, thread_id).with_for_update())
        if thread is None:
            raise ThreadNotFoundError(f"thread {thread_id} not found")
        _bind(thread, workflow_id)


async def create_turn(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    thread_id: UUID,
    *,
    message: str,
    base_workflow_id: str,
    base_version: int,
    pending_ops: Sequence[JsonValue] | None = None,
    goal_file: dict[str, JsonValue] | None = None,
) -> StoredDraft:
    """Add a queued chat turn (`kind` `message`, its text in `goal`) to the thread, which gives it
    its provider, model, connection and repo. The thread's row is locked, so two callers cannot
    both start a turn. Raises `ThreadNotFoundError`, `TurnInProgressError` while the last turn is
    `queued` or `running`, and `ThreadOtherWorkflowError`."""
    async with sessions.begin() as session:
        thread = await session.scalar(_thread(workspace_id, thread_id).with_for_update())
        if thread is None:
            raise ThreadNotFoundError(f"thread {thread_id} not found")
        last = await session.scalar(
            select(ArchitectDraftRow.status)
            .where(ArchitectDraftRow.thread_id == thread_id)
            .order_by(ArchitectDraftRow.created_at.desc(), ArchitectDraftRow.id.desc())
            .limit(1)
        )
        if last in LIVE_DRAFT_STATUSES:
            raise TurnInProgressError(f"thread {thread_id} has a turn in progress")
        _bind(thread, base_workflow_id)
        row = ArchitectDraftRow(
            id=uuid4(),
            workspace_id=workspace_id,
            goal=message,
            repo=thread.repo,
            base_name=None,
            base_workflow_id=base_workflow_id,
            base_version=base_version,
            mode=thread.mode,
            provider=thread.provider,
            model=thread.model,
            copilot_connection_id=thread.copilot_connection_id,
            status="queued",
            kind="message",
            pending_ops=list(pending_ops) if pending_ops is not None else None,
            thread_id=thread_id,
            **(
                {"goal_file": goal_file} if goal_file is not None else {}
            ),  # SQL NULL, not JSON null
        )
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return _stored(row)


async def earlier_turns(
    sessions: async_sessionmaker[AsyncSession], draft: StoredDraft
) -> list[StoredDraft]:
    """The turns of the draft's thread before it, oldest first (what a chat turn is told)."""
    async with sessions() as session:
        rows = await session.scalars(
            select(ArchitectDraftRow)
            .where(
                ArchitectDraftRow.thread_id == draft.thread_id,
                ArchitectDraftRow.workspace_id == draft.workspace_id,
                tuple_(ArchitectDraftRow.created_at, ArchitectDraftRow.id)
                < tuple_(draft.created_at, draft.id),
            )
            .order_by(ArchitectDraftRow.created_at, ArchitectDraftRow.id)
        )
        return [_stored(r) for r in rows]


async def goal_file_in_effect(
    sessions: async_sessionmaker[AsyncSession], draft: StoredDraft
) -> dict[str, JsonValue] | None:
    """The goal file a turn works from (9.11): its own, else the latest one attached to an
    earlier turn of its thread. `None` when the thread never had one."""
    if draft.goal_file is not None:
        return draft.goal_file
    async with sessions() as session:
        return await session.scalar(
            select(ArchitectDraftRow.goal_file)
            .where(
                ArchitectDraftRow.thread_id == draft.thread_id,
                ArchitectDraftRow.workspace_id == draft.workspace_id,
                ArchitectDraftRow.goal_file.is_not(None),
                tuple_(ArchitectDraftRow.created_at, ArchitectDraftRow.id)
                < tuple_(draft.created_at, draft.id),
            )
            .order_by(ArchitectDraftRow.created_at.desc(), ArchitectDraftRow.id.desc())
            .limit(1)
        )


async def record_decision(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    decision: dict[str, JsonValue],
) -> None:
    """Record what the person did with a finished turn's proposal, once. Raises
    `DraftNotFoundError`, `NoProposalError` (not finished, or no ops) and
    `DecisionRecordedError`."""
    async with sessions.begin() as session:
        row = await session.scalar(_one(workspace_id, draft_id).with_for_update())
        if row is None:
            raise DraftNotFoundError(f"draft {draft_id} not found")
        ops = (row.result or {}).get("ops")
        if row.status not in ("valid", "invalid") or not ops:
            raise NoProposalError(f"draft {draft_id} has no proposal")
        if row.decision is not None:
            raise DecisionRecordedError(f"draft {draft_id} already has a decision")
        row.decision = decision
        row.decided_at = func.now()


async def get_draft(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, draft_id: UUID
) -> StoredDraft | None:
    async with sessions() as session:
        row = await session.scalar(_one(workspace_id, draft_id))
        return _stored(row) if row else None


def _one(workspace_id: UUID, draft_id: UUID):
    return select(ArchitectDraftRow).where(
        ArchitectDraftRow.id == draft_id, ArchitectDraftRow.workspace_id == workspace_id
    )


def _encode_cursor(created_at: datetime, draft_id: UUID) -> str:
    raw = json.dumps([created_at.isoformat(), str(draft_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        created_at, draft_id = json.loads(raw)
        return datetime.fromisoformat(created_at), UUID(draft_id)
    except (binascii.Error, ValueError, TypeError) as e:
        raise InvalidDraftCursorError(f"invalid cursor {cursor!r}") from e


async def list_drafts(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    *,
    cursor: str | None = None,
    limit: int = 25,
) -> tuple[list[StoredDraft], str | None]:
    """One page of the workspace's drafts, newest first, and the cursor of the next page (`None`
    on the last). Raises `InvalidDraftCursorError` for a cursor this function did not return."""
    query = select(ArchitectDraftRow).where(
        ArchitectDraftRow.workspace_id == workspace_id, ArchitectDraftRow.kind != "adaptation"
    )
    if cursor is not None:
        query = query.where(
            tuple_(ArchitectDraftRow.created_at, ArchitectDraftRow.id)
            < tuple_(*_decode_cursor(cursor))
        )
    # One more than a page tells whether there is a next one.
    query = query.order_by(ArchitectDraftRow.created_at.desc(), ArchitectDraftRow.id.desc()).limit(
        limit + 1
    )
    async with sessions() as session:
        rows = [_stored(row) for row in await session.scalars(query)]
    if len(rows) <= limit:
        return rows, None
    last = rows[limit - 1]
    return rows[:limit], _encode_cursor(last.created_at, last.id)


# --- the worker's side -------------------------------------------------------------------------


def _claim(worker_id: str, ttl_s: float) -> Update:
    return update(ArchitectDraftRow).values(
        status="running",
        worker_id=worker_id,
        lease_expires_at=func.now() + timedelta(seconds=ttl_s),
        attempt=ArchitectDraftRow.attempt + 1,
        started_at=func.coalesce(ArchitectDraftRow.started_at, func.now()),
    )


async def claim_draft(
    sessions: async_sessionmaker[AsyncSession], draft_id: UUID, worker_id: str, ttl_s: float
) -> StoredDraft | None:
    """Take a newly queued draft; `None` if it is not queued or another worker already has it."""
    claim = _claim(worker_id, ttl_s).where(
        ArchitectDraftRow.id == draft_id,
        ArchitectDraftRow.status == "queued",
        ArchitectDraftRow.lease_expires_at.is_(None),
    )
    async with sessions.begin() as session:
        row = await session.scalar(claim.returning(ArchitectDraftRow))
        return _stored(row) if row else None


def _held(workspace_id: UUID, draft_id: UUID, worker_id: str):
    return (
        ArchitectDraftRow.id == draft_id,
        ArchitectDraftRow.workspace_id == workspace_id,
        ArchitectDraftRow.worker_id == worker_id,
        ArchitectDraftRow.status == "running",
    )


async def renew_draft_lease(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    worker_id: str,
    ttl_s: float,
) -> bool:
    """Extend `worker_id`'s lease on the draft; `False` if it no longer holds it."""
    async with sessions.begin() as session:
        renewed = await session.scalar(
            update(ArchitectDraftRow)
            .where(*_held(workspace_id, draft_id, worker_id))
            .values(lease_expires_at=func.now() + timedelta(seconds=ttl_s))
            .returning(ArchitectDraftRow.id)
        )
    return renewed is not None


async def append_draft_event(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    worker_id: str,
    type: str,
    payload: dict[str, JsonValue],
) -> int | None:
    """Add an event after the draft's last one and return its `seq` (from 1, with no gaps), or
    `None` when `worker_id` does not hold the draft. The draft's row is locked, so two writers
    cannot take the same `seq`."""
    async with sessions.begin() as session:
        locked = await session.scalar(
            select(ArchitectDraftRow.id)
            .where(*_held(workspace_id, draft_id, worker_id))
            .with_for_update()
        )
        if locked is None:
            return None
        last = await session.scalar(
            select(func.max(ArchitectDraftEventRow.seq)).where(
                ArchitectDraftEventRow.draft_id == draft_id
            )
        )
        seq = (last or 0) + 1
        session.add(ArchitectDraftEventRow(draft_id=draft_id, seq=seq, type=type, payload=payload))
        return seq


async def list_draft_events(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    *,
    after_seq: int = 0,
) -> list[StoredDraftEvent]:
    """The draft's events with `seq > after_seq`, in order; none for another workspace's draft."""
    async with sessions() as session:
        rows = await session.scalars(
            select(ArchitectDraftEventRow)
            .join(ArchitectDraftRow, ArchitectDraftRow.id == ArchitectDraftEventRow.draft_id)
            .where(
                ArchitectDraftRow.workspace_id == workspace_id,
                ArchitectDraftEventRow.draft_id == draft_id,
                ArchitectDraftEventRow.seq > after_seq,
            )
            .order_by(ArchitectDraftEventRow.seq)
        )
        return [StoredDraftEvent(r.seq, r.type, r.payload, r.created_at) for r in rows]


async def record_draft_round(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    worker_id: str,
    round_: dict[str, JsonValue],
) -> bool:
    """Add a round to the draft's `result.rounds` while it runs, so a poll shows progress;
    `False` when `worker_id` does not hold the draft. `finish_draft` replaces the result."""
    async with sessions.begin() as session:
        row = await session.scalar(
            select(ArchitectDraftRow)
            .where(*_held(workspace_id, draft_id, worker_id))
            .with_for_update()
        )
        if row is None:
            return False
        result = dict(row.result or {})
        rounds = result.get("rounds")
        result["rounds"] = [*(rounds if isinstance(rounds, list) else []), round_]
        row.result = result
        return True


async def finish_draft(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    worker_id: str,
    *,
    status: str,
    failure: str | None,
    result: dict[str, JsonValue],
) -> bool:
    """End a running draft with its outcome and release its lease; `False` when `worker_id` does
    not hold it (a worker that lost its lease must not overwrite the next one's draft)."""
    if status not in FINISHED_DRAFT_STATUSES:
        raise ValueError(f"{status!r} is not a final draft status")
    async with sessions.begin() as session:
        done = await session.scalar(
            update(ArchitectDraftRow)
            .where(*_held(workspace_id, draft_id, worker_id))
            .values(
                status=status,
                failure=failure,
                result=result,
                finished_at=func.now(),
                worker_id=None,
                lease_expires_at=None,
            )
            .returning(ArchitectDraftRow.id)
        )
    return done is not None


async def release_draft(
    sessions: async_sessionmaker[AsyncSession], draft_id: UUID, worker_id: str
) -> None:
    """Give the draft up (a drain): its lease is expired now, so the sweep queues it again."""
    async with sessions.begin() as session:
        await session.execute(
            update(ArchitectDraftRow)
            .where(
                ArchitectDraftRow.id == draft_id,
                ArchitectDraftRow.worker_id == worker_id,
                ArchitectDraftRow.status == "running",
            )
            .values(lease_expires_at=func.now())
        )


# --- cancel and accept -------------------------------------------------------------------------


async def request_draft_cancel(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, draft_id: UUID
) -> str:
    """Record that the draft should be cancelled and return its status before: the worker ends it
    as `failed` with `cancelled` within its poll (one that claims a cancelled draft ends it at
    once). Asking again is harmless. Raises `DraftNotFoundError`, or `DraftEndedError` once the
    draft has finished."""
    async with sessions.begin() as session:
        row = await session.scalar(_one(workspace_id, draft_id).with_for_update())
        if row is None:
            raise DraftNotFoundError(f"draft {draft_id} not found")
        before = row.status
        if before not in LIVE_DRAFT_STATUSES:
            raise DraftEndedError(f"draft {draft_id} has already finished ({before})")
        if row.cancel_requested_at is None:
            row.cancel_requested_at = func.now()
        return before


async def draft_cancel_requested(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, draft_id: UUID
) -> bool:
    async with sessions() as session:
        at = await session.scalar(
            select(ArchitectDraftRow.cancel_requested_at).where(
                ArchitectDraftRow.id == draft_id, ArchitectDraftRow.workspace_id == workspace_id
            )
        )
    return at is not None


async def mark_draft_accepted(
    session: AsyncSession,
    workspace_id: UUID,
    draft_id: UUID,
    workflow_id: str,
    version: int,
) -> bool:
    """Record the workflow and version a `valid` draft became, in the caller's transaction (the
    one that created them), so a draft is never accepted without its workflow or the reverse.
    `False` when the draft is not `valid` or is already accepted; the row is locked, so two
    accepts cannot both succeed."""
    row = await session.scalar(_one(workspace_id, draft_id).with_for_update())
    if row is None or row.status != "valid" or row.accepted_workflow_id is not None:
        return False
    row.accepted_workflow_id = workflow_id
    row.accepted_version = version
    row.accepted_at = func.now()
    return True


async def get_draft_for_update(
    session: AsyncSession, workspace_id: UUID, draft_id: UUID
) -> StoredDraft | None:
    """The draft, with its row locked until the caller's transaction ends: accept reads it, checks
    it and applies it without another accept getting in between."""
    row = await session.scalar(_one(workspace_id, draft_id).with_for_update())
    return _stored(row) if row else None


class TemplateGoneError(LookupError):
    """The template a draft was based on is not there any more, or its parameters no longer
    build a spec."""


def template_start(
    blank: dict[str, JsonValue], based_on: dict[str, JsonValue] | None
) -> dict[str, JsonValue]:
    """The spec a draft's ops apply to when it starts from a blank workflow (`blank`, 9.4) or from
    a template (`based_on`, 9.6): the template's spec built with its parameters, under the blank
    workflow's id and name. Raises `TemplateGoneError`."""
    if not based_on:
        return blank
    template = get_template(str(based_on.get("template_id")))
    parameters = based_on.get("parameters")
    if template is None or not isinstance(parameters, dict):
        raise TemplateGoneError(f"template {based_on.get('template_id')!r} is not available")
    try:
        spec = template.build_spec(parameters)
    except ValidationError as e:
        raise TemplateGoneError(
            f"template {template.id!r} does not take the draft's parameters any more"
        ) from e
    start = spec.model_dump(mode="json", exclude_defaults=True)
    return {**start, "id": blank["id"], "name": blank["name"]}


async def template_start_in(
    session: AsyncSession,
    workspace_id: UUID,
    blank: dict[str, JsonValue],
    based_on: dict[str, JsonValue] | None,
) -> dict[str, JsonValue]:
    """`template_start`, also for a draft that started from a workspace template (9.9): the spec
    of the stored workflow version `based_on` names (`workflow` `{id, version}`, recorded when the
    draft was made), under the blank workflow's id and name. The version is immutable, so a
    template withdrawn or hidden since still starts it; only a workflow that is gone raises
    `TemplateGoneError`."""
    workflow = based_on.get("workflow") if based_on else None
    if not isinstance(workflow, dict):
        return template_start(blank, based_on)
    workflow_id, version = workflow.get("id"), workflow.get("version")
    bound = based_on.get("parameters") if based_on else None
    bindings = based_on.get("bindings") if based_on else None
    stored = (
        await session.get(WorkflowVersion, (workspace_id, workflow_id, version))
        if isinstance(workflow_id, str) and isinstance(version, int)
        else None
    )
    if stored is None:
        raise TemplateGoneError(f"workflow {workflow_id!r} version {version!r} is not available")
    spec: dict[str, JsonValue] = dict(stored.spec)
    if isinstance(bound, dict) and bound and isinstance(bindings, list):
        # A published template's parameters (15.2): bound as they were when the draft was made.
        try:
            spec = cast(
                dict[str, JsonValue],
                bind(
                    spec,
                    [TemplateParameter.model_validate(b) for b in bindings],
                    bound,
                ),
            )
        except (ValidationError, ParameterValueError) as e:
            raise TemplateGoneError(
                f"workflow {workflow_id!r} v{version!r} no longer takes the draft's parameters"
            ) from e
    return {**spec, "id": blank["id"], "name": blank["name"]}


async def _accept_in(
    session: AsyncSession,
    draft: StoredDraft,
    ops: Sequence[GraphOp],
    name: str | None,
    based_on: dict[str, JsonValue] | None,
) -> StoredWorkflowVersion:
    """Make the locked, `valid` and not yet accepted `draft` a workflow version in the caller's
    transaction (`accept_draft` has the details) and mark it accepted."""
    extra: dict[str, JsonValue] = {"draft_id": str(draft.id)}
    if draft.base_workflow_id is None:
        assert draft.base_name is not None, "a draft's base is a name or a workflow"
        blank = blank_spec(name or draft.base_name).model_dump(mode="json", exclude_defaults=True)
        start = await template_start_in(session, draft.workspace_id, blank, based_on)
        created = await create_workflow_in(session, draft.workspace_id, start, audit_extra=extra)
        workflow_id, base_version = created.workflow_id, created.version
    else:
        assert draft.base_version is not None, "an edit draft has its base version resolved"
        workflow_id, base_version = draft.base_workflow_id, draft.base_version
    stored = await update_workflow_in(
        session, draft.workspace_id, workflow_id, base_version, ops, audit_extra=extra
    )
    accepted = await mark_draft_accepted(
        session, draft.workspace_id, draft.id, workflow_id, stored.version
    )
    assert accepted, "the row is locked and was checked by the caller"
    thread = await session.scalar(_thread(draft.workspace_id, draft.thread_id).with_for_update())
    if thread is not None and thread.workflow_id is None:
        thread.workflow_id = workflow_id
    return stored


async def accept_draft(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    *,
    ops: Sequence[GraphOp],
    name: str | None = None,
    based_on: dict[str, JsonValue] | None = None,
) -> StoredWorkflowVersion:
    """Make a `valid` draft a workflow version, all in one transaction with the draft's row locked:
    for a new base, the blank workflow (version 1, called `name`, else the draft's base name) and
    the draft's `ops` as its next version, so the version stores the ops and their base; for an
    edit, the ops applied as `PATCH` applies them, on the draft's `base_version`. The audit
    entries are the ones a `PATCH` or `POST /workflows` writes, with the draft's id. The draft is
    marked accepted with the workflow and version it became.

    Raises `DraftNotFoundError`, `DraftAlreadyAcceptedError`, `DraftNotValidError`,
    `WorkflowExistsError` (a new base's id is taken), `WorkflowNotFoundError`,
    `VersionConflictError` (the workflow moved on since the draft's base), `TemplateGoneError`
    and the engine's `OpError`. Nothing is stored when one is raised. A draft from a template
    (`based_on`, 9.6) stores the template's spec as version 1 instead of the blank workflow."""
    async with sessions.begin() as session:
        draft = await get_draft_for_update(session, workspace_id, draft_id)
        if draft is None:
            raise DraftNotFoundError(f"draft {draft_id} not found")
        if draft.accepted_workflow_id is not None:
            raise DraftAlreadyAcceptedError(draft.accepted_workflow_id, draft.accepted_version)
        if draft.status != "valid":
            raise DraftNotValidError(draft.status)
        return await _accept_in(session, draft, ops, name, based_on)


# --- the Autonomous hand-off (9.7) -------------------------------------------------------------


class LaunchRefusedError(Exception):
    """The hand-off cannot start the run, for a reason that is not the draft's: the connection
    it used is gone, or the workflow calls others. Nothing is stored."""


@dataclass(frozen=True)
class LaunchedDraft:
    """What `launch_draft` did: the workflow version and the queued run, and whether this call
    created them (`False`: the draft had started its run already)."""

    run_id: UUID
    workflow_id: str
    version: int
    created: bool


async def launch_draft(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    *,
    ops: Sequence[GraphOp],
    based_on: dict[str, JsonValue] | None,
) -> LaunchedDraft:
    """Start the run of a `valid` Autonomous draft, in one transaction with the draft's row
    locked: accept it as a new workflow (as `accept_draft` does: version 1 from the template,
    version 2 from `ops`), insert the queued run of that version (`create_run_in`: the goal as its
    input, the draft's repo at its default branch, provider, model and connection, the draft's
    budget as its hard stop, `trigger` `architect`) and record `run_id` and `launch`. The caller
    pushes the run's id on the queue after the commit.

    A draft that has started its run already returns it with `created=False` and writes nothing.
    Raises `DraftNotFoundError`, `DraftNotValidError`, `DraftAlreadyAcceptedError` (a person
    accepted it first), `LaunchRefusedError`, `WorkflowExistsError`, `TemplateGoneError`, the
    engine's `OpError`, and `PolicyViolationError` and `ProviderGapError` from `create_run_in`.
    Nothing is stored when one is raised."""
    async with sessions.begin() as session:
        draft = await get_draft_for_update(session, workspace_id, draft_id)
        if draft is None:
            raise DraftNotFoundError(f"draft {draft_id} not found")
        if draft.run_id is not None:
            assert draft.accepted_workflow_id is not None and draft.accepted_version is not None
            return LaunchedDraft(
                draft.run_id, draft.accepted_workflow_id, draft.accepted_version, created=False
            )
        if draft.accepted_workflow_id is not None:
            raise DraftAlreadyAcceptedError(draft.accepted_workflow_id, draft.accepted_version)
        if draft.status != "valid":
            raise DraftNotValidError(draft.status)
        assert draft.mode == "autonomous" and draft.base_workflow_id is None, (
            "only an Autonomous draft on a new base is launched"
        )
        stored = await _accept_in(session, draft, ops, None, based_on)
        spec = WorkflowSpec.model_validate(stored.spec)
        if next(subflow_refs(stored.spec), None) is not None:
            raise LaunchRefusedError("the workflow calls other workflows")
        connection: tuple[UUID, str] | None = None
        if draft.provider == "copilot":
            person = (
                await session.get(GithubUserConnection, draft.copilot_connection_id)
                if draft.copilot_connection_id is not None
                else None
            )
            if (
                person is None
                or person.workspace_id != workspace_id
                or person.needs_attention is not None
            ):
                raise LaunchRefusedError("the Copilot connection is gone or needs attention")
            connection = (person.id, person.login)
        # A workspace template is a stored version the run records as `workflow_version`; only a
        # built-in template is a run's `template_id`.
        built_in = based_on is not None and not isinstance(based_on.get("workflow"), dict)
        template_id = str(based_on["template_id"]) if based_on and built_in else None
        parameters = based_on.get("parameters") if based_on and built_in else None
        # 9.11: a workflow that wants a spec file gets the draft's goal file as its own.
        spec_file: dict[str, JsonValue] | None = None
        run_input = draft.goal
        if (
            draft.goal_file is not None
            and spec.input is not None
            and spec.input.kind == "spec_file"
        ):
            if len(str(draft.goal_file.get("text") or "").encode()) > MAX_RUN_SPEC_FILE_BYTES:
                raise LaunchRefusedError("the goal file is over a run's 256 KB limit")
            spec_file = draft.goal_file
            run_input = str(draft.goal_file.get("path") or draft.goal_file.get("name") or "")
        run_id = await create_run_in(
            session,
            spec,
            run_input,
            RepoSource(url=f"https://github.com/{draft.repo}"),
            workspace_id,
            template_id=template_id,
            template_parameters=parameters if isinstance(parameters, dict) else None,
            budget_usd=draft.budget_usd,
            trigger="architect",
            workflow_version=(stored.workflow_id, stored.version),
            copilot_connection=connection,
            provider="copilot" if draft.provider == "copilot" else "claude",
            architect_draft_id=draft.id,
            spec_file=spec_file,
        )
        row = await session.get_one(ArchitectDraftRow, draft_id)
        row.run_id = run_id
        row.launch = {"started": True}
        return LaunchedDraft(run_id, stored.workflow_id, stored.version, created=True)


async def record_launch_refused(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft_id: UUID,
    reason: str,
) -> bool:
    """Record why the hand-off did not start the draft's run (`launch` `{started: false,
    reason}`); the draft stays `valid` and unaccepted. `False` when it already has a decision."""
    async with sessions.begin() as session:
        row = await session.scalar(_one(workspace_id, draft_id).with_for_update())
        if row is None or row.launch is not None or row.run_id is not None:
            return False
        row.launch = {"started": False, "reason": reason}
        return True
