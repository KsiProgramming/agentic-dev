"""Ratings and the workspace templates they promote (9.9), on a real Postgres."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from pydantic import JsonValue
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.spec import parse_spec
from agentic_store import (
    NoteTooLongError,
    PostgresEventSink,
    RunNotFoundError,
    RunNotRatableError,
    TemplateNotOfferedError,
    clear_rating,
    create_run,
    create_workflow,
    get_offered,
    hide,
    list_offered,
    max_event_seq,
    rating_of,
    refresh,
    set_rating,
)
from agentic_store.models import (
    DEFAULT_WORKSPACE_ID,
    AuditEvent,
    Workflow,
    WorkflowVersion,
    Workspace,
)

pytestmark = pytest.mark.integration


def flow_spec(workflow_id: str) -> dict[str, JsonValue]:
    agent = {"type": "agent", "role": "R", "instructions": "Go."}
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Docs flow",
        "root": {"type": "sequence", "id": "main", "steps": [{**agent, "id": "a"}]},
    }


async def a_workflow(sessions: async_sessionmaker[AsyncSession], versions: int = 1) -> str:
    """A stored workflow with `versions` versions."""
    workflow_id = f"tpl-{uuid4().hex[:10]}"
    await create_workflow(sessions, DEFAULT_WORKSPACE_ID, flow_spec(workflow_id))
    for version in range(2, versions + 1):
        async with sessions.begin() as session:
            session.add(
                WorkflowVersion(
                    workspace_id=DEFAULT_WORKSPACE_ID,
                    workflow_id=workflow_id,
                    version=version,
                    spec=flow_spec(workflow_id),
                    base_version=version - 1,
                    ops=[],
                )
            )
            await session.flush()
            await session.execute(
                update(Workflow)
                .where(Workflow.workspace_id == DEFAULT_WORKSPACE_ID, Workflow.id == workflow_id)
                .values(latest_version=version)
            )
    return workflow_id


async def ended_run(
    sessions: async_sessionmaker[AsyncSession],
    workflow_id: str,
    version: int,
    event: str = "run_completed",
    payload: dict[str, JsonValue] | None = None,
) -> UUID:
    """A run of the version that ended through the sink, as a worker ends one."""
    run_id = await create_run(
        sessions,
        parse_spec(flow_spec(workflow_id)),
        "go",
        workflow_version=(workflow_id, version),
    )
    sink = PostgresEventSink(sessions)
    now = datetime.now(UTC)
    await sink.emit(RunEvent(run_id=run_id, seq=1, type="run_started", created_at=now))
    seq = await max_event_seq(sessions, run_id)
    await sink.emit(
        RunEvent(run_id=run_id, seq=seq + 1, type=event, payload=payload or {}, created_at=now)
    )
    return run_id


async def rate(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    value: str,
    note: str | None = None,
    workspace_id: UUID = DEFAULT_WORKSPACE_ID,
) -> None:
    async with sessions.begin() as session:
        await set_rating(session, workspace_id, run_id, value, note)  # pyright: ignore[reportArgumentType]


async def good_version(
    sessions: async_sessionmaker[AsyncSession], workflow_id: str, version: int, runs: int = 3
) -> list[UUID]:
    """`runs` completed runs of the version, the first two rated up: it passes the rule."""
    ids = [await ended_run(sessions, workflow_id, version) for _ in range(runs)]
    for run_id in ids[:2]:
        await rate(sessions, run_id, "up")
    return ids


async def offered(sessions: async_sessionmaker[AsyncSession], workflow_id: str) -> int | None:
    async with sessions() as session:
        template = await get_offered(session, DEFAULT_WORKSPACE_ID, workflow_id)
    return template.version if template else None


async def audited(
    sessions: async_sessionmaker[AsyncSession], workflow_id: str, prefix: str
) -> list[AuditEvent]:
    async with sessions() as session:
        rows = await session.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.workspace_id == DEFAULT_WORKSPACE_ID,
                AuditEvent.action.startswith(prefix),
                AuditEvent.details["workflow_id"].astext == workflow_id,
            )
            .order_by(AuditEvent.id)
        )
        return list(rows)


# --- ratings -----------------------------------------------------------------------------------


async def test_a_rating_is_set_changed_and_cleared(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await ended_run(sessions, workflow_id, 1)

    async with sessions() as session:
        assert await rating_of(session, DEFAULT_WORKSPACE_ID, run_id) is None
    await rate(sessions, run_id, "up", "  Worked well.  ")
    async with sessions() as session:
        first = await rating_of(session, DEFAULT_WORKSPACE_ID, run_id)
    assert first is not None and (first.value, first.note) == ("up", "Worked well.")

    await rate(sessions, run_id, "down", "   ")  # a blank note is no note
    async with sessions() as session:
        changed = await rating_of(session, DEFAULT_WORKSPACE_ID, run_id)
    assert changed is not None and (changed.value, changed.note) == ("down", None)
    assert changed.rated_at == first.rated_at

    async with sessions.begin() as session:
        assert await clear_rating(session, DEFAULT_WORKSPACE_ID, run_id) is True
    async with sessions.begin() as session:
        assert await clear_rating(session, DEFAULT_WORKSPACE_ID, run_id) is False
        assert await rating_of(session, DEFAULT_WORKSPACE_ID, run_id) is None


async def test_an_unended_run_cannot_be_rated(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await create_run(sessions, parse_spec(flow_spec("never-ended")), "go")
    async with sessions.begin() as session:
        with pytest.raises(RunNotRatableError):
            await set_rating(session, DEFAULT_WORKSPACE_ID, run_id, "up")
    async with sessions.begin() as session:
        with pytest.raises(RunNotRatableError):
            await clear_rating(session, DEFAULT_WORKSPACE_ID, run_id)


async def test_a_note_over_500_characters_is_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await ended_run(sessions, workflow_id, 1)
    async with sessions.begin() as session:
        with pytest.raises(NoteTooLongError):
            await set_rating(session, DEFAULT_WORKSPACE_ID, run_id, "up", "x" * 501)
        await set_rating(session, DEFAULT_WORKSPACE_ID, run_id, "up", "x" * 500)


async def test_a_rating_is_scoped_to_its_workspace(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await ended_run(sessions, workflow_id, 1)
    other = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other, name=f"ws-{other.hex[:6]}"))
    await rate(sessions, run_id, "up")

    async with sessions.begin() as session:
        with pytest.raises(RunNotFoundError):
            await set_rating(session, other, run_id, "down")
    async with sessions.begin() as session:
        with pytest.raises(RunNotFoundError):
            await clear_rating(session, other, run_id)
    async with sessions() as session:
        assert await rating_of(session, other, run_id) is None
        mine = await rating_of(session, DEFAULT_WORKSPACE_ID, run_id)
    assert mine is not None and mine.value == "up"


async def test_the_audit_holds_the_value_and_never_the_note(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await ended_run(sessions, workflow_id, 1)
    await rate(sessions, run_id, "up", "SECRET-NOTE-TEXT")
    async with sessions.begin() as session:
        await clear_rating(session, DEFAULT_WORKSPACE_ID, run_id)
    async with sessions() as session:
        rows = list(
            await session.scalars(
                select(AuditEvent)
                .where(AuditEvent.run_id == run_id, AuditEvent.action.startswith("run.rat"))
                .order_by(AuditEvent.id)
            )
        )
    assert [(r.action, r.details) for r in rows] == [
        ("run.rated", {"value": "up"}),
        ("run.rating_cleared", {"value": "up"}),
    ]
    assert "SECRET-NOTE-TEXT" not in str([r.details for r in rows])


# --- templates ---------------------------------------------------------------------------------


async def test_a_version_that_crosses_the_rule_is_promoted(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    runs = [await ended_run(sessions, workflow_id, 1) for _ in range(3)]
    await rate(sessions, runs[0], "up")
    assert await offered(sessions, workflow_id) is None  # one up is too few

    await rate(sessions, runs[1], "up")

    assert await offered(sessions, workflow_id) == 1
    async with sessions() as session:
        [template] = [
            t
            for t in await list_offered(session, DEFAULT_WORKSPACE_ID)
            if t.workflow_id == workflow_id
        ]
    assert template.evidence == {
        "runs": 3,
        "completed": 3,
        "cancelled_by_person": 0,
        "ups": 2,
        "downs": 0,
    }
    [promoted] = await audited(sessions, workflow_id, "template.")
    assert promoted.action == "template.promoted"
    assert promoted.details["version"] == 1 and promoted.details["name"] == "Docs flow"


async def test_a_down_rating_withdraws_it_and_an_older_passing_version_takes_its_place(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await good_version(sessions, workflow_id, 1)
    assert await offered(sessions, workflow_id) == 1
    v2_runs = await good_version(sessions, workflow_id, 2, runs=4)
    assert await offered(sessions, workflow_id) == 2  # the newest passing version

    await rate(sessions, v2_runs[2], "down")
    assert await offered(sessions, workflow_id) == 2  # 2 ups, 1 down: still passes
    await rate(sessions, v2_runs[3], "down")
    assert await offered(sessions, workflow_id) == 1  # ups equal downs: version 1 again

    actions = [
        (a.action, a.details["version"]) for a in await audited(sessions, workflow_id, "template.")
    ]
    assert actions == [
        ("template.promoted", 1),
        ("template.promoted", 2),
        ("template.promoted", 1),
    ]
    moved = (await audited(sessions, workflow_id, "template."))[1]
    assert moved.details["replaces"] == 1


async def test_a_rating_that_breaks_the_rule_withdraws_the_only_version(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    runs = await good_version(sessions, workflow_id, 1)
    assert await offered(sessions, workflow_id) == 1

    await rate(sessions, runs[2], "down")
    await rate(sessions, runs[1], "down")  # 1 up, 2 down

    assert await offered(sessions, workflow_id) is None
    last = (await audited(sessions, workflow_id, "template."))[-1]
    assert last.action == "template.withdrawn"
    assert last.details["reason"] == "too_few_ups" and last.details["version"] == 1


async def test_clearing_a_rating_can_withdraw_it(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    runs = await good_version(sessions, workflow_id, 1)
    assert await offered(sessions, workflow_id) == 1
    async with sessions.begin() as session:
        await clear_rating(session, DEFAULT_WORKSPACE_ID, runs[0])
    assert await offered(sessions, workflow_id) is None


async def test_a_failing_run_withdraws_it(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    await good_version(sessions, workflow_id, 1, runs=4)  # 4 of 4 completed
    assert await offered(sessions, workflow_id) == 1
    await ended_run(sessions, workflow_id, 1, "run_failed", {"error": "boom"})  # 4 of 5 = 80%
    assert await offered(sessions, workflow_id) == 1
    await ended_run(
        sessions, workflow_id, 1, "run_cancelled", {"reason": "Approval expired", "expired": True}
    )
    assert await offered(sessions, workflow_id) is None  # 4 of 6 = 67%


async def test_a_run_a_person_cancelled_does_not_count_against_it(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    await good_version(sessions, workflow_id, 1, runs=3)
    await ended_run(sessions, workflow_id, 1, "run_cancelled", {"reason": "cancelled by user"})
    assert await offered(sessions, workflow_id) == 1


async def test_a_hidden_version_is_never_offered_again_and_a_newer_passing_one_is(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions, versions=3)
    await good_version(sessions, workflow_id, 2)
    assert await offered(sessions, workflow_id) == 2

    async with sessions.begin() as session:
        with pytest.raises(TemplateNotOfferedError):
            await hide(session, DEFAULT_WORKSPACE_ID, workflow_id, 1)
    async with sessions.begin() as session:
        await hide(session, DEFAULT_WORKSPACE_ID, workflow_id, 2)
    assert await offered(sessions, workflow_id) is None

    # More good runs of the hidden version change nothing.
    await ended_run(sessions, workflow_id, 2)
    async with sessions.begin() as session:
        await refresh(session, DEFAULT_WORKSPACE_ID, workflow_id)
    assert await offered(sessions, workflow_id) is None

    await good_version(sessions, workflow_id, 3)
    assert await offered(sessions, workflow_id) == 3
    [hidden] = await audited(sessions, workflow_id, "template.hidden")
    assert hidden.details["version"] == 2


async def test_another_workspace_sees_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    await good_version(sessions, workflow_id, 1)
    other = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other, name=f"ws-{other.hex[:6]}"))
    async with sessions.begin() as session:
        assert await list_offered(session, other) == []
        assert await get_offered(session, other, workflow_id) is None
        assert await refresh(session, other, workflow_id) == "none"
        with pytest.raises(TemplateNotOfferedError):
            await hide(session, other, workflow_id, 1)
    assert await offered(sessions, workflow_id) == 1
