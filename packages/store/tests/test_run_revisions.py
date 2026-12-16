"""The revisions of a run's spec and the decision on the Architect's proposal at a checkpoint
(9.8), on a real Postgres."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import JsonValue
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.gate import GateDecision
from agentic_engine.policy import PolicyOverrides
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_store import (
    AdaptationNoLongerValidError,
    AuditEvent,
    InvalidAdaptationDecisionError,
    PendingRevision,
    PostgresEventSink,
    RevisionConflictError,
    Run,
    RunRevisionNotFoundError,
    add_revision,
    create_adaptation_draft,
    create_run,
    current_spec,
    get_policy_overrides,
    get_run,
    list_revisions,
    max_event_seq,
    pending_adaptation,
    record_approval,
    replace_policy_overrides,
)
from agentic_store.expiry import expire_gates
from agentic_store.models import DEFAULT_WORKSPACE_ID, ArchitectDraftRow, Workspace

pytestmark = pytest.mark.integration

WORKER = "worker-1"


def flow() -> WorkflowSpec:
    agent = {"type": "agent", "role": "R", "instructions": "Go."}
    return parse_spec(
        {
            "spec_version": "0",
            "id": "adapting",
            "name": "Adapting",
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [{**agent, "id": "a"}, {**agent, "id": "b"}],
            },
        }
    )


def revised(spec: WorkflowSpec, instructions: str) -> dict[str, JsonValue]:
    data = spec.model_dump(mode="json", exclude_none=True)
    data["root"]["steps"][1]["instructions"] = instructions
    return data


async def a_run(sessions: async_sessionmaker[AsyncSession], hold: bool = False) -> UUID:
    run_id = await create_run(sessions, flow(), "go")
    if hold:
        async with sessions.begin() as session:
            await session.execute(
                update(Run).where(Run.id == run_id).values(worker_id=WORKER, status="running")
            )
    return run_id


async def test_a_run_starts_on_revision_one_with_its_own_spec(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await a_run(sessions)
    run = await get_run(sessions, run_id)
    assert run is not None
    assert (run.spec_revision, run.adaptations) == (1, 0)
    revision, spec = await current_spec(sessions, run_id)
    assert revision == 1 and spec["id"] == "adapting"
    [first] = await list_revisions(sessions, DEFAULT_WORKSPACE_ID, run_id)
    assert first.revision == 1 and first.source is None


async def test_a_revision_becomes_the_runs_spec_and_the_original_stays_readable(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await a_run(sessions)
    new = revised(flow(), "Try harder.")
    added = await add_revision(
        sessions,
        run_id,
        new,
        [{"op": "setParam"}],
        base_revision=1,
        adaptation_id=None,
        source="auto",
    )
    assert added.revision == 2 and added.base_revision == 1 and added.source == "auto"
    run = await get_run(sessions, run_id)
    assert run is not None
    assert (run.spec_revision, run.adaptations) == (2, 1)
    steps = run.spec.root.steps  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
    assert steps[1].instructions == "Try harder."  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    first, second = await list_revisions(sessions, DEFAULT_WORKSPACE_ID, run_id)
    assert first.spec["root"]["steps"][1]["instructions"] == "Go."  # pyright: ignore[reportArgumentType, reportCallIssue, reportIndexIssue, reportOptionalSubscript]
    assert second.spec == new


async def test_a_revision_made_on_an_old_revision_is_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await a_run(sessions)
    new = revised(flow(), "One.")
    kwargs = {"adaptation_id": None, "source": "auto"}
    await add_revision(sessions, run_id, new, [], base_revision=1, **kwargs)  # pyright: ignore[reportArgumentType]
    with pytest.raises(RevisionConflictError):
        await add_revision(sessions, run_id, new, [], base_revision=1, **kwargs)  # pyright: ignore[reportArgumentType]


async def test_a_worker_that_lost_the_lease_writes_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await a_run(sessions, hold=True)
    with pytest.raises(RevisionConflictError):
        await add_revision(
            sessions,
            run_id,
            revised(flow(), "x"),
            [],
            base_revision=1,
            adaptation_id=None,
            source="auto",
            worker_id="someone-else",
        )
    assert (await current_spec(sessions, run_id))[0] == 1
    await add_revision(
        sessions,
        run_id,
        revised(flow(), "x"),
        [],
        base_revision=1,
        adaptation_id=None,
        source="auto",
        worker_id=WORKER,
    )
    assert (await current_spec(sessions, run_id))[0] == 2


async def test_revisions_are_append_only(sessions: async_sessionmaker[AsyncSession]) -> None:
    run_id = await a_run(sessions)
    await add_revision(
        sessions,
        run_id,
        revised(flow(), "x"),
        [],
        base_revision=1,
        adaptation_id=None,
        source="auto",
    )
    async with sessions() as session:
        with pytest.raises(DBAPIError, match="append-only"):
            await session.execute(text("UPDATE run_spec_revisions SET source = 'person'"))
    async with sessions() as session:
        with pytest.raises(DBAPIError, match="append-only"):
            await session.execute(text("DELETE FROM run_spec_revisions"))


async def test_revisions_are_scoped_to_the_workspace(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await a_run(sessions)
    other = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other, name="Other"))
    with pytest.raises(RunRevisionNotFoundError):
        await list_revisions(sessions, other, run_id)


async def test_the_policy_carries_the_adaptation_settings(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    before = await get_policy_overrides(sessions, DEFAULT_WORKSPACE_ID)
    assert before.adapt_runs is False and before.max_adaptations is None
    await replace_policy_overrides(
        sessions, DEFAULT_WORKSPACE_ID, PolicyOverrides(adapt_runs=True, max_adaptations=3)
    )
    try:
        run_id = await create_run(sessions, flow(), "go")
        run = await get_run(sessions, run_id)
        assert run is not None
        assert run.policy.adapt_runs is True and run.policy.max_adaptations == 3
        off = parse_spec(
            {**flow().model_dump(mode="json", exclude_none=True), "adapt": {"enabled": False}}
        )
        other = await get_run(sessions, await create_run(sessions, off, "go"))
        assert other is not None and other.policy.adapt_runs is False
    finally:
        await replace_policy_overrides(sessions, DEFAULT_WORKSPACE_ID, before)


# A proposal waiting for a decision


async def waiting_run(sessions: async_sessionmaker[AsyncSession]) -> tuple[UUID, UUID]:
    """A run paused at a checkpoint, its adaptation draft and the proposal waiting for a person."""
    run_id = await a_run(sessions)
    draft = await create_adaptation_draft(
        sessions,
        DEFAULT_WORKSPACE_ID,
        run_id=run_id,
        run_name="Adapting",
        goal="step 'b' failed",
        repo="acme/web",
        checkpoint={"kind": "step_failed", "node_id": "b", "details": {}},
        provider="claude",
        model=None,
        copilot_connection_id=None,
        worker_id=WORKER,
        ttl_s=60,
    )
    sink = PostgresEventSink(sessions)
    seq = await max_event_seq(sessions, run_id)
    now = await _now(sessions)
    events = [  # pyright: ignore[reportUnknownVariableType]
        ("run_started", None, {}),
        (
            "checkpoint_reached",
            "b",
            {"kind": "step_failed", "node_id": "b", "details": {"error": "boom"}},
        ),
        (
            "gate_waiting",
            "b",
            {
                "title": "The Architect proposes a change",
                "expires_at": (now + timedelta(hours=1)).isoformat(),  # pyright: ignore[reportOptionalOperand, reportUnknownMemberType]
                "adaptation": {"draft_id": str(draft.id), "class": "structural"},
            },
        ),
    ]
    for i, (kind, node, payload) in enumerate(events, start=seq + 1):  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
        await sink.emit(
            RunEvent(run_id=run_id, seq=i, type=kind, node_id=node, payload=payload, created_at=now)  # pyright: ignore[reportArgumentType]
        )
    return run_id, draft.id


async def _now(sessions: async_sessionmaker[AsyncSession]):
    async with sessions() as session:
        return await session.scalar(select(func.now()))


async def test_a_waiting_proposal_is_on_the_run_and_nobody_has_decided_it(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id, draft_id = await waiting_run(sessions)
    async with sessions() as session:
        run = await session.get_one(Run, run_id)
    assert run.status == "waiting"
    assert run.waiting_gate is not None
    assert run.waiting_gate["adaptation"] == {"draft_id": str(draft_id), "class": "structural"}
    assert await pending_adaptation(sessions, run_id) is None


async def test_approving_adds_the_revision_with_the_decision_and_queues_the_run(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id, draft_id = await waiting_run(sessions)
    new = revised(flow(), "Better.")
    await record_approval(
        sessions,
        run_id,
        "b",
        GateDecision(decision="approve", selection=["0"]),
        PendingRevision(new, [{"op": "setParam"}], 1, draft_id),
    )
    async with sessions() as session:
        run = await session.get_one(Run, run_id)
        audits = list(
            await session.scalars(select(AuditEvent.action).where(AuditEvent.run_id == run_id))
        )
    assert (run.status, run.spec_revision, run.adaptations) == ("queued", 2, 1)
    assert "adaptation.applied" in audits
    found = await pending_adaptation(sessions, run_id)
    assert found is not None
    assert found.node_id == "b" and found.adaptation_id == draft_id
    assert found.checkpoint["kind"] == "step_failed"
    assert found.decision.selection == ["0"]
    assert found.revision is not None and found.revision.revision == 2
    assert found.before_spec is not None
    assert found.before_spec["root"]["steps"][1]["instructions"] == "Go."  # pyright: ignore[reportArgumentType, reportCallIssue, reportIndexIssue, reportOptionalSubscript]


async def test_rejecting_adds_no_revision(sessions: async_sessionmaker[AsyncSession]) -> None:
    run_id, _ = await waiting_run(sessions)
    await record_approval(sessions, run_id, "b", GateDecision(decision="reject"))
    found = await pending_adaptation(sessions, run_id)
    assert found is not None and found.revision is None and found.decision.decision == "reject"
    async with sessions() as session:
        run = await session.get_one(Run, run_id)
        audits = list(
            await session.scalars(select(AuditEvent.action).where(AuditEvent.run_id == run_id))
        )
    assert (run.spec_revision, run.adaptations) == (1, 0)
    assert "adaptation.rejected" in audits


async def test_a_proposal_takes_only_accept_or_reject(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id, draft_id = await waiting_run(sessions)
    new = PendingRevision(revised(flow(), "x"), [], 1, draft_id)
    with pytest.raises(InvalidAdaptationDecisionError):
        await record_approval(
            sessions,
            run_id,
            "b",
            GateDecision(decision="changes", comments=[{"item": "a", "text": "x"}]),  # pyright: ignore[reportArgumentType]
        )
    with pytest.raises(InvalidAdaptationDecisionError):
        await record_approval(sessions, run_id, "b", GateDecision(decision="approve"))
    with pytest.raises(InvalidAdaptationDecisionError):
        await record_approval(sessions, run_id, "b", GateDecision(decision="reject"), new)


async def test_a_proposal_made_on_an_old_revision_cannot_be_approved(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id, draft_id = await waiting_run(sessions)
    await add_revision(
        sessions,
        run_id,
        revised(flow(), "someone else"),
        [],
        base_revision=1,
        adaptation_id=None,
        source="auto",
    )
    with pytest.raises(AdaptationNoLongerValidError):
        await record_approval(
            sessions,
            run_id,
            "b",
            GateDecision(decision="approve", selection=["0"]),
            PendingRevision(revised(flow(), "x"), [], 1, draft_id),
        )
    assert (await current_spec(sessions, run_id))[0] == 2


async def test_an_unanswered_proposal_expires_and_cancels_the_run(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id, _ = await waiting_run(sessions)
    async with sessions.begin() as session:
        await session.execute(
            update(Run).where(Run.id == run_id).values(gate_expires_at=func.now() - timedelta(1))
        )
    assert run_id in await expire_gates(sessions)
    async with sessions() as session:
        run = await session.get_one(Run, run_id)
        audits = list(
            await session.scalars(select(AuditEvent.action).where(AuditEvent.run_id == run_id))
        )
    assert run.cancel_reason == "Adaptation proposal expired"
    assert "adaptation.expired" in audits


async def test_an_adaptation_draft_is_never_requeued_and_is_not_listed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id, draft_id = await waiting_run(sessions)
    async with sessions() as session:
        row = await session.get_one(ArchitectDraftRow, draft_id)
    assert (row.kind, row.status, row.run_id_adapted) == ("adaptation", "running", run_id)
    assert row.attempt >= 2  # a lapsed lease ends it `worker_lost` rather than queue it again
    from agentic_store import list_drafts

    drafts, _ = await list_drafts(sessions, DEFAULT_WORKSPACE_ID, limit=100)
    assert draft_id not in [d.id for d in drafts]
