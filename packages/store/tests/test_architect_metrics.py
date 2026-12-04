"""The Architect's metrics read from stored rows (9.10), on a real Postgres: every record, the
metrics worked out from them, the calibration data, and that another workspace's rows are never
read."""

from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4

import pytest
from pydantic import JsonValue
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.architect_eval import stored_metrics
from agentic_engine.events import RunEvent
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_store import (
    PostgresEventSink,
    Run,
    Workspace,
    calibration_data,
    create_run,
    create_workflow,
    draft_records,
    draft_run_outcomes,
    max_event_seq,
    turn_decisions,
)
from agentic_store.models import (
    ArchitectDraftRow,
    ArchitectThreadRow,
    RunLearning,
    RunRating,
    Workflow,
    WorkflowVersion,
)

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def flow_spec(workflow_id: str) -> dict[str, JsonValue]:
    agent = {"type": "agent", "role": "R", "instructions": "Go."}
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Metrics",
        "root": {"type": "sequence", "id": "main", "steps": [{**agent, "id": "a"}]},
    }


def parsed(workflow_id: str) -> WorkflowSpec:
    return parse_spec(flow_spec(workflow_id))


async def new_workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"ws-{workspace_id.hex[:6]}"))
    return workspace_id


async def a_workflow(sessions: async_sessionmaker[AsyncSession], workspace_id: UUID) -> str:
    workflow_id = f"metrics-{uuid4().hex[:10]}"
    await create_workflow(sessions, workspace_id, flow_spec(workflow_id))
    return workflow_id


async def add_version(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    workflow_id: str,
    version: int,
    ops: list[JsonValue],
) -> None:
    async with sessions.begin() as session:
        session.add(
            WorkflowVersion(
                workspace_id=workspace_id,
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
            .where(Workflow.workspace_id == workspace_id, Workflow.id == workflow_id)
            .values(latest_version=version)
        )


async def add_draft(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    *,
    status: str,
    rounds: int = 1,
    template: str | None = None,
    ops: int = 3,
    cost: float = 0.2,
    seconds: float = 20,
    kind: str = "goal",
    mode: str = "assisted",
    thread_id: UUID | None = None,
    decision: dict[str, JsonValue] | None = None,
    accepted: tuple[str, int] | None = None,
    estimate: dict[str, JsonValue] | None = None,
    age: int = 0,
) -> UUID:
    draft_id = uuid4()
    thread = thread_id or uuid4()
    result: dict[str, JsonValue] = {
        "ops": [cast(JsonValue, {"op": "addNode"}) for _ in range(ops)],
        "rounds": [{"round": i + 1} for i in range(rounds)],
        "usage": {"cost_usd": cost},
        "seconds": seconds,
        "based_on": {"template_id": template, "parameters": {}} if template else None,
        "estimate": estimate,
    }
    async with sessions.begin() as session:
        if thread_id is None:
            session.add(
                ArchitectThreadRow(
                    id=thread, workspace_id=workspace_id, repo="o/r", provider="claude"
                )
            )
            await session.flush()
        session.add(
            ArchitectDraftRow(
                id=draft_id,
                workspace_id=workspace_id,
                goal="g",
                repo="o/r",
                base_name="Blank",
                provider="claude",
                status=status,
                kind=kind,
                mode=mode,
                thread_id=thread,
                result=result,
                decision=decision,
                accepted_workflow_id=accepted[0] if accepted else None,
                accepted_version=accepted[1] if accepted else None,
                accepted_at=NOW if accepted else None,
                created_at=NOW - timedelta(days=age),
            )
        )
    return draft_id


async def run_of(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    workflow_id: str,
    version: int,
    draft_id: UUID | None,
    *,
    event: str = "run_completed",
    payload: dict[str, JsonValue] | None = None,
    cost: str = "1.00",
    active_ms: int | None = None,
    template_id: str | None = None,
) -> UUID:
    run_id = await create_run(
        sessions,
        parsed(workflow_id),
        "go",
        workspace_id=workspace_id,
        workflow_version=(workflow_id, version),
    )
    async with sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id == run_id)
            .values(
                estimated_usd=cost,
                architect_draft_id=draft_id,
                template_id=template_id,
            )
        )
    sink = PostgresEventSink(sessions)
    seq = await max_event_seq(sessions, run_id)
    stamp = datetime.now(UTC)
    if seq == 0:
        await sink.emit(RunEvent(run_id=run_id, seq=1, type="run_started", created_at=stamp))
        seq = 1
    await sink.emit(
        RunEvent(run_id=run_id, seq=seq + 1, type=event, payload=payload or {}, created_at=stamp)
    )
    if active_ms is not None:
        async with sessions.begin() as session:
            await session.execute(
                update(RunLearning).where(RunLearning.run_id == run_id).values(active_ms=active_ms)
            )
    return run_id


async def test_drafts_decisions_and_runs_become_records_and_metrics(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ws = await new_workspace(sessions)
    other = await new_workspace(sessions)

    # Every status, and drafts that are not drafts here (a Manual review, an adaptation).
    await add_draft(sessions, ws, status="valid", rounds=1, template="generate-docs", cost=0.1)
    await add_draft(sessions, ws, status="valid", rounds=2, cost=0.3, seconds=40)
    await add_draft(sessions, ws, status="invalid", rounds=3, cost=0.5)
    await add_draft(sessions, ws, status="no_proposal", rounds=0, ops=0, cost=0.1)
    await add_draft(sessions, ws, status="answered", rounds=0, ops=0, cost=0.1)
    await add_draft(sessions, ws, status="failed", rounds=0, ops=0, cost=0)
    await add_draft(sessions, ws, status="queued", rounds=0, ops=0)  # not finished
    await add_draft(sessions, ws, status="answered", mode="manual", ops=0)
    await add_draft(sessions, ws, status="valid", kind="adaptation")
    # A draft of another workspace is never read.
    await add_draft(sessions, other, status="invalid", rounds=3)

    async with sessions() as session:
        records = await draft_records(session, ws)
        assert sorted(r.status for r in records) == [
            "answered",
            "failed",
            "invalid",
            "no_proposal",
            "valid",
            "valid",
        ]
        valid = sorted((r for r in records if r.status == "valid"), key=lambda r: r.rounds)
        assert [(r.rounds, r.template, r.cost_usd) for r in valid] == [
            (1, "generate-docs", 0.1),
            (2, None, 0.3),
        ]
        assert valid[1].seconds == 40
        assert len(await draft_records(session, ws, since=NOW + timedelta(days=1))) == 0
        assert len(await draft_records(session, other)) == 1


async def test_a_thread_with_decisions(sessions: async_sessionmaker[AsyncSession]) -> None:
    ws = await new_workspace(sessions)
    first = await add_draft(
        sessions,
        ws,
        status="valid",
        decision={
            "outcome": "partial",
            "changes": [
                {"id": "addNode:a", "accepted": True},
                {"id": "addNode:b", "accepted": True},
                {"id": "setParam:c", "accepted": False},
            ],
        },
    )
    thread = await thread_of(sessions, first)
    await add_draft(
        sessions,
        ws,
        status="invalid",
        kind="message",
        thread_id=thread,
        decision={"outcome": "rejected", "changes": [{"id": "x:y", "accepted": False}]},
    )
    await add_draft(sessions, ws, status="valid", kind="message", thread_id=thread, ops=2)
    await add_draft(sessions, ws, status="answered", kind="message", thread_id=thread, ops=0)

    async with sessions() as session:
        found = await turn_decisions(session, ws)

    assert sorted(((d.valid, d.outcome, d.changes, d.accepted) for d in found), key=str) == [
        (False, "rejected", 1, 0),
        (True, "partial", 3, 2),
        (True, None, 2, 0),  # undecided: its ops are its changes
    ]
    metrics = stored_metrics([], found, [])
    assert metrics.changes_accepted_share is not None
    assert (metrics.changes_accepted_share.value, metrics.changes_accepted_share.n) == (
        0.6667,
        3,
    )


async def thread_of(sessions: async_sessionmaker[AsyncSession], draft_id: UUID) -> UUID:
    async with sessions() as session:
        row = await session.get(ArchitectDraftRow, draft_id)
    assert row is not None
    return row.thread_id


async def test_run_outcomes_edit_distance_success_and_cost_against_the_template(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ws = await new_workspace(sessions)
    other = await new_workspace(sessions)

    # The template's own completed runs: mean cost 1.00.
    template_flow = await a_workflow(sessions, ws)
    for cost in ("0.80", "1.20"):
        await run_of(sessions, ws, template_flow, 1, None, cost=cost, template_id="generate-docs")

    # Draft A: accepted as version 1, run unedited; completed at 1.50 (1.5x the template).
    flow_a = await a_workflow(sessions, ws)
    draft_a = await add_draft(
        sessions, ws, status="valid", template="generate-docs", accepted=(flow_a, 1)
    )
    await run_of(sessions, ws, flow_a, 1, draft_a, cost="1.50", active_ms=1000)

    # Draft B: a person made 3 ops on version 2 before the run, which failed.
    flow_b = await a_workflow(sessions, ws)
    draft_b = await add_draft(sessions, ws, status="valid", ops=9, accepted=(flow_b, 1))
    await add_version(
        sessions, ws, flow_b, 2, [{"op": "setParam"}, {"op": "setParam"}, {"op": "addNode"}]
    )
    await run_of(sessions, ws, flow_b, 2, draft_b, event="run_failed", payload={"error": "x"})

    # Draft C: a person cancelled its run; another run of A's draft is a later run.
    flow_c = await a_workflow(sessions, ws)
    draft_c = await add_draft(sessions, ws, status="valid", accepted=(flow_c, 1))
    await run_of(
        sessions, ws, flow_c, 1, draft_c, event="run_cancelled", payload={"reason": "cancelled"}
    )
    await run_of(sessions, ws, flow_a, 1, draft_a, cost="9.00")

    # Another workspace's draft and run.
    flow_o = await a_workflow(sessions, other)
    draft_o = await add_draft(sessions, other, status="valid", accepted=(flow_o, 1))
    await run_of(sessions, other, flow_o, 1, draft_o)

    async with sessions() as session:
        outcomes = await draft_run_outcomes(session, ws)

    assert len(outcomes) == 4
    assert {o.draft_id for o in outcomes} == {str(draft_a), str(draft_b), str(draft_c)}
    by_status = {(o.draft_id, o.status): o for o in outcomes}
    first_a = by_status[(str(draft_a), "completed")]
    assert first_a.template_mean_cost == pytest.approx(1.0)
    failed_b = by_status[(str(draft_b), "failed")]
    assert dict(failed_b.person_ops) == {"addNode": 1, "setParam": 2}
    assert by_status[(str(draft_c), "cancelled")].cancelled_by_person is True

    async with sessions() as session:
        drafts = await draft_records(session, ws)
        decisions = await turn_decisions(session, ws)
    metrics = stored_metrics(drafts, decisions, outcomes)
    assert metrics.edit_distance is not None
    # First run of each draft: A 0 ops, B 3 ops, C 0 ops.
    assert (metrics.edit_distance.absolute.value, metrics.edit_distance.absolute.n) == (1.0, 3)
    assert metrics.edit_distance.unedited.value == pytest.approx(0.6667)
    # B 3 of (3 + 9): 0.25; A and C have draft ops accepted, no person ops: 0. Mean 0.0833.
    assert metrics.edit_distance.ratio.value == pytest.approx(0.0833, abs=1e-3)
    assert metrics.success_rate is not None
    # 4 runs, 1 a person's cancel: 3 counted, A's two runs completed, B's failed.
    assert (metrics.success_rate.value, metrics.success_rate.n) == (0.6667, 3)
    assert metrics.cost_vs_template is not None
    # A's two completed runs: 1.5 and 9.0 over a 1.0 mean (the later run counts its own cost).
    assert metrics.cost_vs_template.n == 2

    async with sessions() as session:
        assert await draft_run_outcomes(session, other) != []
        assert {o.draft_id for o in await draft_run_outcomes(session, other)} == {str(draft_o)}


async def test_calibration_data_pairs_an_estimate_with_the_first_run_and_counts_ratings(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ws = await new_workspace(sessions)
    estimate: dict[str, JsonValue] = {
        "basis": "list_prices",
        "runs_used": 0,
        "cost_usd": {"low": 0.5, "high": 2.0},
        "active_ms": {"low": 500, "high": 2000},
        "unpriced_nodes": [],
    }
    flow = await a_workflow(sessions, ws)
    draft = await add_draft(sessions, ws, status="valid", accepted=(flow, 1), estimate=estimate)
    first = await run_of(sessions, ws, flow, 1, draft, cost="1.00", active_ms=900)
    await run_of(sessions, ws, flow, 1, draft, cost="7.00", active_ms=9000)  # a later run
    async with sessions.begin() as session:
        session.add(RunRating(run_id=first, workspace_id=ws, value="up"))

    async with sessions() as session:
        data = await calibration_data(session, ws)

    assert data.estimate.floor.sample == 1 and data.estimate.floor.reached is False
    assert data.estimate.by_basis == {"list_prices": 1}
    assert data.estimate.cost.inside == 1.0 and data.estimate.active_time.inside == 1.0
    assert data.plan.floor.sample == 0
    assert data.promotion.versions == 1 and data.promotion.floor.reached is False
