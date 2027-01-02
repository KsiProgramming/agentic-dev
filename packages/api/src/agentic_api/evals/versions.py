"""Both kinds of subject as rows of versions, each compared with the one before (17.4)."""

from collections.abc import Sequence
from typing import cast

from agentic_api.evals.models import EvalFiguresOut, EvalVersionDetailOut
from agentic_api.workflows.evaluation_shown import eval_case_out, eval_publication_out
from agentic_engine.golden import (
    CaseRuns,
    GoldenHistory,
    VersionFigures,
    case_runs,
    comparable,
    same_workflow,
    version_figures,
)
from agentic_runtime import Provider
from agentic_store import WorkflowHistory


def figures_out(figures: VersionFigures) -> EvalFiguresOut:
    return EvalFiguresOut.model_validate(figures.model_dump(exclude={"cases"}))


def _changes(row: EvalVersionDetailOut, before: EvalVersionDetailOut) -> None:
    now, then = row.figures, before.figures
    # A case that could not be judged leaves the two means over different cases.
    if row.compared != "same" or now.not_judged or then.not_judged:
        return
    if now.score is not None and then.score is not None:
        row.score_change = now.score - then.score
    cost, earlier = now.cost_per_passing_case, then.cost_per_passing_case
    # Two lower bounds have no difference.
    if cost is not None and earlier is not None and not (now.cost_partial or then.cost_partial):
        row.cost_change = cost - earlier


def workflow_versions(history: WorkflowHistory) -> list[EvalVersionDetailOut]:
    rows: list[EvalVersionDetailOut] = []
    before: list[CaseRuns] | None = None
    for record in history.versions:
        figures = version_figures(record.cases)
        row = EvalVersionDetailOut(
            key=str(record.version),
            version=record.version,
            evaluated_at=record.evaluated_at,
            compared="first" if before is None else comparable(before, record.cases),
            figures=figures_out(figures),
            cases=[eval_case_out(c) for c in figures.cases],
            publications=[
                out
                for g in history.gates
                if g.version == record.version and (out := eval_publication_out(g)) is not None
            ],
        )
        if rows:
            _changes(row, rows[-1])
        rows.append(row)
        before = record.cases
    return rows


def providers_of(history: GoldenHistory) -> list[Provider]:
    """Those the template was recorded on, the newest recording's first."""
    found = [e.provider for e in reversed(history.entries) if e.provider in ("claude", "copilot")]
    return cast("list[Provider]", list(dict.fromkeys(found)))


def template_versions(
    history: GoldenHistory, provider: Provider | None
) -> list[EvalVersionDetailOut]:
    rows: list[EvalVersionDetailOut] = []
    entries = [e for e in history.entries if e.provider == provider]
    runs: Sequence[CaseRuns] = []
    for number, entry in enumerate(entries):
        before, runs = runs, case_runs(entry)
        figures = version_figures(runs)
        accepted = {c.case: c.accepted for c in entry.cases}
        row = EvalVersionDetailOut(
            key=entry.recorded_at.isoformat(),
            version=None,
            evaluated_at=entry.recorded_at,
            commit=entry.commit,
            model=entry.model,
            compared="first" if number == 0 else comparable(before, runs),
            same_workflow=number > 0 and same_workflow(entries[number - 1], entry),
            figures=figures_out(figures),
            # A recording's run is not in this database.
            cases=[
                eval_case_out(c, accepted=accepted.get(c.case)).model_copy(update={"runs": []})
                for c in figures.cases
            ],
        )
        if rows:
            _changes(row, rows[-1])
        rows.append(row)
    return rows
