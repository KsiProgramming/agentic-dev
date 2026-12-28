"""The golden cases, evaluations and publishing gate of a stored workflow (17.3).

A sealed case is cut down in one place, `evaluation_shown`: every response goes through it, so
nothing it expects, no failed check and no reason of the judge leaves the API."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agentic_engine.golden import ExpectedFinding
from agentic_runtime import Provider

GateState = Literal["not_evaluated", "passed", "no_worse", "override"]
GateCode = Literal["not_evaluated", "evaluation_incomplete", "scored_worse"]
PublishTarget = Literal["composite", "template"]
EvaluationStatus = Literal["queued", "running", "waiting", "completed", "failed", "cancelled"]
CaseResultStatus = Literal["passed", "failed", "error"]


class GateRecordOut(BaseModel):
    """What the gate said when a version was published or offered (17.3)."""

    state: GateState
    cases: int = Field(description="The workflow's golden cases then.")
    passed: int = Field(description="Those that passed.")
    previous_version: int | None = None
    evaluation_id: UUID | None = None
    override_reason: str | None = Field(
        default=None, description="Why a person published a version the gate refused."
    )


class GateOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(
        min_length=1,
        max_length=500,
        description="Why the version is published although the gate refuses it. Kept in the "
        "audit log and shown on the version.",
    )


class UnmetFloorOut(BaseModel):
    check: Literal["min_judge", "min_trajectory"]
    floor: float
    score: float


class ScoreOut(BaseModel):
    status: CaseResultStatus
    score: float | None = None
    run_id: UUID | None = None
    unmet: list[UnmetFloorOut] = Field(
        default_factory=list[UnmetFloorOut],
        description="The floors the run did not reach. Empty for a sealed case.",
    )


class GateCaseOut(BaseModel):
    """What the gate says of one case."""

    case: str
    sealed: bool
    verdict: Literal["ok", "worse", "not_judged", "not_run"]
    before: ScoreOut | None = Field(default=None, description="On the previous version.")
    after: ScoreOut | None = Field(default=None, description="On this version.")


class CaseItemOut(BaseModel):
    """One check of a case on a run."""

    what: str
    held: bool
    reason: str = ""


class CaseResultOut(BaseModel):
    """One run of one case. A sealed case's has its name, result and run only."""

    case: str
    version: int
    side: Literal["previous", "new"]
    attempt: int
    status: CaseResultStatus
    score: float | None = None
    run_id: UUID | None = None
    items: list[CaseItemOut] | None = Field(default=None, description="Unset for a sealed case.")
    error: str | None = Field(default=None, description="Unset for a sealed case.")
    judge_score: float | None = None
    judge_reasons: dict[str, str] | None = Field(default=None, description="Unset when sealed.")
    cost_usd: float | None = None


class CaseOut(BaseModel):
    id: str
    sealed: bool
    definition: dict[str, JsonValue] | None = Field(
        default=None,
        description="The case as saved (`WorkflowCase`); unset for a sealed case, whose "
        "expectations are never returned.",
    )
    last_result: CaseResultOut | None = None
    created_at: datetime
    updated_at: datetime


class CasesResponse(BaseModel):
    items: list[CaseOut]
    max_cases: int


class CaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case: dict[str, JsonValue] = Field(
        description="A golden case as a JSON object (`WorkflowCase`): `id`, `repo`, `sha`, "
        "`input`, `expect`, `budget_usd`, `timeout_s` and what else it sets."
    )
    sealed: bool | None = Field(
        default=None, description="Chooses `sealed` over the file's. A sealed case stays sealed."
    )


class CaseProblemDetail(BaseModel):
    """The `detail` of a refused case."""

    code: Literal[
        "invalid_case",
        "case_does_not_fit",
        "case_exists",
        "case_limit",
        "case_sealed",
        "run_not_usable",
    ]
    message: str
    problems: list[str] = Field(default_factory=list[str])


class RubricOut(BaseModel):
    rubric: dict[str, JsonValue] | None = Field(description="`Rubric`, or null when none.")
    updated_at: datetime | None = None


class RubricRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rubric: dict[str, JsonValue] = Field(
        description="3 to 5 `criteria`, each with an `id`, a `question` and four `levels`."
    )


class StartEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    target: PublishTarget
    provider: Provider | None = Field(default=None, description="Default: the workspace's.")
    copilot_connection_id: UUID | None = Field(
        default=None, description="With `provider` `copilot`; default: the only usable one."
    )


class CurrentCaseOut(BaseModel):
    case: str
    side: Literal["previous", "new"]
    run_id: UUID


class EvaluationOut(BaseModel):
    id: UUID
    version: int
    previous_version: int | None
    target: PublishTarget
    provider: Provider
    status: EvaluationStatus
    failure: str | None = None
    cancel_requested: bool
    cases: int
    done: int = Field(description="The case runs stored so far.")
    planned: int = Field(description="The case runs known to be needed so far.")
    current: CurrentCaseOut | None = None
    results: list[CaseResultOut]
    created_at: datetime
    finished_at: datetime | None = None


class CaseChangeOut(BaseModel):
    action: Literal[
        "workflow.case_added",
        "workflow.case_replaced",
        "workflow.case_deleted",
        "workflow.rubric_changed",
    ]
    case: str | None = None
    at: datetime


class PlannedRunsOut(BaseModel):
    """What "Run cases" would run before any case is found worse; each worse case adds up to two
    runs."""

    runs: int
    cost_limit_usd: float
    reused: int = Field(description="Cases whose previous result is still usable.")


class GateOut(BaseModel):
    """Whether `version` may be published to `target` now, and what a person can do."""

    version: int
    target: PublishTarget
    previous_version: int | None
    cases: int
    allowed: bool
    code: GateCode | None = Field(default=None, description="Why it is refused, when it is.")
    overridable: bool
    state: GateState | None = Field(
        default=None,
        description="What a publication now would be recorded as; unset when it is refused.",
    )
    results: list[GateCaseOut]
    evaluation: EvaluationOut | None = Field(
        default=None, description="The latest evaluation of this version."
    )
    changes: list[CaseChangeOut] = Field(
        description="Case and rubric changes since the last publication."
    )
    planned: PlannedRunsOut


class GateRefusedDetail(BaseModel):
    """The `detail` of a publication the gate refuses."""

    code: GateCode
    message: str
    cases: list[GateCaseOut]
    overridable: bool


class HeldVersionOut(BaseModel):
    """A highly rated version the gate keeps from replacing the offered template."""

    version: int
    code: GateCode


class CaseFromRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID


class CaseProposalOut(BaseModel):
    """A case proposed from a run. What the run produced is beside it, not in what it expects."""

    case: dict[str, JsonValue]
    found_files: list[str] = Field(description="The files the run added or changed.")
    found_findings: list[ExpectedFinding] = Field(description="The findings the run reported.")
