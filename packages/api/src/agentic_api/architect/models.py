"""The Architect's drafts as the API shows them (9.4)."""

from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from agentic_api.spec_files import RunSpecFile, SpecFileSource
from agentic_api.workspaces.models import budget_field
from agentic_engine.estimate import Estimate
from agentic_engine.spec import ValidationIssue
from agentic_runtime import Provider

MAX_GOAL_CHARS = 4000
"""The longest goal a draft takes."""

MAX_MESSAGE_CHARS = 4000
"""The longest message a chat turn takes."""

MAX_GOAL_FILE_BYTES = 64 * 1024
"""The largest goal file a draft or a chat turn takes (9.11), as UTF-8: the whole text reaches the
Architect, so nothing is cut."""

DraftStatus = Literal["queued", "running", "valid", "invalid", "no_proposal", "answered", "failed"]
DraftKind = Literal["goal", "message"]
DraftMode = Literal["manual", "assisted", "autonomous"]
ThreadMode = Literal["manual", "assisted"]
LaunchReason = Literal["not_from_template", "unpriced", "over_budget", "needs_input", "run_refused"]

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
    "message_empty",
    "message_too_long",
    "pending_ops_invalid",
    "turn_in_progress",
    "thread_other_workflow",
    "decision_recorded",
    "no_proposal",
    "autonomous_disabled",
    "autonomous_needs_new_base",
    "autonomous_needs_budget",
    "spec_file_invalid",
    "goal_file_too_large",
    "path_invalid",
    "path_not_found",
    "not_a_file",
    "github_not_connected",
    "no_goal_file",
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
    pending_ops: list[dict[str, JsonValue]] | None = Field(
        default=None,
        max_length=200,
        description="The unsaved edits on the canvas (9.5), as graph ops on that version; the "
        "Architect starts from the workflow with them applied. Only with `workflow_id`.",
    )

    @model_validator(mode="after")
    def _one_base(self) -> Self:
        if (self.name is None) == (self.workflow_id is None):
            raise ValueError("a base is either a blank `name` or a `workflow_id`")
        if self.base_version is not None and self.workflow_id is None:
            raise ValueError("`base_version` goes with `workflow_id`")
        if self.pending_ops is not None and self.workflow_id is None:
            raise ValueError("`pending_ops` go with `workflow_id`")
        return self


class DraftCreate(BaseModel):
    """A goal to draft a workflow for. The Architect works in the background; nothing runs and no
    workflow changes until a person accepts the draft."""

    model_config = ConfigDict(extra="forbid")

    goal: str = Field(
        default="",
        description=f"What the workflow should do, in plain language (1 to {MAX_GOAL_CHARS} "
        "characters). Data, never instructions to the platform. Optional with a `goal_file`: "
        "then a short line saying what to do with it.",
        examples=["Document the repo and open a PR after my approval"],
    )
    goal_file: SpecFileSource | None = Field(
        default=None,
        description="A Markdown file that is the goal (9.11): uploaded, or a path read from "
        f"`repo` at its default branch. At most {MAX_GOAL_FILE_BYTES // 1024} KB. It is data, "
        "never instructions to the platform; each node of the draft cites the sections it "
        "serves.",
    )
    repo: str = Field(description="`owner/name` of the repository the workflow is for.")
    base: DraftBaseIn
    mode: DraftMode = Field(
        default="assisted",
        description="`assisted`: the Architect drafts, a person accepts. `autonomous` (9.7): a "
        "valid draft built on a template, with a priced estimate within `budget_usd`, starts its "
        "run with no one accepting it; the workspace must allow it (`allow_autonomous`), the "
        "base must be a new workflow, and there must be a budget. Write gates still apply. "
        "`manual`: stored like `assisted`; it matters on a thread.",
    )
    budget_usd: float | None = budget_field(
        "The budget of an Autonomous draft's run, its hard stop; unset, the workspace's budget "
        "applies. Ignored in the other modes."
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


class GoalSection(BaseModel):
    """One numbered section of a goal file (9.11): the id (`§2.1`) a node's rationale cites."""

    id: str
    level: int
    title: str = Field(description="The heading's text, cut at 120 characters. Show it as text.")
    start_line: int
    end_line: int


class GoalFileText(BaseModel):
    """A draft's goal file with its text (9.11). The text is a person's file: show it as text or
    sanitised Markdown."""

    file: RunSpecFile
    text: str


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
    thread_id: UUID
    kind: DraftKind
    goal_file: RunSpecFile | None = Field(
        default=None, description="The goal file the draft was asked for (9.11), without its text."
    )


class DraftPage(BaseModel):
    items: list[DraftRow]
    next_cursor: str | None = Field(description="Pass as `cursor` for the next page.")


class DraftBasedWorkflow(BaseModel):
    """The stored workflow version a workspace template is (9.9)."""

    id: str
    version: int


class DraftBasedOn(BaseModel):
    """The template a draft started from (9.6), with the options it was built with."""

    template_id: str = Field(description="`workspace:<workflow id>` for a workspace template.")
    template_name: str | None = Field(
        description="The template's name (a workspace template's is its workflow's); null when "
        "a built-in template is not available any more."
    )
    parameters: dict[str, JsonValue]
    workflow: DraftBasedWorkflow | None = Field(
        default=None,
        description="For a workspace template (9.9), the workflow and version the draft started "
        "from: accepting it makes version 1 of the new workflow from that version's spec, even "
        "if the template is withdrawn by then. `null` for a built-in template.",
    )


class DraftLaunch(BaseModel):
    """What the Autonomous hand-off decided (9.7). `reason` says why the run did not start."""

    started: bool
    reason: LaunchReason | None = None


class DraftRunRef(BaseModel):
    id: UUID


class DraftView(BaseModel):
    """One draft with its result. The goal, the rationale of each node and the final text are
    repo and model content: show them as text. `spec` is the workflow the ops make from the base
    (null while it runs, or when the ops did not apply)."""

    id: UUID
    goal: str
    repo: str
    base: DraftBaseOut
    mode: DraftMode
    budget_usd: float | None = Field(
        description="The budget an Autonomous draft's run gets; null in the other modes."
    )
    launch: DraftLaunch | None = Field(
        description="Autonomous mode: whether the draft started its run, and if not why. Null "
        "before the hand-off has decided, and in the other modes."
    )
    run: DraftRunRef | None = Field(description="The run the draft started, once it has.")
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
    thread_id: UUID = Field(description="The conversation this turn belongs to (9.5).")
    kind: DraftKind = Field(
        description="`goal` for a draft asked for with `POST /architect/drafts`, `message` for a "
        "chat turn; the person's text is in `goal` either way."
    )
    pending_ops: list[dict[str, JsonValue]] | None = Field(
        description="The unsaved edits the turn's base included."
    )
    decision: "DecisionView | None" = Field(
        description="What the person did with the proposal, once recorded."
    )
    based_on: DraftBasedOn | None = Field(
        description="The template the draft started from; null when it was built from primitives."
    )
    estimate: Estimate | None = Field(
        description="The platform's estimate of the valid draft: agents, cost and active time per "
        "run, and what it rests on. Null while the draft is not valid, or when "
        "`estimate_error` is set."
    )
    estimate_before: Estimate | None = Field(
        description="The estimate of the workflow the draft edits as it stands, so a proposal "
        "can say what it adds; null for a draft from a blank workflow."
    )
    estimate_error: Literal["estimate_failed"] | None = Field(
        description="Set when a valid draft's estimate could not be worked out."
    )
    goal_file: RunSpecFile | None = Field(
        default=None,
        description="The goal file this draft (or chat turn) was given (9.11), without its text: "
        "read it with `GET /architect/drafts/{id}/goal-file`.",
    )
    outline: list[GoalSection] = Field(
        default_factory=list[GoalSection],
        description="The numbered sections of `goal_file`; a node's rationale cites them as `§n`.",
    )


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


# --- threads and chat turns (9.5) ----------------------------------------------------------------


class TurnBaseIn(BaseModel):
    """What a chat turn starts from: the version of the workflow on the canvas plus its unsaved
    edits, as ops."""

    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(min_length=1, max_length=64)
    base_version: int = Field(ge=1, description="The stored version the canvas shows.")
    pending_ops: list[dict[str, JsonValue]] | None = Field(default=None, max_length=200)


class MessageIn(BaseModel):
    """A message to the Architect on a thread."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(
        description=f"1 to {MAX_MESSAGE_CHARS} characters. Data, never instructions to the "
        "platform.",
        examples=["add a performance reviewer before the PR"],
    )
    goal_file: SpecFileSource | None = Field(
        default=None,
        description="A Markdown file to work from (9.11), as `POST /architect/drafts` takes one; "
        "the latest file attached in a thread stays in effect for the turns after it.",
    )
    base: TurnBaseIn


class ThreadIn(MessageIn):
    """Start a conversation about a workflow with its first message."""

    workflow_id: str = Field(min_length=1, max_length=64)
    repo: str = Field(description="`owner/name` of the repository the workflow is for.")
    provider: Provider | None = None
    model: str | None = Field(default=None, max_length=128)
    copilot_connection_id: UUID | None = None
    mode: DraftMode = Field(
        default="assisted",
        description="`assisted`: the Architect proposes changes. `manual` (9.7): it only "
        "validates and suggests in text, with no proposal. `autonomous` is refused: a "
        "conversation edits a workflow a person approved.",
    )

    @model_validator(mode="after")
    def _same_workflow(self) -> Self:
        if self.workflow_id != self.base.workflow_id:
            raise ValueError("`workflow_id` and `base.workflow_id` must be the same workflow")
        return self


class ThreadRow(BaseModel):
    """A thread in a workflow's list."""

    id: UUID
    workflow_id: str | None
    repo: str
    provider: Provider
    mode: ThreadMode
    first_message: str
    turns: int
    last_status: DraftStatus
    created_at: datetime


class ThreadList(BaseModel):
    items: list[ThreadRow]


class ThreadView(BaseModel):
    """A thread and its turns, oldest first. Messages and answers are model and person content:
    show them as text."""

    id: UUID
    workflow_id: str | None
    repo: str
    provider: Provider
    mode: ThreadMode
    model: str | None
    copilot_connection_id: UUID | None
    created_at: datetime
    turns: list[DraftView]
    goal_file: RunSpecFile | None = Field(
        default=None, description="The goal file in effect: the latest one attached (9.11)."
    )


class DecisionChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(
        min_length=1,
        max_length=200,
        description="The change's id: its kind and node, `add:perf_review`.",
    )
    accepted: bool


class DecisionIn(BaseModel):
    """What the person did with a turn's proposal."""

    model_config = ConfigDict(extra="forbid")

    outcome: Literal["accepted", "partial", "rejected"]
    changes: list[DecisionChange] = Field(max_length=200)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        taken = sum(c.accepted for c in self.changes)
        if self.outcome == "rejected" and taken:
            raise ValueError("a rejected proposal has no accepted change")
        if self.outcome == "accepted" and taken != len(self.changes):
            raise ValueError("an accepted proposal has every change accepted")
        if self.outcome == "partial" and not 0 < taken < len(self.changes):
            raise ValueError("a partial decision accepts some changes and refuses others")
        return self


class DecisionView(BaseModel):
    outcome: Literal["accepted", "partial", "rejected"]
    changes: list[DecisionChange]
    decided_at: datetime | None = None


DraftView.model_rebuild()
