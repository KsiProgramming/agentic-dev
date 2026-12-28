from datetime import datetime
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
    computed_field,
    model_validator,
)

from agentic_api.spec_files import RunSpecFile, SpecFileSource
from agentic_api.workspaces.models import budget_field
from agentic_engine.agent import IssueBrief, ReviewBrief
from agentic_engine.artifacts import GateArtifact
from agentic_engine.edit_share import EditCounts
from agentic_engine.events import RunEvent
from agentic_engine.evidence import EvidencePack
from agentic_engine.gate import (
    MAX_CHANGE_COMMENTS,
    MAX_DISMISSED,
    MAX_REVIEW_FILES,
    DismissalErrorCode,
    EditErrorCode,
    FileChange,
    FileEdit,
    GateComment,
    SelectionErrorCode,
    SelectionShown,
    SendBackErrorCode,
)
from agentic_engine.review_gate import ReviewShown
from agentic_engine.spec import (
    MAX_SELECT_ITEMS,
    REPO_TOOL_PREFIXES,
    ValidationIssue,
    WorkflowSpec,
    iter_nodes,
    messages,
    node_tools,
    tool_issues,
)
from agentic_engine.templates import NewRepo, get_template
from agentic_github import repo_full_name
from agentic_runtime import Provider
from agentic_runtime.plans import WritePlan
from agentic_runtime.rules import RuleFiles
from agentic_sandbox import RepoSource


class TemplateRun(BaseModel):
    """A run of a template (`GET /templates`) with its options."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="The template's id, e.g. `generate-docs`.")
    parameters: dict[str, JsonValue] = Field(
        default_factory=dict[str, JsonValue],
        description="The template's options, as its `parameters` schema describes.",
    )

    def build_spec(self) -> WorkflowSpec:
        template = get_template(self.id)
        if template is None:
            raise ValueError(f"unknown template {self.id!r}")
        try:
            return template.build_spec(self.parameters)
        except ValidationError as e:
            reasons = [
                f"parameters.{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
                for err in e.errors()
            ]
            raise ValueError("; ".join(reasons)) from None


class StoredWorkflowRun(BaseModel):
    """A stored workflow (`POST /workflows`) to run, at one of its versions (5.7)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="The workflow's id in the run's workspace.")
    version: int | None = Field(default=None, ge=1, description="Default: the latest.")
    parameters: dict[str, JsonValue] | None = Field(
        default=None,
        description="The values of a published template's parameters (15.2, `GET /templates` → "
        "`parameters`), by key. Only for the version a live published template offers (`409` "
        "`template_not_offered` otherwise; with no `version`, that one). They are checked against "
        "the template's schema (`422`, on the parameter) and applied to the version's spec, which "
        "is the run's spec. Unset: the version runs as it is.",
    )


class PolicyErrorDetail(BaseModel):
    """The `detail` of a run refused because its workflow is above the workspace's run limits, or
    has a budget that cannot be enforced (an agent's model has no price): `errors` names each
    problem (node, limit and value), `message` says it for people. `issues` are the same
    problems with their code, path and node, as `POST /workflows/{id}/validate` gives them."""

    code: Literal["policy_limits"] = "policy_limits"
    message: str
    errors: list[str]
    issues: list[ValidationIssue]


class CreateRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow: WorkflowSpec | None = Field(
        default=None,
        description="The workflow to run. Give this, `template` or `stored_workflow`, only one.",
    )
    template: TemplateRun | None = Field(
        default=None,
        description="A template to build the workflow from. Give this, `workflow` or "
        "`stored_workflow`, only one.",
    )
    stored_workflow: StoredWorkflowRun | None = Field(
        default=None,
        description="A version of a stored workflow of the workspace to run; the run records "
        "it. Give this, `workflow` or `template`, only one.",
    )
    input: str = ""
    copilot_connection_id: UUID | None = Field(
        default=None,
        description="Run on this person's Copilot (8.2): the id of one of the workspace's personal "
        "GitHub connections (`GET /workspaces/{id}/github-user`). Every agent of the run then "
        "uses that person's subscription and nobody else's. Unset: the run is on Claude. "
        "Refused with `422` `copilot_connection_not_found` or `409` `copilot_needs_attention`.",
    )
    provider: Provider | None = Field(
        default=None,
        description="The provider the run's agents use unless a node names its own (8.3): the "
        "New run sheet's choice. It beats the workflow's `provider` and the workspace's default. "
        "Unset: those apply, then Claude. A run on Copilot needs `copilot_connection_id`: "
        "refused with `422` `copilot_connection_required`, naming the agents, without one. A "
        "run a trigger starts stays on Claude.",
    )
    spec_file: SpecFileSource | None = Field(
        default=None,
        description="The Markdown spec file the run is given (7.7), uploaded or read from the "
        "repo, when the workflow's `input` has `kind: \"spec_file\"`; the run's `input` is then "
        "the file's name or path.",
    )
    repo: RepoSource | None = Field(
        default=None,
        description="The repo the run works on, cloned into its sandbox. Needed by `repo.*` "
        "tools, and `github.*` tools need it to be on GitHub (`https://github.com/<owner>/<name>`).",
    )
    new_repo: NewRepo | None = Field(
        default=None,
        description="A repo to create for the run, in the organisation the workspace's GitHub "
        "App is installed on, instead of `repo`. The run first waits for approval to create it "
        "(gate `approve_repo`), creates it (`create_repo`), then runs the workflow on it.",
    )
    workspace_id: UUID | None = Field(
        default=None,
        description="The workspace the run belongs to; its connections are used. Default: the "
        "default workspace.",
    )
    trigger: Literal["manual", "api"] = Field(
        default="api",
        description="Who starts the run: `manual` for a person in the web app, `api` for a "
        "script or another client.",
    )
    budget_usd: float | None = budget_field(
        "USD the run may spend, a hard stop once reached. Unset: the workspace's default budget."
    )

    @model_validator(mode="after")
    def _one_workflow(self) -> Self:
        sources = [self.workflow, self.template, self.stored_workflow]
        if sum(source is not None for source in sources) != 1:
            raise ValueError("give one of `workflow`, `template` and `stored_workflow`")
        if self.template is not None:
            self.workflow = self.template.build_spec()
        return self

    @model_validator(mode="after")
    def _one_repo(self) -> Self:
        if self.repo is not None and self.new_repo is not None:
            raise ValueError("give either `repo` or `new_repo`")
        return self

    @model_validator(mode="after")
    def _spec_fits(self) -> Self:
        if self.workflow is not None:  # A stored workflow is checked once read (`with_spec`).
            self._check_spec()
        return self

    def _check_spec(self) -> None:
        """Every tool is known, and the repo the tools need is given."""
        if issues := tool_issues(self.spec().root):
            raise ValueError("; ".join(messages(issues)))
        for _, node in iter_nodes(self.spec().root):
            tools = node_tools(node)
            repo_tools = [t for t in tools if t.startswith(REPO_TOOL_PREFIXES)]
            if repo_tools and self.repo is None and self.new_repo is None:
                raise ValueError(
                    f"node {node.id!r} uses {', '.join(repo_tools)}, which need a `repo`"
                )
            github_tools = [t for t in tools if t.startswith("github.")]
            if github_tools and self.repo is not None and repo_full_name(self.repo.url) is None:
                raise ValueError(
                    f"node {node.id!r} uses {', '.join(github_tools)}, which need a `repo` on "
                    "GitHub (https://github.com/<owner>/<name>)"
                )

    def spec(self) -> WorkflowSpec:
        """The workflow to run: `workflow`, the one built from `template`, or the stored one
        given to `with_spec`."""
        assert self.workflow is not None, "validated, or read from the stored workflow"
        return self.workflow

    def with_spec(self, spec: WorkflowSpec) -> Self:
        """This request with the stored workflow's `spec` to run, checked as a `workflow` is.
        Raises `ValueError` when it needs a repo the request does not give."""
        request = self.model_copy(update={"workflow": spec})
        request._check_spec()
        return request

    def uses_github(self) -> bool:
        return uses_github(self.spec())


def uses_github(spec: WorkflowSpec) -> bool:
    """Whether a node of `spec` names a `github.*` tool."""
    return any(
        tool.startswith("github.") for _, node in iter_nodes(spec.root) for tool in node_tools(node)
    )


def uses_jira(spec: WorkflowSpec) -> bool:
    """Whether a node of `spec` names a `jira.*` tool (7.2)."""
    return any(
        tool.startswith("jira.") for _, node in iter_nodes(spec.root) for tool in node_tools(node)
    )


class RerunParam(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(
        description="The step's parameter, by its JSON field names, as `setParam` takes it.",
        examples=["instructions"],
    )
    value: JsonValue


class RerunFrom(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: str = Field(description="A top-level step of the run, which it reached.")
    set_params: list[RerunParam] = Field(
        default_factory=list[RerunParam],
        description="Parameters of that step to change for the rerun; no other node changes.",
    )
    use_wip: bool = Field(
        default=False,
        description="Start from the uncommitted work the step left when the run ended in it.",
    )


class RerunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    budget_usd: float | None = budget_field(
        "USD the new run may spend. Unset: the workspace's default budget as it is now."
    )
    from_: RerunFrom | None = Field(
        default=None,
        alias="from",
        description="Rerun from this step (12.4) instead of from the beginning: the steps "
        "before it are neither run nor charged again, and the code is restored as it was "
        "before it.",
    )


class CreateRunResponse(BaseModel):
    run_id: UUID
    status: Literal["queued"] = "queued"
    events_url: str


class AdaptationChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ops: list[int] | None = Field(
        default=None,
        max_length=200,
        description="The indices of the proposal's `ops` to take; unset takes all of them.",
    )


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: str = Field(description="The gate the run is waiting at.")
    decision: Literal["approve", "reject", "changes"]
    comment: str | None = Field(
        default=None,
        max_length=2000,
        description="Why, recorded with the decision; a rejection's becomes the run's reason.",
    )
    comments: list[GateComment] = Field(
        default_factory=list[GateComment],
        max_length=MAX_CHANGE_COMMENTS,
        description="A request for changes (7.8): what to change, each comment on one of the "
        "things the gate showed; at least one, and only with `changes`. The gate completes and "
        "the loop it is in goes round again with them. Refused (`409`) on a gate that takes none "
        "or has taken as many as its `changes_left` allowed.",
    )
    edits: list[FileEdit] = Field(
        default_factory=list[FileEdit],
        max_length=MAX_REVIEW_FILES,
        description="An approval's new text for files of the gate's `changes` (editable ones "
        "only); the gate commits them on the writers' branches before the run goes on.",
    )
    selection: list[str] | None = Field(
        default=None,
        max_length=MAX_SELECT_ITEMS,
        description="A selection gate's approval (6.7): the keys of the items chosen, from its "
        "`select.keys`; required to approve one, refused anywhere else.",
    )
    dismissed: list[str] | None = Field(
        default=None,
        max_length=MAX_DISMISSED,
        description="A review gate's approval (13.6): the `fingerprint`s of the review comments "
        "dismissed, from the gate's `review.comments`; the pull request's notes leave them out. "
        "Refused (`422`) with `dismiss_not_allowed` on a reject or a gate with no review, "
        "`unknown_dismissal` for a fingerprint the gate did not show and `duplicate_dismissal` "
        "for one twice. A request for changes may dismiss too (13.12).",
    )
    adaptation: AdaptationChoice | None = Field(
        default=None,
        description="Accepting a proposal at a checkpoint (9.8): which of its ops to take (all "
        "when unset). Refused (`422`) with `adaptation_decision_invalid` for ops that are not "
        "the proposal's or do not apply together, and (`409`) when the run is no longer on the "
        "revision the proposal was made against.",
    )
    approve_writes: list[str] = Field(
        default_factory=list[str],
        max_length=MAX_DISMISSED,
        description="The optional writes this approval approves, by write id (the `node_id` of a "
        "plan in the gate's `plans` with `optional: true`, 14.5), such as the run record. An "
        "optional write not listed is skipped. Refused (`422`) with `unknown_write`, "
        "`write_not_optional` and `approve_writes_with_reject`.",
    )
    send_back: list[str] | None = Field(
        default=None,
        max_length=MAX_DISMISSED,
        description="A review gate's request for changes (13.12): the `fingerprint`s of the "
        "review comments to send back to the writer, whatever their severity, with `decision` "
        "`changes`. They count on the gate's rounds (`review.rounds_left`): refused (`409`) when "
        "none is left. Refused (`422`) with `send_back_not_allowed` on a gate with no review or "
        "another decision, `unknown_send_back`, `duplicate_send_back` and `send_back_and_dismiss`.",
    )


class AnswerCheckResponse(BaseModel):
    """What "Check now" found (7.9)."""

    run_id: UUID
    found: bool = Field(
        description="True when someone other than the platform has answered on the issue: the "
        "run is queued again and builds on. False: the run keeps waiting."
    )


class FileEditCountsOut(BaseModel):
    """The counts of one file of an approved gate (14.3): lines, never content."""

    path: str
    node_id: str
    attribution: Literal["why", "diff"] = Field(
        description="`why`: the agent's lines come from the line attribution (14.2); `diff`: "
        "counted from the plain diff of the file."
    )
    agent: int
    kept: int
    edited: int
    added: int
    share: float | None


class EditCountsOut(BaseModel):
    """How much of the agent's work people changed at the gates (14.3). `agent` is the lines the
    agent wrote, `kept` those found unchanged in the approved text, `edited` those a person
    rewrote or removed, `added` the lines a person wrote that rewrite none of the agent's.
    `share` is `(edited + added) / (agent + added)`, `null` when that has no lines."""

    gates: int = Field(description="Approved gates counted; each approved pass of a loop counts.")
    gates_unedited: int = Field(description="Of those, approved without changing a line.")
    files: int
    files_skipped: int = Field(
        description="Files without contents (binary, too large), not counted."
    )
    diff_fallback: bool = Field(
        description="Some file's agent lines were counted from the plain diff, as it had no "
        "line attribution."
    )
    agent: int
    kept: int
    edited: int
    added: int
    share: float | None
    by_file: list[FileEditCountsOut] = Field(
        default_factory=list[FileEditCountsOut],
        description="One gate's files; empty in a run's totals.",
    )


def edit_counts_out(counts: EditCounts | dict[str, Any] | None) -> EditCountsOut | None:
    """The API form of the engine's counts (or of the stored JSON)."""
    if counts is None:
        return None
    c = counts if isinstance(counts, EditCounts) else EditCounts.model_validate(counts)
    return EditCountsOut(
        **c.model_dump(exclude={"by_file"}),
        share=c.share,
        by_file=[FileEditCountsOut(**f.model_dump(), share=f.share) for f in c.by_file],
    )


class RunRecordOut(BaseModel):
    """The run's record in the repo (14.5): the setting it was created with and its outcome."""

    enabled: bool = Field(description="Whether the run writes a record (frozen at creation).")
    include_prompts: bool = Field(
        default=False, description="Whether the record holds prompts and approvers' comments."
    )
    status: Literal["pending", "pushed", "skipped", "failed"] | None = Field(
        default=None,
        description="`pending` until the record step ends, then `pushed`, `skipped` or `failed`; "
        "`null` when `enabled` is false.",
    )
    reason: str | None = Field(
        default=None,
        description="Why it was skipped (`not_approved`, `rejected`, `expired`) or the code of "
        "the failure (`push_refused`, `push_failed`, `retries_exhausted`).",
    )
    url: str | None = Field(default=None, description="The `summary.md` on GitHub, when pushed.")
    commit: str | None = Field(default=None, description="The record's commit, when pushed.")


def run_record_out(stored: dict[str, Any] | None) -> RunRecordOut | None:
    """The API form of `runs.run_record`; `None` for runs from before 14.5."""
    if stored is None:
        return None
    enabled = stored.get("enabled") is True
    status = stored.get("status")
    if not enabled:
        status = None
    elif status not in ("pushed", "skipped", "failed"):
        status = "pending"
    return RunRecordOut(
        enabled=enabled,
        include_prompts=stored.get("include_prompts") is True,
        status=status
        if status in ("pushed", "skipped", "failed")
        else "pending"
        if enabled
        else None,
        reason=stored.get("reason"),
        url=stored.get("url"),
        commit=stored.get("commit"),
    )


class ApprovalResponse(BaseModel):
    run_id: UUID
    node_id: str
    decision: Literal["approve", "reject", "changes"]
    status: Literal["queued"] = "queued"
    edited_files: int = Field(
        default=0, description="Files the approval changes: its edits that change a file."
    )
    edit_counts: EditCountsOut | None = Field(
        default=None,
        description="What this approval changed of the agent's lines (14.3); `null` when the "
        "decision is not counted (a reject, or a gate with no editable file).",
    )


class EditErrorDetail(BaseModel):
    """The `detail` of an approval refused because its edits do not fit the files the gate
    showed, or its selection the items it showed (6.7): `code` says how, `path` names the file at
    fault, if one is."""

    code: (
        EditErrorCode
        | SelectionErrorCode
        | DismissalErrorCode
        | SendBackErrorCode
        | Literal["unknown_write", "write_not_optional", "approve_writes_with_reject"]
        | Literal["breaker_decision_invalid"]
        | Literal["adaptation_decision_invalid"]
    )
    message: str
    path: str | None = None


class CancelResponse(BaseModel):
    run_id: UUID
    status: Literal["cancelling"] = Field(
        default="cancelling",
        description="The worker ends the run `cancelled`; its event stream shows when.",
    )


type RunStatus = Literal["queued", "running", "waiting", "completed", "failed", "cancelled"]

type RunTrigger = Literal["manual", "api", "rerun", "jira", "github", "architect", "evaluation"]


class RunEvaluationRef(BaseModel):
    """The golden case an evaluation's run runs (17.3)."""

    workflow_id: str
    evaluation_id: UUID
    version: int
    case: str


class PrReviewRef(BaseModel):
    """The pull request review a follow-up run works from (7.6): references, never the text."""

    pr_url: str = Field(description="The pull request the follow-up pushes to.")
    number: int
    kind: Literal["issue_comment", "review", "review_comment"] = Field(
        description="Where the `@<app> fix this` comment was: in the conversation, a review's "
        "body, or inline on the diff."
    )
    comment_url: str = Field(description="The comment on GitHub; empty if it had no link.")
    author: str = Field(description="The GitHub login of the person who asked.")


class JiraIssueRef(BaseModel):
    """The Jira issue a trigger started the run on (7.3)."""

    site: str = Field(description="The site's host, e.g. `acme.atlassian.net`.")
    key: str
    url: str = Field(description="The issue in Jira: `https://<site>/browse/<key>`.")


class WorkflowRef(BaseModel):
    id: str
    name: str
    version: int | None = Field(
        default=None,
        description="The version of the stored workflow `id` the run was started from (5.7); "
        "`null` for a run of a template or of a spec sent with it.",
    )


class RerunFromRef(BaseModel):
    """Where a rerun from a step (12.4) started: the top-level step `node_id` of `run_id`."""

    run_id: UUID
    node_id: str
    use_wip: bool = Field(
        default=False, description="Whether it started from the uncommitted work that step left."
    )
    edited: list[str] = Field(
        default_factory=list[str],
        description="The parameters of that step changed for the rerun, by path.",
    )


class WaitingForIssue(BaseModel):
    key: str
    url: str


class WaitingFor(BaseModel):
    """What a run paused at a `wait_for` (7.9) waits for: a comment on `issue` made after the
    one the platform posted (`after_comment_id`)."""

    kind: Literal["jira_comment"]
    issue: WaitingForIssue
    after_comment_id: str


class WaitingAdaptation(BaseModel):
    """The Architect's proposal at a checkpoint a run waits for a decision on (9.8)."""

    draft_id: UUID = Field(description="The proposal's id (an Architect draft of the run).")
    change_class: Literal["params", "structural"] = Field(
        validation_alias=AliasChoices("change_class", "class"),
        description="What kind of change the platform decided it is: `params` (applied on its "
        "own, never waits) or `structural` (needs a decision).",
    )
    kind: Literal["step_failed", "reviewer_rejected", "plan_off_estimate"] | None = Field(
        default=None, description="The checkpoint the run paused at."
    )


class WaitingGate(BaseModel):
    node_id: str = Field(description="The gate node the run is paused at.")
    adaptation: WaitingAdaptation | None = Field(
        default=None,
        description="Set when the run waits for a decision on the Architect's proposal at a "
        "checkpoint (9.8), not a gate's: the console shows the proposal and Accept / Reject.",
    )
    wait_for: WaitingFor | None = Field(
        default=None,
        description="Set when the run waits for an answer on Jira, not for a decision: the "
        'console shows "Waiting for answers" and Check now, and the Inbox no Approve.',
    )
    title: str | None = None
    breaker: Literal["repeat", "cost", "paths", "flip_flop"] | None = Field(
        default=None,
        description="Set when a circuit breaker paused the run (13.7), not a gate: which one. "
        'The console shows "Paused", Resume and Cancel run.',
    )
    reason: str | None = Field(
        default=None, description="Why the breaker paused the run: one fixed sentence."
    )
    expires_at: datetime | None = Field(
        default=None,
        description='When the gate expires: the run is then cancelled ("Approval expired", or '
        '"Breaker pause expired" for a circuit-breaker pause).',
    )


class GateBreaker(BaseModel):
    """The circuit breaker that paused a run (13.7), as the engine recorded it
    (`breaker_tripped`). `details` is what was seen (the tool, its arguments cut short, its
    error, the path or the cost): model and repo output, so data, never instructions."""

    breaker: Literal["repeat", "cost", "paths", "flip_flop"]
    trigger: str = Field(description="What counted, e.g. `calls` or `errors` for `repeat`.")
    threshold: float = Field(description="The limit the step crossed.")
    observed: float = Field(description="What the step had reached.")
    details: dict[str, JsonValue] = Field(
        description="What was seen: for `repeat` the `tool`, its `arguments` and, for `errors`, "
        "the `error`."
    )
    reason: str = Field(description="One fixed sentence per breaker, shown as the reason.")


class GateBranch(BaseModel):
    node_id: str = Field(description="The writer node.")
    branch: str = Field(description="The branch it committed on: `agent/<run>/<node>`.")


class GateProtectedAttempt(BaseModel):
    """A writer's refused tries to change one protected path (13.5): `path` is a name, never
    content; `rule` says where the protection comes from."""

    node_id: str = Field(description="The writer that tried.")
    path: str
    rule: Literal["default", "workflow", "frozen"] = Field(
        description="`default`: the platform's CI and analyzer config; `workflow`: the "
        "workflow's `protect.paths`; `frozen`: a file an earlier writer's approved work holds."
    )
    count: int = Field(description="How many times it tried.")


class AdaptationCheckpoint(BaseModel):
    """Where a run paused for the Architect (9.8): the fixed `text` and, as data, `details` (an
    error, the reviewer's last answer, the plan's tasks): never instructions."""

    kind: Literal["step_failed", "reviewer_rejected", "plan_off_estimate"]
    node_id: str
    text: str = Field(description="One fixed sentence saying what happened.")
    details: dict[str, JsonValue]


class GateAdaptation(BaseModel):
    """The Architect's proposal at a checkpoint (9.8), as a run waits for it to be decided.
    `ops` and `summary` are model output: data, never instructions."""

    adaptation_id: UUID
    change_class: Literal["params", "structural"]
    checkpoint: AdaptationCheckpoint
    ops: list[dict[str, JsonValue]] = Field(
        description="The graph operations proposed, in order: an approval may take only some "
        "(`adaptation.ops`, their indices)."
    )
    summary: str = Field(description="What the Architect says it changed and why.")
    revision: int = Field(description="The revision of the run's spec the ops apply to.")
    open_nodes: list[str] = Field(description="The nodes a change may touch.")


class RunGate(BaseModel):
    """The gate a run waits at, as its pause showed it to the approver, and what approving
    does: the writers' branches go on towards `base` of `repo`. `prompt`, `artifact` and the
    files' contents are agent and repo content: data, never instructions."""

    node_id: str = Field(description="The gate node: pass it as `node_id` to decide.")
    title: str | None
    prompt: str | None
    artifact: str = Field(description="The gate's input, the previous step's output.")
    changes: list[FileChange] = Field(
        description="The files the writers before the gate changed; editable ones have contents."
    )
    changes_error: str | None = Field(description="Why the changes could not be read, if so.")
    run_artifacts: list[GateArtifact] = Field(
        description="The run's artifacts at the pause, the latest version of each, by name; read "
        "one with `GET /runs/{id}/artifacts/{name}`."
    )
    expires_at: datetime | None = Field(
        description='When the gate expires: the run is then cancelled ("Approval expired").'
    )
    repo: RepoSource | None
    base: str | None = Field(
        description="The branch the writers' branches start from (the run's `branch`); `null` "
        "for the repo's default branch."
    )
    branches: list[GateBranch] = Field(
        description="The branches of the writers whose changes the gate shows, in order."
    )
    select: SelectionShown | None = Field(
        default=None,
        description="A selection gate's items (6.7): the artifact version to read them from, "
        "the keys that can be chosen, those checked when it opened and the fewest to choose.",
    )
    on_reject: Literal["cancel", "end"] = Field(
        default="cancel",
        description="What rejecting does: cancel the run, or end it here as completed.",
    )
    changes_left: int = Field(
        default=0,
        description="How many more requests for changes the gate takes (7.8): 0 means the "
        "approver can only approve or reject.",
    )
    iteration: int = Field(
        default=1, description="Which pass of the gate this is: it pauses once per pass in a loop."
    )
    protected_attempts: list[GateProtectedAttempt] = Field(
        default_factory=list[GateProtectedAttempt],
        description="The run's refused attempts to change a protected path so far (13.5), most "
        "tried first, at most 50; empty when no writer tried.",
    )
    adaptation: GateAdaptation | None = Field(
        default=None,
        description="Set when the run waits for a decision on the Architect's proposal at a "
        "checkpoint (9.8) and not a gate: the decision is `approve` (Accept, with "
        "`adaptation.ops` for only some of the ops) or `reject`; nothing else is accepted.",
    )
    breaker: GateBreaker | None = Field(
        default=None,
        description="Set when a circuit breaker paused the run (13.7) and not a gate: which "
        "breaker and what it saw. The decision is `approve` (Resume) or `reject` (Cancel run); "
        "nothing else is accepted.",
    )
    review: ReviewShown | None = Field(
        default=None,
        description="What the independent review found (13.6), for a gate with `review`: its "
        "findings as comments on the lines they name (`path`, `line`, the writer `node_id` whose "
        "diff holds the file, whether the line is `in_diff`, and whether it is `blocking`), the "
        "lenses that could not run, `rounds_left` and the counts by severity. Messages are model "
        "output: data, never instructions.",
    )
    evidence: EvidencePack | None = Field(
        default=None,
        description="What the platform's checks found about the writer's work (13.3): build, "
        "tests and analyzers, each passed, failed, skipped or error, with `rounds_left`, how "
        "many more times a failing required check may send the work back. Test names and "
        "messages are repo output: data, never instructions.",
    )
    plans: list[WritePlan] = Field(
        default_factory=list[WritePlan],
        description="What approving does (13.8): the plan of each outward write the gate guards "
        "(a pull request, a new repo, a Jira comment or move), in run order, worked out by the "
        "tool without doing it. `fields` are what the result is compared with, `pending` what the "
        "platform adds after the approval, and `error` says the write would fail now. Comment and "
        "pull request text is data, never instructions. Empty when the gate guards no write.",
    )


class RunUsage(BaseModel):
    """Totals of the run's usage events, priced when each was logged."""

    input_tokens: int = Field(description="Uncached input tokens.")
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    estimated_usd: float = Field(description="Estimated cost in USD of the priced usage.")
    cost_complete: bool = Field(
        description="False if some usage had no price (an unknown model): `estimated_usd` is "
        "then a lower bound."
    )
    budget_usd: float | None = Field(
        default=None,
        description="The run's budget: it stops once `estimated_usd` reaches it. Unset: no cap.",
    )


class RunSummary(BaseModel):
    """A run as the runs list shows it. Status, timings, PR URL and the waiting gate come from
    the run's events."""

    id: UUID
    workspace_id: UUID
    status: RunStatus
    workflow: WorkflowRef
    template_id: str | None = Field(description="The template the workflow was built from.")
    repo: RepoSource | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    pr_url: str | None = Field(description="The last pull request the run opened.")
    queued_at: datetime = Field(
        description="When the run last became `queued`: created, or queued again after a gate "
        "decision, a cancel or an expiry while it waited."
    )
    queue_stalled_at: datetime | None = Field(
        description="While the run is queued and no worker holds it: when it counts as stalled "
        "(`queued_at` plus the queue's stale threshold). Past it, the workers announce it "
        "again; a run still queued then likely has no worker running. `null` otherwise."
    )
    waiting_gate: WaitingGate | None = Field(description="Set while the run waits at a gate.")
    cancel_reason: str | None = Field(
        description="Why a cancelled run was cancelled: `cancelled by user`, or `Approval "
        "expired` when its gate waited past its time to live."
    )
    expired: bool = Field(
        description='True for a run cancelled because its gate expired: shown as "Expired".'
    )
    rerun_of: UUID | None = Field(description="The run this one repeats.")
    rerun_from: RerunFromRef | None = Field(
        default=None,
        description="Set for a rerun from a step of `rerun_of` (12.4): the steps before it were "
        "not run again.",
    )
    trigger: RunTrigger = Field(
        description="What started the run: a person in the web app (`manual`), another client "
        "(`api`), a rerun of `rerun_of` (`rerun`), a Jira trigger (`jira`, 7.3), or a review "
        "comment on the pull request of `rerun_of` (`github`, 7.6), or an Autonomous Architect "
        "draft (`architect`, 9.7: `architect_draft_id`)."
    )
    architect_draft_id: UUID | None = Field(
        default=None,
        description="For `trigger: architect` (9.7): the Architect draft that started the run; "
        "no person reviewed the workflow it made, and every write gate still applies.",
    )
    pr_review: PrReviewRef | None = Field(
        default=None,
        description="For a follow-up (`trigger: github`, 7.6): the pull request and the comment "
        "that started it.",
    )
    jira_issue: JiraIssueRef | None = Field(
        default=None,
        description="The Jira issue a trigger started the run on (7.3); a rerun keeps it.",
    )
    copilot_login: str | None = Field(
        default=None,
        description="The GitHub login whose Copilot subscription the run uses (8.2), as it was "
        "when the run started; `null`: the run is on Claude.",
    )
    provider: Provider = Field(
        description="The provider the run was started on (8.3): its agents' default, from the "
        "run's own choice, the workflow, the workspace or Claude. A node may name its own."
    )
    providers: list[Provider] = Field(
        description="The providers the run's agents use (8.3), fixed when the run was created: "
        "`['claude', 'copilot']` for a run that mixes them."
    )
    branch: str | None = Field(
        description="The branch the run works on: the repo's `ref`, else the default branch of a "
        "repo the run created; `null` when it is the repo's default branch, not known yet."
    )
    usage: RunUsage
    protected_attempts: int = Field(
        default=0,
        description="How many times a writer tried to change a protected path (13.5): each "
        "refused write or commit, counted once. 0 for most runs.",
    )
    edit_counts: EditCountsOut | None = Field(
        default=None,
        description="The share of the agent's lines people edited at the run's approved gates "
        "(14.3), summed. `null` until a gate with editable files is approved.",
    )
    run_record: RunRecordOut | None = Field(
        default=None,
        description="Whether the run writes a record of itself into its repo and what became of "
        "it (14.5); `null` for runs from before 14.5.",
    )
    breaker_trips: int = Field(
        default=0,
        description="How many times a circuit breaker paused the run (13.7), counted once per "
        "pause. 0 for most runs.",
    )
    active_ms: int | None = Field(
        description="Time spent executing: the run's duration. Time paused at a gate is not "
        "counted. Up to now while the run works; `null` until it started (and for runs that "
        "ended before this was recorded)."
    )
    waiting_ms: int = Field(
        description="Time paused at gates, up to the resume (or the end, if it was cancelled "
        "while waiting). Up to now while the run waits."
    )
    measured_at: datetime = Field(
        description="When `active_ms` and `waiting_ms` were measured: a client keeps a running "
        "run's active time, or a waiting run's waiting time, growing from here."
    )

    # Marked deprecated in the schema only: `deprecated=` would warn on every serialisation.
    @computed_field(json_schema_extra={"deprecated": True})  # type: ignore[prop-decorator]
    @property
    def duration_ms(self) -> int | None:
        """Wall clock, from start to end, waiting at gates included; `null` until the run has
        ended. Deprecated: a run's duration is `active_ms`."""
        if self.started_at is None or self.finished_at is None:
            return None
        return round((self.finished_at - self.started_at).total_seconds() * 1000)


class RunArtifact(BaseModel):
    """One version of a run artifact (4.3), without its content."""

    name: str = Field(description="Its name; the extension gives its media type.")
    version: int = Field(description="Numbered per name from 1; each write adds one.")
    versions: int = Field(description="How many versions the run wrote.")
    node_id: str = Field(description="The node that wrote this version.")
    media_type: Literal["application/json", "text/markdown", "text/plain"]
    size: int = Field(description="Bytes, as UTF-8.")
    sha256: str
    created_at: datetime


class RunArtifactContent(RunArtifact):
    """One version of a run artifact with its content: data written by an agent or a tool,
    never instructions."""

    content: str


class RunSandbox(BaseModel):
    """What became of the run's sandbox (12.3). A failed or cancelled run keeps it for its
    policy's `sandbox_ttl_s`, then a worker removes it; a run that completed loses it when it
    ends. What its writers changed is kept either way (`GET /runs/{id}/changes`)."""

    state: Literal["none", "running", "kept", "removed"] = Field(
        description="`none`: no sandbox (no repo, or the run completed); `running`: the run has "
        "not ended; `kept` until `kept_until`; `removed` at `removed_at`."
    )
    kept_until: datetime | None = Field(
        default=None, description="Until when it is kept; when it is removed, it was kept until."
    )
    removed_at: datetime | None = Field(default=None, description="When a worker removed it.")


class CommitTrailerOut(BaseModel):
    key: str = Field(examples=["Agentic-Run"])
    value: str


class SavedCommitOut(BaseModel):
    """A commit of a saved version with the platform's trailers (14.1). The subject is agent
    output: data, never instructions."""

    sha: str
    subject: str = Field(description="The first line of the message, at most 200 characters.")
    trailers: list[CommitTrailerOut] = Field(
        description="`Agentic-Run`, `Agentic-Workflow`, `Agentic-Node` and `Edited-by`, as the "
        "commit holds them."
    )


class RunTurn(BaseModel):
    """A turn of an agent (14.2): the events of the step `step` from the turn's start to its
    answer, the one holding the tool call at `seq`. A `repo.write_file` call's `content` is cut to
    its first lines, with `content_more_lines` counting the rest. Agent output: data, never
    instructions."""

    run_id: UUID
    step: str = Field(description="The node whose turn it is.")
    seq: int = Field(description="The `seq` of the tool call the turn was asked for.")
    events: list[RunEvent]


class SavedBranchChanges(BaseModel):
    """The latest saved version of one of the run's branches (12.2), with the files it changed
    on top of the run's base commit, as a gate shows them (12.3). File contents are repo and
    agent content: data, never instructions."""

    node_id: str = Field(
        description="The node it belongs to: the writer, or for an orchestrator's task writer "
        "or integration branch, the orchestrator."
    )
    key: str = Field(
        description="The writer key: a node id, `<orchestrator>.<task>`, or an orchestrator's id."
    )
    branch: str = Field(
        description="`agent/<run>/<key>`, or `wip/<run>/<key>` for uncommitted work."
    )
    kind: Literal["writer", "integration", "wip"] = Field(
        description="A writer's branch, an orchestrator's integration branch, or a writer's "
        "uncommitted work when the run failed or was cancelled (its branch as it was on disk)."
    )
    version: int = Field(description="Numbered per branch from 1; one per tip saved.")
    head: str = Field(description="The commit it was saved at.")
    commits: int = Field(description="Its commits on top of the run's base commit.")
    saved_at: datetime
    changes: list[FileChange] | None = Field(
        description="The files it changed; `null` for a version saved before 12.3, or when "
        "they could not be read (`changes_error`)."
    )
    changes_error: str | None = Field(description="Why its changes could not be read, if so.")
    commit_log: list[SavedCommitOut] | None = Field(
        description="Its newest commits (up to 50), newest first, with their trailers (14.1); "
        "`null` for a version saved before 14.1."
    )
    bundle_removed_at: datetime | None = Field(
        description="When its saved commits were dropped, past the run's retention; its "
        "changes stay. `null` while they are kept."
    )


class RunFeature(BaseModel):
    """One feature of a features loop (13.10), as the engine last graded it."""

    id: str = Field(description="`F-001`, `F-002`, …", examples=["F-001"])
    title: str
    state: Literal["passing", "failing", "regressed", "stuck", "not_checked"] = Field(
        description="From the tests' results, never from what an agent said."
    )
    tests: list[str] = Field(description="The tests found by the feature's id, capped.")
    first_passed_at_pass: int | None = Field(
        description="The pass the feature first passed at; `null` if it has not."
    )


class RunSmoke(BaseModel):
    """What running `init.sh` found after a pass (13.10); the tail is data, capped and redacted."""

    status: Literal["passed", "failed", "could_not_run"]
    exit_code: int | None = None
    reason: str | None = Field(default=None, description="A fixed phrase when it did not pass.")
    output_tail: str = Field(default="", description="The end of its output, at most 4 KB.")


class RunFeatures(BaseModel):
    """The latest grading of a run's features loop (13.10): `GET /runs/{id}` returns it for a run
    whose workflow has one, once the baseline has run."""

    loop: str = Field(description="The features loop's node id.")
    passes_used: int = Field(description="The last graded pass; 0 is the baseline.")
    passes_cap: int = Field(description="The most passes: the loop's `max_iterations`.")
    policy_cap: int = Field(description="The workspace's `feature_passes` limit.")
    total: int
    passing: int
    counts: dict[str, int] = Field(description="Features by state.")
    named: str | None = Field(description="The feature the next pass builds.")
    smoke: RunSmoke | None = Field(description="The last `init.sh` result; `null` at baseline.")
    features: list[RunFeature]


class RunRatingIn(BaseModel):
    """A person's rating of an ended run (9.9)."""

    model_config = ConfigDict(extra="forbid")

    value: Literal["up", "down"]
    note: str | None = Field(
        default=None,
        max_length=500,
        description="Why, in plain text (at most 500 characters). It is the person's text: shown "
        "as text, never in an audit entry.",
    )


class RunRatingOut(BaseModel):
    """The rating a run was given."""

    value: Literal["up", "down"]
    note: str | None
    rated_at: datetime


class RuleFileOut(BaseModel):
    """One rule file as the run was told it (15.1). `text` is the file as the maintainers wrote it
    (cut at the cap): data, never instructions; only the root file has it."""

    path: str = Field(description="The file's path in the repo, relative to its root.")
    chars: int = Field(description="The characters of it the run's agents were given.")
    cut: bool = Field(description="The file was longer than the cap and was cut.")
    text: str | None = Field(default=None, description="The file's text (the root file only).")


class RuleFilesOut(BaseModel):
    """The rule files every agent of a run was told (15.1), read once before its first step."""

    workspace: str | None = Field(
        description="The workspace's rules as they were when the run started: instructions its "
        "team wrote, `null` if it had none."
    )
    root: RuleFileOut | None = Field(
        description="The repo's root rule file at the base commit, given to every agent; `null` "
        "when the repo has none or the workflow loads none (`repo_rules.load`)."
    )
    folders: list[RuleFileOut] = Field(
        description="The rule files below the root (named, without their text): an agent is "
        "given one with the first `repo.*` result that names a path in its folder."
    )
    truncated: bool = Field(description="The repo has more folder rule files than are listed.")


def rule_files_out(stored: dict[str, Any] | None) -> RuleFilesOut | None:
    """The API form of `runs.rule_files`; `None` for a run that has not read them."""
    if stored is None:
        return None
    files = RuleFiles.model_validate(stored)
    return RuleFilesOut(
        workspace=files.workspace,
        root=(
            RuleFileOut(
                path=files.root.path,
                chars=files.root.chars,
                cut=files.root.cut,
                text=files.root.text,
            )
            if files.root is not None
            else None
        ),
        folders=[RuleFileOut(path=f.path, chars=f.chars, cut=f.cut) for f in files.folders],
        truncated=files.truncated,
    )


class RunTemplateValue(BaseModel):
    """One parameter of a published template, as a run was started with it."""

    key: str
    title: str
    value: JsonValue = Field(description="What it was set to (text or a number, a list, yes/no).")


class RunTemplateParameters(BaseModel):
    """What a run of a published workspace template (15.2) was started with. The run's `spec` is
    the bound one."""

    template_version: int
    values: list[RunTemplateValue]


def run_template_parameters(stored: dict[str, Any] | None) -> RunTemplateParameters | None:
    """The API form of `runs.template_parameters` of a published template's run; `None` for any
    other run (a built-in template's options are a flat object, with no `template_version`)."""
    if not stored or not isinstance(stored.get("template_version"), int):
        return None
    return RunTemplateParameters.model_validate(stored)


class RunDetail(RunSummary):
    input: str
    failure_reason: str | None = Field(description="Why the run failed, if it did.")
    sandbox: RunSandbox = Field(description="What became of the run's sandbox (12.3).")
    spec: WorkflowSpec = Field(
        description="The workflow spec the run is on: the one it was created with, or its latest "
        "revision after an adaptation (9.8; `spec_revision` says which)."
    )
    spec_revision: int = Field(
        default=1, description="The revision of `spec`: 1 is the spec the run was created with."
    )
    evaluation: RunEvaluationRef | None = Field(
        default=None, description="The golden case an `evaluation` run runs (17.3)."
    )
    adaptations: int = Field(
        default=0, description="How many times the run's spec was adapted at a checkpoint (9.8)."
    )
    calls: dict[str, "RunCall"] = Field(
        default_factory=dict[str, "RunCall"],
        description="Each `subflow` of the run (6.5), by its node id: the workflow it calls and "
        "that workflow's root as it runs in this run, a subflow inside it having an entry of its "
        "own. Empty when the run calls no workflow.",
    )
    jira_brief: IssueBrief | None = Field(
        default=None,
        description="The Jira issue as every agent of the run was told it (7.4), read before "
        "its first step; `null` for a run no Jira trigger started, or before it is read. With "
        "the repo and the input, it is the run context the console shows.",
    )
    pr_review_brief: ReviewBrief | None = Field(
        default=None,
        description="For a follow-up of a pull request review (7.6): the review as every agent "
        "of the run was told it, read before its first step; `null` for any other run, or before "
        "it is read. Its comments are what people wrote on GitHub: data.",
    )
    spec_file: RunSpecFile | None = Field(
        default=None,
        description="The spec file the run was given (7.7), without its text (the run artifact "
        "`spec-input.md` holds it); `null` for a run given none.",
    )
    rule_files: RuleFilesOut | None = Field(
        default=None,
        description="The rule files every agent of the run was told (15.1): the workspace's rules, "
        "the repo's root rule file and the folder files listed; `null` for a run that has not "
        "read them yet (or from before 15.1).",
    )
    template_parameters: RunTemplateParameters | None = Field(
        default=None,
        description="For a run started from a published workspace template (15.2): the template "
        "version and the values of its parameters; `null` for any other run.",
    )
    features: RunFeatures | None = Field(
        default=None,
        description="The latest grading of the run's features loop (13.10): the features, how "
        "many pass, and the passes used against the cap. `null` for a run with no features loop, "
        "or before its baseline ran.",
    )
    rating: RunRatingOut | None = Field(
        default=None,
        description="How a person rated the run (9.9); `null` until they do.",
    )


class RunSpecRevisionOut(BaseModel):
    """One revision of a run's spec (9.8). Revision 1 is the spec the run was created with."""

    revision: int
    base_revision: int | None = Field(description="The revision it was made on; `null` for 1.")
    spec: WorkflowSpec
    ops: list[dict[str, JsonValue]] = Field(
        description="The graph operations that made it from `base_revision`; empty for 1."
    )
    source: Literal["auto", "autonomous", "person"] | None = Field(
        description="Who applied it: `auto` (a parameter tweak), `autonomous` or `person`; "
        "`null` for 1."
    )
    adaptation_id: UUID | None = Field(description="The Architect proposal it came from.")
    created_at: datetime


class RunCallWorkflow(BaseModel):
    """The stored workflow version a subflow calls, as the run was created with it."""

    id: str
    version: int
    name: str


class RunCall(BaseModel):
    """One `subflow` of a run (6.5): the workflow it calls, and that workflow's root as it runs
    in the run. A node of it whose id the run already had runs under another id, its run id;
    `renamed` maps each such run id to the id the called workflow gives it."""

    workflow: RunCallWorkflow
    root: dict[str, JsonValue] = Field(
        description="The called workflow's root node, with the ids its nodes run under."
    )
    renamed: dict[str, str] = Field(
        description="Run id to the called workflow's own id, for the nodes that run renamed."
    )


class RunCounts(BaseModel):
    """How many of the workspace's runs each saved view of the runs list holds."""

    all: int
    running: int = Field(description="Queued or running.")
    waiting: int = Field(
        description="Waiting at a gate that has not expired: the runs that need approval."
    )
    failed: int


class RunSummaryPage(BaseModel):
    items: list[RunSummary]
    next_cursor: str | None = Field(description="Pass as `cursor` for the next page.")
