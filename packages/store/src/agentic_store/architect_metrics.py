"""The Architect's metrics, read from what a workspace stored (9.10): its drafts, the decisions on
their proposals, and the runs of the workflows they made (`run_learning`).

Each function turns rows into the plain records of `agentic_engine.architect_eval`, where the
figures are worked out. Every query names the workspace, so another workspace's rows are never
read. Manual drafts propose nothing and adaptation drafts belong to a run, so neither is a draft
here.
"""

from datetime import datetime
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import Integer, Select, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentic_engine.architect_eval.calibration import (
    Calibration,
    EstimateSample,
    PlanSample,
    VersionSample,
    calibrate,
)
from agentic_engine.architect_eval.metrics import DraftRecord, RunOutcome, TurnDecision
from agentic_engine.events import PLAN_MADE
from agentic_engine.templates.workspace import workflow_id_of
from agentic_store.models import (
    EVALUATION_TRIGGER,
    ArchitectDraftRow,
    Run,
    RunEventRow,
    RunLearning,
)
from agentic_store.workspace_templates import evidence_by_version

_FINISHED = ("valid", "invalid", "no_proposal", "answered", "failed")


def _drafts(workspace_id: UUID, since: datetime | None) -> Select[ArchitectDraftRow]:
    """The workspace's finished goal and message drafts, newest first (a manual one is a review,
    an adaptation belongs to its run)."""
    query = select(ArchitectDraftRow).where(
        ArchitectDraftRow.workspace_id == workspace_id,
        ArchitectDraftRow.status.in_(_FINISHED),
        ArchitectDraftRow.kind.in_(("goal", "message")),
        ArchitectDraftRow.mode != "manual",
    )
    if since is not None:
        query = query.where(ArchitectDraftRow.created_at >= since)
    return query.order_by(ArchitectDraftRow.created_at.desc(), ArchitectDraftRow.id)


def _dict(value: JsonValue | None) -> dict[str, JsonValue]:
    return value if isinstance(value, dict) else {}


def _number(value: JsonValue | None) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


def _template_of(result: dict[str, JsonValue] | None) -> str | None:
    template = _dict(_dict(result).get("based_on")).get("template_id")
    return template if isinstance(template, str) else None


def draft_record(row: ArchitectDraftRow) -> DraftRecord:
    """The record of one finished draft, from its stored result."""
    result = _dict(row.result)
    rounds = result.get("rounds")
    usage = _dict(result.get("usage"))
    return DraftRecord(
        status=row.status,
        rounds=len(rounds) if isinstance(rounds, list) else 0,
        template=_template_of(row.result),
        cost_usd=_number(usage.get("cost_usd")),
        seconds=_number(result.get("seconds")),
    )


async def draft_records(
    session: AsyncSession, workspace_id: UUID, since: datetime | None = None
) -> list[DraftRecord]:
    """The records of the workspace's finished drafts, optionally from `since` on."""
    rows = await session.scalars(_drafts(workspace_id, since))
    return [draft_record(row) for row in rows]


def turn_decision(row: ArchitectDraftRow) -> TurnDecision:
    """What the person decided about a draft's proposal. A draft with no decision has
    `outcome=None`; its changes are the ops it proposed."""
    result = _dict(row.result)
    decision = row.decision if isinstance(row.decision, dict) else None
    raw = decision.get("changes") if decision else None
    changes = [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []
    outcome = decision.get("outcome") if decision else None
    ops = result.get("ops")
    return TurnDecision(
        valid=row.status == "valid",
        outcome=outcome if isinstance(outcome, str) else ("decided" if decision else None),
        changes=len(changes) if decision else (len(ops) if isinstance(ops, list) else 0),
        accepted=sum(1 for c in changes if c.get("accepted") is True),
    )


async def turn_decisions(
    session: AsyncSession, workspace_id: UUID, since: datetime | None = None
) -> list[TurnDecision]:
    """The decisions on the workspace's proposals (drafts with ops), optionally from `since` on."""
    rows = await session.scalars(_drafts(workspace_id, since))
    return [turn_decision(row) for row in rows if _dict(row.result).get("ops")]


async def _template_costs(
    session: AsyncSession, workspace_id: UUID, templates: set[str]
) -> dict[str, float]:
    """The mean cost of the completed runs of each template, by the id a draft says it is based
    on. A built-in template's runs carry its id; a workspace template (`workspace:<workflow>`)
    is a stored workflow, read by its id. Runs launched by a draft are not the template's."""
    costs: dict[str, float] = {}
    for template in templates:
        stored = workflow_id_of(template)
        column = Run.workflow_id if stored is not None else Run.template_id
        mean = await session.scalar(
            select(func.avg(Run.estimated_usd)).where(
                Run.workspace_id == workspace_id,
                Run.status == "completed",
                Run.architect_draft_id.is_(None),
                Run.trigger != EVALUATION_TRIGGER,
                column == (stored if stored is not None else template),
            )
        )
        if mean is not None:
            costs[template] = float(mean)
    return costs


async def draft_run_outcomes(
    session: AsyncSession, workspace_id: UUID, since: datetime | None = None
) -> list[RunOutcome]:
    """The ended runs of workflows the workspace's drafts made, each with its draft's id, the
    ops people made before it and, for a draft based on a template, the template's mean cost.
    `since` filters by the draft's creation."""
    drafts = _drafts(workspace_id, since).subquery()
    rows = (
        await session.execute(
            select(RunLearning, ArchitectDraftRow)
            .join(ArchitectDraftRow, ArchitectDraftRow.id == RunLearning.draft_id)
            .where(
                RunLearning.workspace_id == workspace_id,
                ArchitectDraftRow.workspace_id == workspace_id,
                ArchitectDraftRow.id.in_(select(drafts.c.id)),
            )
            .order_by(RunLearning.finished_at, RunLearning.run_id)
        )
    ).all()
    templates = {t for _, draft in rows if (t := _template_of(draft.result)) is not None}
    costs = await _template_costs(session, workspace_id, templates)
    outcomes: list[RunOutcome] = []
    for learning, draft in rows:
        template = _template_of(draft.result)
        finished = learning.finished_at.timestamp() if learning.finished_at else 0.0
        outcomes.append(
            RunOutcome(
                draft_id=str(draft.id),
                status=learning.status,
                finished_at=finished,
                person_ops={k: int(_number(v)) for k, v in learning.person_ops.items()},
                draft_ops_accepted=learning.draft_ops_accepted,
                cost_usd=float(learning.cost_usd),
                template_mean_cost=costs.get(template) if template else None,
                cancelled_by_person=learning.status == "cancelled",
            )
        )
    return outcomes


async def estimate_samples(
    session: AsyncSession, workspace_id: UUID, since: datetime | None = None
) -> list[EstimateSample]:
    """A draft's estimate against the first completed run of the workflow it made, for the
    drafts that have both."""
    drafts = _drafts(workspace_id, since).subquery()
    found = (
        await session.execute(
            select(RunLearning, ArchitectDraftRow)
            .join(ArchitectDraftRow, ArchitectDraftRow.id == RunLearning.draft_id)
            .where(
                RunLearning.workspace_id == workspace_id,
                ArchitectDraftRow.workspace_id == workspace_id,
                ArchitectDraftRow.id.in_(select(drafts.c.id)),
                RunLearning.status == "completed",
                RunLearning.active_ms.is_not(None),
            )
            .order_by(RunLearning.finished_at, RunLearning.run_id)
        )
    ).all()
    first: dict[UUID, tuple[RunLearning, ArchitectDraftRow]] = {}
    for learning, draft in found:
        first.setdefault(draft.id, (learning, draft))
    rows = list(first.values())
    samples: list[EstimateSample] = []
    for learning, draft in rows:
        estimate = _dict(_dict(draft.result).get("estimate"))
        cost, active = _dict(estimate.get("cost_usd")), _dict(estimate.get("active_ms"))
        if not cost or not active or learning.active_ms is None:
            continue
        unpriced = estimate.get("unpriced_nodes")
        samples.append(
            EstimateSample(
                draft_id=str(draft.id),
                basis=str(estimate.get("basis", "")),
                runs_used=int(_number(estimate.get("runs_used"))),
                cost_low=_number(cost.get("low")),
                cost_high=_number(cost.get("high")),
                active_low_ms=_number(active.get("low")),
                active_high_ms=_number(active.get("high")),
                cost_usd=float(learning.cost_usd),
                active_ms=float(learning.active_ms),
                unpriced=bool(unpriced),
            )
        )
    return samples


async def plan_samples(session: AsyncSession, workspace_id: UUID) -> list[PlanSample]:
    """The task count of each orchestrator's first plan in the workspace's completed runs."""
    tasks = cast(func.jsonb_array_length(RunEventRow.payload["tasks"]), Integer)
    key = func.coalesce(Run.template_id, Run.workflow_id)
    rows = (
        await session.execute(
            select(key, Run.id, RunEventRow.node_id, tasks)
            .join(Run, Run.id == RunEventRow.run_id)
            .where(
                Run.workspace_id == workspace_id,
                Run.status == "completed",
                Run.trigger != EVALUATION_TRIGGER,
                RunEventRow.type == PLAN_MADE,
                cast(RunEventRow.payload["round"].astext, Integer) == 1,
            )
            .order_by(Run.created_at, Run.id)
        )
    ).all()
    return [
        PlanSample(workflow_key=k, run_id=str(run_id), node_id=node, tasks=count)
        for k, run_id, node, count in rows
        if node is not None
    ]


async def version_samples(session: AsyncSession, workspace_id: UUID) -> list[VersionSample]:
    """The promotion evidence of every stored workflow version that has a run record."""
    workflows = await session.scalars(
        select(RunLearning.workflow_id)
        .where(RunLearning.workspace_id == workspace_id, RunLearning.workflow_id.is_not(None))
        .distinct()
        .order_by(RunLearning.workflow_id)
    )
    samples: list[VersionSample] = []
    for workflow_id in workflows:
        assert workflow_id is not None
        found = await evidence_by_version(session, workspace_id, workflow_id)
        samples += [VersionSample(workflow_id, v, e) for v, e in sorted(found.items())]
    return samples


async def calibration_data(session: AsyncSession, workspace_id: UUID) -> Calibration:
    """What `calibrate` prints: the estimate against actuals, the orchestrators' first plans and
    the promotion evidence of the workspace, each with its floor."""
    return calibrate(
        await estimate_samples(session, workspace_id),
        await plan_samples(session, workspace_id),
        await version_samples(session, workspace_id),
    )
