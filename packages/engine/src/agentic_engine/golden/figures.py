"""A version's score and cost on its golden cases (17.4), pure: one definition for a team
workflow's stored evaluations and a built-in template's recordings.

A case's result is the `typical` one of its runs, as the publishing gate takes it. The cost per
passing case is each case's mean run cost, added up (failed cases included), divided by the cases
that passed: the gate's extra runs of a worse case are its own cost, not the template's. A run
that could not be judged counts in no score and no cost, and a figure that could not be made is
`None`, never 0."""

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict

from agentic_engine.golden.gate import Score, UnmetFloor, confirmed, is_worse, typical
from agentic_engine.golden.judge import CaseStatus

type Comparison = Literal["same", "cases_changed", "rubric_changed"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CaseRun(_Model):
    """One run of one case."""

    status: CaseStatus
    score: float | None = None
    judge: float | None = None
    trajectory: float | None = None
    cost_usd: float | None = None
    judge_cost_usd: float | None = None
    run_id: str | None = None
    unmet: list[UnmetFloor] = []


class CaseRuns(_Model):
    """A case of one version and its runs. `case_hash` and `rubric_hash` say what it was judged
    as."""

    case: str
    case_hash: str = ""
    rubric_hash: str = ""
    sealed: bool = False
    runs: list[CaseRun] = []
    before: Score | None = None
    """The result the gate held these runs against, when it compared them with an earlier
    version."""


class CaseFigures(_Model):
    case: str
    sealed: bool
    status: CaseStatus
    """Of the typical run."""
    score: float | None
    judge: float | None
    trajectory: float | None
    cost_usd: float | None
    """The mean cost of a run of the case that could be judged."""
    cost_partial: bool
    """Some run had no price: `cost_usd` is a lower bound."""
    unmet: list[UnmetFloor] = []
    runs: list[CaseRun] = []


class VersionFigures(_Model):
    passing: int
    total: int
    not_judged: int
    score: float | None
    judge: float | None
    trajectory: float | None
    cost_per_passing_case: float | None
    """`None` when no case passed or no run has a price."""
    cost_partial: bool
    judge_cost_usd: float | None
    """The judge's calls, never added to the cost of the runs."""
    cases: list[CaseFigures] = []


def _mean(values: Sequence[float | None]) -> float | None:
    found = [v for v in values if v is not None]
    return sum(found) / len(found) if found else None


def _case_figures(case: CaseRuns) -> CaseFigures | None:
    scores = [
        Score(status=r.status, score=r.score, run_id=r.run_id, unmet=r.unmet) for r in case.runs
    ]
    shown = scores
    # As the gate shows a case it confirmed worse: the typical one of the worse runs.
    if case.before is not None and scores and confirmed(case.before, scores) == "yes":
        shown = [s for s in scores if is_worse(case.before, s)]
    middle = typical(shown)
    if middle is None:
        return None
    run = next(r for r, s in zip(case.runs, scores, strict=True) if s is middle)
    judged = [r for r in case.runs if r.status != "error"]
    priced = [r.cost_usd for r in judged if r.cost_usd is not None]
    return CaseFigures(
        case=case.case,
        sealed=case.sealed,
        status=run.status,
        score=run.score,
        judge=run.judge,
        trajectory=run.trajectory,
        # An unpriced run adds nothing, so the mean stays a lower bound.
        cost_usd=sum(priced) / len(judged) if priced else None,
        cost_partial=len(priced) < len(judged),
        unmet=run.unmet,
        runs=case.runs,
    )


def version_figures(cases: Sequence[CaseRuns]) -> VersionFigures:
    """The figures of a version from the runs of its cases. A case with no run is left out."""
    found = [f for c in cases if (f := _case_figures(c)) is not None]
    judged = [c for c in found if c.status != "error"]
    passing = sum(c.status == "passed" for c in found)
    costs = [c.cost_usd for c in judged if c.cost_usd is not None]
    judge_costs = [r.judge_cost_usd for c in found for r in c.runs if r.judge_cost_usd is not None]
    return VersionFigures(
        passing=passing,
        total=len(found),
        not_judged=len(found) - len(judged),
        score=_mean([c.score for c in judged]),
        # A sealed case's judge and trajectory scores are not told, and a mean would give them
        # away.
        judge=_mean([c.judge for c in judged if not c.sealed]),
        trajectory=_mean([c.trajectory for c in judged if not c.sealed]),
        cost_per_passing_case=sum(costs) / passing if passing and costs else None,
        cost_partial=any(c.cost_partial or c.cost_usd is None for c in judged),
        judge_cost_usd=sum(judge_costs) if judge_costs else None,
        cases=found,
    )


def comparable(before: Sequence[CaseRuns], after: Sequence[CaseRuns]) -> Comparison:
    """Whether two versions' figures say something about each other: the same cases, judged as
    the same, under the same rubric."""
    if {(c.case, c.case_hash) for c in before} != {(c.case, c.case_hash) for c in after}:
        return "cases_changed"
    if {c.rubric_hash for c in before} != {c.rubric_hash for c in after}:
        return "rubric_changed"
    return "same"
