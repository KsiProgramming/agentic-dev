"""The run queue: a Redis list of run ids. The API pushes, workers pop.

Only the id travels; the spec and input are read from Postgres. Popping removes the job: the
queue only announces runs. Who runs a run is decided by its lease in Postgres
(`agentic_store.lease`), and a run whose worker died comes back by reclaiming it there.

Postgres is the queue's source of truth (12.1). A run `queued` with no lease was announced but
never claimed, or its id was lost (a worker killed between popping it and claiming it), so every
worker sweeps (`requeue_stale_runs`): a run left like that past a threshold is announced again.
Announcing an id twice is harmless, since only one claim of it succeeds.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_store.architect_drafts import MAX_DRAFT_ATTEMPTS
from agentic_store.definition_drafts import MAX_DEFINITION_ATTEMPTS
from agentic_store.models import ArchitectDraftRow, DefinitionDraftRow, Run, RunQuestionRow
from agentic_store.run_questions import MAX_QUESTION_ATTEMPTS

RUN_QUEUE = "runs:queue"
ARCHITECT_QUEUE = "architect:queue"
"""The Architect's draft jobs (9.4): a Redis list of draft ids, announced and swept like runs."""

QUESTION_QUEUE = "questions:queue"
"""Questions asked of a run (14.4): question ids, announced and swept like drafts."""

DEFINITION_QUEUE = "definitions:queue"
"""Definitions drafted from a file (15.5): draft ids, announced and swept like questions."""

EVALUATION_QUEUE = "evaluations:queue"
"""Evaluations of a workflow's golden cases (17.3): ids, announced and swept by
`agentic_store.evaluations.due_evaluations`."""

type JobKind = Literal["run", "draft", "question", "definition", "evaluation"]


async def enqueue_evaluation(redis: Redis, evaluation_id: UUID) -> None:
    await redis.lpush(EVALUATION_QUEUE, str(evaluation_id))  # pyright: ignore[reportUnknownMemberType]


async def enqueue_run(redis: Redis, run_id: UUID) -> None:
    await redis.lpush(RUN_QUEUE, str(run_id))  # pyright: ignore[reportUnknownMemberType]


async def dequeue_run(redis: Redis, timeout_s: float) -> UUID | None:
    """The oldest queued run id, waiting up to `timeout_s`; `None` if the queue stayed empty."""
    item: Any = await redis.brpop([RUN_QUEUE], timeout=timeout_s)  # pyright: ignore[reportUnknownMemberType]
    return None if item is None else UUID(bytes(item[1]).decode())


async def requeue_stale_runs(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, stale_s: float
) -> list[UUID]:
    """Announce again every run `queued` with no lease that neither became queued nor was
    announced by a sweep in the last `stale_s` seconds, and return their ids.

    The rows are locked (`SKIP LOCKED`) and stamped `enqueued_at` before their ids are pushed,
    so workers sweeping at once push each id once, and the next sweep waits `stale_s` again.
    `queued_at` is left alone: it says since when the run has waited. If the push fails after
    the commit, the next sweep past `stale_s` pushes the ids again."""
    cutoff = func.now() - timedelta(seconds=stale_s)
    async with sessions.begin() as session:
        stale = (
            select(Run.id)
            .where(
                Run.status == "queued",
                Run.lease_expires_at.is_(None),
                # GREATEST skips NULLs: a run never swept counts from `queued_at`.
                func.greatest(Run.queued_at, Run.enqueued_at) < cutoff,
            )
            .with_for_update(skip_locked=True)
        )
        ids = list(
            await session.scalars(
                update(Run)
                .where(Run.id.in_(stale))
                .values(enqueued_at=func.now())
                .returning(Run.id)
            )
        )
    for run_id in ids:
        await enqueue_run(redis, run_id)
    return ids


async def enqueue_draft(redis: Redis, draft_id: UUID) -> None:
    await redis.lpush(ARCHITECT_QUEUE, str(draft_id))  # pyright: ignore[reportUnknownMemberType]


async def dequeue_job(redis: Redis, timeout_s: float) -> tuple[JobKind, UUID] | None:
    """The oldest id on the run, draft, question, definition or evaluation queue, waiting up to
    `timeout_s`, and which queue it came from; `None` if all stayed empty. Redis serves the first
    non-empty key, so while all wait a run id is taken first, then a draft, a question, a
    definition and an evaluation: people's work goes before an evaluation's next step."""
    queues = [RUN_QUEUE, ARCHITECT_QUEUE, QUESTION_QUEUE, DEFINITION_QUEUE, EVALUATION_QUEUE]
    item: Any = await redis.brpop(queues, timeout=timeout_s)  # pyright: ignore[reportUnknownMemberType]
    if item is None:
        return None
    key = bytes(item[0]).decode()
    kinds: dict[str, JobKind] = {
        ARCHITECT_QUEUE: "draft",
        QUESTION_QUEUE: "question",
        DEFINITION_QUEUE: "definition",
        EVALUATION_QUEUE: "evaluation",
    }
    kind: JobKind = kinds.get(key, "run")
    return kind, UUID(bytes(item[1]).decode())


@dataclass(frozen=True)
class DraftSweep:
    """What one sweep did: drafts announced again, and drafts ended `worker_lost`."""

    announced: list[UUID]
    lost: list[UUID]


async def requeue_stale_drafts(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, stale_s: float
) -> DraftSweep:
    """Recover drafts a worker left behind, with Postgres as the source of truth (12.1):

    - a `queued` draft with no lease that neither became queued nor was announced in the last
      `stale_s` seconds is announced again (its id was lost, or no worker took it);
    - a `running` draft whose lease lapsed goes back to `queued` and is announced, once (its
      second attempt starts from the beginning: a draft has no checkpoint and costs cents), and
      ends `failed` with `worker_lost` when it was already on its second attempt.

    Rows are locked with `SKIP LOCKED` and stamped `enqueued_at` before ids are pushed, so
    workers sweeping at once act once on each draft."""
    cutoff = func.now() - timedelta(seconds=stale_s)
    async with sessions.begin() as session:
        stale = (
            select(ArchitectDraftRow.id)
            .where(
                ArchitectDraftRow.status == "queued",
                ArchitectDraftRow.lease_expires_at.is_(None),
                func.greatest(ArchitectDraftRow.created_at, ArchitectDraftRow.enqueued_at) < cutoff,
            )
            .with_for_update(skip_locked=True)
        )
        announced = list(
            await session.scalars(
                update(ArchitectDraftRow)
                .where(ArchitectDraftRow.id.in_(stale))
                .values(enqueued_at=func.now())
                .returning(ArchitectDraftRow.id)
            )
        )
        lapsed = (
            select(ArchitectDraftRow.id)
            .where(
                ArchitectDraftRow.status == "running",
                ArchitectDraftRow.lease_expires_at < func.now(),
            )
            .with_for_update(skip_locked=True)
        )
        again = list(
            await session.scalars(
                update(ArchitectDraftRow)
                .where(
                    ArchitectDraftRow.id.in_(lapsed),
                    ArchitectDraftRow.attempt < MAX_DRAFT_ATTEMPTS,
                )
                .values(
                    status="queued",
                    worker_id=None,
                    lease_expires_at=None,
                    enqueued_at=func.now(),
                )
                .returning(ArchitectDraftRow.id)
            )
        )
        lost = list(
            await session.scalars(
                update(ArchitectDraftRow)
                .where(
                    ArchitectDraftRow.id.in_(lapsed),
                    ArchitectDraftRow.attempt >= MAX_DRAFT_ATTEMPTS,
                )
                .values(
                    status="failed",
                    failure="worker_lost",
                    worker_id=None,
                    lease_expires_at=None,
                    finished_at=func.now(),
                )
                .returning(ArchitectDraftRow.id)
            )
        )
    for draft_id in [*announced, *again]:
        await enqueue_draft(redis, draft_id)
    return DraftSweep(announced=[*announced, *again], lost=lost)


async def enqueue_question(redis: Redis, question_id: UUID) -> None:
    await redis.lpush(QUESTION_QUEUE, str(question_id))  # pyright: ignore[reportUnknownMemberType]


@dataclass(frozen=True)
class QuestionSweep:
    """What one sweep did: questions announced again, and questions ended `worker_lost`."""

    announced: list[UUID]
    lost: list[UUID]


async def requeue_stale_questions(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, stale_s: float
) -> QuestionSweep:
    """Recover questions a worker left behind, as `requeue_stale_drafts` does for drafts: a
    `queued` question with no lease past `stale_s` is announced again; a `running` one whose lease
    lapsed goes back to `queued` and is announced, once (it reads the same record again), and
    ends `failed` with `worker_lost` when it was already on its second attempt."""
    cutoff = func.now() - timedelta(seconds=stale_s)
    async with sessions.begin() as session:
        stale = (
            select(RunQuestionRow.id)
            .where(
                RunQuestionRow.status == "queued",
                RunQuestionRow.lease_expires_at.is_(None),
                func.greatest(RunQuestionRow.created_at, RunQuestionRow.enqueued_at) < cutoff,
            )
            .with_for_update(skip_locked=True)
        )
        announced = list(
            await session.scalars(
                update(RunQuestionRow)
                .where(RunQuestionRow.id.in_(stale))
                .values(enqueued_at=func.now())
                .returning(RunQuestionRow.id)
            )
        )
        lapsed = (
            select(RunQuestionRow.id)
            .where(RunQuestionRow.status == "running", RunQuestionRow.lease_expires_at < func.now())
            .with_for_update(skip_locked=True)
        )
        again = list(
            await session.scalars(
                update(RunQuestionRow)
                .where(
                    RunQuestionRow.id.in_(lapsed), RunQuestionRow.attempt < MAX_QUESTION_ATTEMPTS
                )
                .values(
                    status="queued", worker_id=None, lease_expires_at=None, enqueued_at=func.now()
                )
                .returning(RunQuestionRow.id)
            )
        )
        lost = list(
            await session.scalars(
                update(RunQuestionRow)
                .where(
                    RunQuestionRow.id.in_(lapsed), RunQuestionRow.attempt >= MAX_QUESTION_ATTEMPTS
                )
                .values(
                    status="failed",
                    failure="worker_lost",
                    worker_id=None,
                    lease_expires_at=None,
                    finished_at=func.now(),
                )
                .returning(RunQuestionRow.id)
            )
        )
    for question_id in [*announced, *again]:
        await enqueue_question(redis, question_id)
    return QuestionSweep(announced=[*announced, *again], lost=lost)


async def enqueue_definition(redis: Redis, draft_id: UUID) -> None:
    await redis.lpush(DEFINITION_QUEUE, str(draft_id))  # pyright: ignore[reportUnknownMemberType]


@dataclass(frozen=True)
class DefinitionSweep:
    """What one sweep did: drafts announced again, and drafts ended `worker_lost`."""

    announced: list[UUID]
    lost: list[UUID]


async def requeue_stale_definitions(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, stale_s: float
) -> DefinitionSweep:
    """Recover definition drafts a worker left behind, as `requeue_stale_questions` does: a
    `queued` draft with no lease past `stale_s` is announced again; a `running` one whose lease
    lapsed goes back to `queued` once, and after `MAX_DEFINITION_ATTEMPTS` ends `worker_lost`."""
    cutoff = func.now() - timedelta(seconds=stale_s)
    row = DefinitionDraftRow
    async with sessions.begin() as session:
        stale = (
            select(row.id)
            .where(
                row.status == "queued",
                row.lease_expires_at.is_(None),
                func.greatest(row.created_at, row.enqueued_at) < cutoff,
            )
            .with_for_update(skip_locked=True)
        )
        announced = list(
            await session.scalars(
                update(row)
                .where(row.id.in_(stale))
                .values(enqueued_at=func.now())
                .returning(row.id)
            )
        )
        lapsed = (
            select(row.id)
            .where(row.status == "running", row.lease_expires_at < func.now())
            .with_for_update(skip_locked=True)
        )
        again = list(
            await session.scalars(
                update(row)
                .where(row.id.in_(lapsed), row.attempt < MAX_DEFINITION_ATTEMPTS)
                .values(
                    status="queued", worker_id=None, lease_expires_at=None, enqueued_at=func.now()
                )
                .returning(row.id)
            )
        )
        lost = list(
            await session.scalars(
                update(row)
                .where(row.id.in_(lapsed), row.attempt >= MAX_DEFINITION_ATTEMPTS)
                .values(
                    status="failed",
                    failure="worker_lost",
                    finished_at=func.now(),
                    worker_id=None,
                    lease_expires_at=None,
                )
                .returning(row.id)
            )
        )
    for draft_id in [*announced, *again]:
        await enqueue_definition(redis, draft_id)
    return DefinitionSweep(announced=[*announced, *again], lost=lost)
