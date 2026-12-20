"""Questions asked of a run (14.4): the stored job, its events, the lease, cancel, the sweep, the
audit entry and the workspace's spend. A question never touches the run's own figures."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.spec import parse_spec
from agentic_store import (
    ARCHITECT_QUEUE,
    MAX_QUESTION_ATTEMPTS,
    QUESTION_QUEUE,
    RUN_QUEUE,
    AuditEvent,
    InvalidTimeZoneError,
    PostgresEventSink,
    QuestionFinishedError,
    QuestionInProgressError,
    QuestionNotFoundError,
    Run,
    RunEventRow,
    RunNotFoundError,
    RunNotStartedError,
    RunQuestionRow,
    append_question_event,
    claim_question,
    create_question,
    create_run,
    create_workspace,
    dequeue_job,
    earlier_questions,
    enqueue_question,
    enqueue_run,
    finish_question,
    get_question,
    list_question_events,
    list_questions,
    question_cancel_requested,
    question_spend,
    release_question,
    renew_question_lease,
    request_question_cancel,
    requeue_stale_questions,
)

pytestmark = pytest.mark.integration

SPEC = (
    Path(__file__).resolve().parents[2]
    / "engine"
    / "tests"
    / "fixtures"
    / "specs"
    / "valid"
    / "single-agent.json"
)
STALE_S = 3600
"""A sweep below moves its own questions this far back, so questions other tests left in the shared
database are not swept as theirs."""


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    await client.delete(RUN_QUEUE, ARCHITECT_QUEUE, QUESTION_QUEUE)
    yield client
    await client.delete(RUN_QUEUE, ARCHITECT_QUEUE, QUESTION_QUEUE)
    await client.aclose()


async def started_run(
    sessions: async_sessionmaker[AsyncSession], events: int = 3
) -> tuple[UUID, UUID]:
    """A run of the default workspace with `events` events. Returns `(workspace, run)`."""
    run_id = await create_run(sessions, parse_spec(json.loads(SPEC.read_text("utf-8"))), "go")
    for seq in range(1, events + 1):
        await PostgresEventSink(sessions).emit(
            RunEvent(
                run_id=run_id,
                seq=seq,
                type="message",
                node_id="w",
                payload={"text": f"m{seq}"},
                created_at=datetime.now(UTC),
            )
        )
    async with sessions() as session:
        run = await session.get(Run, run_id)
        assert run is not None
        return run.workspace_id, run_id


async def ask(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, run_id: UUID, text: str = "Why?"
) -> Any:
    return await create_question(
        sessions,
        workspace_id,
        run_id,
        question=text,
        anchor=None,
        provider="copilot",
        model=None,
        copilot_connection_id=None,
    )


async def test_a_question_is_queued_numbered_and_audited_without_its_text(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id, run_id = await started_run(sessions)
    secret = "why did the secret-question happen"
    first = await ask(sessions, workspace_id, run_id, secret)
    assert (first.position, first.status, first.attempt, first.as_of_seq) == (1, "queued", 0, None)

    with pytest.raises(QuestionInProgressError):
        await ask(sessions, workspace_id, run_id)

    claimed = await claim_question(sessions, first.id, "w1", 30)
    assert claimed is not None and claimed.as_of_seq == 3
    assert await finish_question(
        sessions, workspace_id, first.id, "w1", status="answered", answer="Because."
    )
    second = await ask(sessions, workspace_id, run_id)
    assert second.position == 2
    assert [q.position for q in await list_questions(sessions, workspace_id, run_id)] == [1, 2]
    assert [q.id for q in await earlier_questions(sessions, second)] == [first.id]

    async with sessions() as session:
        rows = (
            await session.scalars(
                select(AuditEvent).where(
                    AuditEvent.run_id == run_id, AuditEvent.action == "run.question_asked"
                )
            )
        ).all()
    assert len(rows) == 2
    assert {json.dumps(r.details, sort_keys=True) for r in rows} == {
        json.dumps({"question_id": str(q.id), "provider": "copilot"}, sort_keys=True)
        for q in (first, second)
    }
    assert secret not in json.dumps([r.details for r in rows])


async def test_another_workspaces_run_and_a_run_with_no_events_are_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id, run_id = await started_run(sessions)
    other = (await create_workspace(sessions, f"q-{uuid4().hex[:8]}")).id
    with pytest.raises(RunNotFoundError):
        await ask(sessions, other, run_id)
    with pytest.raises(RunNotStartedError):
        await ask(sessions, workspace_id, (await started_run(sessions, events=0))[1])
    assert await get_question(sessions, other, run_id, uuid4()) is None


async def test_the_record_is_fixed_at_the_first_claim_and_kept_on_a_retry(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id, run_id = await started_run(sessions)
    q = await ask(sessions, workspace_id, run_id)
    first = await claim_question(sessions, q.id, "w1", 30)
    assert first is not None and first.as_of_seq == 3 and first.attempt == 1
    assert await claim_question(sessions, q.id, "w2", 30) is None  # already running

    await PostgresEventSink(sessions).emit(
        RunEvent(
            run_id=run_id,
            seq=4,
            type="message",
            node_id="w",
            payload={"text": "later"},
            created_at=datetime.now(UTC),
        )
    )
    await release_question(sessions, q.id, "w1")
    async with sessions.begin() as session:
        await session.execute(
            update(RunQuestionRow)
            .where(RunQuestionRow.id == q.id)
            .values(status="queued", worker_id=None, lease_expires_at=None)
        )
    again = await claim_question(sessions, q.id, "w2", 30)
    assert again is not None and again.as_of_seq == 3 and again.attempt == 2


async def test_a_worker_that_lost_its_lease_writes_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id, run_id = await started_run(sessions)
    q = await ask(sessions, workspace_id, run_id)
    await claim_question(sessions, q.id, "w1", 30)
    assert await append_question_event(sessions, workspace_id, q.id, "w1", "message", {"t": 1}) == 1
    assert await append_question_event(sessions, workspace_id, q.id, "w1", "tool_call", {}) == 2
    assert await append_question_event(sessions, workspace_id, q.id, "w2", "message", {}) is None
    assert not await renew_question_lease(sessions, workspace_id, q.id, "w2", 30)
    assert not await finish_question(sessions, workspace_id, q.id, "w2", status="answered")
    assert await renew_question_lease(sessions, workspace_id, q.id, "w1", 30)
    events = await list_question_events(sessions, workspace_id, run_id, q.id, after_seq=1)
    assert [(e.seq, e.type) for e in events] == [(2, "tool_call")]
    other = (await create_workspace(sessions, f"q-{uuid4().hex[:8]}")).id
    assert await list_question_events(sessions, other, run_id, q.id) == []
    with pytest.raises(ValueError):
        await finish_question(sessions, workspace_id, q.id, "w1", status="running")


async def test_cancel_is_recorded_until_the_question_finishes(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id, run_id = await started_run(sessions)
    q = await ask(sessions, workspace_id, run_id)
    assert not await question_cancel_requested(sessions, workspace_id, q.id)
    await request_question_cancel(sessions, workspace_id, run_id, q.id)
    await request_question_cancel(sessions, workspace_id, run_id, q.id)  # harmless
    assert await question_cancel_requested(sessions, workspace_id, q.id)
    await claim_question(sessions, q.id, "w1", 30)
    await finish_question(sessions, workspace_id, q.id, "w1", status="failed", failure="cancelled")
    with pytest.raises(QuestionFinishedError):
        await request_question_cancel(sessions, workspace_id, run_id, q.id)
    with pytest.raises(QuestionNotFoundError):
        await request_question_cancel(sessions, workspace_id, run_id, uuid4())


async def test_the_sweep_announces_a_lost_id_requeues_a_lapsed_question_once_then_fails_it(
    sessions: async_sessionmaker[AsyncSession], redis: Redis
) -> None:
    workspace_id, run_id = await started_run(sessions)
    lost = await ask(sessions, workspace_id, run_id)
    async with sessions.begin() as session:
        await session.execute(
            update(RunQuestionRow)
            .where(RunQuestionRow.id == lost.id)
            .values(created_at=func.now() - timedelta(hours=2))
        )
    swept = await requeue_stale_questions(sessions, redis, STALE_S)
    assert swept.announced == [lost.id] and swept.lost == []
    assert (await dequeue_job(redis, 1)) == ("question", lost.id)
    assert (await requeue_stale_questions(sessions, redis, STALE_S)).announced == []

    for attempt in range(1, MAX_QUESTION_ATTEMPTS + 1):
        claimed = await claim_question(sessions, lost.id, "w1", 30)
        assert claimed is not None and claimed.attempt == attempt
        async with sessions.begin() as session:
            await session.execute(
                update(RunQuestionRow)
                .where(RunQuestionRow.id == lost.id)
                .values(lease_expires_at=func.now() - timedelta(seconds=5))
            )
        swept = await requeue_stale_questions(sessions, redis, STALE_S)
        if attempt < MAX_QUESTION_ATTEMPTS:
            assert swept.announced == [lost.id] and swept.lost == []
            assert (await dequeue_job(redis, 1)) == ("question", lost.id)
        else:
            assert swept.lost == [lost.id] and swept.announced == []
    final = await get_question(sessions, workspace_id, run_id, lost.id)
    assert final is not None and (final.status, final.failure) == ("failed", "worker_lost")


async def test_a_job_says_it_is_a_question(redis: Redis) -> None:
    question_id, run_id = uuid4(), uuid4()
    await enqueue_question(redis, question_id)
    await enqueue_run(redis, run_id)
    assert await dequeue_job(redis, 1) == ("run", run_id)
    assert await dequeue_job(redis, 1) == ("question", question_id)
    assert await dequeue_job(redis, 0.1) is None


async def test_a_question_leaves_the_runs_own_figures_alone(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id, run_id = await started_run(sessions)
    async with sessions() as session:
        before = await session.get(Run, run_id)
        assert before is not None
        figures = (before.estimated_usd, before.input_tokens, before.edit_counts)
        count = await session.scalar(
            select(func.count()).select_from(RunEventRow).where(RunEventRow.run_id == run_id)
        )
    q = await ask(sessions, workspace_id, run_id)
    await claim_question(sessions, q.id, "w1", 30)
    await finish_question(
        sessions,
        workspace_id,
        q.id,
        "w1",
        status="answered",
        answer="x",
        usage={"cost_usd": 0.5, "input_tokens": 10_000},
    )
    async with sessions() as session:
        after = await session.get(Run, run_id)
        assert after is not None
        assert (after.estimated_usd, after.input_tokens, after.edit_counts) == figures
        assert count == await session.scalar(
            select(func.count()).select_from(RunEventRow).where(RunEventRow.run_id == run_id)
        )


async def test_the_spend_is_this_month_in_the_zone_and_all_time(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = (await create_workspace(sessions, f"spend-{uuid4().hex[:8]}")).id
    run_id = await create_run(
        sessions, parse_spec(json.loads(SPEC.read_text("utf-8"))), "go", workspace_id=workspace_id
    )
    await PostgresEventSink(sessions).emit(
        RunEvent(
            run_id=run_id,
            seq=1,
            type="message",
            node_id="w",
            payload={"text": "x"},
            created_at=datetime.now(UTC),
        )
    )
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    usages: list[tuple[datetime, dict[str, Any]]] = [
        (datetime(2026, 12, 10, tzinfo=UTC), {"cost_usd": 0.25, "unpriced": False}),
        (datetime(2026, 12, 12, tzinfo=UTC), {"cost_usd": 0.5, "unpriced": True}),
        (datetime(2026, 11, 20, tzinfo=UTC), {"cost_usd": 1.0, "unpriced": False}),
        # 23:30 on 30 November in UTC is already December in Paris.
        (datetime(2026, 11, 30, 23, 30, tzinfo=UTC), {"cost_usd": 2.0, "unpriced": False}),
    ]
    for finished, usage in usages:
        q = await ask(sessions, workspace_id, run_id)
        await claim_question(sessions, q.id, "w1", 30)
        await finish_question(sessions, workspace_id, q.id, "w1", status="answered", usage=usage)
        async with sessions.begin() as session:
            await session.execute(
                update(RunQuestionRow).where(RunQuestionRow.id == q.id).values(finished_at=finished)
            )

    month, total = await question_spend(sessions, workspace_id, "UTC", now)
    assert (month.questions, float(month.cost_usd), month.unpriced) == (2, 0.75, 1)
    assert (total.questions, float(total.cost_usd), total.unpriced) == (4, 3.75, 1)
    paris, _ = await question_spend(sessions, workspace_id, "Europe/Paris", now)
    assert (paris.questions, float(paris.cost_usd)) == (3, 2.75)
    empty, _ = await question_spend(
        sessions, (await create_workspace(sessions, f"e-{uuid4().hex[:8]}")).id, "UTC", now
    )
    assert (empty.questions, float(empty.cost_usd), empty.unpriced) == (0, 0.0, 0)
    with pytest.raises(InvalidTimeZoneError):
        await question_spend(sessions, workspace_id, "Mars/Olympus")
