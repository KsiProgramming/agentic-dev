"""Finished runs searched for the Architect (9.6): scoped to the workspace, finished only, newest
first, the input cut, and the agent executions counted."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_store import (
    MAX_RUNS,
    Run,
    RunEventRow,
    Workspace,
    create_run,
    run_stats_by_source,
    search_runs,
)

pytestmark = pytest.mark.integration


def spec() -> WorkflowSpec:
    return parse_spec(
        {
            "spec_version": "0",
            "id": "search",
            "name": "Search",
            "root": {
                "type": "sequence",
                "id": "s",
                "steps": [
                    {"type": "agent", "id": "a", "role": "A", "instructions": "Go."},
                    {"type": "gate", "id": "g", "title": "Ok?"},
                ],
            },
        }
    )


async def new_workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"ws-{workspace_id.hex[:6]}"))
    return workspace_id


async def finished(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    key: str,
    *,
    status: str = "completed",
    usd: float = 0.5,
    active_ms: int = 1000,
    age: int = 0,
    text: str = "go",
) -> UUID:
    run_id = await create_run(sessions, spec(), text, workspace_id=workspace_id, template_id=key)
    async with sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id == run_id)
            .values(
                status=status,
                estimated_usd=usd,
                active_ms=active_ms,
                created_at=datetime.now(UTC) - timedelta(minutes=age),
                repo={"url": "https://github.com/acme/api"},
            )
        )
        for seq, node in enumerate(("a", "a", "g"), start=1):  # the gate is not an agent
            session.add(
                RunEventRow(
                    run_id=run_id,
                    seq=seq,
                    type="node_started",
                    node_id=node,
                    payload={},
                    created_at=datetime.now(UTC),
                )
            )
    return run_id


async def test_only_finished_runs_of_the_workspace_come_back_newest_first(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    mine, theirs = await new_workspace(sessions), await new_workspace(sessions)
    old = await finished(sessions, mine, "t", age=10)
    new = await finished(sessions, mine, "t", age=1)
    await finished(sessions, mine, "t", status="running")
    await finished(sessions, mine, "t", status="waiting")
    await finished(sessions, theirs, "t")

    hits = await search_runs(sessions, mine)

    assert [h.id for h in hits] == [new, old]


async def test_a_hit_carries_the_figures_the_architect_reads(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace = await new_workspace(sessions)
    await finished(sessions, workspace, "t", usd=0.25, active_ms=4200, text="x" * 500)

    (hit,) = await search_runs(sessions, workspace)

    assert hit.source == "t"
    assert hit.repo == "acme/api"
    assert hit.estimated_usd == pytest.approx(0.25)
    assert hit.active_ms == 4200
    assert hit.agent_executions == 2
    assert len(hit.input) == 300


async def test_the_filters_narrow_the_search_and_the_limit_is_capped(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace = await new_workspace(sessions)
    for i in range(MAX_RUNS + 3):
        await finished(sessions, workspace, "t", age=i)
    await finished(sessions, workspace, "other", status="failed")

    assert len(await search_runs(sessions, workspace, limit=500)) == MAX_RUNS
    assert len(await search_runs(sessions, workspace, template_id="other")) == 1
    assert [h.status for h in await search_runs(sessions, workspace, status="failed")] == ["failed"]
    assert await search_runs(sessions, workspace, repo="acme/api", template_id="other")
    assert await search_runs(sessions, workspace, repo="acme/web") == []
    assert await search_runs(sessions, workspace, repo="100%") == []


async def test_the_stats_group_by_template_with_the_median_of_the_completed_runs(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace = await new_workspace(sessions)
    for usd, ms in ((0.1, 1000), (0.3, 3000), (0.9, 9000)):
        await finished(sessions, workspace, "docs", usd=usd, active_ms=ms)
    await finished(sessions, workspace, "docs", status="failed", usd=50)
    await finished(sessions, workspace, "audit")
    await finished(sessions, await new_workspace(sessions), "docs")  # another workspace

    stats = await run_stats_by_source(sessions, workspace)
    by = {s.source: s for s in stats}

    assert [s.source for s in stats] == ["docs", "audit"]
    assert (by["docs"].runs, by["docs"].succeeded) == (4, 3)
    assert by["docs"].median_usd == pytest.approx(0.3)
    assert by["docs"].median_active_ms == 3000
    only = await run_stats_by_source(sessions, workspace, sources={"audit"})
    assert [s.source for s in only] == ["audit"]
