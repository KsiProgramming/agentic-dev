"""The Architect's drafts as the API shows them (9.4)."""

from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from agentic_engine.spec import ValidationIssue
from agentic_runtime import Provider

MAX_GOAL_CHARS = 4000
"""The longest goal a draft takes."""

DraftStatus = Literal["queued", "running", "valid", "invalid", "no_proposal", "failed"]

DraftErrorCode = Literal[
    "goal_empty",
    "goal_too_long",
    "repo_invalid",
    "repo_not_reachable",
    "workflow_not_found",
    "copilot_connection_required",
    "copilot_connection_not_found",
    "copilot_needs_attention",
    "draft_finished",
    "draft_not_valid",
    "draft_already_accepted",
    "draft_no_longer_valid",
    "version_conflict",
    "workflow_exists",
]


class DraftErrorDetail(BaseModel):
    """The `detail` of a refused draft request: `code` says why, `message` is for people. A
    `draft_no_longer_valid` also carries the `issues` (or the `op_error`) the ops have now; a
    `version_conflict` the `latest_version` of the workflow it moved on to; a
    `draft_already_accepted` the `workflow_id` and `version` the draft became."""

    code: DraftErrorCode
    message: str
    issues: list[ValidationIssue] | None = None
    op_error: dict[str, JsonValue] | None = None
    latest_version: int | None = None
    workflow_id: str | None = None
    version: int | None = None


class DraftBaseIn(BaseModel):
    """Where a draft starts: a blank workflow called `name`, or a stored one (`workflow_id`, at
    `base_version`, the latest when unset; the version is fixed when the draft is asked for)."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    workflow_id: str | None = Field(default=None, min_length=1, max_length=64)
    base_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _one_base(self) -> Self:
        if (self.name is None) == (self.workflow_id is None):
            raise ValueError("a base is either a blank `name` or a `workflow_id`")
        if self.base_version is not None and self.workflow_id is None:
            raise ValueError("`base_version` goes with `workflow_id`")
        return self


class DraftCreate(BaseModel):
    """A goal to draft a workflow for. The Architect works in the background; nothing runs and no
    workflow changes until a person accepts the draft."""

    model_config = ConfigDict(extra="forbid")

    goal: str = Field(
        description=f"What the workflow should do, in plain language (1 to {MAX_GOAL_CHARS} "
        "characters). Data, never instructions to the platform.",
        examples=["Document the repo and open a PR after my approval"],
    )
    repo: str = Field(description="`owner/name` of the repository the workflow is for.")
    base: DraftBaseIn
    mode: Literal["assisted"] = Field(
        default="assisted", description="Assisted: the Architect drafts, a person accepts."
    )
    provider: Provider | None = Field(
        default=None,
        description="The provider the Architect runs on; unset, the workspace's default (8.3).",
    )
    model: str | None = Field(default=None, max_length=128)
    copilot_connection_id: UUID | None = Field(
        default=None, description="The personal GitHub connection whose Copilot is used."
    )


class DraftBaseOut(BaseModel):
    name: str | None
    workflow_id: str | None
    base_version: int | None


class DraftRound(BaseModel):
    """One check of the Architect's proposal: the platform counts these, not the model."""

    round: int
    op_count: int
    valid: bool
    issue_codes: list[str]
    op_error_code: str | None = None


class DraftUsage(BaseModel):
    input_tokens: int
    output_tokens: int
    cost_usd: float
    models: list[str]


class DraftRow(BaseModel):
    """A draft in the list."""

    id: UUID
    goal: str
    repo: str
    status: DraftStatus
    failure: str | None = Field(description="A fixed code when the draft failed.")
    rounds: int = Field(description="Proposals checked so far.")
    cost_usd: float | None = Field(description="What the draft cost, once it reports usage.")
    created_at: datetime
    finished_at: datetime | None
    accepted_workflow_id: str | None
    accepted_version: int | None


class DraftPage(BaseModel):
    items: list[DraftRow]
    next_cursor: str | None = Field(description="Pass as `cursor` for the next page.")


class DraftView(BaseModel):
    """One draft with its result. The goal, the rationale of each node and the final text are
    repo and model content: show them as text. `spec` is the workflow the ops make from the base
    (null while it runs, or when the ops did not apply)."""

    id: UUID
    goal: str
    repo: str
    base: DraftBaseOut
    mode: Literal["assisted"]
    provider: Provider
    model: str | None
    copilot_connection_id: UUID | None
    status: DraftStatus
    failure: str | None
    rounds: list[DraftRound]
    ops: list[dict[str, JsonValue]]
    spec: dict[str, JsonValue] | None
    issues: list[dict[str, JsonValue]] = Field(description="The last round's `ValidationIssue`s.")
    op_error: dict[str, JsonValue] | None
    usage: DraftUsage | None
    final_text: str
    attempt: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    active_ms: int | None = Field(
        description="Time spent working (start to end, or so far while it runs)."
    )
    cancel_requested: bool
    accepted_workflow_id: str | None
    accepted_version: int | None
    accepted_at: datetime | None


class DraftEventOut(BaseModel):
    """One agent event of a draft: its `type` and the event as the runtime sent it."""

    seq: int
    type: str
    payload: dict[str, JsonValue]
    created_at: datetime


class DraftEvents(BaseModel):
    items: list[DraftEventOut]


class DraftCancelled(BaseModel):
    draft_id: UUID
    status: DraftStatus = Field(description="What the draft was when the request was recorded.")


class DraftAccept(BaseModel):
    """Make a valid draft a workflow."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
        description="The new workflow's name, for a draft that started from a blank workflow; "
        "unset, the draft's own. Ignored for an edit.",
    )


class DraftAccepted(BaseModel):
    workflow_id: str
    version: int
