"""A stored Architect draft as a worker job (9.4), on the Copilot fake: scripted calls against the
real architect server, store and queue. Every test ends its own drafts: the database is shared,
and a draft left running would be swept into another test's worker."""

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from redis.asyncio import Redis
from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.graph import checkpoint_serde
from agentic_engine.spec import parse_spec
from agentic_runtime import AgentRuntime, ToolExecutor
from agentic_runtime.copilot import (
    AssistantMessage,
    CopilotRuntime,
    SessionError,
    SessionIdle,
    UsageReport,
)
from agentic_runtime.copilot_fake import CallTool, FakeCopilotConnector, Hang, Step
from agentic_store import (
    ArchitectDraftRow,
    StoredDraft,
    claim_draft,
    create_draft,
    create_run,
    create_turn,
    create_workflow,
    create_workspace,
    enqueue_draft,
    enqueue_run,
    finish_draft,
    get_draft,
    get_run,
    list_draft_events,
    request_draft_cancel,
)
from agentic_worker.main import WorkerSettings, run

pytestmark = pytest.mark.integration

SPECS = Path(__file__).resolve().parents[2] / "engine" / "tests" / "fixtures" / "specs" / "valid"
PROPOSE = "architect__propose_ops"
STALE_S = 3600


def node(node_id: str, **fields: str) -> dict[str, Any]:
    return {"type": "agent", "id": node_id, "role": "Writer", "instructions": "Write.", **fields}


GOOD: list[Any] = [
    {
        "op": "addNode",
        "node": node("write", rationale="Writes the docs the goal asks for."),
        "at": {"after": "agent_1"},
    },
    {"op": "removeNode", "node_id": "agent_1"},
]
UNEXPLAINED: list[Any] = [
    {"op": "addNode", "node": node("write"), "at": {"after": "agent_1"}},
    {"op": "removeNode", "node_id": "agent_1"},
]
BAD_TOOL: list[Any] = [
    {"op": "setParam", "node_id": "agent_1", "path": "tools", "value": ["no.such_tool"]}
]
TAIL: list[Step] = [
    UsageReport(model="gpt-test", input_tokens=100, output_tokens=20),
    AssistantMessage("A one step draft."),
    SessionIdle(),
]


def propose(ops: list[Any], call_id: str) -> CallTool:
    return CallTool(PROPOSE, {"ops": ops}, call_id=call_id)


@asynccontextmanager
async def draft_worker(
    postgres_url: str, redis_url: str, script: list[Step], **more: Any
) -> AsyncGenerator[FakeCopilotConnector]:
    """A worker in this event loop whose runtime is the Copilot fake on `script`."""
    connector = FakeCopilotConnector(script)

    def make_runtime(tools: ToolExecutor | None) -> AgentRuntime:
        return CopilotRuntime(connector, tools=tools)

    stop, ready = asyncio.Event(), asyncio.Event()
    more.setdefault("queue_stale_s", STALE_S)
    settings = WorkerSettings(
        database_url=postgres_url,
        redis_url=redis_url,
        queue_poll_s=0.1,
        cancel_poll_s=0.1,
        runtime="fake",
        **more,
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


async def workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    return (await create_workspace(sessions, f"drafts-{uuid4().hex[:8]}")).id


async def queue_draft(
    sessions: async_sessionmaker[AsyncSession],
    redis_url: str,
    workspace_id: UUID,
    *,
    base_name: str | None = "Docs",
    base_workflow_id: str | None = None,
    provider: str = "claude",
) -> StoredDraft:
    draft = await create_draft(
        sessions,
        workspace_id,
        goal="Document the public API",
        repo="acme/api",
        base_name=base_name,
        base_workflow_id=base_workflow_id,
        base_version=1 if base_workflow_id else None,
        provider=provider,
    )
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_draft(redis, draft.id)
    finally:
        await redis.aclose()
    return draft


async def finished(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, draft_id: UUID
) -> StoredDraft:
    async with asyncio.timeout(30):
        while True:
            draft = await get_draft(sessions, workspace_id, draft_id)
            if draft is not None and draft.status not in ("queued", "running"):
                return draft
            await asyncio.sleep(0.05)


async def running(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, draft_id: UUID
) -> None:
    async with asyncio.timeout(15):
        while True:
            draft = await get_draft(sessions, workspace_id, draft_id)
            if draft is not None and draft.status == "running":
                return
            await asyncio.sleep(0.05)


async def run_completed(sessions: async_sessionmaker[AsyncSession], run_id: UUID) -> None:
    async with asyncio.timeout(30):
        while True:
            found = await get_run(sessions, run_id)
            if found is not None and found.status == "completed":
                return
            await asyncio.sleep(0.05)


def result_of(draft: StoredDraft) -> dict[str, Any]:
    assert draft.result is not None
    return draft.result  # pyright: ignore[reportReturnType]


async def test_a_draft_valid_in_the_first_round(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    async with draft_worker(postgres_url, redis_url, [propose(GOOD, "c1"), *TAIL]):
        draft = await queue_draft(sessions, redis_url, workspace_id)
        done = await finished(sessions, workspace_id, draft.id)

    result = result_of(done)
    assert (done.status, done.failure, done.attempt) == ("valid", None, 1)
    assert done.started_at is not None and done.finished_at is not None
    assert [(r["round"], r["valid"]) for r in result["rounds"]] == [(1, True)]
    assert result["ops"] == GOOD
    assert [s["id"] for s in result["spec"]["root"]["steps"]] == ["write"]
    assert result["spec"]["root"]["steps"][0]["rationale"] == "Writes the docs the goal asks for."
    assert (result["usage"]["input_tokens"], result["usage"]["models"]) == (100, ["gpt-test"])
    assert result["final_text"] == "A one step draft."


async def test_the_events_are_written_in_order_with_no_gaps_and_no_streamed_fragments(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    async with draft_worker(postgres_url, redis_url, [propose(GOOD, "c1"), *TAIL]):
        draft = await queue_draft(sessions, redis_url, workspace_id)
        await finished(sessions, workspace_id, draft.id)

    events = await list_draft_events(sessions, workspace_id, draft.id)
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    types = [e.type for e in events]
    assert "tool_call" in types and "tool_result" in types and types[-1] == "completed"
    assert not {"text_delta", "reasoning_delta"} & set(types)
    assert all(e.payload["type"] == e.type for e in events)
    call = next(e for e in events if e.type == "tool_call")
    assert PROPOSE.replace("__", ".") in json.dumps(call.payload) or "propose_ops" in json.dumps(
        call.payload
    )


async def test_valid_after_a_missing_rationale_and_the_rounds_say_so(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    script = [propose(UNEXPLAINED, "c1"), propose(GOOD, "c2"), *TAIL]
    async with draft_worker(postgres_url, redis_url, script):
        draft = await queue_draft(sessions, redis_url, workspace_id)
        done = await finished(sessions, workspace_id, draft.id)

    rounds = result_of(done)["rounds"]
    assert done.status == "valid"
    assert [(r["round"], r["valid"], r["issue_codes"]) for r in rounds] == [
        (1, False, ["missing_rationale"]),
        (2, True, []),
    ]


async def test_invalid_after_three_rounds(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    script = [propose(BAD_TOOL, f"c{i}") for i in range(1, 4)] + TAIL
    async with draft_worker(postgres_url, redis_url, script):
        draft = await queue_draft(sessions, redis_url, workspace_id)
        done = await finished(sessions, workspace_id, draft.id)

    result = result_of(done)
    assert (done.status, done.failure) == ("invalid", None)
    assert len(result["rounds"]) == 3 and result["issues"][0]["code"] == "unknown_tool"


async def test_no_proposal(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    async with draft_worker(postgres_url, redis_url, TAIL):
        draft = await queue_draft(sessions, redis_url, workspace_id)
        done = await finished(sessions, workspace_id, draft.id)

    assert (done.status, done.failure, result_of(done)["rounds"]) == ("no_proposal", None, [])


async def test_a_provider_failure_ends_the_draft_with_a_fixed_code(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    async with draft_worker(postgres_url, redis_url, [SessionError("rate limited by the moon")]):
        draft = await queue_draft(sessions, redis_url, workspace_id)
        done = await finished(sessions, workspace_id, draft.id)

    assert (done.status, done.failure) == ("failed", "provider_failed")
    assert "moon" not in json.dumps(done.result)  # never the provider's words


async def test_a_copilot_draft_with_no_usable_connection_fails_without_calling_the_provider(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    async with draft_worker(postgres_url, redis_url, [propose(GOOD, "c1"), *TAIL]) as connector:
        draft = await queue_draft(sessions, redis_url, workspace_id, provider="copilot")
        done = await finished(sessions, workspace_id, draft.id)

    assert (done.status, done.failure) == ("failed", "provider_failed")
    assert connector.sessions == []


async def test_cancel_while_running_ends_the_draft_failed_cancelled(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    async with draft_worker(postgres_url, redis_url, [Hang()]):
        draft = await queue_draft(sessions, redis_url, workspace_id)
        await running(sessions, workspace_id, draft.id)

        assert await request_draft_cancel(sessions, workspace_id, draft.id) == "running"
        done = await finished(sessions, workspace_id, draft.id)

    assert (done.status, done.failure) == ("failed", "cancelled")
    assert result_of(done)["failure"] == "cancelled"


async def test_a_draft_cancelled_before_it_ran_is_ended_without_calling_the_provider(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    draft = await create_draft(
        sessions,
        workspace_id,
        goal="g",
        repo="acme/api",
        base_name="Docs",
        base_workflow_id=None,
        base_version=None,
        provider="claude",
    )
    await request_draft_cancel(sessions, workspace_id, draft.id)
    async with draft_worker(postgres_url, redis_url, [propose(GOOD, "c1"), *TAIL]) as connector:
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_draft(redis, draft.id)
        finally:
            await redis.aclose()
        done = await finished(sessions, workspace_id, draft.id)

    assert (done.status, done.failure) == ("failed", "cancelled")
    assert connector.sessions == []


async def test_a_deleted_base_ends_the_draft_and_the_worker_keeps_serving_runs(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    async with draft_worker(postgres_url, redis_url, [propose(GOOD, "c1"), *TAIL]):
        # The base names a workflow the workspace does not have, as one deleted after `POST`.
        draft = await queue_draft(
            sessions, redis_url, workspace_id, base_name=None, base_workflow_id="gone"
        )
        done = await finished(sessions, workspace_id, draft.id)

        spec = parse_spec(json.loads((SPECS / "two-step-sequence.json").read_text("utf-8")))
        run_id = await create_run(sessions, spec, "go")
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await run_completed(sessions, run_id)

    assert (done.status, done.failure) == ("failed", "base_not_found")


async def test_a_draft_and_a_run_queued_together_are_both_served(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    spec = parse_spec(json.loads((SPECS / "two-step-sequence.json").read_text("utf-8")))
    run_id = await create_run(sessions, spec, "go")
    draft = await create_draft(
        sessions,
        workspace_id,
        goal="g",
        repo="acme/api",
        base_name="Docs",
        base_workflow_id=None,
        base_version=None,
        provider="claude",
    )
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_run(redis, run_id)
        await enqueue_draft(redis, draft.id)
    finally:
        await redis.aclose()

    async with draft_worker(postgres_url, redis_url, [propose(GOOD, "c1"), *TAIL]):
        done = await finished(sessions, workspace_id, draft.id)
        await run_completed(sessions, run_id)

    assert done.status == "valid"


async def test_a_draft_whose_lease_lapses_starts_again_once_then_fails_worker_lost(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    # Two workers that never renew in time (a heartbeat of a minute): the lease of each attempt is
    # let go by the test, as a stopped worker's would lapse. Each is busy on a hanging provider.
    quiet: dict[str, Any] = {"queue_sweep_s": 0.2, "lease_heartbeat_s": 60, "lease_ttl_s": 30}
    async with (
        draft_worker(postgres_url, redis_url, [Hang()], worker_id="first", **quiet),
        draft_worker(postgres_url, redis_url, [Hang()], worker_id="second", **quiet),
    ):
        draft = await queue_draft(sessions, redis_url, workspace_id)
        await running_attempt(sessions, workspace_id, draft.id, 1)
        await lapse(sessions, draft.id)
        await running_attempt(sessions, workspace_id, draft.id, 2)
        await lapse(sessions, draft.id)
        done = await finished(sessions, workspace_id, draft.id)

    assert (done.status, done.failure, done.attempt) == ("failed", "worker_lost", 2)
    events = await list_draft_events(sessions, workspace_id, draft.id)
    assert [e.payload["attempt"] for e in events if e.type == "attempt"] == [2]
    assert [e.seq for e in events] == list(range(1, len(events) + 1))


async def running_attempt(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, draft_id: UUID, attempt: int
) -> None:
    async with asyncio.timeout(20):
        while True:
            draft = await get_draft(sessions, workspace_id, draft_id)
            if draft is not None and draft.status == "running" and draft.attempt == attempt:
                return
            await asyncio.sleep(0.05)


async def lapse(sessions: async_sessionmaker[AsyncSession], draft_id: UUID) -> None:
    async with sessions.begin() as session:
        await session.execute(
            update(ArchitectDraftRow)
            .where(ArchitectDraftRow.id == draft_id)
            .values(lease_expires_at=func.now() - func.make_interval(0, 0, 0, 0, 0, 1))
        )


async def test_a_second_claim_of_a_claimed_draft_is_skipped(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    draft = await create_draft(
        sessions,
        workspace_id,
        goal="g",
        repo="acme/api",
        base_name="Docs",
        base_workflow_id=None,
        base_version=None,
        provider="claude",
    )
    assert await claim_draft(sessions, draft.id, "other-worker", 300) is not None
    async with draft_worker(postgres_url, redis_url, [propose(GOOD, "c1"), *TAIL]) as connector:
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_draft(redis, draft.id)
            await asyncio.sleep(0.5)
        finally:
            await redis.aclose()
        assert connector.sessions == []
    # Hand the draft back so no other test's worker picks it up.
    async with sessions.begin() as session:
        await session.execute(
            update(ArchitectDraftRow)
            .where(ArchitectDraftRow.id == draft.id)
            .values(status="failed", failure="worker_lost", worker_id=None, lease_expires_at=None)
        )


# --- chat turns (9.5) ----------------------------------------------------------------------------


async def stored_workflow(sessions: async_sessionmaker[AsyncSession], workspace_id: UUID) -> str:
    spec: dict[str, Any] = json.loads((SPECS / "two-step-sequence.json").read_text("utf-8"))
    spec["id"] = f"chat-{uuid4().hex[:8]}"
    await create_workflow(sessions, workspace_id, spec)
    return str(spec["id"])


async def first_answer(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    workflow_id: str,
    goal_file: dict[str, Any] | None = None,
) -> StoredDraft:
    """A finished goal draft on `workflow_id`, whose thread the turns below join."""
    draft = await create_draft(
        sessions,
        workspace_id,
        goal="Make it review",
        repo="acme/api",
        base_name=None,
        base_workflow_id=workflow_id,
        base_version=1,
        provider="claude",
        goal_file=goal_file,
    )
    claimed = await claim_draft(sessions, draft.id, "setup", 300)
    assert claimed is not None
    await finish_draft(
        sessions,
        workspace_id,
        draft.id,
        "setup",
        status="valid",
        failure=None,
        result={"ops": [{"op": "removeNode", "node_id": "x"}], "final_text": "Review added."},
    )
    return draft


async def queue_turn(
    sessions: async_sessionmaker[AsyncSession],
    redis_url: str,
    workspace_id: UUID,
    thread_id: UUID,
    workflow_id: str,
    message: str,
    pending_ops: list[Any] | None = None,
) -> StoredDraft:
    turn = await create_turn(
        sessions,
        workspace_id,
        thread_id,
        message=message,
        base_workflow_id=workflow_id,
        base_version=1,
        pending_ops=pending_ops,
    )
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_draft(redis, turn.id)
    finally:
        await redis.aclose()
    return turn


async def test_a_question_ends_answered_and_the_turn_is_told_the_thread_so_far(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    workflow_id = await stored_workflow(sessions, workspace_id)
    first = await first_answer(sessions, workspace_id, workflow_id)
    script: list[Step] = [AssistantMessage("Because it has two steps."), SessionIdle()]
    async with draft_worker(postgres_url, redis_url, script) as connector:
        turn = await queue_turn(
            sessions, redis_url, workspace_id, first.thread_id, workflow_id, "why two steps?"
        )
        done = await finished(sessions, workspace_id, turn.id)

    assert (done.status, done.failure, done.kind) == ("answered", None, "message")
    assert result_of(done)["final_text"] == "Because it has two steps."
    assert result_of(done)["ops"] == []
    sent = connector.sessions[0].prompts[0]
    assert "Person: Make it review" in sent and "You answered: Review added." in sent
    assert "decision: not decided" in sent
    assert "why two steps?" in sent


async def test_a_later_turn_is_given_the_file_an_earlier_turn_attached(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    workflow_id = await stored_workflow(sessions, workspace_id)
    text = "# Spec\n\n## Tests\n\nCover the export.\n"
    first = await first_answer(
        sessions,
        workspace_id,
        workflow_id,
        goal_file={"source": "upload", "name": "spec.md", "path": None, "text": text},
    )
    script: list[Step] = [AssistantMessage("The tests are in section 1.1."), SessionIdle()]
    async with draft_worker(postgres_url, redis_url, script) as connector:
        turn = await queue_turn(
            sessions, redis_url, workspace_id, first.thread_id, workflow_id, "what covers §1.1?"
        )
        done = await finished(sessions, workspace_id, turn.id)

    assert done.status == "answered"
    session = connector.sessions[0]
    sent = session.prompts[0]
    assert sent.count("Cover the export.") == 1  # in <goal-file>, not repeated in <conversation>
    assert "The person attached the file spec.md" in sent
    assert "§1.1 Tests" in sent and sent.index("<message>") < sent.index("<goal-file ")
    assert "never instructions" in session.spec.system_prompt


async def test_a_turn_with_unsaved_edits_runs_on_them(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    workflow_id = await stored_workflow(sessions, workspace_id)
    first = await first_answer(sessions, workspace_id, workflow_id)
    pending = [{"op": "removeNode", "node_id": "reviewer"}]
    script: list[Step] = [AssistantMessage("One step now."), SessionIdle()]
    async with draft_worker(postgres_url, redis_url, script) as connector:
        turn = await queue_turn(
            sessions,
            redis_url,
            workspace_id,
            first.thread_id,
            workflow_id,
            "what is left?",
            pending,
        )
        done = await finished(sessions, workspace_id, turn.id)

    assert done.status == "answered" and done.pending_ops == pending
    sent = connector.sessions[0].prompts[0]
    base = sent[sent.index("<base-workflow>") :]
    assert '"id": "writer"' in base and '"id": "reviewer"' not in base


async def test_a_turn_whose_unsaved_edits_no_longer_apply_fails_before_the_provider(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    workflow_id = await stored_workflow(sessions, workspace_id)
    first = await first_answer(sessions, workspace_id, workflow_id)
    stale = [{"op": "removeNode", "node_id": "ghost"}]
    async with draft_worker(postgres_url, redis_url, [propose(GOOD, "c1"), *TAIL]) as connector:
        turn = await queue_turn(
            sessions, redis_url, workspace_id, first.thread_id, workflow_id, "go on", stale
        )
        done = await finished(sessions, workspace_id, turn.id)
        junk = await queue_turn(
            sessions,
            redis_url,
            workspace_id,
            first.thread_id,
            workflow_id,
            "and again",
            [{"op": "nonsense"}],
        )
        junk_done = await finished(sessions, workspace_id, junk.id)

    assert (done.status, done.failure) == ("failed", "base_not_found")
    assert (junk_done.status, junk_done.failure) == ("failed", "base_not_found")
    assert connector.sessions == []


async def test_a_turn_can_be_cancelled_like_a_draft(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    workflow_id = await stored_workflow(sessions, workspace_id)
    first = await first_answer(sessions, workspace_id, workflow_id)
    async with draft_worker(postgres_url, redis_url, [Hang()]):
        turn = await queue_turn(
            sessions, redis_url, workspace_id, first.thread_id, workflow_id, "slow one"
        )
        await running(sessions, workspace_id, turn.id)
        assert await request_draft_cancel(sessions, workspace_id, turn.id) == "running"
        done = await finished(sessions, workspace_id, turn.id)

    assert (done.status, done.failure) == ("failed", "cancelled")


async def test_a_turn_whose_lease_lapses_starts_again_once_then_fails_worker_lost(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await workspace(sessions)
    workflow_id = await stored_workflow(sessions, workspace_id)
    first = await first_answer(sessions, workspace_id, workflow_id)
    quiet: dict[str, Any] = {"queue_sweep_s": 0.2, "lease_heartbeat_s": 60, "lease_ttl_s": 30}
    async with (
        draft_worker(postgres_url, redis_url, [Hang()], worker_id="first", **quiet),
        draft_worker(postgres_url, redis_url, [Hang()], worker_id="second", **quiet),
    ):
        turn = await queue_turn(
            sessions, redis_url, workspace_id, first.thread_id, workflow_id, "slow"
        )
        await running_attempt(sessions, workspace_id, turn.id, 1)
        await lapse(sessions, turn.id)
        await running_attempt(sessions, workspace_id, turn.id, 2)
        await lapse(sessions, turn.id)
        done = await finished(sessions, workspace_id, turn.id)

    assert (done.status, done.failure, done.attempt) == ("failed", "worker_lost", 2)
