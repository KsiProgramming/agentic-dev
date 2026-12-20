"""A question asked of a run as a worker job (14.4), on the Copilot fake: scripted calls against
the real `run` server, store and queue. Every test ends its own questions: the database is shared,
and a question left running would be swept into another test's worker."""

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.graph import checkpoint_serde
from agentic_engine.spec import parse_spec
from agentic_runtime import AgentRuntime, ToolExecutor
from agentic_runtime.copilot import AssistantMessage, CopilotRuntime, SessionIdle, UsageReport
from agentic_runtime.copilot_fake import CallTool, FakeCopilotConnector, Hang, Step
from agentic_store import (
    PostgresEventSink,
    Run,
    RunEventRow,
    StoredQuestion,
    create_question,
    create_run,
    enqueue_question,
    get_question,
    list_question_events,
    request_question_cancel,
)
from agentic_worker.main import WorkerSettings, run
from agentic_worker.run_question import MAX_TOOL_CALLS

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
TOKEN = "ghp_0123456789abcdefghijABCDEFGHIJ012345"
TAIL: list[Step] = [
    UsageReport(model="gpt-test", input_tokens=100, output_tokens=20),
    SessionIdle(),
]
STALE_S = 3600


def call(name: str, args: dict[str, Any], call_id: str) -> CallTool:
    return CallTool(f"run__{name}", args, call_id=call_id)


@asynccontextmanager
async def question_worker(
    postgres_url: str, redis_url: str, script: list[Step]
) -> AsyncGenerator[FakeCopilotConnector]:
    """A worker in this event loop whose runtime is the Copilot fake on `script`."""
    connector = FakeCopilotConnector(script)

    def make_runtime(tools: ToolExecutor | None) -> AgentRuntime:
        return CopilotRuntime(connector, tools=tools)

    stop, ready = asyncio.Event(), asyncio.Event()
    settings = WorkerSettings(
        database_url=postgres_url,
        redis_url=redis_url,
        queue_poll_s=0.1,
        cancel_poll_s=0.1,
        runtime="fake",
        queue_stale_s=STALE_S,
    )
    task = asyncio.create_task(
        run(
            settings,
            stop,
            ready,
            make_runtime=make_runtime,
            checkpointer=InMemorySaver(serde=checkpoint_serde()),
        )
    )
    try:
        async with asyncio.timeout(10):
            await ready.wait()
        yield connector
    finally:
        stop.set()
        async with asyncio.timeout(10):
            await task


async def seed(sessions: async_sessionmaker[AsyncSession]) -> tuple[UUID, UUID]:
    run_id = await create_run(sessions, parse_spec(json.loads(SPEC.read_text("utf-8"))), "go")
    events: list[tuple[str, dict[str, Any]]] = [
        ("node_started", {}),
        ("tool_call", {"call_id": "c1", "name": "repo.write_file", "arguments": {"path": "a.txt"}}),
        ("tool_result", {"call_id": "c1", "output": f"ok {TOKEN}", "is_error": False}),
        ("message", {"text": "Wrote a.txt"}),
    ]
    for seq, (kind, payload) in enumerate(events, start=1):
        await PostgresEventSink(sessions).emit(
            RunEvent(
                run_id=run_id,
                seq=seq,
                type=kind,
                node_id="w",
                payload=payload,
                created_at=datetime.now(UTC),
            )
        )
    async with sessions() as session:
        stored = await session.get(Run, run_id)
        assert stored is not None
        return stored.workspace_id, run_id


async def queue_question(
    sessions: async_sessionmaker[AsyncSession], redis_url: str, ids: tuple[UUID, UUID]
) -> StoredQuestion:
    question = await create_question(
        sessions,
        ids[0],
        ids[1],
        question="Why did w write a.txt?",
        anchor=None,
        provider="claude",
        model=None,
        copilot_connection_id=None,
    )
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_question(redis, question.id)
    finally:
        await redis.aclose()
    return question


async def finished(
    sessions: async_sessionmaker[AsyncSession], ids: tuple[UUID, UUID], question_id: UUID
) -> StoredQuestion:
    async with asyncio.timeout(30):
        while True:
            found = await get_question(sessions, ids[0], ids[1], question_id)
            if found is not None and found.status not in ("queued", "running"):
                return found
            await asyncio.sleep(0.05)


async def running(
    sessions: async_sessionmaker[AsyncSession], ids: tuple[UUID, UUID], question_id: UUID
) -> None:
    async with asyncio.timeout(15):
        while True:
            found = await get_question(sessions, ids[0], ids[1], question_id)
            if found is not None and found.status == "running":
                return
            await asyncio.sleep(0.05)


async def test_a_question_is_answered_with_links_events_and_its_own_cost(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    ids = await seed(sessions)
    async with sessions() as session:
        before = await session.get(Run, ids[1])
        assert before is not None
        figures = (before.estimated_usd, before.input_tokens)
        events_before = await session.scalar(
            select(func.count()).select_from(RunEventRow).where(RunEventRow.run_id == ids[1])
        )
    script: list[Step] = [
        call("read_turn", {"seq": 1}, "c1"),
        AssistantMessage(f"It wrote the file [turn 1] and said {TOKEN} [turn 999]."),
        *TAIL,
    ]
    async with question_worker(postgres_url, redis_url, script):
        question = await queue_question(sessions, redis_url, ids)
        done = await finished(sessions, ids, question.id)

    assert (done.status, done.failure, done.attempt, done.as_of_seq) == ("answered", None, 1, 4)
    assert (
        done.answer is not None and TOKEN not in done.answer and "[REDACTED:github]" in done.answer
    )
    assert done.citations == [{"seq": 1, "step": "w"}] and done.dropped_citations == 1
    assert done.turns_read == [{"seq": 1, "step": "w"}]
    assert done.usage is not None and done.usage["input_tokens"] == 100
    assert done.usage["tool_calls"] == 1

    events = await list_question_events(sessions, ids[0], ids[1], question.id)
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    types = [e.type for e in events]
    assert "tool_call" in types and "tool_result" in types and types[-1] == "completed"
    assert not {"text_delta", "reasoning_delta"} & set(types)
    assert TOKEN not in json.dumps([e.payload for e in events])

    async with sessions() as session:
        after = await session.get(Run, ids[1])
        assert after is not None
        assert (after.estimated_usd, after.input_tokens) == figures
        assert events_before == await session.scalar(
            select(func.count()).select_from(RunEventRow).where(RunEventRow.run_id == ids[1])
        )


async def test_the_tool_limit_ends_the_question_with_its_code(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    ids = await seed(sessions)
    script: list[Step] = [call("list_steps", {}, f"c{i}") for i in range(MAX_TOOL_CALLS + 1)]
    async with question_worker(postgres_url, redis_url, [*script, Hang()]):
        question = await queue_question(sessions, redis_url, ids)
        done = await finished(sessions, ids, question.id)
    assert (done.status, done.failure, done.answer) == ("failed", "tool_limit", None)


async def test_cancelling_a_running_question_ends_it_cancelled(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    ids = await seed(sessions)
    async with question_worker(postgres_url, redis_url, [Hang()]):
        question = await queue_question(sessions, redis_url, ids)
        await running(sessions, ids, question.id)
        await request_question_cancel(sessions, ids[0], ids[1], question.id)
        done = await finished(sessions, ids, question.id)
    assert (done.status, done.failure) == ("failed", "cancelled")


async def test_a_question_cancelled_before_it_ran_never_starts_the_agent(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    ids = await seed(sessions)
    question = await create_question(
        sessions,
        ids[0],
        ids[1],
        question="Why?",
        anchor=None,
        provider="claude",
        model=None,
        copilot_connection_id=None,
    )
    await request_question_cancel(sessions, ids[0], ids[1], question.id)
    async with question_worker(postgres_url, redis_url, [AssistantMessage("no"), *TAIL]) as fake:
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_question(redis, question.id)
        finally:
            await redis.aclose()
        done = await finished(sessions, ids, question.id)
    assert (done.status, done.failure) == ("failed", "cancelled")
    assert fake.sessions == []


async def test_a_copilot_question_without_a_connection_fails_with_a_fixed_code(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    ids = await seed(sessions)
    question = await create_question(
        sessions,
        ids[0],
        ids[1],
        question="Why?",
        anchor=None,
        provider="copilot",
        model=None,
        copilot_connection_id=None,
    )
    async with question_worker(postgres_url, redis_url, [AssistantMessage("no"), *TAIL]):
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_question(redis, question.id)
        finally:
            await redis.aclose()
        done = await finished(sessions, ids, question.id)
    assert (done.status, done.failure) == ("failed", "provider_failed")


async def test_a_followup_is_told_the_earlier_exchange(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    ids = await seed(sessions)
    script: list[Step] = [AssistantMessage("It was small [turn 1]."), *TAIL]
    async with question_worker(postgres_url, redis_url, script) as fake:
        first = await queue_question(sessions, redis_url, ids)
        await finished(sessions, ids, first.id)
        second = await queue_question(sessions, redis_url, ids)
        done = await finished(sessions, ids, second.id)
    assert done.position == 2
    sent = fake.sessions[-1].prompts[0]
    assert "Question: Why did w write a.txt?" in sent and "Answer: It was small" in sent
