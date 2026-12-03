"""The record of an ended run (9.9), on a real Postgres."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from pydantic import JsonValue
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_store import PostgresEventSink, Run, create_run, create_workflow, max_event_seq
from agentic_store.learning import write_record
from agentic_store.models import (
    DEFAULT_WORKSPACE_ID,
    Approval,
    ArchitectDraftRow,
    ArchitectThreadRow,
    RunLearning,
    RunSpecRevision,
    Workflow,
    WorkflowVersion,
)

pytestmark = pytest.mark.integration


def flow_spec(workflow_id: str) -> dict[str, JsonValue]:
    agent = {"type": "agent", "role": "R", "instructions": "Go."}
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Learning",
        "root": {"type": "sequence", "id": "main", "steps": [{**agent, "id": "a"}]},
    }


def parsed(workflow_id: str) -> WorkflowSpec:
    return parse_spec(flow_spec(workflow_id))


async def a_workflow(sessions: async_sessionmaker[AsyncSession]) -> str:
    workflow_id = f"learn-{uuid4().hex[:10]}"
    await create_workflow(sessions, DEFAULT_WORKSPACE_ID, flow_spec(workflow_id))
    return workflow_id


async def add_version(
    sessions: async_sessionmaker[AsyncSession],
    workflow_id: str,
    version: int,
    ops: list[JsonValue] | None,
) -> None:
    async with sessions.begin() as session:
        session.add(
            WorkflowVersion(
                workspace_id=DEFAULT_WORKSPACE_ID,
                workflow_id=workflow_id,
                version=version,
                spec=flow_spec(workflow_id),
                base_version=version - 1,
                ops=ops,
            )
        )
        await session.flush()
        await session.execute(
            update(Workflow)
            .where(Workflow.workspace_id == DEFAULT_WORKSPACE_ID, Workflow.id == workflow_id)
            .values(latest_version=version)
        )


async def end(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    event: str = "run_completed",
    payload: dict[str, JsonValue] | None = None,
) -> None:
    """Start and end `run_id`, through the sink as a worker does."""
    sink = PostgresEventSink(sessions)
    seq = await max_event_seq(sessions, run_id)
    now = datetime.now(UTC)
    if seq == 0:
        await sink.emit(RunEvent(run_id=run_id, seq=1, type="run_started", created_at=now))
        seq = 1
    await sink.emit(
        RunEvent(run_id=run_id, seq=seq + 1, type=event, payload=payload or {}, created_at=now)
    )


async def record(sessions: async_sessionmaker[AsyncSession], run_id: UUID) -> RunLearning:
    async with sessions() as session:
        row = await session.get(RunLearning, run_id)
    assert row is not None
    return row


async def count(sessions: async_sessionmaker[AsyncSession], run_id: UUID) -> int:
    async with sessions() as session:
        return (
            await session.scalar(
                select(func.count()).select_from(RunLearning).where(RunLearning.run_id == run_id)
            )
            or 0
        )


@pytest.mark.parametrize(
    ("event", "payload", "status"),
    [
        ("run_completed", {}, "completed"),
        ("run_failed", {"error": "boom"}, "failed"),
        ("run_cancelled", {"reason": "cancelled by user"}, "cancelled"),
        ("run_cancelled", {"reason": "Approval expired", "expired": True}, "expired"),
    ],
)
async def test_each_end_status_writes_one_record(
    sessions: async_sessionmaker[AsyncSession],
    event: str,
    payload: dict[str, JsonValue],
    status: str,
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await create_run(
        sessions, parsed(workflow_id), "go", workflow_version=(workflow_id, 1)
    )
    assert await count(sessions, run_id) == 0  # nothing before the run ends

    await end(sessions, run_id, event, payload)

    row = await record(sessions, run_id)
    assert row.status == status
    assert (row.workspace_id, row.workflow_id, row.workflow_version) == (
        DEFAULT_WORKSPACE_ID,
        workflow_id,
        1,
    )
    assert row.spec_revision == 1
    assert row.finished_at is not None
    assert row.gates == {"approved": 0, "approved_with_edits": 0, "rejected": 0, "sent_back": 0}
    assert row.draft_id is None and row.person_ops == {}


async def test_a_run_of_no_stored_workflow_has_a_record_without_a_version(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await create_run(sessions, parsed("ad-hoc"), "go")
    await end(sessions, run_id)
    row = await record(sessions, run_id)
    assert (row.workflow_id, row.workflow_version) == (None, None)


async def test_a_rerun_has_a_record_of_its_own(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    first = await create_run(sessions, parsed(workflow_id), "go", workflow_version=(workflow_id, 1))
    second = await create_run(
        sessions, parsed(workflow_id), "go", workflow_version=(workflow_id, 1)
    )
    await end(sessions, first, "run_failed")
    await end(sessions, second)
    assert (await record(sessions, first)).status == "failed"
    assert (await record(sessions, second)).status == "completed"


async def test_a_replayed_end_event_writes_one_row(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await create_run(
        sessions, parsed(workflow_id), "go", workflow_version=(workflow_id, 1)
    )
    await end(sessions, run_id)
    async with sessions.begin() as session:
        run = await session.get(Run, run_id)
        assert run is not None
        assert await write_record(session, run, "failed") is False
    assert await count(sessions, run_id) == 1
    assert (await record(sessions, run_id)).status == "completed"


async def test_the_drafts_ops_are_counted_and_person_ops_are_the_later_versions(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)  # version 1
    thread_id = uuid4()
    draft_id = uuid4()
    async with sessions.begin() as session:
        session.add(
            ArchitectThreadRow(
                id=thread_id,
                workspace_id=DEFAULT_WORKSPACE_ID,
                repo="o/r",
                provider="claude",
                workflow_id=workflow_id,
            )
        )
        await session.flush()
        session.add(
            ArchitectDraftRow(
                id=draft_id,
                workspace_id=DEFAULT_WORKSPACE_ID,
                goal="g",
                repo="o/r",
                base_name="Blank",
                provider="claude",
                status="valid",
                thread_id=thread_id,
                result={"ops": [{"op": "addNode"}, {"op": "addNode"}, {"op": "connect"}]},
                decision={
                    "outcome": "partial",
                    "changes": [
                        {"id": "c1", "accepted": True},
                        {"id": "c2", "accepted": True},
                        {"id": "c3", "accepted": False},
                    ],
                },
                accepted_workflow_id=workflow_id,
                accepted_version=1,
                accepted_at=func.now(),
            )
        )
    await add_version(
        sessions, workflow_id, 2, [{"op": "setParam"}, {"op": "setParam"}, {"op": "removeNode"}]
    )
    await add_version(sessions, workflow_id, 3, [{"op": "addNode"}])
    await add_version(sessions, workflow_id, 4, [{"op": "setParam"}])  # after the version run
    run_id = await create_run(
        sessions, parsed(workflow_id), "go", workflow_version=(workflow_id, 3)
    )
    await end(sessions, run_id)

    row = await record(sessions, run_id)
    assert row.draft_id == draft_id
    assert (row.draft_ops_proposed, row.draft_ops_accepted) == (3, 2)
    assert row.person_ops == {"addNode": 1, "removeNode": 1, "setParam": 2}


async def test_without_a_draft_every_version_after_the_first_is_a_persons(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    await add_version(sessions, workflow_id, 2, [{"op": "connect"}])
    run_id = await create_run(
        sessions, parsed(workflow_id), "go", workflow_version=(workflow_id, 2)
    )
    await end(sessions, run_id)
    row = await record(sessions, run_id)
    assert row.draft_id is None and (row.draft_ops_proposed, row.draft_ops_accepted) == (0, 0)
    assert row.person_ops == {"connect": 1}


async def test_gate_edits_and_send_backs_are_counted(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await create_run(
        sessions, parsed(workflow_id), "go", workflow_version=(workflow_id, 1)
    )
    edit: list[JsonValue] = [{"path": "a.txt", "old": "a", "new": "b"}]
    async with sessions.begin() as session:
        for node, decision, edits in [
            ("g1", "approve", None),
            ("g2", "approve", edit),
            ("g3", "approve", edit),
            ("g4", "changes", None),
            ("g5", "changes", None),
            ("g6", "reject", None),
        ]:
            session.add(Approval(run_id=run_id, node_id=node, decision=decision, edits=edits))
    await end(sessions, run_id, "run_cancelled", {"reason": "rejected"})
    row = await record(sessions, run_id)
    assert row.gates == {"approved": 1, "approved_with_edits": 2, "rejected": 1, "sent_back": 2}


async def test_adaptations_the_pr_and_the_cost_are_kept(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await create_run(
        sessions, parsed(workflow_id), "go", workflow_version=(workflow_id, 1)
    )
    async with sessions.begin() as session:
        for revision, source in [(2, "auto"), (3, "person"), (4, "auto")]:
            session.add(
                RunSpecRevision(
                    run_id=run_id,
                    revision=revision,
                    base_revision=revision - 1,
                    spec=flow_spec(workflow_id),
                    ops=[],
                    source=source,
                )
            )
        await session.execute(
            update(Run)
            .where(Run.id == run_id)
            .values(
                spec_revision=4,
                adaptations=3,
                pr_url="https://github.com/o/r/pull/1",
                estimated_usd="1.25",
            )
        )
    await end(sessions, run_id)
    row = await record(sessions, run_id)
    assert row.spec_revision == 4
    assert row.adaptations == {"applied": 3, "by": {"auto": 2, "person": 1}}
    assert row.pr_opened is True
    assert str(row.cost_usd) == "1.25000000"
    assert row.active_ms is not None


async def test_a_learning_step_that_fails_never_stops_the_run_from_ending(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_args: object, **_kwargs: object) -> bool:
        raise RuntimeError("the record cannot be written")

    monkeypatch.setattr("agentic_store.sink.write_record", broken)
    workflow_id = await a_workflow(sessions)
    run_id = await create_run(
        sessions, parsed(workflow_id), "go", workflow_version=(workflow_id, 1)
    )

    await end(sessions, run_id)

    async with sessions() as session:
        run = await session.get(Run, run_id)
    assert run is not None and run.status == "completed"
    assert await count(sessions, run_id) == 0
