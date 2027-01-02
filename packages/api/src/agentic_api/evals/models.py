"""What the Evals page reads (17.4). The figures are computed by `agentic_engine.golden.figures`;
a figure that could not be made is null, never 0."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from agentic_api.workflows.evaluation_models import (
    CaseResultStatus,
    GateState,
    UnmetFloorOut,
)
from agentic_runtime import Provider

type EvalKind = Literal["workflow", "template"]
type Compared = Literal["first", "same", "cases_changed", "rubric_changed"]


class EvalFiguresOut(BaseModel):
    passing: int
    total: int
    not_judged: int
    score: float | None = Field(description="Mean output score of the cases that could be judged.")
    judge: float | None
    trajectory: float | None
    cost_per_passing_case: float | None = Field(
        description="Each case's mean run cost, added up, over the cases that passed. Null when "
        "no case passed or no run has a price."
    )
    cost_partial: bool = Field(description="Some run had no price: the cost is a lower bound.")
    judge_cost_usd: float | None = Field(description="The judge's calls, apart from the runs'.")


class EvalRunOut(BaseModel):
    status: CaseResultStatus
    score: float | None = None
    run_id: str | None = None


class EvalCaseOut(BaseModel):
    """A case of one version. A sealed case has its name, result and runs only."""

    case: str
    sealed: bool
    status: CaseResultStatus
    score: float | None = None
    judge: float | None = None
    trajectory: float | None = None
    cost_usd: float | None = Field(
        default=None, description="The mean cost of a run of the case that could be judged."
    )
    cost_partial: bool = False
    runs: list[EvalRunOut] = Field(
        default_factory=list[EvalRunOut], description="Empty for a built-in template."
    )
    unmet: list[UnmetFloorOut] = Field(default_factory=list[UnmetFloorOut])
    accepted: str | None = Field(
        default=None, description="Why a person accepted that the case got worse (built-in)."
    )


class EvalPublicationOut(BaseModel):
    """How a version was published or offered as a template."""

    target: Literal["composite", "template"]
    state: GateState
    cases: int
    passed: int
    override_reason: str | None = None
    at: datetime


class EvalVersionOut(BaseModel):
    """A version of a team workflow, or one recording of a built-in template."""

    key: str = Field(description="The version number, or the recording's time.")
    version: int | None = Field(description="Null for a built-in template.")
    evaluated_at: datetime
    commit: str | None = None
    model: str | None = None
    compared: Compared = Field(
        description="Whether its figures say something about those of the version before."
    )
    same_workflow: bool = Field(
        default=False, description="A built-in template's workflow did not change since."
    )
    score_change: float | None = Field(default=None, description="Only when comparable.")
    cost_change: float | None = Field(
        default=None, description="Of the cost per passing case; only when comparable."
    )
    figures: EvalFiguresOut


class EvalVersionDetailOut(EvalVersionOut):
    cases: list[EvalCaseOut]
    publications: list[EvalPublicationOut] = Field(default_factory=list[EvalPublicationOut])


class EvalSubjectOut(BaseModel):
    kind: EvalKind
    id: str
    name: str
    cases: int = Field(description="The golden cases it has now.")
    provider: Provider | None = None
    latest: EvalVersionOut | None = Field(default=None, description="Null: not evaluated.")


class EvalListOut(BaseModel):
    items: list[EvalSubjectOut]


class EvalDetailOut(BaseModel):
    kind: EvalKind
    id: str
    name: str
    cases: int
    providers: list[Provider] = Field(description="Those with results, the newest first.")
    provider: Provider | None = Field(description="The one the versions are of.")
    versions: list[EvalVersionDetailOut] = Field(description="The oldest first.")
