"""Architect drafts (9.4): the stored job, its events, the lease, cancel, accept and the sweep."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import JsonValue
from redis.asyncio import Redis
from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_store import (
    ARCHITECT_QUEUE,
    MAX_DRAFT_ATTEMPTS,
    RUN_QUEUE,
    ArchitectDraftRow,
    DecisionRecordedError,
    DraftEndedError,
    DraftNotFoundError,
    InvalidDraftCursorError,
    NoProposalError,
    StoredDraft,
    ThreadNotFoundError,
    ThreadOtherWorkflowError,
    TurnInProgressError,
    append_draft_event,
    bind_thread,
    claim_draft,
    create_draft,
    create_thread,
    create_turn,
    create_workspace,
    dequeue_job,
    draft_cancel_requested,
    earlier_turns,
    enqueue_draft,
    enqueue_run,
    finish_draft,
    get_draft,
    get_thread,
    list_draft_events,
    list_drafts,
    list_threads,
    mark_draft_accepted,
    record_decision,
    record_draft_round,
    release_draft,
    renew_draft_lease,
    request_draft_cancel,
    requeue_stale_drafts,
)

pytestmark = pytest.mark.integration

# A sweep below uses this threshold and moves its own drafts two hours back, so drafts other tests
# left in the shared database (created minutes ago) are not swept as theirs.
STALE_S = 3600


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    await client.delete(RUN_QUEUE, ARCHITECT_QUEUE)
    yield client
    await client.delete(RUN_QUEUE, ARCHITECT_QUEUE)
    await client.aclose()


async def workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    return (await create_workspace(sessions, f"drafts-{uuid4().hex[:8]}")).id


async def new_draft(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, goal: str = "Document it"
) -> StoredDraft:
    return await create_draft(
        sessions,
        workspace_id,
        goal=goal,
        repo="o/r",
        base_name="Docs",
        base_workflow_id=None,
        base_version=None,
        provider="copilot",
    )


async def set_draft(
    sessions: async_sessionmaker[AsyncSession], draft_id: UUID, **values: object
) -> None:
    async with sessions.begin() as session:
        await session.execute(
            update(ArchitectDraftRow).where(ArchitectDraftRow.id == draft_id).values(**values)
        )


async def queue_contents(redis: Redis, key: str) -> list[UUID]:
    items: list[Any] = await redis.lrange(key, 0, -1)  # pyright: ignore[reportUnknownMemberType]
    return [UUID(bytes(i).decode()) for i in items]


async def running(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, worker: str = "w1"
) -> StoredDraft:
    draft = await new_draft(sessions, workspace_id)
    claimed = await claim_draft(sessions, draft.id, worker, 300)
    assert claimed is not None
    return claimed


# --- create, read, list -----------------------------------------------------------------------


async def test_a_new_draft_is_queued_with_its_base_and_goal(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)

    draft = await new_draft(sessions, workspace_id, goal="Audit and fix")

    assert (draft.status, draft.attempt, draft.mode) == ("queued", 0, "assisted")
    assert (draft.goal, draft.repo, draft.base_name, draft.provider) == (
        "Audit and fix",
        "o/r",
        "Docs",
        "copilot",
    )
    assert draft.result is None and draft.accepted_workflow_id is None
    assert await get_draft(sessions, workspace_id, draft.id) == draft


async def test_a_base_is_a_name_or_a_workflow_never_both_or_neither(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)

    for name, workflow_id in ((None, None), ("Docs", "docs")):
        with pytest.raises(Exception, match="ck_architect_drafts_base"):
            await create_draft(
                sessions,
                workspace_id,
                goal="g",
                repo="o/r",
                base_name=name,
                base_workflow_id=workflow_id,
                base_version=None,
                provider="claude",
            )


async def test_another_workspaces_draft_is_not_found(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    mine, theirs = await workspace(sessions), await workspace(sessions)
    draft = await new_draft(sessions, theirs)

    assert await get_draft(sessions, mine, draft.id) is None
    assert await list_draft_events(sessions, mine, draft.id) == []
    assert await list_drafts(sessions, mine) == ([], None)
    with pytest.raises(DraftNotFoundError):
        await request_draft_cancel(sessions, mine, draft.id)
    assert await draft_cancel_requested(sessions, mine, draft.id) is False


async def test_the_list_is_newest_first_in_pages(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    made = [await new_draft(sessions, workspace_id, goal=f"g{i}") for i in range(5)]

    first, cursor = await list_drafts(sessions, workspace_id, limit=2)
    second, cursor2 = await list_drafts(sessions, workspace_id, limit=2, cursor=cursor)
    third, cursor3 = await list_drafts(sessions, workspace_id, limit=2, cursor=cursor2)

    assert [d.id for d in [*first, *second, *third]] == [d.id for d in reversed(made)]
    assert cursor is not None and cursor2 is not None and cursor3 is None
    with pytest.raises(InvalidDraftCursorError):
        await list_drafts(sessions, workspace_id, cursor="not a cursor")


# --- the worker's side ------------------------------------------------------------------------


async def test_a_draft_is_claimed_once(sessions: async_sessionmaker[AsyncSession]) -> None:
    workspace_id = await workspace(sessions)
    draft = await new_draft(sessions, workspace_id)

    first = await claim_draft(sessions, draft.id, "w1", 300)
    second = await claim_draft(sessions, draft.id, "w2", 300)

    assert first is not None and second is None
    assert (first.status, first.attempt, first.started_at is not None) == ("running", 1, True)


async def test_only_the_holder_renews_the_lease(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await running(sessions, workspace_id, "w1")

    assert await renew_draft_lease(sessions, workspace_id, draft.id, "w1", 300) is True
    assert await renew_draft_lease(sessions, workspace_id, draft.id, "w2", 300) is False
    assert await renew_draft_lease(sessions, uuid4(), draft.id, "w1", 300) is False


async def test_events_are_numbered_from_one_with_no_gaps_even_when_written_at_once(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await running(sessions, workspace_id)

    seqs = await asyncio.gather(
        *(
            append_draft_event(sessions, workspace_id, draft.id, "w1", "message", {"n": n})
            for n in range(12)
        )
    )

    events = await list_draft_events(sessions, workspace_id, draft.id)
    assert sorted(s for s in seqs if s is not None) == list(range(1, 13))
    assert [e.seq for e in events] == list(range(1, 13))
    after = await list_draft_events(sessions, workspace_id, draft.id, after_seq=10)
    assert [e.seq for e in after] == [11, 12]


async def test_a_worker_that_does_not_hold_the_draft_writes_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await running(sessions, workspace_id, "w1")

    assert await append_draft_event(sessions, workspace_id, draft.id, "w2", "message", {}) is None
    assert await record_draft_round(sessions, workspace_id, draft.id, "w2", {"round": 1}) is False
    finished = await finish_draft(
        sessions, workspace_id, draft.id, "w2", status="valid", failure=None, result={}
    )

    assert finished is False
    assert await list_draft_events(sessions, workspace_id, draft.id) == []
    stored = await get_draft(sessions, workspace_id, draft.id)
    assert stored is not None and (stored.status, stored.result) == ("running", None)


async def test_rounds_show_while_the_draft_runs_and_the_result_replaces_them(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await running(sessions, workspace_id)

    await record_draft_round(sessions, workspace_id, draft.id, "w1", {"round": 1, "valid": False})
    await record_draft_round(sessions, workspace_id, draft.id, "w1", {"round": 2, "valid": True})
    midway = await get_draft(sessions, workspace_id, draft.id)
    assert midway is not None and midway.result is not None
    assert [r["round"] for r in midway.result["rounds"]] == [1, 2]  # type: ignore[union-attr,index]

    final: dict[str, JsonValue] = {
        "status": "valid",
        "rounds": [{"round": 1}, {"round": 2}],
        "ops": [],
    }
    done = await finish_draft(
        sessions, workspace_id, draft.id, "w1", status="valid", failure=None, result=final
    )

    stored = await get_draft(sessions, workspace_id, draft.id)
    assert done is True and stored is not None
    assert (stored.status, stored.result, stored.finished_at is not None) == ("valid", final, True)
    # A finished draft has no lease: nobody renews it, and nobody writes to it.
    assert await renew_draft_lease(sessions, workspace_id, draft.id, "w1", 300) is False
    assert await append_draft_event(sessions, workspace_id, draft.id, "w1", "x", {}) is None


async def test_a_draft_ends_in_a_final_status_only(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await running(sessions, workspace_id)

    with pytest.raises(ValueError):
        await finish_draft(
            sessions, workspace_id, draft.id, "w1", status="running", failure=None, result={}
        )


# --- cancel and accept ------------------------------------------------------------------------


async def test_cancel_is_recorded_for_a_live_draft_and_refused_once_it_finished(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await running(sessions, workspace_id)
    assert await draft_cancel_requested(sessions, workspace_id, draft.id) is False

    assert await request_draft_cancel(sessions, workspace_id, draft.id) == "running"
    assert await request_draft_cancel(sessions, workspace_id, draft.id) == "running"  # harmless
    assert await draft_cancel_requested(sessions, workspace_id, draft.id) is True

    await finish_draft(
        sessions,
        workspace_id,
        draft.id,
        "w1",
        status="failed",
        failure="cancelled",
        result={"status": "failed"},
    )
    with pytest.raises(DraftEndedError):
        await request_draft_cancel(sessions, workspace_id, draft.id)


async def test_a_queued_draft_can_be_cancelled_too(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await new_draft(sessions, workspace_id)

    assert await request_draft_cancel(sessions, workspace_id, draft.id) == "queued"
    assert await draft_cancel_requested(sessions, workspace_id, draft.id) is True


async def accept(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, draft_id: UUID, version: int = 1
) -> bool:
    async with sessions.begin() as session:
        return await mark_draft_accepted(session, workspace_id, draft_id, "docs", version)


async def test_only_a_valid_draft_is_accepted_and_only_once(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await running(sessions, workspace_id)
    assert await accept(sessions, workspace_id, draft.id) is False  # still running

    await finish_draft(
        sessions, workspace_id, draft.id, "w1", status="valid", failure=None, result={"ops": []}
    )

    assert await accept(sessions, uuid4(), draft.id) is False  # another workspace
    assert await accept(sessions, workspace_id, draft.id, version=3) is True
    assert await accept(sessions, workspace_id, draft.id, version=4) is False
    stored = await get_draft(sessions, workspace_id, draft.id)
    assert stored is not None
    assert (stored.accepted_workflow_id, stored.accepted_version) == ("docs", 3)
    assert stored.accepted_at is not None


async def test_an_invalid_draft_is_not_accepted(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await running(sessions, workspace_id)
    await finish_draft(
        sessions, workspace_id, draft.id, "w1", status="invalid", failure=None, result={}
    )

    assert await accept(sessions, workspace_id, draft.id) is False


async def test_accepting_rolls_back_with_its_transaction(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await running(sessions, workspace_id)
    await finish_draft(
        sessions, workspace_id, draft.id, "w1", status="valid", failure=None, result={}
    )

    with pytest.raises(RuntimeError):
        async with sessions.begin() as session:
            assert await mark_draft_accepted(session, workspace_id, draft.id, "docs", 1)
            raise RuntimeError("the workflow could not be created")

    stored = await get_draft(sessions, workspace_id, draft.id)
    assert stored is not None and stored.accepted_workflow_id is None
    assert await accept(sessions, workspace_id, draft.id) is True


# --- the queue and the sweep ------------------------------------------------------------------


async def test_a_job_says_which_queue_it_came_from(redis: Redis) -> None:
    run_id, draft_id = uuid4(), uuid4()
    await enqueue_draft(redis, draft_id)
    await enqueue_run(redis, run_id)

    assert await dequeue_job(redis, 1) == ("run", run_id)
    assert await dequeue_job(redis, 1) == ("draft", draft_id)
    assert await dequeue_job(redis, 0.1) is None


async def test_an_unclaimed_queued_draft_past_the_threshold_is_announced_again(
    sessions: async_sessionmaker[AsyncSession], redis: Redis
) -> None:
    workspace_id = await workspace(sessions)
    lost = await new_draft(sessions, workspace_id)
    fresh = await new_draft(sessions, workspace_id)
    claimed = await new_draft(sessions, workspace_id)
    await claim_draft(sessions, claimed.id, "w1", 300)
    await set_draft(sessions, lost.id, created_at=func.now() - timedelta(seconds=2 * STALE_S))
    await set_draft(sessions, claimed.id, created_at=func.now() - timedelta(seconds=2 * STALE_S))

    swept = await requeue_stale_drafts(sessions, redis, STALE_S)

    assert lost.id in swept.announced
    assert fresh.id not in swept.announced and claimed.id not in swept.announced
    assert lost.id in await queue_contents(redis, ARCHITECT_QUEUE)
    # It waits the threshold again, and a worker can still claim it.
    assert lost.id not in (await requeue_stale_drafts(sessions, redis, STALE_S)).announced
    assert await claim_draft(sessions, lost.id, "w2", 300) is not None


async def test_a_lapsed_lease_starts_the_draft_again_once_then_fails_it_worker_lost(
    sessions: async_sessionmaker[AsyncSession], redis: Redis
) -> None:
    workspace_id = await workspace(sessions)
    draft = await running(sessions, workspace_id, "w1")
    await set_draft(sessions, draft.id, lease_expires_at=func.now() - timedelta(minutes=1))

    first = await requeue_stale_drafts(sessions, redis, STALE_S)

    assert draft.id in first.announced and draft.id not in first.lost
    again = await get_draft(sessions, workspace_id, draft.id)
    assert again is not None and (again.status, again.attempt) == ("queued", 1)
    assert draft.id in await queue_contents(redis, ARCHITECT_QUEUE)

    # Its second attempt is lost as well: no third start.
    second_claim = await claim_draft(sessions, draft.id, "w2", 300)
    assert second_claim is not None and second_claim.attempt == MAX_DRAFT_ATTEMPTS
    await set_draft(sessions, draft.id, lease_expires_at=func.now() - timedelta(minutes=1))
    second = await requeue_stale_drafts(sessions, redis, STALE_S)

    assert draft.id in second.lost and draft.id not in second.announced
    ended = await get_draft(sessions, workspace_id, draft.id)
    assert ended is not None
    assert (ended.status, ended.failure, ended.finished_at is not None) == (
        "failed",
        "worker_lost",
        True,
    )


async def test_a_draft_with_a_live_lease_is_left_alone_and_a_released_one_is_picked_up(
    sessions: async_sessionmaker[AsyncSession], redis: Redis
) -> None:
    workspace_id = await workspace(sessions)
    held = await running(sessions, workspace_id, "w1")
    drained = await running(sessions, workspace_id, "w1")
    await release_draft(sessions, drained.id, "w1")

    swept = await requeue_stale_drafts(sessions, redis, STALE_S)

    assert held.id not in swept.announced + swept.lost
    assert drained.id in swept.announced


async def test_a_finished_draft_is_never_swept(
    sessions: async_sessionmaker[AsyncSession], redis: Redis
) -> None:
    workspace_id = await workspace(sessions)
    draft = await running(sessions, workspace_id)
    await finish_draft(
        sessions, workspace_id, draft.id, "w1", status="valid", failure=None, result={}
    )
    await set_draft(
        sessions,
        draft.id,
        created_at=func.now() - timedelta(seconds=2 * STALE_S),
        lease_expires_at=func.now() - timedelta(minutes=1),
    )

    swept = await requeue_stale_drafts(sessions, redis, STALE_S)

    assert draft.id not in swept.announced + swept.lost
    stored = await get_draft(sessions, workspace_id, draft.id)
    assert stored is not None and stored.status == "valid"


# --- threads, turns and decisions (9.5) --------------------------------------------------------


async def test_a_draft_starts_a_thread_of_its_own(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await new_draft(sessions, workspace_id, goal="Audit")

    found = await get_thread(sessions, workspace_id, draft.thread_id)

    assert found is not None
    thread, turns = found
    assert (thread.workflow_id, thread.repo, thread.provider) == (None, "o/r", "copilot")
    assert [(t.id, t.kind) for t in turns] == [(draft.id, "goal")]
    assert await get_thread(sessions, uuid4(), draft.thread_id) is None  # another workspace


async def finished_turn(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    thread_id: UUID,
    workflow_id: str = "wf",
) -> StoredDraft:
    turn = await create_turn(
        sessions,
        workspace_id,
        thread_id,
        message="add a reviewer",
        base_workflow_id=workflow_id,
        base_version=1,
    )
    claimed = await claim_draft(sessions, turn.id, "w1", 300)
    assert claimed is not None
    await finish_draft(
        sessions,
        workspace_id,
        turn.id,
        "w1",
        status="valid",
        failure=None,
        result={"ops": [{"op": "removeNode", "node_id": "x"}]},
    )
    return turn


async def test_a_turn_joins_the_thread_with_its_provider_and_binds_it(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    first = await new_draft(sessions, workspace_id)
    await set_draft(sessions, first.id, status="answered")

    turn = await create_turn(
        sessions,
        workspace_id,
        first.thread_id,
        message="why 6 workers?",
        base_workflow_id="wf",
        base_version=2,
        pending_ops=[{"op": "setParam"}],
    )

    assert (turn.kind, turn.status, turn.goal, turn.thread_id) == (
        "message",
        "queued",
        "why 6 workers?",
        first.thread_id,
    )
    assert (turn.provider, turn.repo, turn.base_workflow_id, turn.base_version) == (
        "copilot",
        "o/r",
        "wf",
        2,
    )
    assert turn.pending_ops == [{"op": "setParam"}]
    found = await get_thread(sessions, workspace_id, first.thread_id)
    assert found is not None and found[0].workflow_id == "wf"
    assert [t.id for t in found[1]] == [first.id, turn.id]
    assert [t.id for t in await earlier_turns(sessions, turn)] == [first.id]
    with pytest.raises(ThreadOtherWorkflowError):
        await bind_thread(sessions, workspace_id, first.thread_id, "other")
    with pytest.raises(ThreadNotFoundError):
        await create_turn(
            sessions, uuid4(), first.thread_id, message="m", base_workflow_id="wf", base_version=1
        )


async def test_only_one_turn_runs_at_a_time(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    thread = await create_thread(sessions, workspace_id, repo="o/r", provider="claude")

    async def ask() -> object:
        try:
            return await create_turn(
                sessions,
                workspace_id,
                thread.id,
                message="go",
                base_workflow_id="wf",
                base_version=1,
            )
        except TurnInProgressError as e:
            return e

    results = await asyncio.gather(ask(), ask())

    assert sorted(type(r).__name__ for r in results) == ["StoredDraft", "TurnInProgressError"]


async def test_a_decision_is_recorded_once_and_only_for_a_proposal(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    thread = await create_thread(sessions, workspace_id, repo="o/r", provider="claude")
    turn = await finished_turn(sessions, workspace_id, thread.id)
    decision: dict[str, JsonValue] = {"outcome": "rejected", "changes": []}

    await record_decision(sessions, workspace_id, turn.id, decision)

    stored = await get_draft(sessions, workspace_id, turn.id)
    assert stored is not None and stored.decision == decision and stored.decided_at is not None
    with pytest.raises(DecisionRecordedError):
        await record_decision(sessions, workspace_id, turn.id, decision)
    with pytest.raises(DraftNotFoundError):
        await record_decision(sessions, uuid4(), turn.id, decision)
    answered = await create_draft(
        sessions,
        workspace_id,
        goal="why?",
        repo="o/r",
        base_name=None,
        base_workflow_id="wf",
        base_version=1,
        provider="claude",
        thread_id=thread.id,
        kind="message",
    )
    await set_draft(sessions, answered.id, status="answered", result={"ops": []})
    with pytest.raises(NoProposalError):
        await record_decision(sessions, workspace_id, answered.id, decision)


async def test_threads_of_a_workflow_are_listed_newest_first(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    older = await create_thread(
        sessions, workspace_id, repo="o/r", provider="claude", workflow_id="wf-l"
    )
    newer = await create_thread(
        sessions, workspace_id, repo="o/r", provider="claude", workflow_id="wf-l"
    )
    await create_thread(sessions, workspace_id, repo="o/r", provider="claude", workflow_id="other")
    await finished_turn(sessions, workspace_id, newer.id, "wf-l")

    rows = await list_threads(sessions, workspace_id, workflow_id="wf-l")
    assert [r.thread.id for r in rows] == [newer.id, older.id]
    assert rows[0].turns == 1 and rows[0].first_message == "add a reviewer"
    assert await list_threads(sessions, uuid4(), workflow_id="wf-l") == []
