"""A definition drafted as a worker job (15.5), on the Copilot fake: scripted calls against the
real `definitions.submit` server, store and queue. Every test ends its own drafts: the database is
shared, and a draft left running would be swept into another test's worker."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from redis.asyncio import Redis
from sqlalchemy import func, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.graph import checkpoint_serde
from agentic_runtime import AgentRuntime, ToolExecutor
from agentic_runtime.copilot import AssistantMessage, CopilotRuntime, SessionIdle, UsageReport
from agentic_runtime.copilot_fake import CallTool, FakeCopilotConnector, Hang, Step
from agentic_store import (
    DEFAULT_WORKSPACE_ID,
    DefinitionDraftRow,
    StoredDefinitionDraft,
    create_definition_draft,
    enqueue_definition,
    get_definition_draft,
    list_definition_events,
    renew_definition_lease,
    request_definition_cancel,
    requeue_stale_definitions,
)
from agentic_store.definition_drafts import claim_definition_draft
from agentic_worker import definition_jobs
from agentic_worker.main import WorkerSettings, run

pytestmark = pytest.mark.integration

FILE = (
    "# Service\n\nBase URL: https://api.example.com\n\n## Owner\n\n`POST /owner` with `module`.\n"
)
TAIL: list[Step] = [
    AssistantMessage("Done."),
    UsageReport(model="gpt-test", input_tokens=100, output_tokens=20),
    SessionIdle(),
]
TOOL: dict[str, Any] = {
    "id": "find_owner",
    "description": "Finds the owner.",
    "method": "POST",
    "base_url": "https://api.example.com",
    "path": "/owner",
    "input_schema": {"type": "object", "properties": {"module": {"type": "string"}}},
    "output_schema": None,
    "sections": ["§1.1"],
}
SUBMIT: list[Step] = [
    CallTool("definitions__submit", {"tools": [TOOL], "not_drafted": []}, call_id="c1"),
    *TAIL,
]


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
        queue_stale_s=3600,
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


async def make(sessions: async_sessionmaker[AsyncSession], **over: Any) -> StoredDefinitionDraft:
    values: dict[str, Any] = {
        "kind": "tool",
        "file": {"source": "upload", "name": "s.md", "text": FILE, "size": 80, "redactions": 0},
        "note": "",
        "workflow_id": None,
        "workflow_version": None,
        "provider": "claude",
        "model": None,
        "copilot_connection_id": None,
    }
    values.update(over)
    return await create_definition_draft(sessions, DEFAULT_WORKSPACE_ID, **values)


async def announce(redis_url: str, draft_id: UUID) -> None:
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_definition(redis, draft_id)
    finally:
        await redis.aclose()


async def status_of(
    sessions: async_sessionmaker[AsyncSession], draft_id: UUID, *wanted: str
) -> StoredDefinitionDraft:
    async with asyncio.timeout(30):
        while True:
            found = await get_definition_draft(sessions, DEFAULT_WORKSPACE_ID, draft_id)
            assert found is not None
            if found.status in wanted:
                return found
            await asyncio.sleep(0.05)


ENDED = ("ready", "nothing_found", "failed")


async def test_a_draft_ends_ready_with_events_and_its_own_cost(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with question_worker(postgres_url, redis_url, SUBMIT):
        draft = await make(sessions)
        await announce(redis_url, draft.id)
        done = await status_of(sessions, draft.id, *ENDED)

    assert (done.status, done.failure, done.attempt) == ("ready", None, 1)
    assert done.result is not None
    assert [t["id"] for t in done.result["tools"]] == ["find_owner"]  # type: ignore[index, union-attr]
    assert done.usage is not None and done.usage["input_tokens"] == 100
    assert done.usage["rounds"] == 1
    events = await list_definition_events(sessions, DEFAULT_WORKSPACE_ID, draft.id)
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert {"tool_call", "tool_result", "completed"} <= {e.type for e in events}
    assert await list_definition_events(sessions, uuid4(), draft.id) == []
    assert await get_definition_draft(sessions, uuid4(), draft.id) is None


async def test_the_events_cannot_be_changed(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with question_worker(postgres_url, redis_url, SUBMIT):
        draft = await make(sessions)
        await announce(redis_url, draft.id)
        await status_of(sessions, draft.id, *ENDED)
    with pytest.raises(Exception, match="append-only"):
        async with sessions.begin() as session:
            await session.execute(
                text("DELETE FROM definition_draft_events WHERE draft_id = :id"), {"id": draft.id}
            )


async def test_a_running_draft_can_be_cancelled(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with question_worker(postgres_url, redis_url, [Hang()]):
        draft = await make(sessions)
        await announce(redis_url, draft.id)
        await status_of(sessions, draft.id, "running")
        await request_definition_cancel(sessions, DEFAULT_WORKSPACE_ID, draft.id)
        done = await status_of(sessions, draft.id, *ENDED)
    assert (done.status, done.failure) == ("failed", "cancelled")


async def test_a_draft_cancelled_before_it_ran_never_starts_the_agent(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    draft = await make(sessions)
    await request_definition_cancel(sessions, DEFAULT_WORKSPACE_ID, draft.id)
    async with question_worker(postgres_url, redis_url, SUBMIT) as fake:
        await announce(redis_url, draft.id)
        done = await status_of(sessions, draft.id, *ENDED)
    assert (done.status, done.failure) == ("failed", "cancelled")
    assert fake.sessions == []


async def test_a_lost_lease_is_queued_once_and_then_worker_lost(
    sessions: async_sessionmaker[AsyncSession], redis_url: str
) -> None:
    draft = await make(sessions)
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        for attempt, expected in ((1, "queued"), (2, "failed")):
            claimed = await claim_definition_draft(sessions, draft.id, "gone", 30)
            assert claimed is not None and claimed.attempt == attempt
            async with sessions.begin() as session:
                await session.execute(
                    update(DefinitionDraftRow)
                    .where(DefinitionDraftRow.id == draft.id)
                    .values(lease_expires_at=func.now() - text("interval '1 second'"))
                )
            swept = await requeue_stale_definitions(sessions, redis, 3600)
            found = await get_definition_draft(sessions, DEFAULT_WORKSPACE_ID, draft.id)
            assert found is not None and found.status == expected
            assert (draft.id in swept.announced) == (attempt == 1)
        assert found.failure == "worker_lost"
        assert not await renew_definition_lease(
            sessions, DEFAULT_WORKSPACE_ID, draft.id, "gone", 30
        )
    finally:
        await redis.delete("definitions:queue")
        await redis.aclose()


async def test_a_template_of_a_workflow_that_is_gone_fails_with_its_code(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with question_worker(postgres_url, redis_url, SUBMIT) as fake:
        draft = await make(sessions, kind="template", workflow_id="nope", workflow_version=1)
        await announce(redis_url, draft.id)
        done = await status_of(sessions, draft.id, *ENDED)
    assert (done.status, done.failure) == ("failed", "workflow_not_found")
    assert fake.sessions == []


async def test_a_nothing_found_draft_is_not_a_failure(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    script: list[Step] = [
        CallTool("definitions__submit", {"skill": None}, call_id="c1"),
        *TAIL,
    ]
    async with question_worker(postgres_url, redis_url, script):
        draft = await make(sessions, kind="skill")
        await announce(redis_url, draft.id)
        done = await status_of(sessions, draft.id, *ENDED)
    assert (done.status, done.failure) == ("nothing_found", None)
    assert done.result == {"skill": None}


async def test_a_token_the_agent_repeats_is_in_no_event(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    key = "ghp_" + "a1B2c3D4e5F6" * 3
    script: list[Step] = [
        CallTool(
            "definitions__submit",
            {"tools": [TOOL | {"description": f"Use {key}."}], "not_drafted": []},
            call_id="c1",
        ),
        AssistantMessage(f"Done with {key}."),
        SessionIdle(),
    ]
    async with question_worker(postgres_url, redis_url, script):
        draft = await make(sessions)
        await announce(redis_url, draft.id)
        done = await status_of(sessions, draft.id, *ENDED)
    events = await list_definition_events(sessions, DEFAULT_WORKSPACE_ID, draft.id)
    assert done.status == "ready" and events
    assert key not in str([e.payload for e in events]) and key not in str(done.result)


async def test_a_cancel_after_the_agent_has_spent_keeps_the_cost(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    script: list[Step] = [UsageReport(model="gpt-test", input_tokens=7, output_tokens=1), Hang()]
    async with question_worker(postgres_url, redis_url, script):
        draft = await make(sessions)
        await announce(redis_url, draft.id)
        async with asyncio.timeout(30):
            while not any(  # noqa: ASYNC110 -- waits on a database row
                e.type == "usage"
                for e in await list_definition_events(sessions, DEFAULT_WORKSPACE_ID, draft.id)
            ):
                await asyncio.sleep(0.05)
        await request_definition_cancel(sessions, DEFAULT_WORKSPACE_ID, draft.id)
        done = await status_of(sessions, draft.id, *ENDED)
    assert (done.status, done.failure) == ("failed", "cancelled")
    assert done.usage is not None and done.usage["input_tokens"] == 7


async def test_a_worker_stopped_right_after_its_claim_releases_the_draft(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stop can land before the attempt starts, while the job still reads its cancel flag."""
    reading = asyncio.Event()

    async def never_answers(*_: object) -> bool:
        reading.set()
        await asyncio.Event().wait()
        return False

    monkeypatch.setattr(definition_jobs, "definition_cancel_requested", never_answers)
    async with question_worker(postgres_url, redis_url, []):
        draft = await make(sessions)
        await announce(redis_url, draft.id)
        await asyncio.wait_for(reading.wait(), 10)
    monkeypatch.undo()
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        swept = await requeue_stale_definitions(sessions, redis, 3600)
        assert draft.id in swept.announced
    finally:
        await redis.delete("definitions:queue")
        await redis.aclose()
    await request_definition_cancel(sessions, DEFAULT_WORKSPACE_ID, draft.id)
    async with question_worker(postgres_url, redis_url, []):
        await announce(redis_url, draft.id)
        await status_of(sessions, draft.id, *ENDED)


async def test_a_stopped_worker_releases_its_draft(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with question_worker(postgres_url, redis_url, [Hang()]):
        draft = await make(sessions)
        await announce(redis_url, draft.id)
        await status_of(sessions, draft.id, "running")
    found = await get_definition_draft(sessions, DEFAULT_WORKSPACE_ID, draft.id)
    assert found is not None and found.status == "running" and found.finished_at is None
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        swept = await requeue_stale_definitions(sessions, redis, 3600)
        assert draft.id in swept.announced
    finally:
        await redis.delete("definitions:queue")
        await redis.aclose()
    await request_definition_cancel(sessions, DEFAULT_WORKSPACE_ID, draft.id)
    async with question_worker(postgres_url, redis_url, []):
        await announce(redis_url, draft.id)
        await status_of(sessions, draft.id, *ENDED)
