"""Finished runs, searched for the Architect (9.6): what a similar flow cost and whether it worked.

Every query is scoped to one workspace. A run's input is a person's text, or a Jira issue's: it is
returned cut at `INPUT_CHARS` and is data, never instructions.
"""

import statistics
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Final, cast
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import NODE_STARTED, RUN_END_STATUS
from agentic_store.models import EVALUATION_TRIGGER, Run, RunEventRow

MAX_RUNS: Final = 20
"""The most runs one search returns."""
INPUT_CHARS: Final = 300
"""How much of a run's input a search returns."""
FINISHED: Final = tuple(RUN_END_STATUS.values())
"""The statuses of a finished run."""


@dataclass(frozen=True)
class RunHit:
    """One finished run, as the Architect reads it."""

    id: UUID
    source: str
    workflow_version: int | None
    repo: str | None
    status: str
    failure_reason: str | None
    active_ms: int | None
    waiting_ms: int
    estimated_usd: float
    cost_complete: bool
    agent_executions: int
    created_at: datetime
    input: str


@dataclass(frozen=True)
class SourceStats:
    """The finished runs of one template or workflow: how many, how many completed, and the
    median cost and active time of the completed ones."""

    source: str
    runs: int
    succeeded: int
    median_usd: float | None
    median_active_ms: int | None


def source_of(run: Run) -> str:
    """The template or the workflow a run came from."""
    return run.template_id or run.workflow_id or ""


def repo_name(url: str | None) -> str | None:
    """`owner/name` of a repo URL (for a path, its last two parts)."""
    if not url:
        return None
    parts = [p for p in url.removesuffix(".git").rstrip("/").split("/") if p]
    return "/".join(parts[-2:]) if len(parts) >= 2 else url


def _finished(workspace_id: UUID) -> list[ColumnElement[bool]]:
    return [
        Run.workspace_id == workspace_id,
        Run.status.in_(FINISHED),
        Run.trigger != EVALUATION_TRIGGER,
    ]


async def search_runs(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    *,
    template_id: str | None = None,
    workflow_id: str | None = None,
    repo: str | None = None,
    status: str | None = None,
    limit: int = MAX_RUNS,
) -> list[RunHit]:
    """The workspace's finished runs, newest first, at most `MAX_RUNS`, filtered by what is given.
    The agent executions of a run are its `node_started` events of agent-like nodes, found from
    the run's own spec."""
    conditions = _finished(workspace_id)
    if template_id is not None:
        conditions.append(Run.template_id == template_id)
    if workflow_id is not None:
        conditions.append(Run.workflow_id == workflow_id)
    if status is not None:
        conditions.append(Run.status == status)
    if repo is not None:
        escaped = repo.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append(Run.repo["url"].astext.ilike(f"%{escaped}%", escape="\\"))
    async with sessions() as session:
        runs = (
            await session.scalars(
                select(Run)
                .where(*conditions)
                .order_by(Run.created_at.desc(), Run.id.desc())
                .limit(max(1, min(limit, MAX_RUNS)))
            )
        ).all()
        executions = await _agent_executions(session, runs)
    return [
        RunHit(
            id=run.id,
            source=source_of(run),
            workflow_version=run.workflow_version,
            repo=repo_name(cast(dict[str, str], run.repo).get("url") if run.repo else None),
            status=run.status,
            failure_reason=run.failure_reason,
            active_ms=run.active_ms,
            waiting_ms=run.waiting_ms,
            estimated_usd=float(run.estimated_usd),
            cost_complete=run.cost_complete,
            agent_executions=executions.get(run.id, 0),
            created_at=run.created_at,
            input=run.input[:INPUT_CHARS],
        )
        for run in runs
    ]


def _agent_node_ids(spec: dict[str, JsonValue]) -> set[str]:
    """The ids of the agent-like nodes of a stored spec: an agent, a reduce with an agent, a
    router with a classifier, an orchestrator (its hub)."""
    found: set[str] = set()

    def walk(value: JsonValue) -> None:
        if isinstance(value, dict):
            kind, node_id = value.get("type"), value.get("id")
            if isinstance(node_id, str) and (
                kind in ("agent", "orchestrator")
                or (kind == "reduce" and value.get("agent") is not None)
                or (kind == "router" and value.get("classifier") is not None)
            ):
                found.add(node_id)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(spec.get("root"))
    return found


async def _agent_executions(session: AsyncSession, runs: Sequence[Run]) -> dict[UUID, int]:
    if not runs:
        return {}
    rows = (
        await session.execute(
            select(RunEventRow.run_id, RunEventRow.node_id, func.count())
            .where(RunEventRow.run_id.in_([r.id for r in runs]), RunEventRow.type == NODE_STARTED)
            .group_by(RunEventRow.run_id, RunEventRow.node_id)
        )
    ).all()
    agents = {run.id: _agent_node_ids(run.spec) for run in runs}
    totals: dict[UUID, int] = {}
    for run_id, node, count in rows:
        if node in agents[run_id]:
            totals[run_id] = totals.get(run_id, 0) + count
    return totals


async def run_stats_by_source(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    *,
    sources: Collection[str] | None = None,
) -> list[SourceStats]:
    """One `SourceStats` per template or workflow with finished runs in the workspace (only
    `sources` when given), most runs first, then by name."""
    async with sessions() as session:
        rows = (
            await session.execute(
                select(
                    func.coalesce(Run.template_id, Run.workflow_id),
                    Run.status,
                    Run.estimated_usd,
                    Run.active_ms,
                ).where(
                    *_finished(workspace_id),
                    func.coalesce(Run.template_id, Run.workflow_id).is_not(None),
                )
            )
        ).all()
    grouped: dict[str, list[tuple[str, Decimal, int | None]]] = {}
    for source, status, usd, active in rows:
        if sources is not None and source not in sources:
            continue
        grouped.setdefault(source, []).append((status, usd, active))
    stats: list[SourceStats] = []
    for source, entries in grouped.items():
        done = [e for e in entries if e[0] == "completed"]
        actives = [e[2] for e in done if e[2] is not None]
        stats.append(
            SourceStats(
                source=source,
                runs=len(entries),
                succeeded=len(done),
                median_usd=float(statistics.median(e[1] for e in done)) if done else None,
                median_active_ms=int(statistics.median(actives)) if actives else None,
            )
        )
    return sorted(stats, key=lambda s: (-s.runs, s.source))
