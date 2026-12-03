"""The Autonomous hand-off (9.7): a valid draft becomes a workflow and a queued run in one
transaction, once."""

from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from pydantic import JsonValue, TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.spec import GraphOp
from agentic_store import (
    DraftAlreadyAcceptedError,
    DraftNotValidError,
    LaunchRefusedError,
    StoredDraft,
    claim_draft,
    create_draft,
    create_workspace,
    finish_draft,
    get_draft,
    launch_draft,
    record_launch_refused,
)
from agentic_store.models import Run, Workflow, WorkflowVersion

pytestmark = pytest.mark.integration

OPS: list[Any] = [{"op": "setParam", "path": "description", "value": "Docs for the repo"}]
BASED_ON: dict[str, JsonValue] = {"template_id": "generate-docs", "parameters": {}}
_OPS = TypeAdapter[list[GraphOp]](list[GraphOp])


async def workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    return (await create_workspace(sessions, f"launch-{uuid4().hex[:8]}")).id


async def valid_draft(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    *,
    mode: str = "autonomous",
    base_name: str | None = None,
    status: str = "valid",
) -> StoredDraft:
    draft = await create_draft(
        sessions,
        workspace_id,
        goal="Document this repo",
        repo="o/r",
        base_name=base_name or f"Docs {uuid4().hex[:6]}",
        base_workflow_id=None,
        base_version=None,
        provider="claude",
        mode=mode,
        budget_usd=Decimal("2"),
    )
    assert await claim_draft(sessions, draft.id, "w1", 300) is not None
    assert await finish_draft(
        sessions, workspace_id, draft.id, "w1", status=status, failure=None, result={}
    )
    stored = await get_draft(sessions, workspace_id, draft.id)
    assert stored is not None
    return stored


async def test_a_launch_creates_one_workflow_and_one_queued_run_linked_both_ways(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await valid_draft(sessions, workspace_id)

    launched = await launch_draft(
        sessions, workspace_id, draft.id, ops=_OPS.validate_python(OPS), based_on=BASED_ON
    )

    assert launched.created and launched.version == 2
    async with sessions() as session:
        run = await session.get_one(Run, launched.run_id)
        versions = list(
            await session.scalars(
                select(WorkflowVersion)
                .where(WorkflowVersion.workspace_id == workspace_id)
                .order_by(WorkflowVersion.version)
            )
        )
    assert [v.version for v in versions] == [1, 2]
    first, second = (cast(dict[str, Any], v.spec) for v in versions)
    assert first["id"] == second["id"] == launched.workflow_id
    assert first["root"]["id"] == "main"  # version 1 is the template's spec
    assert second["description"] == "Docs for the repo"  # version 2 holds the ops
    assert (run.status, run.trigger, run.architect_draft_id) == ("queued", "architect", draft.id)
    assert (run.input, run.repo_url, run.branch) == (
        "Document this repo",
        "https://github.com/o/r",
        None,
    )
    assert (run.workflow_id, run.workflow_version, run.template_id) == (
        launched.workflow_id,
        2,
        "generate-docs",
    )
    assert Decimal(str(run.policy["budget_usd"])) == 2
    assert run.provider == "claude"
    stored = await get_draft(sessions, workspace_id, draft.id)
    assert stored is not None
    assert (stored.run_id, stored.launch) == (launched.run_id, {"started": True})
    assert (stored.accepted_workflow_id, stored.accepted_version) == (launched.workflow_id, 2)


async def test_a_second_launch_creates_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await valid_draft(sessions, workspace_id)
    ops = _OPS.validate_python(OPS)
    first = await launch_draft(sessions, workspace_id, draft.id, ops=ops, based_on=BASED_ON)

    again = await launch_draft(sessions, workspace_id, draft.id, ops=ops, based_on=BASED_ON)

    assert (again.run_id, again.created) == (first.run_id, False)
    async with sessions() as session:
        runs = await session.scalar(
            select(func.count()).select_from(Run).where(Run.workspace_id == workspace_id)
        )
        workflows = await session.scalar(
            select(func.count()).select_from(Workflow).where(Workflow.workspace_id == workspace_id)
        )
    assert (runs, workflows) == (1, 1)


async def test_a_draft_that_is_not_valid_launches_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await valid_draft(sessions, workspace_id, status="invalid")

    with pytest.raises(DraftNotValidError):
        await launch_draft(
            sessions, workspace_id, draft.id, ops=_OPS.validate_python(OPS), based_on=BASED_ON
        )

    async with sessions() as session:
        runs = await session.scalar(
            select(func.count()).select_from(Run).where(Run.workspace_id == workspace_id)
        )
        workflows = await session.scalar(
            select(func.count()).select_from(Workflow).where(Workflow.workspace_id == workspace_id)
        )
    assert (runs, workflows) == (0, 0)


async def test_a_draft_a_person_accepted_first_is_not_launched(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    from agentic_store import accept_draft

    workspace_id = await workspace(sessions)
    draft = await valid_draft(sessions, workspace_id)
    await accept_draft(
        sessions, workspace_id, draft.id, ops=_OPS.validate_python(OPS), based_on=BASED_ON
    )

    with pytest.raises(DraftAlreadyAcceptedError):
        await launch_draft(
            sessions, workspace_id, draft.id, ops=_OPS.validate_python(OPS), based_on=BASED_ON
        )

    async with sessions() as session:
        runs = await session.scalar(
            select(func.count()).select_from(Run).where(Run.workspace_id == workspace_id)
        )
    assert runs == 0


async def test_a_copilot_draft_without_its_connection_writes_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await create_draft(
        sessions,
        workspace_id,
        goal="Document",
        repo="o/r",
        base_name="Docs",
        base_workflow_id=None,
        base_version=None,
        provider="copilot",
        mode="autonomous",
        budget_usd=Decimal("2"),
    )
    assert await claim_draft(sessions, draft.id, "w1", 300) is not None
    await finish_draft(
        sessions, workspace_id, draft.id, "w1", status="valid", failure=None, result={}
    )

    with pytest.raises(LaunchRefusedError):
        await launch_draft(
            sessions, workspace_id, draft.id, ops=_OPS.validate_python(OPS), based_on=BASED_ON
        )

    stored = await get_draft(sessions, workspace_id, draft.id)
    assert stored is not None
    assert (stored.accepted_workflow_id, stored.run_id, stored.launch) == (None, None, None)
    async with sessions() as session:
        workflows = await session.scalar(
            select(func.count()).select_from(Workflow).where(Workflow.workspace_id == workspace_id)
        )
    assert workflows == 0


async def test_a_refused_launch_is_recorded_once_and_the_draft_stays_valid(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await workspace(sessions)
    draft = await valid_draft(sessions, workspace_id)

    assert await record_launch_refused(sessions, workspace_id, draft.id, "over_budget") is True
    assert await record_launch_refused(sessions, workspace_id, draft.id, "unpriced") is False

    stored = await get_draft(sessions, workspace_id, draft.id)
    assert stored is not None
    assert (stored.status, stored.accepted_workflow_id, stored.run_id) == ("valid", None, None)
    assert stored.launch == {"started": False, "reason": "over_budget"}
