"""The stored evaluations of a workspace's workflows, version by version (17.4).

A version's cases are those of the newest completed evaluation that measured it, as the new or the
previous side. A case that evaluation did not run on the version (its result was reused) takes the
runs of the newest completed evaluation that did: the same version, case, rubric and provider,
however old. Only completed evaluations count, and providers are never mixed.

Everything is read in a fixed number of queries, whatever the number of workflows."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentic_engine.golden import (
    CaseRun,
    CaseRuns,
    JudgedItem,
    Score,
    WorkflowCase,
    unmet_floors,
)
from agentic_engine.golden.rubric import Rubric, Verdict
from agentic_runtime import Provider
from agentic_store.models import (
    EvaluationResultRow,
    Workflow,
    WorkflowCaseRow,
    WorkflowEvaluationRow,
    WorkflowPublication,
    WorkflowVersion,
    WorkspaceTemplate,
)


@dataclass(frozen=True)
class VersionRecord:
    """A version as one evaluation measured it."""

    version: int
    evaluated_at: datetime
    """When the newest of the runs it is made of ended."""
    cases: list[CaseRuns]


@dataclass(frozen=True)
class GateRecord:
    """What the gate said when a version was published or offered as a template (17.3)."""

    version: int
    target: str
    at: datetime
    gate: dict[str, JsonValue]


@dataclass(frozen=True)
class WorkflowHistory:
    workflow_id: str
    name: str
    cases: int
    """The golden cases the workflow has now."""
    providers: list[Provider]
    """Those with a completed evaluation, the newest evaluation's first."""
    provider: Provider | None
    """The one `versions` are of."""
    versions: list[VersionRecord]
    """By version number."""
    gates: list[GateRecord]


@dataclass(frozen=True)
class _Evaluation:
    id: UUID
    version: int
    previous_version: int | None
    provider: str
    rubric_hash: str
    cases: list[WorkflowCase]
    before: dict[str, Score]
    """The previous version's result of each case the gate compares with."""


@dataclass(frozen=True)
class _Row:
    evaluation_id: UUID
    version: int
    side: str
    case_id: str
    case_hash: str
    rubric_hash: str
    provider: str
    at: datetime
    run: CaseRun


def _evaluations(workspace_id: UUID, ids: Collection[str]) -> Select[*tuple[Any, ...]]:
    return (
        select(
            WorkflowEvaluationRow.id,
            WorkflowEvaluationRow.workflow_id,
            WorkflowEvaluationRow.version,
            WorkflowEvaluationRow.previous_version,
            WorkflowEvaluationRow.provider,
            WorkflowEvaluationRow.rubric,
            WorkflowEvaluationRow.cases,
            WorkflowEvaluationRow.before,
        )
        .where(
            WorkflowEvaluationRow.workspace_id == workspace_id,
            WorkflowEvaluationRow.workflow_id.in_(ids),
            WorkflowEvaluationRow.status == "completed",
        )
        # The newest first.
        .order_by(WorkflowEvaluationRow.created_at.desc(), WorkflowEvaluationRow.id)
    )


def _results(workspace_id: UUID, ids: Collection[str], *, detail: bool) -> Select[*tuple[Any, ...]]:
    """The few fields of each result that the figures need, not the whole JSON."""
    columns: list[Any] = [
        EvaluationResultRow.evaluation_id,
        EvaluationResultRow.workflow_id,
        EvaluationResultRow.version,
        EvaluationResultRow.side,
        EvaluationResultRow.case_id,
        EvaluationResultRow.case_hash,
        EvaluationResultRow.rubric_hash,
        EvaluationResultRow.provider,
        EvaluationResultRow.status,
        EvaluationResultRow.score,
        EvaluationResultRow.run_id,
        EvaluationResultRow.created_at,
        EvaluationResultRow.result[("usage", "cost_usd")].label("cost_usd"),
        EvaluationResultRow.result["verdict"].label("verdict"),
        EvaluationResultRow.result[("trajectory", "score")].label("trajectory"),
    ]
    if detail:
        columns.append(EvaluationResultRow.result["items"].label("items"))
    return (
        select(*columns)
        .join(WorkflowEvaluationRow, WorkflowEvaluationRow.id == EvaluationResultRow.evaluation_id)
        .where(
            EvaluationResultRow.workspace_id == workspace_id,
            EvaluationResultRow.workflow_id.in_(ids),
            WorkflowEvaluationRow.status == "completed",
        )
        .order_by(EvaluationResultRow.id)
    )


def _run(row: Any) -> CaseRun:
    verdict = Verdict.model_validate(row.verdict) if row.verdict else None
    judge = verdict.score if verdict else None
    trajectory = cast("float | None", row.trajectory)
    items = cast("list[object]", getattr(row, "items", None) or [])
    return CaseRun(
        status=row.status,
        score=row.score,
        judge=judge,
        trajectory=trajectory,
        cost_usd=row.cost_usd,
        judge_cost_usd=verdict.usage.cost_usd if verdict else None,
        run_id=str(row.run_id) if row.run_id else None,
        unmet=unmet_floors(
            [JudgedItem.model_validate(i) for i in items], judge=judge, trajectory=trajectory
        ),
    )


def _versions(
    evaluations: Sequence[_Evaluation], rows: Sequence[_Row], sealed: set[str]
) -> list[VersionRecord]:
    """`evaluations` of one provider, the newest first, and their results, the oldest first."""
    measured: dict[int, _Evaluation] = {}
    for one in evaluations:
        measured.setdefault(one.version, one)
        if one.previous_version is not None:
            measured.setdefault(one.previous_version, one)
    ran: dict[tuple[UUID, str, str], list[_Row]] = {}
    # Every evaluation's runs of a case as it was on a version, to find a reused result in.
    of_case: dict[tuple[int, str, str], dict[UUID, list[_Row]]] = {}
    for row in rows:
        ran.setdefault((row.evaluation_id, row.side, row.case_id), []).append(row)
        if row.run.status != "error":
            key = (row.version, row.case_hash, row.rubric_hash)
            of_case.setdefault(key, {}).setdefault(row.evaluation_id, []).append(row)
    order = [e.id for e in evaluations]
    by_id = {e.id: e for e in evaluations}
    found: list[VersionRecord] = []
    for version, evaluation in sorted(measured.items()):
        side = "new" if evaluation.version == version else "previous"
        cases: list[CaseRuns] = []
        dates: list[datetime] = []
        for case in evaluation.cases:
            runs = ran.get((evaluation.id, side, case.id))
            if not runs:
                reused = of_case.get((version, case.hash, evaluation.rubric_hash), {})
                runs = next((reused[i] for i in order if i in reused), None)
            if not runs:
                continue  # never run on this version: it cannot be, on that version
            dates += [r.at for r in runs]
            # What the gate held these runs against: this evaluation's for the version it is of,
            # else that of the evaluation that ran them as its own version's.
            held = evaluation if side == "new" else None
            if held is None and runs[0].side == "new":
                held = by_id[runs[0].evaluation_id]
            cases.append(
                CaseRuns(
                    case=case.id,
                    case_hash=case.hash,
                    rubric_hash=evaluation.rubric_hash,
                    sealed=case.id in sealed,
                    runs=[r.run for r in runs],
                    before=held.before.get(case.id) if held else None,
                )
            )
        if cases:
            found.append(VersionRecord(version, max(dates), cases))
    return found


async def _subjects(
    session: AsyncSession, workspace_id: UUID, workflow_id: str | None
) -> dict[str, str]:
    """`{id: name}` of the workspace's workflows, or of the one asked for."""
    query = (
        select(Workflow.id, WorkflowVersion.spec["name"].astext)
        .join(
            WorkflowVersion,
            (WorkflowVersion.workspace_id == Workflow.workspace_id)
            & (WorkflowVersion.workflow_id == Workflow.id)
            & (WorkflowVersion.version == Workflow.latest_version),
        )
        .where(Workflow.workspace_id == workspace_id)
    )
    if workflow_id is not None:
        query = query.where(Workflow.id == workflow_id)
    return {key: name or key for key, name in (await session.execute(query)).all()}


async def _gates(session: AsyncSession, workspace_id: UUID, workflow_id: str) -> list[GateRecord]:
    published = await session.execute(
        select(
            WorkflowPublication.version,
            WorkflowPublication.published_at,
            WorkflowPublication.gate,
        ).where(
            WorkflowPublication.workspace_id == workspace_id,
            WorkflowPublication.workflow_id == workflow_id,
        )
    )
    offered = await session.execute(
        select(
            WorkspaceTemplate.version,
            WorkspaceTemplate.published_at,
            WorkspaceTemplate.promoted_at,
            WorkspaceTemplate.gate,
        ).where(
            WorkspaceTemplate.workspace_id == workspace_id,
            WorkspaceTemplate.workflow_id == workflow_id,
        )
    )
    records = [GateRecord(v, "composite", at, gate) for v, at, gate in published.all() if gate]
    records += [
        GateRecord(v, "template", published_at or promoted_at, gate)
        for v, published_at, promoted_at, gate in offered.all()
        if gate
    ]
    return sorted(records, key=lambda r: (r.version, r.at))


async def workflow_histories(
    session: AsyncSession,
    workspace_id: UUID,
    workflow_id: str | None = None,
    provider: str | None = None,
) -> list[WorkflowHistory]:
    """Each workflow of the workspace that has a golden case or a completed evaluation, by name,
    with its versions on one provider: `provider`, or the one of its newest evaluation.

    With `workflow_id`, only that workflow, whether or not it has either, with the floors its runs
    did not reach and its gate records; an unknown one answers `[]`."""
    names = await _subjects(session, workspace_id, workflow_id)
    if not names:
        return []
    case_query = select(
        WorkflowCaseRow.workflow_id,
        WorkflowCaseRow.case_id,
        WorkflowCaseRow.definition["sealed"].label("sealed"),
    ).where(WorkflowCaseRow.workspace_id == workspace_id, WorkflowCaseRow.workflow_id.in_(names))
    cases: dict[str, int] = {}
    sealed: dict[str, set[str]] = {}
    for owner, case_id, is_sealed in (await session.execute(case_query)).all():
        cases[owner] = cases.get(owner, 0) + 1
        if is_sealed:
            sealed.setdefault(owner, set()).add(case_id)

    evaluations: dict[str, list[_Evaluation]] = {}
    for row in (await session.execute(_evaluations(workspace_id, names))).all():
        frozen = [WorkflowCase.model_validate(c) for c in row.cases]
        # Sealed in any of them: a case deleted and added again, unsealed, keeps nothing open.
        sealed.setdefault(row.workflow_id, set()).update(c.id for c in frozen if c.sealed)
        evaluations.setdefault(row.workflow_id, []).append(
            _Evaluation(
                id=row.id,
                version=row.version,
                previous_version=row.previous_version,
                provider=row.provider,
                rubric_hash=Rubric.model_validate(row.rubric).hash if row.rubric else "",
                cases=frozen,
                before={
                    case: Score.model_validate(score)
                    for case, score in row.before.items()
                    if score is not None and row.previous_version != row.version
                },
            )
        )

    rows: dict[str, list[_Row]] = {}
    query = _results(workspace_id, names, detail=workflow_id is not None)
    for row in (await session.execute(query)).all():
        rows.setdefault(row.workflow_id, []).append(
            _Row(
                evaluation_id=row.evaluation_id,
                version=row.version,
                side=row.side,
                case_id=row.case_id,
                case_hash=row.case_hash,
                rubric_hash=row.rubric_hash,
                provider=row.provider,
                at=row.created_at,
                run=_run(row),
            )
        )
    gates = await _gates(session, workspace_id, workflow_id) if workflow_id else []

    found: list[WorkflowHistory] = []
    for key, name in sorted(names.items(), key=lambda item: (item[1].casefold(), item[0])):
        of_workflow = evaluations.get(key, [])
        if workflow_id is None and not of_workflow and not cases.get(key):
            continue
        providers = cast("list[Provider]", list(dict.fromkeys(e.provider for e in of_workflow)))
        chosen = provider if provider in providers else (providers[0] if providers else None)
        versions = _versions(
            [e for e in of_workflow if e.provider == chosen],
            [r for r in rows.get(key, []) if r.provider == chosen],
            sealed.get(key, set()),
        )
        found.append(
            WorkflowHistory(
                workflow_id=key,
                name=name,
                cases=cases.get(key, 0),
                providers=providers,
                provider=chosen,
                versions=versions,
                gates=gates,
            )
        )
    return found
