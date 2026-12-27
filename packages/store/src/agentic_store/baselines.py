"""What each node of a workflow usually costs (13.7), for the cost circuit breaker.

The baseline of a node is the mean cost of one execution of it over the last `BASELINE_RUNS`
completed runs of the same workflow: the template's id, or the stored workflow's id at any version.
A node counts only once `MIN_RUNS` of those runs ran it; until then the breaker does not watch it.
The baselines are worked out when a run is created and stored on it (`runs.cost_baselines`), so a
resume never moves the line.

The same history serves the Architect's estimate (9.6): `estimate_baselines` reads it with no
`MIN_RUNS` floor, since even one past run is a better figure than a list price, and each node also
has its mean **active** time (`mean_active_ms`): from its `node_started` to its end event, so time
a run spent waiting at a gate is never in it.
"""

from collections.abc import Collection
from datetime import datetime
from decimal import Decimal
from typing import Final
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import ColumnElement, Integer, Numeric, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.estimate import NodeBaseline
from agentic_engine.events import (
    NODE_CANCELLED,
    NODE_COMPLETED,
    NODE_FAILED,
    NODE_STARTED,
    PLAN_MADE,
)
from agentic_store.models import EVALUATION_TRIGGER, Run, RunEventRow

BASELINE_RUNS: Final = 20
"""How many completed runs of the workflow the average is taken over."""
MIN_RUNS: Final = 5
"""How many of them must have run a node for it to have a baseline."""


async def cost_baselines(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    workflow_key: str | None,
    node_ids: Collection[str],
) -> dict[str, JsonValue] | None:
    """`{node_id: {"mean_usd": float, "runs": int}}` for the nodes of `node_ids` that at least
    `MIN_RUNS` of the last `BASELINE_RUNS` completed runs of `workflow_key` ran; `None` when there
    is none."""
    async with sessions() as session:
        return await baselines_in(session, workspace_id, workflow_key, node_ids)


async def estimate_baselines(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    workflow_key: str | None,
    node_ids: Collection[str],
) -> dict[str, NodeBaseline]:
    """What each of `node_ids` cost and how long it was active in the last `BASELINE_RUNS`
    completed runs of `workflow_key` (9.6), by node id, for the nodes any of them ran. Unlike
    `cost_baselines` it has no `MIN_RUNS` floor: `runs` says how many runs a figure rests on."""
    async with sessions() as session:
        found = await baselines_in(session, workspace_id, workflow_key, node_ids, min_runs=1)
    baselines: dict[str, NodeBaseline] = {}
    for node, entry in (found or {}).items():
        assert isinstance(entry, dict)
        usd, active, runs = entry["mean_usd"], entry.get("mean_active_ms"), entry["runs"]
        assert isinstance(usd, int | float) and isinstance(runs, int)
        baselines[node] = NodeBaseline(
            runs=runs,
            mean_usd=float(usd),
            mean_active_ms=int(active) if isinstance(active, int | float) else None,
        )
    return baselines


async def baselines_in(
    session: AsyncSession,
    workspace_id: UUID,
    workflow_key: str | None,
    node_ids: Collection[str],
    *,
    min_runs: int = MIN_RUNS,
) -> dict[str, JsonValue] | None:
    """`cost_baselines` inside the caller's session. `min_runs` is how many runs must have run a
    node (and how many completed runs there must be at all) for it to count."""
    if workflow_key is None or not node_ids:
        return None
    ids = (
        await session.scalars(
            select(Run.id)
            .where(
                Run.workspace_id == workspace_id,
                Run.status == "completed",
                Run.trigger != EVALUATION_TRIGGER,
                func.coalesce(Run.template_id, Run.workflow_id) == workflow_key,
            )
            .order_by(Run.finished_at.desc().nulls_last(), Run.created_at.desc())
            .limit(BASELINE_RUNS)
        )
    ).all()
    if len(ids) < min_runs:
        return None
    spent: ColumnElement[Decimal] = cast(RunEventRow.payload["estimated_usd"].astext, Numeric)
    costs = {
        (run_id, node): total or Decimal(0)
        for run_id, node, total in (
            await session.execute(
                select(RunEventRow.run_id, RunEventRow.node_id, func.sum(spent))
                .where(
                    RunEventRow.run_id.in_(ids),
                    RunEventRow.type == "usage",
                    RunEventRow.node_id.in_(node_ids),
                )
                .group_by(RunEventRow.run_id, RunEventRow.node_id)
            )
        ).all()
    }
    started = (
        await session.execute(
            select(RunEventRow.run_id, RunEventRow.node_id, func.count())
            .where(
                RunEventRow.run_id.in_(ids),
                RunEventRow.type == NODE_STARTED,
                RunEventRow.node_id.in_(node_ids),
            )
            .group_by(RunEventRow.run_id, RunEventRow.node_id)
        )
    ).all()
    runs: dict[str, int] = {}
    executions: dict[str, int] = {}
    total: dict[str, Decimal] = {}
    for run_id, node, count in started:
        assert node is not None
        runs[node] = runs.get(node, 0) + 1
        executions[node] = executions.get(node, 0) + count
        total[node] = total.get(node, Decimal(0)) + costs.get((run_id, node), Decimal(0))
    active = await _active_ms(session, ids, node_ids)
    found: dict[str, JsonValue] = {}
    for node, n in sorted(runs.items()):
        if n < min_runs:
            continue
        entry: dict[str, JsonValue] = {"mean_usd": float(total[node] / executions[node]), "runs": n}
        if node in active:
            entry["mean_active_ms"] = round(active[node])
        found[node] = entry
    return found or None


async def _active_ms(
    session: AsyncSession, run_ids: Collection[UUID], node_ids: Collection[str]
) -> dict[str, float]:
    """The mean active milliseconds of one execution of each node: every `node_started` is paired,
    in order, with the node's next end event in the same run. An execution with no end (an attempt
    that was cut off) is left out, as is a node's wait at a gate, which is never inside an agent's
    start and end."""
    rows = (
        await session.execute(
            select(
                RunEventRow.run_id, RunEventRow.node_id, RunEventRow.type, RunEventRow.created_at
            )
            .where(
                RunEventRow.run_id.in_(run_ids),
                RunEventRow.node_id.in_(node_ids),
                RunEventRow.type.in_((NODE_STARTED, NODE_COMPLETED, NODE_FAILED, NODE_CANCELLED)),
            )
            .order_by(RunEventRow.run_id, RunEventRow.seq)
        )
    ).all()
    starts: dict[tuple[UUID, str], list[datetime]] = {}
    ends: dict[tuple[UUID, str], list[datetime]] = {}
    for run_id, node, kind, at in rows:
        assert node is not None
        (starts if kind == NODE_STARTED else ends).setdefault((run_id, node), []).append(at)
    spent: dict[str, float] = {}
    paired: dict[str, int] = {}
    for key, began in starts.items():
        finished = ends.get(key, [])
        for start, end in zip(began, finished, strict=False):
            spent[key[1]] = spent.get(key[1], 0.0) + (end - start).total_seconds() * 1000
            paired[key[1]] = paired.get(key[1], 0) + 1
    return {node: spent[node] / paired[node] for node in spent}


async def plan_baselines_in(
    session: AsyncSession,
    workspace_id: UUID,
    workflow_key: str | None,
    node_ids: Collection[str],
) -> dict[str, JsonValue] | None:
    """`{node_id: {"mean_tasks": float, "runs": int}}` (9.8): the mean number of tasks in the first
    plan of each orchestrator of `node_ids` over the last `BASELINE_RUNS` completed runs of
    `workflow_key`, for the nodes at least `MIN_RUNS` of them planned; `None` when there is none.
    Worked out when a run is created and frozen on it, as `cost_baselines` is, for the
    `plan_off_estimate` checkpoint."""
    if workflow_key is None or not node_ids:
        return None
    ids = (
        await session.scalars(
            select(Run.id)
            .where(
                Run.workspace_id == workspace_id,
                Run.status == "completed",
                Run.trigger != EVALUATION_TRIGGER,
                func.coalesce(Run.template_id, Run.workflow_id) == workflow_key,
            )
            .order_by(Run.finished_at.desc().nulls_last(), Run.created_at.desc())
            .limit(BASELINE_RUNS)
        )
    ).all()
    if len(ids) < MIN_RUNS:
        return None
    tasks = cast(func.jsonb_array_length(RunEventRow.payload["tasks"]), Integer)
    rows = (
        await session.execute(
            select(
                RunEventRow.node_id, func.count(func.distinct(RunEventRow.run_id)), func.avg(tasks)
            )
            .where(
                RunEventRow.run_id.in_(ids),
                RunEventRow.type == PLAN_MADE,
                RunEventRow.node_id.in_(node_ids),
                cast(RunEventRow.payload["round"].astext, Integer) == 1,
            )
            .group_by(RunEventRow.node_id)
        )
    ).all()
    found: dict[str, JsonValue] = {
        node: {"mean_tasks": round(float(mean), 2), "runs": runs}
        for node, runs, mean in rows
        if node is not None and runs >= MIN_RUNS and mean is not None
    }
    return found or None
