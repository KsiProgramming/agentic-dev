"""Questions asked of a run (14.4): stored, queued, leased and cancellable like an Architect
draft, in their own tables so run Q&A stays out of the drafts list, the evals and the accept code.

The cost of a question is on its row (`usage`) and nowhere else: it never writes a `run_events`
row or touches `runs.estimated_usd`, the budget meter, the edit share or the baselines. Every
read and write takes the workspace, and a worker's writes name the worker, so one that lost its
lease writes nothing."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Final
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import JsonValue
from sqlalchemy import Numeric, Update, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_store.approvals import RunNotFoundError
from agentic_store.audit import audit
from agentic_store.models import Run, RunEventRow, RunQuestionEventRow, RunQuestionRow

LIVE_QUESTION_STATUSES: Final = ("queued", "running")
FINISHED_QUESTION_STATUSES: Final = ("answered", "failed")
MAX_QUESTION_ATTEMPTS: Final = 2
"""A question has no checkpoint and costs cents: a lapsed lease queues it once more, then it ends
`worker_lost`."""


class QuestionError(Exception):
    """Base of what the question store refuses."""


class QuestionNotFoundError(QuestionError):
    """No such question in this workspace (or run)."""


class QuestionInProgressError(QuestionError):
    """The run already has a question `queued` or `running`."""


class RunNotStartedError(QuestionError):
    """The run has no events yet: there is nothing to ask about."""


class QuestionFinishedError(QuestionError):
    """The question has already finished."""


class InvalidTimeZoneError(ValueError):
    """Not an IANA time zone name."""


@dataclass(frozen=True)
class StoredQuestion:
    id: UUID
    workspace_id: UUID
    run_id: UUID
    position: int
    question: str
    anchor: dict[str, JsonValue] | None
    provider: str
    model: str | None
    copilot_connection_id: UUID | None
    status: str
    failure: str | None
    answer: str | None
    citations: list[JsonValue]
    turns_read: list[JsonValue]
    dropped_citations: int
    usage: dict[str, JsonValue] | None
    as_of_seq: int | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    attempt: int
    cancel_requested_at: datetime | None


@dataclass(frozen=True)
class StoredQuestionEvent:
    seq: int
    type: str
    payload: dict[str, JsonValue]
    created_at: datetime


def _stored(row: RunQuestionRow) -> StoredQuestion:
    return StoredQuestion(
        id=row.id,
        workspace_id=row.workspace_id,
        run_id=row.run_id,
        position=row.position,
        question=row.question,
        anchor=row.anchor,
        provider=row.provider,
        model=row.model,
        copilot_connection_id=row.copilot_connection_id,
        status=row.status,
        failure=row.failure,
        answer=row.answer,
        citations=list(row.citations or []),
        turns_read=list(row.turns_read or []),
        dropped_citations=row.dropped_citations,
        usage=row.usage,
        as_of_seq=row.as_of_seq,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        attempt=row.attempt,
        cancel_requested_at=row.cancel_requested_at,
    )


# --- the API's side ----------------------------------------------------------------------------


async def create_question(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    run_id: UUID,
    *,
    question: str,
    anchor: dict[str, JsonValue] | None,
    provider: str,
    model: str | None,
    copilot_connection_id: UUID | None,
) -> StoredQuestion:
    """Add a queued question to the run's conversation, with an audit entry `run.question_asked`
    (the question's id and provider, never its text) in the same transaction. The run's row is
    locked, so two callers cannot both start a question. Raises `RunNotFoundError` for a run that
    is not the workspace's, `RunNotStartedError` and `QuestionInProgressError`."""
    async with sessions.begin() as session:
        run = await session.scalar(
            select(Run.id)
            .where(Run.id == run_id, Run.workspace_id == workspace_id)
            .with_for_update()
        )
        if run is None:
            raise RunNotFoundError(f"run {run_id} not found")
        if not await session.scalar(
            select(RunEventRow.id).where(RunEventRow.run_id == run_id).limit(1)
        ):
            raise RunNotStartedError(f"run {run_id} has not started")
        last = (
            await session.execute(
                select(RunQuestionRow.position, RunQuestionRow.status)
                .where(RunQuestionRow.run_id == run_id)
                .order_by(RunQuestionRow.position.desc())
                .limit(1)
            )
        ).first()
        if last is not None and last.status in LIVE_QUESTION_STATUSES:
            raise QuestionInProgressError(f"run {run_id} has a question in progress")
        row = RunQuestionRow(
            id=uuid4(),
            workspace_id=workspace_id,
            run_id=run_id,
            position=(last.position if last else 0) + 1,
            question=question,
            provider=provider,
            model=model,
            copilot_connection_id=copilot_connection_id,
            status="queued",
            **({"anchor": anchor} if anchor is not None else {}),  # SQL NULL, not JSON null
        )
        session.add(row)
        audit(
            session,
            workspace_id,
            "run.question_asked",
            run_id=run_id,
            details={"question_id": str(row.id), "provider": provider},
        )
        await session.flush()
        await session.refresh(row)
        return _stored(row)


def _one(workspace_id: UUID, run_id: UUID, question_id: UUID):
    return select(RunQuestionRow).where(
        RunQuestionRow.id == question_id,
        RunQuestionRow.run_id == run_id,
        RunQuestionRow.workspace_id == workspace_id,
    )


async def get_question(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, run_id: UUID, question_id: UUID
) -> StoredQuestion | None:
    async with sessions() as session:
        row = await session.scalar(_one(workspace_id, run_id, question_id))
        return _stored(row) if row else None


async def get_question_by_id(
    sessions: async_sessionmaker[AsyncSession], question_id: UUID
) -> StoredQuestion | None:
    """A question by id alone, for the worker that was handed only the id."""
    async with sessions() as session:
        row = await session.get(RunQuestionRow, question_id)
        return _stored(row) if row else None


async def list_questions(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, run_id: UUID
) -> list[StoredQuestion]:
    """The run's conversation, in order."""
    async with sessions() as session:
        rows = await session.scalars(
            select(RunQuestionRow)
            .where(RunQuestionRow.run_id == run_id, RunQuestionRow.workspace_id == workspace_id)
            .order_by(RunQuestionRow.position)
        )
        return [_stored(r) for r in rows]


async def earlier_questions(
    sessions: async_sessionmaker[AsyncSession], question: StoredQuestion
) -> list[StoredQuestion]:
    """The questions of the run's conversation before `question`, oldest first (what a follow-up
    is told)."""
    async with sessions() as session:
        rows = await session.scalars(
            select(RunQuestionRow)
            .where(
                RunQuestionRow.run_id == question.run_id,
                RunQuestionRow.workspace_id == question.workspace_id,
                RunQuestionRow.position < question.position,
            )
            .order_by(RunQuestionRow.position)
        )
        return [_stored(r) for r in rows]


async def list_question_events(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    run_id: UUID,
    question_id: UUID,
    *,
    after_seq: int = 0,
) -> list[StoredQuestionEvent]:
    """The question's events with `seq > after_seq`, in order; none for another workspace's."""
    async with sessions() as session:
        rows = await session.scalars(
            select(RunQuestionEventRow)
            .join(RunQuestionRow, RunQuestionRow.id == RunQuestionEventRow.question_id)
            .where(
                RunQuestionRow.workspace_id == workspace_id,
                RunQuestionRow.run_id == run_id,
                RunQuestionEventRow.question_id == question_id,
                RunQuestionEventRow.seq > after_seq,
            )
            .order_by(RunQuestionEventRow.seq)
        )
        return [StoredQuestionEvent(r.seq, r.type, r.payload, r.created_at) for r in rows]


async def request_question_cancel(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, run_id: UUID, question_id: UUID
) -> None:
    """Record that the question should be cancelled: the worker ends it `failed` with `cancelled`
    within its poll (one that claims a cancelled question ends it at once). Asking again is
    harmless. Raises `QuestionNotFoundError`, or `QuestionFinishedError` once it has finished."""
    async with sessions.begin() as session:
        row = await session.scalar(_one(workspace_id, run_id, question_id).with_for_update())
        if row is None:
            raise QuestionNotFoundError(f"question {question_id} not found")
        if row.status not in LIVE_QUESTION_STATUSES:
            raise QuestionFinishedError(f"question {question_id} has already finished")
        if row.cancel_requested_at is None:
            row.cancel_requested_at = func.now()


async def question_cancel_requested(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, question_id: UUID
) -> bool:
    async with sessions() as session:
        at = await session.scalar(
            select(RunQuestionRow.cancel_requested_at).where(
                RunQuestionRow.id == question_id, RunQuestionRow.workspace_id == workspace_id
            )
        )
    return at is not None


# --- the worker's side -------------------------------------------------------------------------


def _claim(worker_id: str, ttl_s: float) -> Update:
    return update(RunQuestionRow).values(
        status="running",
        worker_id=worker_id,
        lease_expires_at=func.now() + timedelta(seconds=ttl_s),
        attempt=RunQuestionRow.attempt + 1,
        started_at=func.coalesce(RunQuestionRow.started_at, func.now()),
        # The record a question reads is fixed when it is first claimed; a retry keeps it.
        as_of_seq=func.coalesce(
            RunQuestionRow.as_of_seq,
            select(func.coalesce(func.max(RunEventRow.seq), 0))
            .where(RunEventRow.run_id == RunQuestionRow.run_id)
            .scalar_subquery(),
        ),
    )


async def claim_question(
    sessions: async_sessionmaker[AsyncSession], question_id: UUID, worker_id: str, ttl_s: float
) -> StoredQuestion | None:
    """Take a newly queued question; `None` if it is not queued or another worker has it."""
    claim = _claim(worker_id, ttl_s).where(
        RunQuestionRow.id == question_id,
        RunQuestionRow.status == "queued",
        RunQuestionRow.lease_expires_at.is_(None),
    )
    async with sessions.begin() as session:
        row = await session.scalar(claim.returning(RunQuestionRow))
        return _stored(row) if row else None


def _held(workspace_id: UUID, question_id: UUID, worker_id: str):
    return (
        RunQuestionRow.id == question_id,
        RunQuestionRow.workspace_id == workspace_id,
        RunQuestionRow.worker_id == worker_id,
        RunQuestionRow.status == "running",
    )


async def renew_question_lease(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    question_id: UUID,
    worker_id: str,
    ttl_s: float,
) -> bool:
    """Extend `worker_id`'s lease on the question; `False` if it no longer holds it."""
    async with sessions.begin() as session:
        renewed = await session.scalar(
            update(RunQuestionRow)
            .where(*_held(workspace_id, question_id, worker_id))
            .values(lease_expires_at=func.now() + timedelta(seconds=ttl_s))
            .returning(RunQuestionRow.id)
        )
    return renewed is not None


async def append_question_event(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    question_id: UUID,
    worker_id: str,
    type: str,
    payload: dict[str, JsonValue],
) -> int | None:
    """Add an event after the question's last one and return its `seq` (from 1, with no gaps), or
    `None` when `worker_id` does not hold the question. The row is locked, so two writers cannot
    take the same `seq`."""
    async with sessions.begin() as session:
        locked = await session.scalar(
            select(RunQuestionRow.id)
            .where(*_held(workspace_id, question_id, worker_id))
            .with_for_update()
        )
        if locked is None:
            return None
        last = await session.scalar(
            select(func.max(RunQuestionEventRow.seq)).where(
                RunQuestionEventRow.question_id == question_id
            )
        )
        seq = (last or 0) + 1
        session.add(
            RunQuestionEventRow(question_id=question_id, seq=seq, type=type, payload=payload)
        )
        return seq


async def finish_question(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    question_id: UUID,
    worker_id: str,
    *,
    status: str,
    failure: str | None = None,
    answer: str | None = None,
    citations: Sequence[JsonValue] = (),
    turns_read: Sequence[JsonValue] = (),
    dropped_citations: int = 0,
    usage: dict[str, JsonValue] | None = None,
) -> bool:
    """End a running question with its outcome and release its lease; `False` when `worker_id`
    does not hold it (a worker that lost its lease must not overwrite the next one's)."""
    if status not in FINISHED_QUESTION_STATUSES:
        raise ValueError(f"{status!r} is not a final question status")
    async with sessions.begin() as session:
        done = await session.scalar(
            update(RunQuestionRow)
            .where(*_held(workspace_id, question_id, worker_id))
            .values(
                status=status,
                failure=failure,
                answer=answer,
                citations=list(citations),
                turns_read=list(turns_read),
                dropped_citations=dropped_citations,
                usage=usage,
                finished_at=func.now(),
                worker_id=None,
                lease_expires_at=None,
            )
            .returning(RunQuestionRow.id)
        )
    return done is not None


async def release_question(
    sessions: async_sessionmaker[AsyncSession], question_id: UUID, worker_id: str
) -> None:
    """Give the question up (a drain): its lease is expired now, so the sweep queues it again."""
    async with sessions.begin() as session:
        await session.execute(
            update(RunQuestionRow)
            .where(
                RunQuestionRow.id == question_id,
                RunQuestionRow.worker_id == worker_id,
                RunQuestionRow.status == "running",
            )
            .values(lease_expires_at=func.now())
        )


# --- the workspace's spend ---------------------------------------------------------------------


@dataclass(frozen=True)
class QuestionSpend:
    """Finished questions that have usage: how many, what they cost and how many had usage with
    no price (the cost is then a lower bound)."""

    questions: int
    cost_usd: Decimal
    unpriced: int


def month_start(time_zone: str, now: datetime | None = None) -> datetime:
    """The first instant of the current month in `time_zone`. Raises `InvalidTimeZoneError`."""
    try:
        zone = ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise InvalidTimeZoneError(time_zone) from None
    local = (now or datetime.now(UTC)).astimezone(zone)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def question_spend(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    time_zone: str,
    now: datetime | None = None,
) -> tuple[QuestionSpend, QuestionSpend]:
    """`(this_month, all_time)` of the workspace's questions, the month in `time_zone`."""
    since = month_start(time_zone, now)
    cost = func.coalesce(func.sum(RunQuestionRow.usage["cost_usd"].astext.cast(Numeric)), 0)
    unpriced = func.count().filter(RunQuestionRow.usage["unpriced"].astext == "true")
    base = select(func.count(), cost, unpriced).where(
        RunQuestionRow.workspace_id == workspace_id,
        RunQuestionRow.status.in_(FINISHED_QUESTION_STATUSES),
        RunQuestionRow.usage.is_not(None),
    )
    async with sessions() as session:
        month = (await session.execute(base.where(RunQuestionRow.finished_at >= since))).one()
        total = (await session.execute(base)).one()
    return (
        QuestionSpend(month[0], Decimal(month[1]), month[2]),
        QuestionSpend(total[0], Decimal(total[1]), total[2]),
    )
