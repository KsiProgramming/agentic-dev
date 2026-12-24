"""Workflow spec v0: the document the canvas, Architect, monitor and engine share.

New primitives are added as members of the `Node` union; existing specs keep validating.
"""

import re
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Annotated, Final, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    PrivateAttr,
    field_validator,
    model_validator,
)

from agentic_engine.expr import (
    ROUTE_VARIABLES,
    ExpressionError,
    compile_condition,
    compile_item_condition,
    compile_list,
    compile_value,
)
from agentic_engine.policy import (
    BREAKER_RANGES,
    BUDGET_MAX_USD,
    BUDGET_MIN_USD,
    PLATFORM_POLICY,
    Policy,
    PolicyLimit,
)
from agentic_engine.ports import schema_problem
from agentic_engine.tool_manifests import RESOURCE_TOOLS, SKILL_TOOLS, CustomPins, legs
from agentic_runtime.custom_tools import MAX_PINS, CustomToolRef, is_custom
from agentic_runtime.findings import FindingsReport, Severity
from agentic_runtime.mcp_resources import MAX_GRANTS, ResourceGrant
from agentic_runtime.paths import glob_problem
from agentic_runtime.plans import ENGINE_ONLY_ARGS, RECORD_ARG
from agentic_runtime.prompts import PromptRef
from agentic_runtime.request import Provider
from agentic_runtime.skills import MAX_SKILLS_PER_NODE, SkillRef

NodeId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]
"""Slug used in branch names (`agent/<run>/<node>`), so it must be path- and ref-safe."""

NonEmptyStr = Annotated[str, Field(min_length=1)]

PortSchema = Annotated[
    dict[str, JsonValue],
    Field(
        description="A JSON Schema 2020-12 whose root is an object, with only local `$ref`s.",
        examples=[{"type": "object", "required": ["findings"], "properties": {"findings": {}}}],
    ),
]
"""A typed port (4.2): checked against the value that crosses it, at runtime."""

ArtifactName = Annotated[
    str,
    Field(
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,58}\.(json|md|txt)$",
        description="A run artifact's name: letters, digits, `.`, `_` and `-`, ending in `.json`, "
        "`.md` or `.txt`, which give its media type.",
        examples=["findings.json"],
    ),
]
"""The name of a run artifact (4.3), shared by the nodes of one run."""

_WRITES_DESCRIPTION = (
    "Write the node's output as this run artifact (a new version each time it runs); a `.json` "
    "artifact must be JSON."
)
_READS_DESCRIPTION = (
    "Take these run artifacts as input, instead of the previous output: one artifact's content, "
    "or an object by name for several."
)


class _Base(BaseModel):
    # One JSON Schema per model: a spec is both sent (`POST /runs`) and read back
    # (`GET /runs/{id}`), and both sides name it the same.
    model_config = ConfigDict(extra="forbid", frozen=True, json_schema_mode_override="validation")


MAX_RATIONALE = 200
"""The longest `rationale` a node takes (9.4): one line for the person reviewing the flow."""


class _NodeBase(_Base):
    """What every node kind shares: an optional one-line reason (9.4). The engine, the validator
    and the run never read it, and it is never put into what an agent receives; it explains the
    flow to people (the side panel, a draft's page)."""

    rationale: str | None = Field(
        default=None,
        max_length=MAX_RATIONALE,
        description="One line, plain text, saying why this node is in the flow. For the people "
        "who read it; it is never given to an agent.",
        examples=["Reads the repo first, so the later steps work from facts."],
    )

    @field_validator("rationale", mode="before")
    @classmethod
    def _one_line(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        value = value.strip()
        if "\n" in value or "\r" in value:
            raise ValueError("rationale must be one line")
        return value or None


class ReviewOf(_Base):
    """Makes an agent an independent reviewer (13.6). The engine builds its input (the spec, the
    reviewed writer's change and its evidence pack, never the previous step's output), gives it
    only read tools, answers findings typed by the engine, and points its reads at the reviewed
    writer's committed work."""

    of: NodeId | None = Field(
        default=None,
        description="The writer (or an orchestrator whose body writes) whose work is reviewed: a "
        "node that completes before this one. Unset means the latest such writer in run order, "
        "so a stored review composite works in any caller.",
    )
    spec_from: ArtifactName | None = Field(
        default=None,
        description="A Markdown run artifact written before this node: the spec the change is "
        "reviewed against.",
    )

    @model_validator(mode="after")
    def _markdown_spec(self) -> Self:
        if self.spec_from is not None and not self.spec_from.endswith(".md"):
            raise ValueError(f"review.spec_from {self.spec_from!r} must be a Markdown artifact")
        return self


class AgentNode(_NodeBase):
    """One agent turn: a role and instructions run on a provider."""

    type: Literal["agent"]
    id: NodeId
    role: NonEmptyStr
    instructions: NonEmptyStr | None = Field(
        default=None,
        description="What the agent is told to do. Exactly one of this and `instructions_from`.",
    )
    instructions_from: PromptRef | None = Field(
        default=None,
        description="Take the instructions from a published version of a team prompt (15.9), "
        "with a value for each of its arguments. Exactly one of this and `instructions`.",
        examples=[{"prompt": "review-change", "version": 1, "arguments": {"area": "docs"}}],
    )
    provider: Provider | None = Field(
        default=None, description="Unset means the workspace default."
    )
    model: NonEmptyStr | None = None
    tools: list[str] = Field(default_factory=list[str])
    input_schema: PortSchema | None = Field(
        default=None, description="Its input must be JSON that matches this, or it does not start."
    )
    output_schema: PortSchema | None = Field(
        default=None,
        description="It is asked to answer with JSON that matches this, and fails if it does not; "
        "the parsed object is its `data`.",
    )
    reads: list[ArtifactName] = Field(
        default_factory=list[str], max_length=8, description=_READS_DESCRIPTION
    )
    writes: ArtifactName | None = Field(default=None, description=_WRITES_DESCRIPTION)
    start_from: NodeId | None = Field(
        default=None,
        description="Start this writer's branch on top of the earlier writer's (13.5): its "
        "files are frozen for this node, which can read but not change them. A gate must come "
        "between them.",
    )
    skills: list[SkillRef] | None = Field(
        default=None,
        max_length=MAX_SKILLS_PER_NODE,
        description="Published skills this agent may load when its task matches (15.3), each "
        "pinned to a version. The agent is told their names and descriptions, and loads one with "
        "`skills.load`; a skill never grants a tool, so grant the tools it needs in `tools`.",
        examples=[[{"id": "adr-writing", "version": 1}]],
    )
    resources: list[ResourceGrant] | None = Field(
        default=None,
        max_length=MAX_GRANTS,
        description="MCP resources this agent may read while it works (15.9), each by URI or URI "
        "template on an MCP tool connection. The agent gets `resources.read`, which reads only "
        "what these allow. What it reads is untrusted data.",
        examples=[[{"connection": "team-docs", "uri": "docs://guide"}]],
    )
    review: ReviewOf | None = Field(
        default=None,
        description="Make this an independent reviewer (13.6): the engine builds its input from "
        "the spec and the reviewed writer's change, it has only read tools, and its answer is "
        "findings. Not with `reads`, `input_schema` or `output_schema`.",
    )
    paths: list[NonEmptyStr] | None = Field(
        default=None,
        max_length=64,
        description="The only repo paths this writer may write (globs on repo-relative paths: "
        "`**`, `*`, `?`, 13.7). A write outside them pauses the run (circuit breaker) and the "
        "repo tools refuse it. Needs a write tool; unset, it may write anywhere that is not "
        "protected.",
        examples=[["docs/**"]],
    )

    @model_validator(mode="after")
    def _unique_reads(self) -> Self:
        return _check_unique_reads(self)

    @model_validator(mode="after")
    def _one_source_of_instructions(self) -> Self:
        if (self.instructions is None) == (self.instructions_from is None):
            raise ValueError("give exactly one of instructions and instructions_from")
        if self.review is not None and (self.instructions_from or self.resources):
            raise ValueError("a reviewer takes neither resources nor instructions_from")
        return self


class ToolNode(_NodeBase):
    """One call of a platform tool with fixed arguments; no model is involved. Its output is the
    next node's input, and an error result fails the node."""

    type: Literal["tool"]
    id: NodeId
    tool: NonEmptyStr = Field(description="The platform tool to call, e.g. `repo.list_files`.")
    args: dict[str, JsonValue] = Field(
        default_factory=dict[str, JsonValue], description="The tool's arguments."
    )
    input_schema: PortSchema | None = Field(
        default=None, description="Its input must be JSON that matches this, or it does not run."
    )
    output_schema: PortSchema | None = Field(
        default=None,
        description="Its structured result (else its text as JSON) must match this, or it fails.",
    )
    reads: list[ArtifactName] = Field(
        default_factory=list[str], max_length=8, description=_READS_DESCRIPTION
    )
    writes: ArtifactName | None = Field(default=None, description=_WRITES_DESCRIPTION)
    args_from: ArtifactName | None = Field(
        default=None,
        description="A user tool's (`custom.<id>`) arguments from a JSON run artifact written "
        "before this node (15.4): the artifact's object is the call's arguments, so a gate "
        "before a write shows the exact payload. Not with `args`.",
    )

    @model_validator(mode="after")
    def _unique_reads(self) -> Self:
        return _check_unique_reads(self)

    @model_validator(mode="after")
    def _args_from(self) -> Self:
        if self.args_from is None:
            return self
        if not is_custom(self.tool):
            raise ValueError(f"node {self.id!r}: `args_from` is for user tools (`custom.<id>`)")
        if not self.args_from.endswith(".json"):
            raise ValueError(f"node {self.id!r}: `args_from` must name a .json artifact")
        if self.args:
            raise ValueError(f"node {self.id!r}: give `args` or `args_from`, not both")
        return self


def _check_unique_reads[N: AgentNode | ToolNode](node: N) -> N:
    if len(set(node.reads)) != len(node.reads):
        raise ValueError(f"node {node.id!r}: `reads` names an artifact twice")
    return node


MAX_SELECT_ITEMS = 1000
"""The most items a selection gate shows (6.7): a findings report keeps at most 1,000."""


class GateSelect(_Base):
    """What a selection gate asks the approver to choose from (6.7): the items of a JSON run
    artifact. Approving names the chosen items by their key."""

    artifact: ArtifactName = Field(
        description="A `.json` run artifact written before the gate, whose items are shown."
    )
    items: NonEmptyStr = Field(
        default="findings",
        max_length=64,
        description="The top-level array field of the artifact that holds the items.",
    )
    key: NonEmptyStr = Field(
        default="fingerprint",
        max_length=64,
        description="The field of each item that names it; items without one cannot be chosen.",
    )
    preselect: NonEmptyStr | None = Field(
        default=None,
        description="A CEL condition over `item`: the items checked when the gate opens.",
    )
    min: int = Field(
        default=1, ge=0, le=MAX_SELECT_ITEMS, description="The fewest items an approval selects."
    )

    @model_validator(mode="after")
    def _json_artifact(self) -> Self:
        if not self.artifact.endswith(".json"):
            raise ValueError(f"select.artifact {self.artifact!r} must be a .json artifact")
        return self


type EvidenceMode = Literal["required", "shown", "off"]
type AnalyzerMode = Literal["no_new", "shown", "off"]

MAX_EVIDENCE_ROUNDS = 10
"""The most times a gate's checks may send the work back (`GateEvidence.max_rounds`)."""


class EvidenceChecks(_Base):
    """Which checks a gate's evidence pack holds, and what each does (13.3). `required` sends the
    work back to the writer when it fails; `shown` only shows it at the gate; `off` does not run.
    `analyzers: no_new` fails on a finding the base commit's report does not have."""

    build: EvidenceMode = Field(default="required", description="Whether the writer's work builds.")
    tests: EvidenceMode = Field(default="required", description="Whether its tests pass.")
    analyzers: AnalyzerMode = Field(
        default="no_new", description="Whether the analyzers find nothing new."
    )
    coverage: EvidenceMode = Field(
        default="off",
        description="Whether the tests run enough of the lines the change touched (13.4): the "
        "share of its changed executable lines they ran, against `coverage_min`.",
    )
    criteria: EvidenceMode = Field(
        default="off",
        description="Whether each acceptance criterion of the spec has a test that fails on the "
        "base and passes on the change (13.4), found by the criterion's id in the test's name.",
    )
    features: EvidenceMode = Field(
        default="off",
        description="Whether each feature of the features artifact has a test, found by the "
        "feature's id in the test's name, that runs and fails on the writer's work as it is "
        "(13.10): the baseline of a features loop. A feature with no such test, or whose test "
        "already passes, sends the initializer back.",
    )


class GateEvidence(_Base):
    """The checks the platform runs before a gate shows a writer's work (13.3): the writer's
    branch is built, its tests run and its analyzers compared with the base's, by the engine and
    never by an agent. A required check that fails sends the work back to the writer without a
    person (at most `max_rounds` times); then, or when it passes, the gate shows the pack."""

    node: NodeId = Field(
        description="The writer (or an orchestrator whose body writes) whose branch is checked: "
        "a node that runs before the gate in the loop's body."
    )
    path: NonEmptyStr = Field(
        default=".",
        max_length=1024,
        description="A directory of the repository to check, relative to its root.",
    )
    checks: EvidenceChecks = Field(default_factory=EvidenceChecks)
    pause: Literal["always", "on_failure"] = Field(
        default="always",
        description="`always`: the gate pauses for a person once the checks have run. "
        "`on_failure`: it passes by itself when no required check failed or could not run, so a "
        "gate between a builder and its reviewer only stops a person when the checks cannot "
        "send the work back any more.",
    )
    coverage_min: int = Field(
        default=80,
        description="The share of the changed executable lines the tests must run for `coverage` "
        "to pass, from 0 to 100.",
        json_schema_extra={"minimum": 0, "maximum": 100},
    )
    criteria_from: ArtifactName = Field(
        default="spec.md",
        description="The Markdown run artifact whose `## Acceptance criteria` section lists the "
        "criteria (`AC-001`, …) that `criteria` checks: written before the gate.",
    )
    features_from: ArtifactName = Field(
        default="features.json",
        description="The features (`.json`) run artifact, written before the gate, whose ids "
        "(`F-001`, …) `features` checks.",
    )
    max_rounds: int = Field(
        default=3,
        ge=1,
        le=MAX_EVIDENCE_ROUNDS,
        description="How many times the checks may send the work back. Never on the loop's last "
        "pass, whatever this says. After that the gate pauses and shows the failing pack.",
    )


MAX_REVIEW_ROUNDS = 10
"""The most times a gate's review may send the work back (`GateReview.max_rounds`)."""


class GateReview(_Base):
    """What a gate does with an independent review's findings (13.6). Findings at or above
    `block_at` send the work back to the writer without a person (at most `max_rounds` times, never
    on the loop's last pass, and counted with the gate's `evidence`); the rest reach the approver
    as comments on the lines they name."""

    from_: ArtifactName = Field(
        alias="from",
        description="The findings (`.json`) artifact written before the gate in the loop's body: "
        "the merged report of the review.",
    )
    block_at: Severity = Field(
        default="high",
        description="The least severe finding that sends the work back: `high` also sends back "
        "`critical`.",
    )
    max_rounds: int = Field(
        default=3,
        ge=1,
        le=MAX_REVIEW_ROUNDS,
        description="How many times the review may send the work back, together with the "
        "gate's `evidence`. Never on the loop's last pass, whatever this says.",
    )
    notes: ArtifactName | None = Field(
        default=None,
        description="A Markdown run artifact the approval writes the comments that were not "
        "dismissed to, as a new version, for `github.openPR`'s `notes_from`.",
    )

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        json_schema_mode_override="validation",
        validate_by_name=True,
        serialize_by_alias=True,
    )

    @model_validator(mode="after")
    def _kinds(self) -> Self:
        if self.notes is not None and not self.notes.endswith(".md"):
            raise ValueError(f"review.notes {self.notes!r} must be a Markdown artifact")
        return self


class GateNode(_NodeBase):
    """A human decision point: the run pauses here until someone approves or rejects. Its input
    (the previous node's output) is shown to the approver and passes through unchanged, unless
    it selects (6.7): then its output is the artifact's items the approver chose."""

    type: Literal["gate"]
    id: NodeId
    title: NonEmptyStr = Field(description="What the approver is asked to decide.")
    prompt: str | None = Field(
        default=None, description="More guidance for the approver, shown with the input."
    )
    ttl_s: int | None = Field(
        default=None,
        ge=1,
        description="Seconds the gate waits for a decision before the run is cancelled; at most "
        "the run's `approval_ttl_s`, which applies when this is unset.",
    )
    select: GateSelect | None = Field(
        default=None,
        description="Ask the approver to choose items of a JSON run artifact; the gate's output "
        "is that artifact with only the chosen items.",
    )
    on_reject: Literal["cancel", "end"] | None = Field(
        default=None,
        description="What a rejection does: cancel the run (unset), or end it here as completed, "
        "skipping the steps after the gate (a step of the root sequence only).",
    )
    on_changes: int | None = Field(
        default=None,
        ge=1,
        le=PLATFORM_POLICY.loop_iterations,
        description="Let the approver send the work back with comments (7.8) at most this many "
        "times: the gate completes with `data.decision` `changes` and the comments, and the "
        "loop it is in goes round again. Only a gate in a loop's body.",
    )
    evidence: GateEvidence | None = Field(
        default=None,
        description="Check the writer's work before the gate shows it (13.3): build, tests and "
        "analyzers. A failing required check sends the work back like a request for changes, "
        "never on the loop's last pass. Only a gate in a loop's body. A person's request for "
        "changes (`on_changes`) counts on the same rounds (13.12).",
    )
    review: GateReview | None = Field(
        default=None,
        description="Act on an independent review's findings (13.6): those at `block_at` or "
        "above send the work back like a request for changes, never on the loop's last pass; "
        "the rest reach the approver as comments, who may send chosen ones back too (13.12). "
        "Only a gate in a loop's body, and not with `select`.",
    )
    writes: ArtifactName | None = Field(
        default=None,
        description="With `select`, store the chosen items as this run artifact. With "
        "`on_changes` (7.8), store the comments of each request for changes as this artifact "
        "(Markdown), a new version each time, for the agents that revise to read.",
    )

    @model_validator(mode="after")
    def _writes_selection(self) -> Self:
        if self.review is not None and self.select is not None:
            raise ValueError(f"gate {self.id!r}: `review` cannot be used with `select`")
        if self.writes is not None and self.select is None and self.on_changes is None:
            raise ValueError(f"gate {self.id!r}: `writes` needs `select` or `on_changes`")
        if self.evidence is not None and self.select is not None:
            raise ValueError(f"gate {self.id!r}: `evidence` cannot be used with `select`")
        if (
            self.writes is not None
            and self.select is not None
            and not self.writes.endswith(".json")
        ):
            raise ValueError(f"gate {self.id!r}: `writes` must be a .json artifact")
        if self.writes is not None and self.select is not None and self.on_changes is not None:
            raise ValueError(f"gate {self.id!r}: `on_changes` cannot be used with `select`")
        return self


ANSWER_TTL_S = 7 * 24 * 60 * 60
"""How long a `wait_for` waits when it sets no `ttl_s` (7.9): 7 days."""
MAX_ANSWER_TTL_S = 30 * 24 * 60 * 60


class WaitForNode(GateNode):
    """A step that holds the run until an answer arrives (7.9), in the waiting state of a gate
    (checkpointed, no active time, expires after `ttl_s`) but continued by the platform when the
    answer is found, never by a person's decision. `jira_comment`: a comment on the run's Jira
    issue, made after the comment the tool node `after_from` posted, by someone other than the
    platform's account. Every rule about a gate (where it may sit) applies to it."""

    type: Literal["wait_for"]  # type: ignore[assignment]
    wait_for: Literal["jira_comment"] = "jira_comment"
    after_from: NodeId = Field(
        description="The `jira.comment` tool node whose comment is the question: only newer "
        "comments answer it."
    )
    ttl_s: int | None = Field(  # type: ignore[assignment]
        default=None,
        ge=1,
        le=MAX_ANSWER_TTL_S,
        description="Seconds to wait for an answer before the run ends as `waiting for answers "
        "expired`; 7 days when unset.",
    )

    @model_validator(mode="after")
    def _plain(self) -> Self:
        if (
            self.select is not None
            or self.on_changes is not None
            or self.writes is not None
            or self.review is not None
        ):
            raise ValueError(
                f"wait_for {self.id!r}: takes no `select`, `on_changes`, `review` or `writes`"
            )
        return self


class SequenceNode(_NodeBase):
    """Runs its steps in order."""

    type: Literal["sequence"]
    id: NodeId
    steps: list["Node"] = Field(min_length=1)


MAX_LOOP_ITERATIONS = PLATFORM_POLICY.loop_iterations
"""The platform's ceiling for loop iterations; a workspace policy may lower it (`policy_errors`)."""


MAX_FEATURE_PASSES = 1000
"""A sanity bound on a features loop's `max_iterations` in the schema; the real cap is the policy's
`feature_passes` (platform ceiling 100), checked by `features_cap_exceeded` and `policy_limit`."""


class FeaturesLoop(_Base):
    """Makes a loop a features loop (13.10): the engine grades a writer's work feature by feature
    after every pass, so a build too big for one agent keeps its progress outside the model.

    `artifact` is the run artifact (`features.json`, `schemas/features.v1.json`) an initializer
    wrote before the loop as its typed output; after that only the engine's verify step writes new
    versions of it (the coder has no tool that does). `node` is the writer in the loop's body that
    is graded: after each pass the engine runs `smoke` (a script of the writer's tree) and the
    tests that name each feature's id, and a feature passes when one of its tests passes on the
    writer's branch and did not pass at the baseline."""

    artifact: ArtifactName = Field(
        default="features.json",
        description="The features run artifact (JSON): the initializer wrote its first version.",
    )
    node: NodeId = Field(
        description="The writer in the loop's body that is graded and told which feature to build."
    )
    smoke: NonEmptyStr = Field(
        default="init.sh",
        max_length=200,
        description="A plain relative path of a shell script the engine runs, in a job with no "
        "network, in the writer's tree after every pass.",
    )
    max_attempts: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Passes on one feature before it is marked stuck and the next is named.",
    )

    @model_validator(mode="after")
    def _plain(self) -> Self:
        if not self.artifact.endswith(".json"):
            raise ValueError(f"features.artifact {self.artifact!r} must be a .json artifact")
        if not re.fullmatch(r"[A-Za-z0-9._/-]+", self.smoke) or any(
            part in ("", "..") for part in self.smoke.split("/")[:-1]
        ):
            raise ValueError(f"features.smoke {self.smoke!r} must be a plain relative path")
        if self.smoke.startswith(("/", "..")) or self.smoke.endswith("/"):
            raise ValueError(f"features.smoke {self.smoke!r} must be a plain relative path")
        return self


class LoopNode(_NodeBase):
    """Runs its body again and again until `until` is true, at most `max_iterations` times.

    Iteration 1 gets the loop's input; each later one gets the previous iteration's output, and
    the loop's output is its last iteration's. `until` is a CEL condition over `last` (the body's
    output), `iteration` (iterations completed, from 1) and `results` (node id → `{status, text,
    data}`, the latest result of each node run so far). Reaching `max_iterations` ends the loop
    normally. The body cannot contain publishers, Jira writes or loops: each is keyed by node
    id, which repeats in every iteration. A gate (7.8: one approval per pass) and a writer (one
    branch, committed to on every pass) may be in it. It may hold an orchestrator (6.9), whose
    plans are kept per iteration and whose writers all land on its one integration branch.

    With `features` (13.10) the loop is a features loop: its `max_iterations` is held to the
    `feature_passes` limit instead of `loop_iterations`, and `until` is optional: it also ends
    when every feature passes, or the run's budget is spent."""

    type: Literal["loop"]
    id: NodeId
    body: "Node"
    until: NonEmptyStr | None = Field(
        default=None,
        description="CEL condition checked after each iteration; true stops the loop. Required "
        "unless the loop has `features`.",
        examples=['last.contains("APPROVED")'],
    )
    max_iterations: int = Field(ge=1, le=MAX_FEATURE_PASSES)
    features: FeaturesLoop | None = Field(
        default=None,
        description="Grade a writer's work feature by feature after every pass (13.10).",
    )

    @model_validator(mode="after")
    def _bounds(self) -> Self:
        if self.features is None:
            if self.until is None:
                raise ValueError(f"loop {self.id!r}: `until` is required without `features`")
            if self.max_iterations > MAX_LOOP_ITERATIONS:
                raise ValueError(
                    f"loop {self.id!r}: max_iterations must be at most {MAX_LOOP_ITERATIONS}"
                )
        return self


MAX_AGENTS_ALIVE = PLATFORM_POLICY.agents_alive
"""The platform's ceiling for agents running at once; caps `map.max_concurrency`. A workspace
policy may lower it (`policy_errors`)."""

MAX_AGENTS_SPAWNED = PLATFORM_POLICY.agents_spawned
"""The platform's ceiling for agents a run may start. A map's item count is only known at
runtime, so the engine checks it there against the run's policy."""


class MapNode(_NodeBase):
    """Runs its body once per item of the list `over` evaluates to, at most `max_concurrency` at
    a time, and outputs the items' outputs in item order.

    `over` is a CEL expression over `last` (the map's input) and `results` (as for a loop's
    `until`), e.g. `results.list_modules.data.modules`. Each item is its body's input: a string
    as is, any other value as JSON. The body can only hold agent, tool and sequence nodes: the
    others are keyed by node id, which repeats for every item. Its items' agents count toward the
    run's `agents_spawned` limit; one item that does not complete fails the map."""

    type: Literal["map"]
    id: NodeId
    over: NonEmptyStr = Field(
        description="CEL expression that evaluates to the list of items.",
        examples=["results.list_modules.data.modules"],
    )
    body: "Node"
    max_concurrency: int = Field(ge=1, le=MAX_AGENTS_ALIVE)


class ReduceAgent(_Base):
    """The agent a `reduce` node with the `agent` strategy runs, as for an `agent` node."""

    role: NonEmptyStr
    instructions: NonEmptyStr
    provider: Provider | None = Field(
        default=None, description="Unset means the workspace default."
    )
    model: NonEmptyStr | None = None


class ReduceNode(_NodeBase):
    """Combines the outputs of the map or parallel `from`, which runs before it: a map's items in
    item order, a parallel's completed branches in branch order.

    `concat` joins them with `separator`. `agent` runs one agent turn whose input is the JSON
    array `[{"item": …, "output": …}]` (data, never instructions; a branch's item is its id).
    `dedupe` and `vote` (4.5) merge findings reports with no model: one finding per issue, with
    the highest severity, the sources that reported it and a confidence; `vote` keeps only the
    issues `min_votes` sources reported. Their output is a findings report."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        json_schema_mode_override="validation",
        validate_by_name=True,
        serialize_by_alias=True,
    )

    type: Literal["reduce"]
    id: NodeId
    from_: NodeId = Field(
        alias="from", description="The map or parallel whose outputs are combined."
    )
    strategy: Literal["concat", "agent", "dedupe", "vote"]
    separator: str | None = Field(
        default=None, description="`concat` only: what goes between outputs (default two newlines)."
    )
    agent: ReduceAgent | None = Field(default=None, description="`agent` only, and required.")
    min_votes: int | None = Field(
        default=None,
        ge=1,
        description="`vote` only: how many sources must report an issue to keep it (default a "
        "majority of the sources that completed).",
    )
    writes: ArtifactName | None = Field(default=None, description=_WRITES_DESCRIPTION)

    @property
    def merges(self) -> bool:
        """Whether it merges findings reports (`dedupe`, `vote`)."""
        return self.strategy in ("dedupe", "vote")

    @model_validator(mode="after")
    def _strategy_fields(self) -> Self:
        if self.strategy == "agent" and self.agent is None:
            raise ValueError("the agent strategy needs `agent`")
        if self.strategy != "agent" and self.agent is not None:
            raise ValueError("`agent` is only used by the agent strategy")
        if self.strategy != "concat" and self.separator is not None:
            raise ValueError("`separator` is only used by the concat strategy")
        if self.strategy != "vote" and self.min_votes is not None:
            raise ValueError("`min_votes` is only used by the vote strategy")
        return self


class ParallelNode(_NodeBase):
    """Runs its branches at the same time, each on the parallel's input, and joins them.

    `join` says when the parallel is done: `all` once every branch completed, `any` once one
    did, `quorum` once `quorum` did. It decides as soon as the outcome is known (`all` fails on
    the first branch that does not complete, the others once the join can no longer be met) and
    the branches still running end `node_cancelled`. `settled` (4.6) never decides early: it
    waits for every branch to end and completes if at least one completed, so one failed branch
    does not cancel the others. Its output is the completed branches' outputs in branch order.
    A branch is one `agent`, `tool` or `sequence` node (4.6: or a `parallel` or a router, and a
    reduce that writes nothing), its id names the branch, and it holds no gate, writer or
    publisher. Every agent in the branches counts toward the run's `agents_spawned` limit when
    the parallel starts."""

    type: Literal["parallel"]
    id: NodeId
    branches: list["Node"] = Field(min_length=2, max_length=MAX_AGENTS_ALIVE)
    join: Literal["all", "any", "quorum", "settled"]
    quorum: int | None = Field(
        default=None, description="`quorum` only, and required: how many branches must complete."
    )

    @model_validator(mode="after")
    def _join_fields(self) -> Self:
        if self.join != "quorum":
            if self.quorum is not None:
                raise ValueError("`quorum` is only used by the quorum join")
            return self
        if self.quorum is None:
            raise ValueError("the quorum join needs `quorum`")
        if not 1 <= self.quorum <= len(self.branches):
            raise ValueError(
                f"`quorum` {self.quorum} must be from 1 to the {len(self.branches)} branches"
            )
        return self


MAX_ROUTES = 8
"""Routes a router may have, besides its `default`."""

DEFAULT_ROUTE = "default"
"""The name `route_chosen` gives a router's `default`; no route may take it as its id."""


class Route(_Base):
    """One way a router can go: `then` runs when this route is chosen."""

    id: NodeId = Field(description="The route's name, shown in the console and the events.")
    when: NonEmptyStr | None = Field(
        default=None,
        description="Rule mode, and required there: the CEL condition that picks this route.",
        examples=['artifacts["findings.json"].findings.size() == 0'],
    )
    description: Annotated[str, Field(max_length=300)] | None = Field(
        default=None, description="What the route is for; a classifier is shown it to choose."
    )
    then: "Node" = Field(description="What runs on this route: one agent, tool or sequence node.")


class RouterClassifier(_Base):
    """The agent that chooses a router's route (classifier mode), as for an `agent` node. It
    answers with one of the router's route ids and a reason, through a typed output the engine
    makes (`classifier_schema`)."""

    instructions: NonEmptyStr
    provider: Provider | None = Field(
        default=None, description="Unset means the workspace default."
    )
    model: NonEmptyStr | None = None


class RouterNode(_NodeBase):
    """Runs exactly one of its routes, on the router's input, and outputs what that route outputs.

    In rule mode every route has `when`, a CEL condition over `last` (the router's input),
    `results` and `artifacts` (as for a loop's `until`); the first route whose condition is true
    runs, else `default`. In classifier mode no route has `when`: one agent (`classifier`)
    chooses a route id, `default` included when there is one, and says why. A router with no
    matching route and no `default` fails, unless `otherwise` is `"skip"` (7.5): then it runs
    nothing and passes its input on. The routes not taken never start. A route is one `agent`,
    `tool` or `sequence` node, and it may hold what the router's own place allows."""

    type: Literal["router"]
    id: NodeId
    routes: list[Route] = Field(min_length=1, max_length=MAX_ROUTES)
    default: "Node | None" = Field(default=None, description="What runs when no route is chosen.")
    otherwise: Literal["fail", "skip"] = Field(
        default="fail",
        description='Rule mode with no `default`: what happens when no route matches. "fail" '
        'fails the router; "skip" runs nothing and passes its input on, for a step that only '
        "runs when its condition holds.",
    )
    classifier: RouterClassifier | None = Field(
        default=None, description="Classifier mode: the agent that chooses the route."
    )

    @property
    def route_ids(self) -> list[str]:
        """The names a route can be chosen by, `default` last if the router has one."""
        ids = [route.id for route in self.routes]
        return [*ids, DEFAULT_ROUTE] if self.default is not None else ids

    def route(self, route_id: str) -> "Node":
        """What runs on the route named `route_id` (`default` for the default)."""
        if route_id == DEFAULT_ROUTE and self.default is not None:
            return self.default
        return next(route.then for route in self.routes if route.id == route_id)

    @model_validator(mode="after")
    def _mode_fields(self) -> Self:
        ids = [route.id for route in self.routes]
        if DEFAULT_ROUTE in ids:
            raise ValueError(f"no route may be named {DEFAULT_ROUTE!r}; use `default`")
        if len(set(ids)) != len(ids):
            raise ValueError("two routes have the same id")
        if self.otherwise == "skip" and (self.default is not None or self.classifier):
            raise ValueError(
                '`otherwise: "skip"` is for a rule router with no `default`: a default or a '
                "classifier always chooses a route"
            )
        if self.classifier is None:
            if missing := [route.id for route in self.routes if route.when is None]:
                raise ValueError(
                    f"route {missing[0]!r} needs `when`, or the router needs `classifier`"
                )
        elif with_when := [route.id for route in self.routes if route.when is not None]:
            raise ValueError(
                f"route {with_when[0]!r} has `when`, but a classifier chooses this router's route"
            )
        return self


MAX_TASK_TITLE = 80
"""The longest title a hub may give a task."""

MAX_TASK_INSTRUCTIONS = 4000
"""The longest instructions a hub may give a task."""

TASK_ID_PATTERN = r"^(?!lock$)[a-z][a-z0-9_-]{0,39}$"
"""A task id a hub plans (6.1): a slug with no `.`, so `<orchestrator>.<task>` names one task's
writer unambiguously (`task_writer_key`); not `lock`, as git refuses a branch ending `.lock`."""


class OrchestratorHub(_Base):
    """The agent that plans an orchestrator's tasks, as for an `agent` node. It answers with the
    tasks through a typed output the engine makes (`orchestrator_plan_schema`). With `tools`, it
    may read the repo first, to plan from the code (6.9): read tools only, as it never writes;
    in a loop's later iteration, or a replan, it reads the integration branch once there is one."""

    role: NonEmptyStr
    instructions: NonEmptyStr
    provider: Provider | None = Field(
        default=None, description="Unset means the workspace default."
    )
    model: NonEmptyStr | None = None
    tools: list[str] = Field(
        default_factory=list[str],
        description="The repo tools the hub may call while it plans: `repo.list_files`, "
        "`repo.read_file`, `repo.search`, `repo.list_modules`, `repo.diff` and `repo.profile` "
        "only.",
    )

    @field_validator("tools")
    @classmethod
    def _reads_only(cls, tools: list[str]) -> list[str]:
        if other := sorted(set(tools) - READ_TOOLS):
            raise ValueError(
                f"a hub may only read the repo, not call {', '.join(other)}; give the work "
                "to its worker instead"
            )
        return tools


MAX_REPLAN_ROUNDS = 3
"""The most times a hub may replan (6.2): each round is a hub turn and up to `max_workers` more
workers, so the cap keeps an orchestrator's cost bounded."""


class OrchestratorReplan(_Base):
    """When an orchestrator's hub plans again (6.2). On `failure`: once a task fails, no other
    task starts, those running finish, those not started are dropped, and the hub plans the
    remaining work from every task's outcome, at most `max_rounds` times."""

    on: Literal["failure"] = Field(description="What makes the hub plan again.")
    max_rounds: int = Field(
        default=1, ge=1, le=MAX_REPLAN_ROUNDS, description="The most times the hub replans."
    )


class OrchestratorNode(_NodeBase):
    """A hub agent plans subtasks at runtime, and the engine runs its body (the worker) once per
    task, at most `max_concurrency` at a time (6.1).

    The hub gets the orchestrator's input and answers with at most `max_workers` tasks, each an
    `id`, a `title` and `instructions`. Each worker's input is `{"task": …, "input": …}` as JSON
    (the task is data, never the worker's instructions). The output is the workers' outputs in
    task order, and a `reduce` may combine them (its sources are the task ids). The body is one
    `agent` or a `sequence` of agent and tool nodes; a writer in it commits on its task's own
    branch (`agent/<run>/<orchestrator>.<task>`). The hub and every worker's agents count toward
    the run's `agents_spawned` limit once the plan is made; one worker that does not complete
    cancels the others and fails the orchestrator, unless `replan` (6.2) lets the hub plan the
    remaining work again. In a loop's body (6.9) it plans afresh each iteration, from the loop
    body's input and every earlier iteration's tasks, and every iteration's tasks build on its one
    integration branch."""

    type: Literal["orchestrator"]
    id: NodeId
    hub: OrchestratorHub
    body: "Node" = Field(description="The worker: what runs once per task.")
    max_workers: int = Field(
        ge=1, le=MAX_AGENTS_SPAWNED, description="The most tasks the hub may plan."
    )
    max_concurrency: int = Field(ge=1, le=MAX_AGENTS_ALIVE)
    replan: OrchestratorReplan | None = Field(
        default=None, description="Unset: a failed task fails the orchestrator."
    )
    writes: ArtifactName | None = Field(default=None, description=_WRITES_DESCRIPTION)
    start_from: NodeId | None = Field(
        default=None,
        description="Start this writer's branch on top of the earlier writer's (13.5): its "
        "files are frozen for this node, which can read but not change them. A gate must come "
        "between them.",
    )


class WorkflowRef(_Base):
    """A stored workflow of the run's workspace, by id and version (6.5)."""

    id: NodeId = Field(description="The stored workflow's id.")
    version: int = Field(ge=1, description="The version to run; a version never changes.")


class SubflowNode(_NodeBase):
    """Runs another stored workflow, by id and version, as one step of this one (6.5).

    The called workflow is read from the run's workspace when the run is created and runs inside
    this run: its nodes share the run's repo, sandbox, limits, budget, artifacts and event log,
    and their ids are its own. Its input is the subflow's input, or the value
    of `input`; its output is the called workflow's. A spec names the workflow only: the engine
    attaches the called workflow's root (`call`) when it resolves the run (`expand_workflow`). A
    node of the called workflow whose id the run already uses runs as `<subflow>-<id>`; the
    called workflow's own expressions still name it by its id."""

    type: Literal["subflow"]
    id: NodeId
    workflow: WorkflowRef = Field(description="The workflow to run, and which version.")
    input: NonEmptyStr | None = Field(
        default=None,
        description="A CEL expression over `last`, `results` and `artifacts` whose value is the "
        "called workflow's input (a string as it is, any other value as JSON); unset, it gets "
        "the subflow's input.",
    )
    _call: "Node | None" = PrivateAttr(default=None)
    _name: str | None = PrivateAttr(default=None)
    _ids: dict[str, str] = PrivateAttr(default_factory=dict[str, str])
    _input_schema: dict[str, JsonValue] | None = PrivateAttr(default=None)
    _output_schema: dict[str, JsonValue] | None = PrivateAttr(default=None)

    @property
    def call(self) -> "Node | None":
        """The called workflow's root, once resolved; `None` before."""
        return self._call

    @property
    def called_name(self) -> str | None:
        """The called workflow's name, once resolved."""
        return self._name

    @property
    def ids(self) -> dict[str, str]:
        """Once resolved, each node id of the called workflow (its own, not those of the
        workflows it calls in turn) to the id it runs under in this run: itself, unless another
        node of the run has it (`expand_workflow`)."""
        return dict(self._ids)

    @property
    def input_schema(self) -> dict[str, JsonValue] | None:
        """Once resolved, the called workflow's `input_schema` (6.6): the subflow's input port.
        A subflow with its own `input` expression has none, as its input is not the step before."""
        return self._input_schema if self.input is None else None

    @property
    def output_schema(self) -> dict[str, JsonValue] | None:
        """Once resolved, the called workflow's `output_schema` (6.6): the subflow's output
        port."""
        return self._output_schema

    @property
    def boundary_input_schema(self) -> dict[str, JsonValue] | None:
        """The called workflow's `input_schema`, checked at runtime against what the called
        workflow is given, whether it comes from the step before or from `input`."""
        return self._input_schema

    def resolved(
        self,
        root: "Node",
        name: str,
        ids: Mapping[str, str],
        input_schema: dict[str, JsonValue] | None = None,
        output_schema: dict[str, JsonValue] | None = None,
    ) -> "SubflowNode":
        """This subflow with the called workflow's `root`, `name`, node `ids` and port schemas
        attached."""
        copy = self.model_copy()
        copy._call = root
        copy._name = name
        copy._ids = dict(ids)
        copy._input_schema = input_schema
        copy._output_schema = output_schema
        return copy


Node = Annotated[
    AgentNode
    | ToolNode
    | GateNode
    | WaitForNode
    | SequenceNode
    | LoopNode
    | MapNode
    | ReduceNode
    | ParallelNode
    | RouterNode
    | OrchestratorNode
    | SubflowNode,
    Field(discriminator="type"),
]


def orchestrator_plan_schema(
    node: OrchestratorNode, max_tasks: int | None = None
) -> dict[str, JsonValue]:
    """The output schema of `node`'s hub: at most `max_tasks` tasks (`max_workers` unless a
    replan says fewer), and why it split the work so. Unique task ids are checked by the engine
    once the plan matches."""
    return {
        "type": "object",
        "required": ["tasks", "reason"],
        "properties": {
            "tasks": {
                "type": "array",
                "maxItems": node.max_workers if max_tasks is None else max_tasks,
                "items": {
                    "type": "object",
                    "required": ["id", "title", "instructions"],
                    "properties": {
                        "id": {"type": "string", "pattern": TASK_ID_PATTERN},
                        "title": {"type": "string", "minLength": 1, "maxLength": MAX_TASK_TITLE},
                        "instructions": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": MAX_TASK_INSTRUCTIONS,
                        },
                    },
                    "additionalProperties": False,
                },
            },
            "reason": {"type": "string", "maxLength": 300},
        },
        "additionalProperties": False,
    }


def task_writer_key(orchestrator_id: str, task_id: str) -> str:
    """What a writer in `orchestrator_id`'s body is known by while it works on task `task_id`:
    its worktree, its branch (`agent/<run>/<key>`) and the node a gate's edits name. A `NodeId`
    and a task id have no `.`, so the key is never another node's id."""
    return f"{orchestrator_id}.{task_id}"


def task_writer_orchestrator(key: str) -> str | None:
    """The orchestrator a task writer's key (`task_writer_key`) belongs to; `None` for a node
    id."""
    orchestrator, dot, _ = key.partition(".")
    return orchestrator if dot else None


def classifier_schema(router: RouterNode) -> dict[str, JsonValue]:
    """The output schema of `router`'s classifier: one of its route ids and why."""
    ids: list[JsonValue] = list(router.route_ids)
    return {
        "type": "object",
        "required": ["route", "reason"],
        "properties": {
            "route": {"enum": ids},
            "reason": {"type": "string", "maxLength": 300},
        },
        "additionalProperties": False,
    }


def router_routes(router: RouterNode, path: str) -> list[tuple[str, str, "Node"]]:
    """`(route id, path, node)` for each of `router`'s routes, `default` last."""
    routes = [(r.id, f"{path}.routes[{i}].then", r.then) for i, r in enumerate(router.routes)]
    if router.default is not None:
        routes.append((DEFAULT_ROUTE, f"{path}.default", router.default))
    return routes


def iter_nodes(node: Node, path: str = "root") -> Iterator[tuple[str, Node]]:
    """Yield `(path, node)` for `node` and all its descendants, depth first.

    Paths use the JSON field names, e.g. `root.steps[1].steps[0]`.
    """
    yield path, node
    match node:
        case SequenceNode():
            for i, step in enumerate(node.steps):
                yield from iter_nodes(step, f"{path}.steps[{i}]")
        case LoopNode() | MapNode() | OrchestratorNode():
            yield from iter_nodes(node.body, f"{path}.body")
        case ParallelNode():
            for i, branch in enumerate(node.branches):
                yield from iter_nodes(branch, f"{path}.branches[{i}]")
        case RouterNode():
            for _, route_path, route in router_routes(node, path):
                yield from iter_nodes(route, route_path)
        case SubflowNode() if node.call is not None:
            yield from iter_nodes(node.call, f"{path}.call")
        case _:
            pass


_SCOPE = re.compile(r"\.(branches\[\d+\]|routes\[\d+\]\.then|default|body)")


def scope_of(path: str) -> str:
    """The innermost parallel branch, router route, or loop or map body the node at `path` is
    in, as that branch's, route's or body's path; `""` for none. What runs there may not run at
    all (a route not taken) or runs apart from the rest of the run (a branch, an item)."""
    ends = [m.end() for m in _SCOPE.finditer(path)]
    return path[: ends[-1]] if ends else ""


def within(path: str, scope: str) -> bool:
    """Whether the node at `path` is in `scope` (`scope_of`); everything is in `""`."""
    return not scope or path == scope or path.startswith((f"{scope}.", f"{scope}["))


def node_tools(node: Node) -> list[str]:
    """The platform tools `node` itself may call: an agent's `tools`, a tool node's `tool`, an
    orchestrator's hub's `tools` (its worker's are its body's)."""
    match node:
        case AgentNode():
            return list(node.tools)
        case ToolNode():
            return [node.tool]
        case OrchestratorNode():
            return list(node.hub.tools)
        case (
            GateNode()
            | SequenceNode()
            | LoopNode()
            | MapNode()
            | ReduceNode()
            | ParallelNode()
            | RouterNode()
            | SubflowNode()
        ):
            return []


READ_TOOLS = frozenset(
    {
        "repo.list_files",
        "repo.read_file",
        "repo.search",
        "repo.list_modules",
        "repo.diff",
        "repo.profile",
    }
)
"""Tools that read the run's repo in the sandbox."""

WRITE_TOOLS = frozenset({"repo.write_file", "repo.commit"})
"""Tools that change a node's own branch in the sandbox: a node naming one is a writer."""

PUBLISH_TOOLS = frozenset({"github.openPR"})
"""Tools that publish a writer's branch outside the sandbox (push, pull request). They are
irreversible, so only a tool node may call one, after a gate that follows the writer."""

CREATE_TOOLS = frozenset({"github.createRepo"})
"""Tools that create the run's repo on GitHub. Irreversible, so only a tool node may call one,
after a gate, as a step of the root sequence before anything uses the repo."""

ARTIFACT_TOOLS = frozenset({"artifacts.list", "artifacts.read"})
"""Tools that read the run's artifacts (4.3). Every run has them, with or without a repo."""

SCAN_TOOLS = frozenset({"scan.lint", "scan.secrets", "scan.dependencies"})
"""Deterministic scanners over the run's repo in the sandbox (4.4): read-only, so allowed
everywhere. Each returns a findings report (`agentic_runtime.findings.FindingsReport`)."""

BUILD_TOOLS = frozenset({"build.restore", "build.test", "build.smoke"})
"""Restores the run's repo's Node and Python packages through a registry's egress proxy, then
builds with no network (13.2), and runs its tests the same way (`build.test`, 13.3); `build.smoke`
runs a script of a writer's tree after the restore, with no network (13.10). It opens a
route out of the sandbox, so only a tool node may call one (`tool_node_only`): a step the
workflow's author draws, never an agent's choice at run time."""

JIRA_READ_TOOLS = frozenset({"jira.getIssue", "jira.search", "jira.listTransitions"})
"""Tools that read the workspace's Jira (7.2), scoped to its picked projects: allowed everywhere.
A run naming any `jira.*` tool needs a connected Jira, not a repo."""

JIRA_WRITE_TOOLS = frozenset({"jira.comment", "jira.transition"})
"""Tools that change a Jira issue (7.2). A comment is read by people as soon as it is posted and a
status change is named in principle 3, so only a tool node may call one, after a gate."""

OUTWARD_WRITE_TOOLS = PUBLISH_TOOLS | CREATE_TOOLS | JIRA_WRITE_TOOLS
"""Every tool that writes outside the run (13.8): a pull request, a new repo, a Jira comment or
move. Each has a plan mode, which the engine calls before a gate to show what approving does."""

RECORD_TOOLS = frozenset({"github.pushRunRecord"})
"""The run record's push (14.5): an outward write, planned at a gate like the others, but called
only by the hidden `run_record` step the engine adds to a run that keeps a record. It is not a
`PLATFORM_TOOL`: no spec may name it."""

PLANNED_WRITE_TOOLS = OUTWARD_WRITE_TOOLS | RECORD_TOOLS
"""The writes a gate plans (13.8): the outward writes and the run record's push."""

JIRA_ISSUE_FROM = frozenset({"request"})
"""What a Jira write's `issue_from` may name: the run's request, which holds one issue key."""

BODY_FROM_TOOLS = frozenset({"github.openPR", "jira.comment"})
"""Tool nodes that may take their `body` from a run artifact (`body_from`, 6.7 and 7.2)."""

COMMIT_TOOLS = frozenset({"repo.commitArtifacts"})
"""Run by the engine itself, not a tool server (7.5): `repo.commitArtifacts {into, dir}` commits
the run artifacts its tool node reads onto the branch of an earlier writer (`into`, an
orchestrator's integration branch), as `<dir>/<name>`, so they are in the pull request a gate
then shows. Only a tool node of the root sequence may call it, before the gate that shows the
branch (`commit_artifacts_issues`)."""

COMMIT_DIR_PLACEHOLDER = "{issue}"
"""What `repo.commitArtifacts`'s `dir` may name: the run's Jira issue, as `<KEY>-<slug>` (7.5)."""

COMMIT_DIR_SPEC = "{spec}"
"""What `repo.commitArtifacts`'s `dir` may also name: the run's spec file (7.7), as the slug of its
first `# ` heading, else of its file name."""

PLATFORM_TOOLS = (
    READ_TOOLS
    | WRITE_TOOLS
    | COMMIT_TOOLS
    | PUBLISH_TOOLS
    | CREATE_TOOLS
    | ARTIFACT_TOOLS
    | SCAN_TOOLS
    | BUILD_TOOLS
    | JIRA_READ_TOOLS
    | JIRA_WRITE_TOOLS
)
"""Every tool a node may name. The tool servers register exactly these (checked in tests), and each
has a manifest of its legs of the lethal trifecta (`agentic_engine.tool_manifests`, 13.9)."""

type IssueCode = Literal[
    "schema",
    "id_mismatch",
    "duplicate_node_id",
    "invalid_expression",
    "not_allowed_in_loop",
    "not_allowed_in_map",
    "not_allowed_in_parallel",
    "reference",
    "publish_not_tool_node",
    "publish_without_gate",
    "create_not_tool_node",
    "create_without_gate",
    "create_not_first",
    "unknown_tool",
    "policy_limit",
    "budget_unpriced_model",
    "invalid_schema",
    "port_mismatch",
    "artifact_unknown",
    "artifact_conflict",
    "invalid_vote",
    "invalid_router",
    "not_allowed_in_orchestrator",
    "subflow_unknown",
    "subflow_cycle",
    "subflow_unpublished",
    "invalid_gate",
    "jira_write_not_tool_node",
    "jira_write_without_gate",
    "jira_write_not_shown",
    "on_review_invalid",
    "copilot_connection_required",
    "no_writer_before",
    "tool_node_only",
    "evidence_not_in_loop",
    "evidence_unknown_writer",
    "invalid_evidence",
    "invalid_protect",
    "allow_unknown_writer",
    "protected_change_without_gate",
    "start_from_unknown_writer",
    "start_from_without_gate",
    "start_from_not_allowed",
    "invalid_review",
    "review_unknown_writer",
    "review_not_in_loop",
    "invalid_gate_review",
    "breakers_out_of_range",
    "paths_without_writes",
    "invalid_paths",
    "lethal_trifecta",
    "features_invalid",
    "features_without_frozen_tests",
    "features_cap_exceeded",
    "missing_rationale",
    "missing_citation",
    "unknown_section",
    "adapt_frozen",
    "not_in_place",
    "invalid_run_record",
    "unknown_skill",
    "skill_unpublished",
    "duplicate_skill",
    "skill_tool_not_granted",
    "unknown_tool_connection",
    "connection_not_mcp",
    "resource_uri_invalid",
    "duplicate_resource",
    "unknown_prompt",
    "prompt_unpublished",
    "prompt_argument_missing",
    "prompt_argument_unknown",
    "custom_tool_unpinned",
    "unknown_custom_tool",
    "custom_tool_unpublished",
    "custom_tool_conflict",
    "custom_write_not_tool_node",
    "custom_write_without_gate",
    "invalid_args",
]


class ValidationIssue(_Base):
    """One reason a workflow cannot run: what is wrong (`code`), where (`path`, `node_id`) and
    what to change (`message`). A `policy_limit` issue also names the `limit`, its `value` and
    what the spec would reach (`observed`)."""

    code: IssueCode = Field(description="The kind of problem; stable, so clients may branch on it.")
    path: str = Field(
        description="Where in the spec, by its JSON field names, e.g. `root.steps[1].body`; "
        "empty for the document itself.",
        examples=["root.steps[1].body"],
    )
    node_id: str | None = Field(default=None, description="The node to fix, if there is one.")
    message: str = Field(description="The problem and what to change, for people.")
    limit: PolicyLimit | None = None
    value: int | None = Field(default=None, description="The limit's value.")
    observed: int | None = Field(default=None, description="What the spec would reach.")


def messages(issues: list[ValidationIssue]) -> list[str]:
    """The issues' messages, in order."""
    return [issue.message for issue in issues]


def duplicate_id_issues(root: Node) -> list[ValidationIssue]:
    """Each node under `root` whose id an earlier node already uses, in run order."""
    issues: list[ValidationIssue] = []
    seen: dict[str, str] = {}
    for path, node in iter_nodes(root):
        if node.id not in seen:
            seen[node.id] = path
            continue
        issues.append(
            ValidationIssue(
                code="duplicate_node_id",
                path=path,
                node_id=node.id,
                message=f"duplicate node id {node.id!r} at {path} (first used at "
                f"{seen[node.id]}); node ids must be unique",
            )
        )
    return issues


def publish_gate_issues(root: Node) -> list[ValidationIssue]:
    """Why the publishing nodes under `root` are not safe to run, in run order (depth first);
    empty if they are. Each must be a tool node whose `from_node` names an earlier writer (an
    orchestrator whose tasks write publishes its integration branch, 6.3), with a gate between
    that writer and itself, so a human approves what is published."""
    issues: list[ValidationIssue] = []
    seen: list[tuple[str, Node]] = []
    tasked = task_workers(root)
    loops: set[str] = set()
    for path, node in iter_nodes(root):
        if isinstance(node, OrchestratorNode):
            seen.append((_runs_in(path, loops), node))
            continue
        if isinstance(node, LoopNode):
            loops.add(path)
        if isinstance(node, SequenceNode | LoopNode | MapNode | ParallelNode | RouterNode):
            continue
        for tool in sorted(PUBLISH_TOOLS.intersection(node_tools(node))):
            if not isinstance(node, ToolNode):
                message = f"node {node.id!r}: {tool} can only be called by a tool node"
                issues.append(
                    ValidationIssue(
                        code="publish_not_tool_node", path=path, node_id=node.id, message=message
                    )
                )
                continue
            # A writer or gate on a route of a router may not have run: only those whose
            # route holds the publisher too count.
            earlier = [n for at, n in seen if within(path, scope_of(at))]
            if found := _publish_issue(node, earlier, tasked):
                code, message = found
                issues.append(
                    ValidationIssue(code=code, path=path, node_id=node.id, message=message)
                )
        seen.append((_runs_in(path, loops), node))
    return issues


def _runs_in(path: str, loops: Collection[str]) -> str:
    """`path` as where its node runs for the nodes after it: a loop's body runs at least once and
    ends before the nodes after the loop (6.9), so a node in it counts as at its loop's place."""
    scope = scope_of(path)
    while scope.endswith(".body") and scope.removesuffix(".body") in loops:
        path = scope.removesuffix(".body")
        scope = scope_of(path)
    return path


def publish_gate_errors(root: Node) -> list[str]:
    """The messages of `publish_gate_issues`."""
    return messages(publish_gate_issues(root))


def _publish_issue(
    node: "ToolNode", earlier: list[Node], tasked: Mapping[str, str] | None = None
) -> tuple[IssueCode, str] | None:
    source = node.args.get("from_node")
    if not isinstance(source, str):
        return (
            "reference",
            f"node {node.id!r}: {node.tool} needs `from_node`, the writer to publish",
        )
    if (orchestrator := (tasked or {}).get(source)) is not None:
        return (
            "reference",
            f"node {node.id!r}: `from_node` {source!r} is a worker of {orchestrator!r}, which "
            f"writes once per task; publish {orchestrator!r}, its integration branch, instead",
        )
    ids = [n.id for n in earlier]
    if source not in ids:
        return (
            "reference",
            f"node {node.id!r}: `from_node` {source!r} is not a node that runs before it",
        )
    writer = earlier[ids.index(source)]
    if not _writes(writer):
        return "reference", f"node {node.id!r}: `from_node` {source!r} is not a writer"
    # A step that commits onto the writer's branch (7.5) changes what is published, too.
    last = max(i for i, n in enumerate(earlier) if n.id == source or commits_into(n) == source)
    between = earlier[last + 1 :]
    if not any(isinstance(n, GateNode) for n in between):
        return (
            "publish_without_gate",
            f"node {node.id!r}: {node.tool} must come after a gate that follows {source!r}, so "
            "a human approves what is published",
        )
    return None


def engine_only_args_issues(root: Node) -> list[ValidationIssue]:
    """`reference` on each outward write whose `args` set `plan` or `expect` (13.8): only the
    engine passes them. A spec that set `plan` would have a gate approve a dry run that writes
    nothing, and one that set `expect` could forge the precondition the write checks."""
    return [
        ValidationIssue(
            code="reference",
            path=f"{path}.args.{name}",
            node_id=node.id,
            message=f"node {node.id!r}: `{name}` is passed by the engine only (the plan of "
            f"{node.tool}); remove it from `args`",
        )
        for path, node in iter_nodes(root)
        if isinstance(node, ToolNode) and node.tool in OUTWARD_WRITE_TOOLS
        for name in sorted((ENGINE_ONLY_ARGS | {RECORD_ARG}) & set(node.args))
    ]


def build_tool_issues(root: Node) -> list[ValidationIssue]:
    """Each node under `root` other than a tool node that names a build tool (`build.restore`,
    13.2), in run order: it opens a route out of the sandbox, so a step the author draws calls it,
    never an agent."""
    return [
        ValidationIssue(
            code="tool_node_only",
            path=path,
            node_id=node.id,
            message=f"node {node.id!r}: {tool} can only be called by a tool node",
        )
        for path, node in iter_nodes(root)
        if not isinstance(node, ToolNode)
        for tool in sorted(BUILD_TOOLS.intersection(node_tools(node)))
    ]


def jira_write_issues(root: Node) -> list[ValidationIssue]:
    """Why the Jira writes under `root` (`jira.comment`, `jira.transition`, 7.2) are not safe to
    run, in run order; empty if they are. Each must be a tool node (`jira_write_not_tool_node`)
    after a gate in its scope (`jira_write_without_gate`), and name its issue (`issue`, or
    `issue_from: "request"`) and, for a comment, its text (`body` or `body_from`), else
    `reference`. A comment whose text comes from an artifact (`body_from`) must be shown at that
    gate: the gate directly follows the step that writes it (a gate shows its input, the step
    before it), and nothing writes it again after the gate (`jira_write_not_shown`)."""
    issues: list[ValidationIssue] = []
    seen: list[tuple[str, Node]] = []
    loops: set[str] = set()
    at_path = dict(iter_nodes(root))
    for path, node in iter_nodes(root):
        if isinstance(node, LoopNode):
            loops.add(path)
        for tool in sorted(JIRA_WRITE_TOOLS.intersection(node_tools(node))):
            found = _jira_write_issue(node, tool, path, seen, at_path)
            if found is not None:
                code, message = found
                issues.append(
                    ValidationIssue(code=code, path=path, node_id=node.id, message=message)
                )
        seen.append((_runs_in(path, loops), node))
    return issues


def _jira_write_issue(
    node: Node,
    tool: str,
    path: str,
    seen: list[tuple[str, Node]],
    at_path: Mapping[str, Node],
) -> tuple[IssueCode, str] | None:
    if not isinstance(node, ToolNode):
        return (
            "jira_write_not_tool_node",
            f"node {node.id!r}: {tool} can only be called by a tool node, after a gate",
        )
    args = node.args
    issue, issue_from = args.get("issue"), args.get("issue_from")
    if (issue is None) == (issue_from is None) or (
        issue is not None and not (isinstance(issue, str) and issue.strip())
    ):
        return (
            "reference",
            f"node {node.id!r}: {tool} needs either `issue` (a key such as PROJ-12) or "
            '`issue_from: "request"`',
        )
    if issue_from is not None and issue_from not in JIRA_ISSUE_FROM:
        return (
            "reference",
            f'node {node.id!r}: `issue_from` can only be "request", the run\'s request',
        )
    body, body_from = args.get("body"), args.get("body_from")
    if tool == "jira.comment" and not (
        (isinstance(body, str) and body.strip()) or isinstance(body_from, str)
    ):
        return "reference", f"node {node.id!r}: {tool} needs `body` or `body_from`"
    to = args.get("to")
    if tool == "jira.transition" and not (isinstance(to, str) and to.strip()):
        return "reference", f"node {node.id!r}: {tool} needs `to`, the transition or status"
    if "links_from" in args and (problem := _links_problem(node, tool, path, seen)) is not None:
        return "reference", problem
    earlier = [(at, n) for at, n in seen if within(path, scope_of(at))]
    gates = [i for i, (_, n) in enumerate(earlier) if isinstance(n, GateNode)]
    if not gates:
        return (
            "jira_write_without_gate",
            f"node {node.id!r}: {tool} must come after a gate, so a human approves what is "
            "written to Jira",
        )
    if tool != "jira.comment" or not isinstance(body_from, str):
        return None
    gate_at, gate = earlier[gates[-1]]
    shown = _previous_step(gate_at, at_path)
    rewritten = [n for _, n in earlier[gates[-1] + 1 :] if _artifact_written(n) == body_from]
    if shown is None or _artifact_written(shown) != body_from or rewritten:
        return (
            "jira_write_not_shown",
            f"node {node.id!r}: the gate {gate.id!r} before it must directly follow the step "
            f"that writes {body_from!r}, and nothing may write it again after the gate, so the "
            "approver reads the comment that is posted",
        )
    return None


def _model_driven(node: Node) -> bool:
    """Whether a model decides something at `node`: an agent, an orchestrator (its hub), a
    reduce that runs an agent, or a router that has a classifier."""
    match node:
        case AgentNode() | OrchestratorNode():
            return True
        case ReduceNode():
            return node.strategy == "agent"
        case RouterNode():
            return node.classifier is not None
        case _:
            return False


def _pick(found: list[tuple[str, str]], avoid: str | None = None) -> tuple[str, str]:
    """The first of `found`, preferring a tool other than `avoid` so a message names as many
    tools as the flow has."""
    return next((f for f in found if f[0] != avoid), found[0])


def custom_write_issues(root: Node, custom: CustomPins) -> list[ValidationIssue]:
    """Why the writing user tools (15.4) under `root` are not safe to run, in run order: one named
    by anything but a tool node (`custom_write_not_tool_node`), with no gate before it in its scope
    (`custom_write_without_gate`), or inside a loop, map, parallel or orchestrator, where one
    approval would be repeated (`not_allowed_in_loop`, `_map`, `_parallel`, `_orchestrator`).
    `custom` holds the tools the workflow pins; any user tool may not set `plan` or `expect`, which
    only the engine passes."""
    writing = {name for name, entry in custom.items() if entry.writes}
    issues: list[ValidationIssue] = []
    seen: list[tuple[str, Node]] = []
    loops: set[str] = set()
    placed = list(iter_nodes(root))
    for path, node in placed:
        if isinstance(node, LoopNode):
            loops.add(path)
        if isinstance(node, ToolNode) and is_custom(node.tool):
            for name in sorted((ENGINE_ONLY_ARGS) & set(node.args)):
                issues.append(
                    ValidationIssue(
                        code="reference",
                        path=f"{path}.args.{name}",
                        node_id=node.id,
                        message=f"node {node.id!r}: `{name}` is passed by the engine only; "
                        "remove it from `args`",
                    )
                )
        for tool in sorted(writing.intersection(node_tools(node))):
            if not isinstance(node, ToolNode):
                issues.append(
                    ValidationIssue(
                        code="custom_write_not_tool_node",
                        path=path,
                        node_id=node.id,
                        message=f"node {node.id!r}: {tool} writes, so only a tool node may call "
                        "it, after a gate",
                    )
                )
                continue
            for above_path, above in placed:
                if above_path == path or not path.startswith((f"{above_path}.", f"{above_path}[")):
                    continue
                match above:
                    case LoopNode():
                        kind = "loop"
                    case MapNode():
                        kind = "map"
                    case ParallelNode():
                        kind = "parallel"
                    case OrchestratorNode():
                        kind = "orchestrator"
                    case _:
                        kind = None
                inside = path.startswith((f"{above_path}.body", f"{above_path}.branches["))
                if kind is not None and inside:
                    issues.append(
                        ValidationIssue(
                            code=_NOT_ALLOWED[kind],
                            path=path,
                            node_id=node.id,
                            message=f"{kind} {above.id!r} at {above_path}: {tool} writes, and a "
                            f"{kind} would repeat it after one approval; call it from a step "
                            "after the gate instead",
                        )
                    )
            earlier = [(at, n) for at, n in seen if within(path, scope_of(at))]
            if not any(isinstance(n, GateNode) for _, n in earlier):
                issues.append(
                    ValidationIssue(
                        code="custom_write_without_gate",
                        path=path,
                        node_id=node.id,
                        message=f"node {node.id!r}: {tool} writes, so it must come after a gate "
                        "a person decides at",
                    )
                )
        seen.append((_runs_in(path, loops), node))
    return issues


_NOT_ALLOWED: dict[str, IssueCode] = {
    "loop": "not_allowed_in_loop",
    "map": "not_allowed_in_map",
    "parallel": "not_allowed_in_parallel",
    "orchestrator": "not_allowed_in_orchestrator",
}


def trifecta_issues(
    root: Node,
    input_kind: str = "text",
    repo_rules: bool = True,
    custom: CustomPins | None = None,
) -> list[ValidationIssue]:
    """`lethal_trifecta` (13.9) on each node that can send data out where the flow has given a
    model private data and untrusted input it could send, in run order.

    The legs are the tools' (`agentic_engine.tool_manifests`). A node that calls a tool that sends
    out (and is not exempt) is flagged when the legs of every node that ran before it, the run's
    context (`input_kind`: a Jira issue or a spec file from the repo; `repo_rules`: the repo's
    rule files every agent is told, 15.1, which are repo content) and the node itself hold
    private data and untrusted input, a model-driven node is among them, and no gate in its scope
    came after the last node that added a leg: a gate before the reads shows nobody what goes
    out. A flow with no model has nothing to steer, so it is never flagged."""
    issues: list[ValidationIssue] = []
    seen: list[tuple[str, Node]] = []
    loops: set[str] = set()
    loop_until: dict[str, str] = {}
    private: list[tuple[str, str]] = []
    untrusted: list[tuple[str, str]] = []
    last_leg = -1  # the position in `seen` of the last node that added a private/untrusted leg
    last_leg_id: str | None = None
    model = False
    if input_kind == "jira_issue":
        private.append(("jira.getIssue", "the run's input"))
        untrusted.append(("jira.getIssue", "the run's input"))
    elif input_kind == "spec_file":
        private.append(("repo.read_file", "the run's input"))
        untrusted.append(("repo.read_file", "the run's input"))
    if repo_rules:
        private.append(("repo.read_file", "repo rule files"))
        untrusted.append(("repo.read_file", "repo rule files"))
    for path, node in iter_nodes(root):
        if isinstance(node, LoopNode):
            loops.add(path)
            loop_until[path] = node.until or ""
        own = legs(
            [
                *node_tools(node),
                *(SKILL_TOOLS if isinstance(node, AgentNode) and node.skills else ()),
                *(RESOURCE_TOOLS if isinstance(node, AgentNode) and node.resources else ()),
            ],
            f"{node.id!r}",
            custom,
        )
        gives = bool(own.private or own.untrusted)
        if own.sends_out:
            now_private = [*private, *own.private]
            now_untrusted = [*untrusted, *own.untrusted]
            here = len(seen) if gives else last_leg
            gated = any(
                isinstance(n, GateNode) and i > here and within(path, scope_of(at))
                for i, (at, n) in enumerate(seen)
            )
            if now_private and now_untrusted and (model or _model_driven(node)) and not gated:
                tool = own.sends_out[0][0]
                untrusted_tool, untrusted_at = _pick(now_untrusted)
                private_tool, private_at = _pick(now_private, untrusted_tool)
                after = node.id if gives else last_leg_id
                fix = (
                    f"{node.id!r} holds all three itself: call {tool} from a tool node after a gate"
                    if after == node.id
                    else (
                        f"put a gate after {after!r} and before {node.id!r}"
                        if after is not None
                        else f"put a gate before {node.id!r}"
                    )
                )
                issues.append(
                    ValidationIssue(
                        code="lethal_trifecta",
                        path=path,
                        node_id=node.id,
                        message=f"node {node.id!r}: {tool} sends data out after {untrusted_tool} "
                        f"({untrusted_at}) read untrusted input and {private_tool} "
                        f"({private_at}) read private data; {fix}, so a human sees what goes "
                        "out",
                    )
                )
        if gives:
            private += own.private
            untrusted += own.untrusted
            last_leg, last_leg_id = len(seen), node.id
        model = model or _model_driven(node)
        at = _exit_gate_at(path, node, loop_until) if isinstance(node, GateNode) else path
        seen.append((_runs_in(at, loops), node))
    return issues


def _exit_gate_at(path: str, gate: GateNode, loop_until: Mapping[str, str]) -> str:
    """Where a gate counts for the nodes after its loop: the loop's own place when the loop's
    `until` reads the gate's decision (`results.<gate>.`), as the loop cannot end before the gate
    answered, even if the gate is on a router's route in the body; else `path`."""
    needle = f"results.{gate.id}."
    inside = [
        loop
        for loop, until in loop_until.items()
        if path.startswith(f"{loop}.body") and needle in until
    ]
    return min(inside, key=len) if inside else path


LINKS_FROM_KEYS = frozenset({"pr", "files"})
"""What a Jira comment's `links_from` names (7.5): the publisher whose pull request it links
(`pr`), and the step whose committed files it links in that pull request (`files`)."""


def _links_problem(
    node: ToolNode, tool: str, path: str, seen: list[tuple[str, Node]]
) -> str | None:
    """Why `node`'s `links_from` cannot be resolved, or `None`: only a `jira.comment` of the root
    sequence takes it, naming an earlier root step that publishes (`pr`) and one that commits
    artifacts (`repo.commitArtifacts`, `files`), the latter only with `pr`, since its links are
    into that pull request."""
    links = node.args["links_from"]
    if tool != "jira.comment":
        return f"node {node.id!r}: only jira.comment takes `links_from`"
    if not _is_root_step(path):
        return f"node {node.id!r}: `links_from` needs the comment to be a step of the root sequence"
    if not isinstance(links, dict) or not links or set(links) - LINKS_FROM_KEYS:
        return f"node {node.id!r}: `links_from` takes `pr` and `files`, each a step's id"
    if "files" in links and "pr" not in links:
        return f"node {node.id!r}: `links_from.files` links into a pull request; name it in `pr`"
    earlier = {n.id: n for at, n in seen if _is_root_step(at) or _is_root_loop_step(at)}
    pr, files = earlier.get(str(links.get("pr"))), earlier.get(str(links.get("files")))
    if "pr" in links and not (isinstance(pr, ToolNode) and pr.tool in PUBLISH_TOOLS):
        return (
            f"node {node.id!r}: `links_from.pr` must name an earlier step that opens a pull request"
        )
    if "files" in links and (files is None or commits_into(files) is None):
        return (
            f"node {node.id!r}: `links_from.files` must name an earlier repo.commitArtifacts step"
        )
    return None


def _is_root_step(path: str) -> bool:
    """Whether the node at `path` is a step of the root sequence."""
    return re.fullmatch(r"root\.steps\[\d+\]", path) is not None


def _is_root_loop_step(path: str) -> bool:
    """Whether the node at `path` is under the body of a loop that is a step of the root
    sequence, at any depth (13.4): a step of it, or of a route of a router in it. Whatever it
    does, it has done by the time the run is past that loop."""
    return re.match(r"root\.steps\[\d+\]\.body\.", path) is not None


def _previous_step(path: str, at_path: Mapping[str, Node]) -> Node | None:
    """The step before the node at `path` in its sequence (whose output is that node's input),
    or `None` when it is the first."""
    head, sep, tail = path.rpartition("[")
    index = tail.removesuffix("]")
    if not sep or not tail.endswith("]") or not index.isdigit() or int(index) == 0:
        return None
    return at_path.get(f"{head}[{int(index) - 1}]")


def _artifact_written(node: Node) -> str | None:
    return node.writes if isinstance(node, AgentNode | ToolNode | ReduceNode) else None


def create_repo_issues(root: Node) -> list[ValidationIssue]:
    """Why the nodes under `root` that create the run's repo are not safe to run, in run order;
    empty if they are. Each must be a tool node, a step of the root sequence, and the only one;
    a gate must come before it, so a human approves the new repo, and no node before it may use
    the repo (`repo.*`, `github.*`), which does not exist yet."""
    issues: list[ValidationIssue] = []
    top = {id(step) for step in root.steps} if isinstance(root, SequenceNode) else set[int]()
    earlier: list[Node] = []
    created = False
    for path, node in iter_nodes(root):
        tools = node_tools(node)
        for tool in sorted(CREATE_TOOLS.intersection(tools)):
            found: tuple[IssueCode, str] | None
            if not isinstance(node, ToolNode):
                found = (
                    "create_not_tool_node",
                    f"node {node.id!r}: {tool} can only be called by a tool node",
                )
            elif created:
                found = (
                    "create_not_first",
                    f"node {node.id!r}: a workflow creates at most one repo",
                )
            elif id(node) not in top:
                found = (
                    "create_not_first",
                    f"node {node.id!r}: {tool} must be a step of the root sequence",
                )
            elif user := next((n for n in earlier if _uses_repo(n)), None):
                found = (
                    "create_not_first",
                    f"node {node.id!r}: {tool} must come before {user.id!r}, which uses the repo",
                )
            elif not any(isinstance(n, GateNode) for n in earlier):
                found = (
                    "create_without_gate",
                    f"node {node.id!r}: {tool} must come after a gate, so a human approves the "
                    "new repo",
                )
            else:
                found = None
            if found is not None:
                code, message = found
                issues.append(
                    ValidationIssue(code=code, path=path, node_id=node.id, message=message)
                )
            created = True
        earlier.append(node)
    return issues


def commit_artifacts_issues(root: Node) -> list[ValidationIssue]:
    """Why the nodes under `root` that commit run artifacts onto a branch (`repo.commitArtifacts`,
    7.5) cannot run, in run order; empty if they can. Each must be a tool node and a step of the
    root sequence, or of the body of a loop that is one (13.4), read at least one artifact
    (`reads`: what it commits), name in `into` a writer that runs before it at the top of the run
    (a writer, or an orchestrator whose tasks write; one in a loop's body counts at its loop's
    place, 6.9), and give `dir`, a relative folder of the repo (`reference` otherwise). That a gate
    comes between it and a publish of `into` is `publish_gate_issues`'s check."""
    issues: list[ValidationIssue] = []
    top = _loop_steps(root)
    earlier: list[Node] = []
    loops: set[str] = set()
    for path, node in iter_nodes(root):
        if isinstance(node, LoopNode):
            loops.add(path)
        for tool in sorted(COMMIT_TOOLS.intersection(node_tools(node))):
            found = _commit_issue(node, tool, id(node) in top, earlier)
            if found is not None:
                issues.append(
                    ValidationIssue(code="reference", path=path, node_id=node.id, message=found)
                )
        if not scope_of(_runs_in(path, loops)):  # it runs whenever the run gets past it
            earlier.append(node)
    return issues


def _commit_issue(node: Node, tool: str, at_top: bool, earlier: list[Node]) -> str | None:
    if not isinstance(node, ToolNode):
        return f"node {node.id!r}: {tool} can only be called by a tool node"
    if not at_top:
        return (
            f"node {node.id!r}: {tool} must be a step of the root sequence, or of the body of a "
            "loop that is one"
        )
    if not node.reads:
        return f"node {node.id!r}: {tool} commits the artifacts it reads; give it `reads`"
    if extra := sorted(set(node.args) - {"into", "dir"}):
        return f"node {node.id!r}: {tool} takes `into` and `dir` only, not {extra[0]!r}"
    into = node.args.get("into")
    writer = next((n for n in earlier if n.id == into), None)
    if not isinstance(into, str) or writer is None:
        return (
            f"node {node.id!r}: `into` must name a writer that runs before it at the top of the "
            "run, whose branch it commits to"
        )
    if not _writes(writer):
        return f"node {node.id!r}: `into` {into!r} is not a writer"
    folder = node.args.get("dir")
    if not isinstance(folder, str) or commit_dir_problem(folder) is not None:
        why = commit_dir_problem(folder) if isinstance(folder, str) else "it is missing"
        return f"node {node.id!r}: `dir` must be a relative folder of the repo: {why}"
    return None


def commit_dir_problem(folder: str) -> str | None:
    """Why `folder` cannot be `repo.commitArtifacts`'s `dir`, or `None`: a relative path of
    plain segments (no `..`, no `.git`, no backslash), whose only placeholder is
    `COMMIT_DIR_PLACEHOLDER` or `COMMIT_DIR_SPEC`, not both."""
    if COMMIT_DIR_PLACEHOLDER in folder and COMMIT_DIR_SPEC in folder:
        return f"{folder!r} names both {COMMIT_DIR_PLACEHOLDER} and {COMMIT_DIR_SPEC}"
    plain = folder.replace(COMMIT_DIR_PLACEHOLDER, "issue").replace(COMMIT_DIR_SPEC, "spec")
    if not plain.strip() or plain.startswith("/") or "\\" in plain:
        return f"{folder!r} is not a relative path"
    if "{" in plain or "}" in plain:
        return (
            f"{folder!r} names a placeholder other than {COMMIT_DIR_PLACEHOLDER} or "
            f"{COMMIT_DIR_SPEC}"
        )
    parts = plain.strip("/").split("/")
    if any(part in {"", ".", ".."} or part.lower() == ".git" for part in parts):
        return f"{folder!r} has an empty, '.', '..' or '.git' segment"
    return None


def commits_into(node: Node) -> str | None:
    """The writer whose branch `node` commits run artifacts onto (`repo.commitArtifacts`'s
    `into`), if it does."""
    if not (isinstance(node, ToolNode) and node.tool in COMMIT_TOOLS):
        return None
    into = node.args.get("into")
    return into if isinstance(into, str) else None


def creates_repo(root: Node) -> bool:
    """Whether a node under `root` creates the run's repo."""
    return any(CREATE_TOOLS.intersection(node_tools(node)) for _, node in iter_nodes(root))


REPO_TOOL_PREFIXES = ("repo.", "github.", "scan.", "build.")
"""Tools that work on the run's repo, so a run naming one needs a repo: `repo.*`, `scan.*` and
`build.*` in its sandbox, `github.*` on its GitHub remote."""


def _uses_repo(node: Node) -> bool:
    return any(tool.startswith(REPO_TOOL_PREFIXES) for tool in node_tools(node))


def loop_issues(root: Node) -> list[ValidationIssue]:
    """Why the loops under `root` cannot run, in run order (depth first); empty if they can. A
    loop's `until` must be a valid condition, and its body must not hold a publisher, a Jira
    write, a repo creator, another loop or a map: the issue is on that node, which is the one
    to move. A gate (7.8), a writer and a parallel (13.6) may be in it. An orchestrator may be in
    it (6.9): its worker is checked by `orchestrator_issues`, and its writers, which commit on task
    branches merged into its integration branch, are allowed."""
    issues: list[ValidationIssue] = []
    for path, node in iter_nodes(root):
        if not isinstance(node, LoopNode):
            continue
        try:
            if node.until is not None:
                compile_condition(node.until)
        except ExpressionError as e:
            message = f"loop {node.id!r} at {path}: invalid until: {e}"
            issues.append(
                ValidationIssue(
                    code="invalid_expression", path=path, node_id=node.id, message=message
                )
            )
        if node.features is not None:
            issues += features_issues(root, path, node)
        for inner_path, inner in _outside_workers(node.body, f"{path}.body"):
            if reason := _not_in_loop(inner):
                message = (
                    f"loop {node.id!r} at {path}: {reason} {inner.id!r} at {inner_path} cannot "
                    "be inside a loop yet"
                )
                issues.append(
                    ValidationIssue(
                        code="not_allowed_in_loop",
                        path=inner_path,
                        node_id=inner.id,
                        message=message,
                    )
                )
    return issues


def features_issues(root: Node, path: str, loop: LoopNode) -> list[ValidationIssue]:
    """Why the features loop `loop` (13.10) at `path` cannot run: `max_iterations` is above the
    platform's `feature_passes` (`features_cap_exceeded`); `features.node` is no writer in its body,
    or no other writer wrote the features artifact before the loop, or the loop's body writes it
    (`features_invalid`: only the initializer writes it, and after that only the engine does); or
    the graded writer does not `start_from` the initializer with a gate between them, so the tests
    it must pass are not frozen (`features_without_frozen_tests`)."""
    spec = loop.features
    assert spec is not None
    issues: list[ValidationIssue] = []

    def add(code: IssueCode, at: str, node_id: str, message: str) -> None:
        issues.append(ValidationIssue(code=code, path=at, node_id=node_id, message=message))

    where = f"loop {loop.id!r} at {path}"
    cap = PLATFORM_POLICY.feature_passes
    if loop.max_iterations > cap:
        add(
            "features_cap_exceeded",
            f"{path}.max_iterations",
            loop.id,
            f"{where}: max_iterations {loop.max_iterations} is above the platform's limit of "
            f"{cap} feature passes",
        )
    inside = {n.id: (p, n) for p, n in iter_nodes(loop.body, f"{path}.body")}
    for inner_path, inner in inside.values():
        if getattr(inner, "writes", None) == spec.artifact:
            add(
                "features_invalid",
                f"{inner_path}.writes",
                inner.id,
                f"{where}: {inner.type} {inner.id!r} writes {spec.artifact!r}, which only the "
                "initializer and the engine's verify step write",
            )
    found = inside.get(spec.node)
    if found is None or not isinstance(found[1], AgentNode) or not _writes(found[1]):
        add(
            "features_invalid",
            f"{path}.features.node",
            loop.id,
            f"{where}: features.node {spec.node!r} must be a writer agent in the loop's body",
        )
        return issues
    coder_path, coder = found
    assert isinstance(coder, AgentNode)
    if coder.start_from is None:
        add(
            "features_without_frozen_tests",
            f"{coder_path}.start_from",
            coder.id,
            f"{where}: {coder.id!r} must `start_from` the initializer (with a gate between them), "
            "so the tests it is graded by are frozen for it",
        )
        return issues
    ordered = list(iter_nodes(root))
    origin = next((n for _, n in ordered if n.id == coder.start_from), None)
    if getattr(origin, "writes", None) != spec.artifact:
        add(
            "features_invalid",
            f"{coder_path}.start_from",
            coder.id,
            f"{where}: the initializer {coder.start_from!r} must write {spec.artifact!r} (its "
            "typed output is the first feature list)",
        )
    return issues


def loop_errors(root: Node) -> list[str]:
    """The messages of `loop_issues`."""
    return messages(loop_issues(root))


def _outside_workers(node: Node, path: str) -> Iterator[tuple[str, Node]]:
    """`iter_nodes`, without the nodes of an orchestrator's worker: they run once per task, and
    `orchestrator_issues` checks them."""
    workers: list[str] = []
    for at, inner in iter_nodes(node, path):
        if any(within(at, worker) for worker in workers):
            continue
        if isinstance(inner, OrchestratorNode):
            workers.append(f"{at}.body")
        yield at, inner


def _not_in_loop(node: Node) -> str | None:
    """Why `node` cannot be in a loop's body, or `None`. A gate (7.8: its approval is per pass,
    `approvals.iteration`) and a writer (it commits onto its one branch each pass, as an
    orchestrator's integration branch does, 6.9) may be."""
    tools = set(node_tools(node))
    match node:
        case GateNode():
            return None
        case LoopNode():
            return "loop"
        case MapNode():
            return "map"
        case ParallelNode():
            return None  # 13.6: the review's lenses run again each pass
        case OrchestratorNode():
            return None  # 6.9: planned afresh each iteration, on one integration branch
        case _ if tools & PUBLISH_TOOLS:
            return "publisher"
        case _ if tools == {"jira.comment"}:
            return None  # 7.9: a question is asked again each round; the tool is idempotent
        case _ if tools & JIRA_WRITE_TOOLS:
            return "Jira write"
        case _ if tools & CREATE_TOOLS:
            return "repo creator"
        case _ if tools & WRITE_TOOLS:
            return None
        case _:
            return None


def _not_in_map_or_parallel(node: Node) -> str | None:
    """`_not_in_loop`, and also a gate and a writer, which only a loop's body may hold (7.8)."""
    if isinstance(node, GateNode):
        return "gate"
    if reason := _not_in_loop(node):
        return reason
    if not isinstance(node, OrchestratorNode) and set(node_tools(node)) & WRITE_TOOLS:
        return "writer"
    return None


def map_issues(root: Node) -> list[ValidationIssue]:
    """Why the maps and reduces under `root` cannot run, in run order (depth first); empty if
    they can. A map's `over` must be a valid list expression, and its body must hold only agent,
    tool, sequence and router nodes, none of them a writer or a publisher. A reduce's `from` must
    name a map or a parallel that runs before it, in the same branch, route or body or around it,
    and a vote's `min_votes` must be reachable by that parallel's join (`invalid_vote`; a map's
    item count is only known when it runs)."""
    issues: list[ValidationIssue] = []
    sources: dict[str, MapNode | ParallelNode | OrchestratorNode] = {}
    scopes: dict[str, str] = {}
    for path, node in iter_nodes(root):
        match node:
            case MapNode():
                try:
                    compile_list(node.over)
                except ExpressionError as e:
                    message = f"map {node.id!r} at {path}: invalid over: {e}"
                    issues.append(
                        ValidationIssue(
                            code="invalid_expression", path=path, node_id=node.id, message=message
                        )
                    )
                for inner_path, inner in iter_nodes(node.body, f"{path}.body"):
                    if reason := _not_in_map(inner):
                        message = (
                            f"map {node.id!r} at {path}: {reason} {inner.id!r} at {inner_path} "
                            "cannot be inside a map yet"
                        )
                        issues.append(
                            ValidationIssue(
                                code="not_allowed_in_map",
                                path=inner_path,
                                node_id=inner.id,
                                message=message,
                            )
                        )
                sources[node.id] = node
                scopes[node.id] = scope_of(path)
            case ParallelNode() | OrchestratorNode():
                sources[node.id] = node
                scopes[node.id] = scope_of(path)
            case ReduceNode() if node.from_ not in sources:
                message = (
                    f"reduce {node.id!r} at {path}: `from` {node.from_!r} is not a map, "
                    "parallel or orchestrator that runs before it"
                )
                issues.append(
                    ValidationIssue(code="reference", path=path, node_id=node.id, message=message)
                )
            # A source in a branch, route or body the reduce is not in may not have run.
            case ReduceNode() if not within(path, scopes[node.from_]):
                message = (
                    f"reduce {node.id!r} at {path}: `from` {node.from_!r} runs inside "
                    f"{scopes[node.from_]}, which the reduce is not in; move the reduce there"
                )
                issues.append(
                    ValidationIssue(code="reference", path=path, node_id=node.id, message=message)
                )
            case ReduceNode() if node.min_votes is not None:
                source = sources[node.from_]
                if isinstance(source, ParallelNode) and (why := _votes_unreachable(node, source)):
                    issues.append(
                        ValidationIssue(
                            code="invalid_vote",
                            path=path,
                            node_id=node.id,
                            message=f"reduce {node.id!r} at {path}: {why}",
                        )
                    )
            case _:
                pass
    return issues


def _votes_unreachable(reduce: ReduceNode, parallel: ParallelNode) -> str | None:
    """Why `reduce`'s `min_votes` can never be met by the branches of `parallel` that complete."""
    votes, branches = reduce.min_votes or 0, len(parallel.branches)
    if votes > branches:
        return f"`min_votes` {votes} is more than the {branches} branches of {parallel.id!r}"
    if parallel.join == "any" and votes > 1:
        return f"`min_votes` {votes} needs more than the one branch an `any` join waits for"
    if parallel.join == "quorum" and votes > (parallel.quorum or 0):
        return (
            f"`min_votes` {votes} is more than the {parallel.quorum} branches the quorum join "
            "waits for"
        )
    return None


def map_errors(root: Node) -> list[str]:
    """The messages of `map_issues`."""
    return messages(map_issues(root))


def _not_in_map(node: Node) -> str | None:
    match node:
        # A subflow's called nodes are checked as nodes of the map themselves.
        case AgentNode() | ToolNode() | SequenceNode() | RouterNode() | SubflowNode():
            return _not_in_map_or_parallel(node)
        case _:
            return node.type


def _not_in_parallel(node: Node) -> str | None:
    """Why `node` cannot be in a parallel's branch: as in a map's body, but a branch may also
    hold a parallel, and a reduce that writes no artifact (4.6)."""
    match node:
        case ParallelNode():
            return None
        case ReduceNode():
            return "writing reduce" if node.writes else None
        case _:
            return _not_in_map(node)


def parallel_issues(root: Node) -> list[ValidationIssue]:
    """Why the parallels under `root` cannot run, in run order (depth first); empty if they can.
    A branch must hold only agent, tool, sequence, router and parallel nodes and reduces that
    write no artifact, none of them a writer or a publisher: the issue is on that node, which is
    the one to move."""
    issues: list[ValidationIssue] = []
    for path, node in iter_nodes(root):
        if not isinstance(node, ParallelNode):
            continue
        for i, branch in enumerate(node.branches):
            for inner_path, inner in iter_nodes(branch, f"{path}.branches[{i}]"):
                if reason := _not_in_parallel(inner):
                    message = (
                        f"parallel {node.id!r} at {path}: {reason} {inner.id!r} at {inner_path} "
                        "cannot be inside a parallel yet"
                    )
                    issues.append(
                        ValidationIssue(
                            code="not_allowed_in_parallel",
                            path=inner_path,
                            node_id=inner.id,
                            message=message,
                        )
                    )
    return issues


def router_issues(root: Node) -> list[ValidationIssue]:
    """Why the routers under `root` cannot run, in run order; empty if they can. Each `when` must
    be a valid condition (`invalid_expression`, on the `when`), and each route an agent, tool or
    sequence node (`invalid_router`, on the route)."""
    issues: list[ValidationIssue] = []
    for path, node in iter_nodes(root):
        if not isinstance(node, RouterNode):
            continue
        for i, route in enumerate(node.routes):
            if route.when is None:
                continue
            try:
                compile_condition(route.when, ROUTE_VARIABLES)
            except ExpressionError as e:
                message = f"router {node.id!r} at {path}: route {route.id!r}: invalid when: {e}"
                issues.append(
                    ValidationIssue(
                        code="invalid_expression",
                        path=f"{path}.routes[{i}].when",
                        node_id=node.id,
                        message=message,
                    )
                )
        for route_id, route_path, route in router_routes(node, path):
            if isinstance(route, AgentNode | ToolNode | SequenceNode):
                continue
            message = (
                f"router {node.id!r} at {path}: route {route_id!r} is {route.type} {route.id!r}; "
                "a route is one agent, tool or sequence node (wrap it in a sequence)"
            )
            issues.append(
                ValidationIssue(
                    code="invalid_router", path=route_path, node_id=route.id, message=message
                )
            )
    return issues


def _not_in_orchestrator(node: Node) -> str | None:
    """Why `node` cannot be in an orchestrator's body (its worker) in 6.1: only agent, tool and
    sequence nodes, and no publisher or repo creator. A writer may be there: it writes on its
    task's own branch."""
    tools = set(node_tools(node))
    match node:
        case AgentNode() | ToolNode() | SequenceNode():
            if tools & PUBLISH_TOOLS:
                return "publisher"
            if tools & JIRA_WRITE_TOOLS:
                return "Jira write"
            if tools & CREATE_TOOLS:
                return "repo creator"
            return None
        case _:
            return node.type


def orchestrator_issues(root: Node) -> list[ValidationIssue]:
    """Why the orchestrators under `root` cannot run, in run order; empty if they can. Its body
    may hold only agent, tool and sequence nodes, none of them a publisher or a repo creator
    (`not_allowed_in_orchestrator`, on that node). An orchestrator may not be inside a map, a
    parallel or another orchestrator (the map and parallel rules and this one say so); it may be
    in a loop (6.9)."""
    issues: list[ValidationIssue] = []
    for path, node in iter_nodes(root):
        if not isinstance(node, OrchestratorNode):
            continue
        for inner_path, inner in iter_nodes(node.body, f"{path}.body"):
            if reason := _not_in_orchestrator(inner):
                message = (
                    f"orchestrator {node.id!r} at {path}: {reason} {inner.id!r} at {inner_path} "
                    "cannot be inside an orchestrator's worker yet"
                )
                issues.append(
                    ValidationIssue(
                        code="not_allowed_in_orchestrator",
                        path=inner_path,
                        node_id=inner.id,
                        message=message,
                    )
                )
    return issues


def task_workers(root: Node) -> dict[str, str]:
    """The id of every node in the body of an orchestrator under `root`, to that orchestrator's
    id: nodes that run once per planned task."""
    return {
        inner.id: node.id
        for _, node in iter_nodes(root)
        if isinstance(node, OrchestratorNode)
        for _, inner in iter_nodes(node.body)
    }


def _writes(node: Node) -> bool:
    """Whether `node` has a branch to publish: it may write itself, or it is an orchestrator
    whose tasks may write (their integration branch, 6.3)."""
    if isinstance(node, OrchestratorNode):
        return any(WRITE_TOOLS.intersection(node_tools(n)) for _, n in iter_nodes(node.body))
    return bool(WRITE_TOOLS.intersection(node_tools(node)))


def _subtree_end(ordered: list[tuple[str, Node]], index: int) -> int:
    """The index of the last node under the node at `ordered[index]` (itself if it has none)."""
    path = ordered[index][0]
    end = index
    for i in range(index + 1, len(ordered)):
        if ordered[i][0].startswith((f"{path}.", f"{path}[")):
            end = i
        else:
            break
    return end


def _in_map_or_parallel(root: Node) -> set[str]:
    """The ids of the nodes inside a map or a parallel, at any depth."""
    ids: set[str] = set()
    for _, node in iter_nodes(root):
        if isinstance(node, MapNode | ParallelNode):
            ids.update(n.id for _, n in iter_nodes(node) if n is not node)
    return ids


def start_from_issues(root: Node) -> list[ValidationIssue]:
    """Why the `start_from` of a node under `root` cannot work (13.5), in run order: the node is
    no writer, or is in a map, a parallel or an orchestrator's body (`start_from_not_allowed`);
    the source is not a writer that completes before it (`start_from_unknown_writer`); or no
    gate comes between them (`start_from_without_gate`), so a person has not approved what the
    node would start from."""
    ordered = list(iter_nodes(root))
    tasked = task_node_ids(root)
    apart = _in_map_or_parallel(root)
    loops = {p for p, n in ordered if isinstance(n, LoopNode)}
    issues: list[ValidationIssue] = []
    for index, (path, node) in enumerate(ordered):
        if not isinstance(node, AgentNode | OrchestratorNode) or node.start_from is None:
            continue
        source = node.start_from
        where = f"{node.type} {node.id!r} at {path}"

        def issue(code: IssueCode, message: str, path: str = path, node: Node = node) -> None:
            issues.append(
                ValidationIssue(
                    code=code, path=f"{path}.start_from", node_id=node.id, message=message
                )
            )

        if not _writes(node):
            issue(
                "start_from_not_allowed",
                f"{where}: `start_from` is for a writer; this node has no write tool",
            )
            continue
        if node.id in apart or (node.id in tasked and not isinstance(node, OrchestratorNode)):
            issue(
                "start_from_not_allowed",
                f"{where}: `start_from` cannot be used in a map, a parallel or an orchestrator's "
                "body; start the orchestrator itself from the writer",
            )
            continue
        if source == node.id:
            issue("start_from_unknown_writer", f"{where}: `start_from` cannot name the node itself")
            continue
        found = [i for i, (_, n) in enumerate(ordered) if n.id == source]
        origin = ordered[found[0]][1] if found else None
        if (
            origin is None
            or not _writes(origin)
            or (origin.id in tasked and not isinstance(origin, OrchestratorNode))
        ):
            issue(
                "start_from_unknown_writer",
                f"{where}: `start_from` {source!r} is not a writer of this workflow",
            )
            continue
        end = _subtree_end(ordered, found[0])
        # A loop's body runs at least once and ends before what follows the loop.
        ran_at = _runs_in(ordered[found[0]][0], loops)
        if end >= index or not within(path, scope_of(ran_at)):
            issue(
                "start_from_unknown_writer",
                f"{where}: `start_from` {source!r} does not complete before this node; "
                "it must run earlier, outside a branch or route this node is not in",
            )
            continue
        if not any(isinstance(n, GateNode) for _, n in ordered[end + 1 : index]):
            issue(
                "start_from_without_gate",
                f"{where}: a gate must come between {source!r} and this node, so a person "
                "approves the work it starts from",
            )
    return issues


def review_issues(root: Node) -> list[ValidationIssue]:
    """Why the review agents under `root` cannot run (13.6), in run order: a tool outside the
    read tools, `reads`, an `input_schema` or an `output_schema`, or a place in a map or an
    orchestrator's body (`invalid_review`: the engine builds its input and types its answer); or
    `of` is no writer that completes before it, or none runs before it when `of` is unset
    (`review_unknown_writer`). A workflow with no writer at all passes with `of` unset: it is a
    composite (6.6) that reviews the writer of its caller, and the caller's expanded workflow is
    checked."""
    ordered = list(iter_nodes(root))
    tasked = task_node_ids(root)
    mapped = {
        inner.id
        for _, node in ordered
        if isinstance(node, MapNode)
        for _, inner in iter_nodes(node)
    }
    writers = writer_node_ids(root) | task_writer_orchestrators(root)
    loops = {p for p, n in ordered if isinstance(n, LoopNode)}
    issues: list[ValidationIssue] = []
    for index, (path, node) in enumerate(ordered):
        if not isinstance(node, AgentNode) or node.review is None:
            continue
        where = f"agent {node.id!r} at {path}"

        def issue(
            code: IssueCode, field: str, message: str, path: str = path, node: Node = node
        ) -> None:
            issues.append(
                ValidationIssue(code=code, path=f"{path}{field}", node_id=node.id, message=message)
            )

        if other := sorted(set(node.tools) - READ_TOOLS):
            issue(
                "invalid_review",
                ".tools",
                f"{where}: a review agent may only read the repo (repo.list_files, "
                f"repo.read_file, repo.search, repo.list_modules, repo.diff, repo.profile), "
                f"not {other}",
            )
        for name, present in (
            ("reads", bool(node.reads)),
            ("input_schema", node.input_schema is not None),
            ("output_schema", node.output_schema is not None),
        ):
            if present:
                issue(
                    "invalid_review",
                    f".{name}",
                    f"{where}: a review agent cannot have `{name}`: the engine builds its input "
                    "and types its findings",
                )
        if node.id in mapped or node.id in tasked:
            issue(
                "invalid_review",
                "",
                f"{where}: a review agent cannot be in a map or an orchestrator's body",
            )
            continue
        candidates = [
            (i, n)
            for i, (_, n) in enumerate(ordered)
            if n.id in writers
            and (node.review.of is None or n.id == node.review.of)
            and _subtree_end(ordered, i) < index
            and within(path, scope_of(_runs_in(ordered[i][0], loops)))
        ]
        if not candidates and node.review.of is None and not writers:
            continue  # a composite (6.6): it reviews the writer of whatever calls it
        if not candidates:
            named = node.review.of
            issue(
                "review_unknown_writer",
                ".review.of" if named else ".review",
                f"{where}: `review.of` {named!r} is not a writer, or an orchestrator whose body "
                "writes, that completes before this node"
                if named
                else f"{where}: no writer runs before this node, so there is no change to review",
            )
    return issues


def task_node_ids(root: Node) -> set[str]:
    """The ids of the orchestrators under `root` and of every node in their bodies: nodes that
    run once per planned task."""
    ids: set[str] = set()
    for _, node in iter_nodes(root):
        if isinstance(node, OrchestratorNode):
            ids.add(node.id)
            ids.update(inner.id for _, inner in iter_nodes(node.body))
    return ids


def tool_issues(root: Node, known_tools: Collection[str] = PLATFORM_TOOLS) -> list[ValidationIssue]:
    """Each tool a node under `root` names that is not one of `known_tools`, in run order."""
    issues: list[ValidationIssue] = []
    known = ", ".join(sorted(known_tools))
    for path, node in iter_nodes(root):
        for tool in node_tools(node):
            if tool in known_tools or is_custom(tool):  # a user tool is checked on its own (15.4)
                continue
            message = (
                f"{node.type} {node.id!r} at {path}: unknown tool {tool!r}; use one of {known}"
            )
            issues.append(
                ValidationIssue(code="unknown_tool", path=path, node_id=node.id, message=message)
            )
    return issues


def writer_before_issues(root: Node) -> list[ValidationIssue]:
    """Each node granted `repo.diff` that no writer runs before, in run order (13.1): the tool
    reads a writer that ran earlier, so it could never return anything. A writer in the body of a
    loop that holds the node counts, since the later iterations come after it; an orchestrator
    whose tasks write counts once its whole subtree has run, and a node in an orchestrator's body
    cannot read its own tasks' writers."""
    tasked = task_node_ids(root)
    loop_writers: list[tuple[set[str], bool]] = []
    ends: set[str] = set()
    for _, node in iter_nodes(root):
        if isinstance(node, LoopNode):
            inside = list(iter_nodes(node.body))
            loop_writers.append(
                (
                    {n.id for _, n in inside},
                    any(_writes(n) and n.id not in tasked for _, n in inside),
                )
            )
        if isinstance(node, OrchestratorNode) and _writes(node):
            ends.add(list(iter_nodes(node))[-1][1].id)
    issues: list[ValidationIssue] = []
    seen = False
    any_writer = any(_writes(n) for _, n in iter_nodes(root))
    for path, node in iter_nodes(root):
        if "repo.diff" in node_tools(node) and not seen:
            looped = any(node.id in ids and writes for ids, writes in loop_writers)
            # A review agent with no writer in its whole workflow is a composite (6.6): it
            # reviews the writer of whatever calls it, which the caller's expansion checks.
            composite = isinstance(node, AgentNode) and node.review is not None and not any_writer
            if not looped and not composite:
                message = (
                    f"{node.type} {node.id!r} at {path}: `repo.diff` reads the work of a writer "
                    "that ran before this node, and none does; put a writer node before it"
                )
                issues.append(
                    ValidationIssue(
                        code="no_writer_before", path=path, node_id=node.id, message=message
                    )
                )
        if node.id not in tasked and not isinstance(node, OrchestratorNode) and _writes(node):
            seen = True
        if node.id in ends:
            seen = True
    return issues


def policy_issues(root: Node, policy: Policy) -> list[ValidationIssue]:
    """Why the spec under `root` cannot run under `policy`, in run order (depth first); empty if
    it can. A loop's `max_iterations` must be within `loop_iterations`, a map's
    `max_concurrency` and a parallel's branches within `agents_alive`, and loops, maps and
    parallels must not nest deeper than `max_depth`, and a gate's `ttl_s` must be within
    `approval_ttl_s`. Agents spawned and wall time are only known at runtime, where the engine
    checks them; agents beyond `agents_alive` at once (a parallel inside a branch) wait there for
    a slot."""
    issues: list[ValidationIssue] = []

    def over(
        node: Node, path: str, limit: PolicyLimit, value: int, observed: int, why: str
    ) -> None:
        issues.append(
            ValidationIssue(
                code="policy_limit",
                path=path,
                node_id=node.id,
                message=f"{node.type} {node.id!r} at {path}: {why}",
                limit=limit,
                value=value,
                observed=observed,
            )
        )

    def visit(node: Node, path: str, depth: int) -> None:
        match node:
            case LoopNode() if (
                node.features is not None and node.max_iterations > policy.feature_passes
            ):
                why = (
                    f"max_iterations {node.max_iterations} is above the workspace limit of "
                    f"{policy.feature_passes} feature passes"
                )
                over(node, path, "feature_passes", policy.feature_passes, node.max_iterations, why)
            case LoopNode() if (
                node.features is None and node.max_iterations > policy.loop_iterations
            ):
                why = (
                    f"max_iterations {node.max_iterations} is above the workspace limit of "
                    f"{policy.loop_iterations}"
                )
                over(
                    node, path, "loop_iterations", policy.loop_iterations, node.max_iterations, why
                )
            case MapNode() | OrchestratorNode() if node.max_concurrency > policy.agents_alive:
                why = (
                    f"max_concurrency {node.max_concurrency} is above the workspace limit of "
                    f"{policy.agents_alive} agents alive"
                )
                over(node, path, "agents_alive", policy.agents_alive, node.max_concurrency, why)
            case ParallelNode() if len(node.branches) > policy.agents_alive:
                why = (
                    f"{len(node.branches)} branches are above the workspace limit of "
                    f"{policy.agents_alive} agents alive"
                )
                over(node, path, "agents_alive", policy.agents_alive, len(node.branches), why)
            case GateNode() if (
                not isinstance(node, WaitForNode)
                and node.ttl_s is not None
                and node.ttl_s > policy.approval_ttl_s
            ):
                why = (
                    f"ttl_s {node.ttl_s} is above the workspace limit of "
                    f"{policy.approval_ttl_s} seconds"
                )
                over(node, path, "approval_ttl_s", policy.approval_ttl_s, node.ttl_s, why)
            case _:
                pass
        match node:
            case LoopNode() | MapNode() | ParallelNode() | OrchestratorNode():
                if depth + 1 > policy.max_depth:
                    why = (
                        f"nesting depth {depth + 1} is above the workspace limit of "
                        f"{policy.max_depth}"
                    )
                    over(node, path, "max_depth", policy.max_depth, depth + 1, why)
                if isinstance(node, ParallelNode):
                    for i, branch in enumerate(node.branches):
                        visit(branch, f"{path}.branches[{i}]", depth + 1)
                else:
                    visit(node.body, f"{path}.body", depth + 1)
            case SequenceNode():
                for i, step in enumerate(node.steps):
                    visit(step, f"{path}.steps[{i}]", depth)
            case RouterNode():
                for _, route_path, route in router_routes(node, path):
                    visit(route, route_path, depth)
            case SubflowNode() if node.call is not None:
                # A call is a level of nesting, so calls nest only as deep as `max_depth`. One
                # that was not resolved has its own issue (`expand_workflow`).
                if depth + 1 > policy.max_depth:
                    why = (
                        f"nesting depth {depth + 1} is above the workspace limit of "
                        f"{policy.max_depth}"
                    )
                    over(node, path, "max_depth", policy.max_depth, depth + 1, why)
                else:
                    visit(node.call, f"{path}.call", depth + 1)
            case _:
                pass

    visit(root, "root", 0)
    return issues


def agents_spawned(node: Node) -> int:
    """The most agents `node` starts, counted before it runs: a router its classifier and its
    largest route. A map's items are only known when it runs, so a map counts none here, and an
    orchestrator only its hub (its workers are counted once it has planned them)."""
    match node:
        case AgentNode():
            return 1
        case ReduceNode():
            return 1 if node.agent is not None else 0
        case ToolNode() | GateNode() | MapNode():
            return 0
        case OrchestratorNode():
            return 1
        case SequenceNode():
            return sum(agents_spawned(step) for step in node.steps)
        case LoopNode():
            return agents_spawned(node.body)
        case ParallelNode():
            return sum(agents_spawned(branch) for branch in node.branches)
        case RouterNode():
            routes = [agents_spawned(route) for _, _, route in router_routes(node, "")]
            return (1 if node.classifier is not None else 0) + max(routes)
        case SubflowNode():
            return 0 if node.call is None else agents_spawned(node.call)


def policy_errors(root: Node, policy: Policy) -> list[str]:
    """The messages of `policy_issues`."""
    return messages(policy_issues(root, policy))


def budget_issues(
    root: Node,
    policy: Policy,
    priced: Callable[[str], bool],
    default_model: str,
    resolved: Mapping[str, tuple[Provider, str | None]] | None = None,
) -> list[ValidationIssue]:
    """Why the budget of `policy` cannot be held to the spec under `root`, in spec order; empty
    if it can, or if there is no budget. Every agent (a reduce's too) must run on a model that
    `priced` knows: its own `model`, else `default_model`. A usage with no price cannot be
    counted against a budget.

    With `resolved` (node id → the provider and model it runs on, 8.3) an agent is checked on the
    model it will run on, and one on Copilot is not checked at all: Copilot is priced by the AI
    credits it reports, not by model."""
    if policy.budget_usd is None:
        return []
    issues: list[ValidationIssue] = []
    for path, node in iter_nodes(root):
        match node:
            case AgentNode():
                model = node.model
            case ReduceNode() if node.agent is not None:
                model = node.agent.model
            case RouterNode() if node.classifier is not None:
                model = node.classifier.model
            case OrchestratorNode():
                model = node.hub.model
            case _:
                continue
        if resolved is not None and node.id in resolved:
            provider, model = resolved[node.id]
            if provider == "copilot":
                continue
        model = model or default_model
        if not priced(model):
            message = (
                f"{node.type} {node.id!r} at {path}: model {model!r} has no price, so the "
                "budget cannot be enforced"
            )
            issues.append(
                ValidationIssue(
                    code="budget_unpriced_model",
                    path=path,
                    node_id=node.id,
                    message=message,
                    limit="budget_usd",
                )
            )
    return issues


def budget_errors(
    root: Node,
    policy: Policy,
    priced: Callable[[str], bool],
    default_model: str,
    resolved: Mapping[str, tuple[Provider, str | None]] | None = None,
) -> list[str]:
    """The messages of `budget_issues`."""
    return messages(budget_issues(root, policy, priced, default_model, resolved))


type PortNode = AgentNode | ToolNode
"""A node that may declare typed ports."""

type PortConsumer = AgentNode | ToolNode | SubflowNode
"""A node whose input may be typed: a port node, or a subflow whose called workflow declares an
`input_schema` (6.6)."""

type PortProducer = AgentNode | ToolNode | ReduceNode | SubflowNode
"""A node whose output may be typed: a port node, a reduce that merges findings, or a subflow
whose called workflow declares an `output_schema` (6.6)."""

FINDINGS_SCHEMA: dict[str, JsonValue] = FindingsReport.model_json_schema()
"""The output schema of a `dedupe` or `vote` reduce: a findings report."""


def output_schema(node: PortProducer) -> dict[str, JsonValue] | None:
    """The schema `node`'s output is typed with, if any (a subflow's is its called workflow's)."""
    if isinstance(node, ReduceNode):
        return FINDINGS_SCHEMA if node.merges else None
    if isinstance(node, AgentNode) and node.review is not None:
        return FINDINGS_SCHEMA  # the engine types a review agent's answer (13.6)
    return node.output_schema


type ArtifactWriter = AgentNode | ToolNode | ReduceNode
"""A node that may write a run artifact."""


_UNTYPED = ReduceNode.model_validate(
    {"type": "reduce", "id": "untyped", "from": "untyped", "strategy": "concat"}
)
"""An artifact's writer when a router's routes write it with different types: a reduce that does
not merge has no typed output, so no port edge is drawn from it."""


@dataclass
class _ArtifactFlow:
    """What `_walk_artifacts` finds: each reader's writers, by artifact name, and the issues."""

    writers: dict[str, dict[str, ArtifactWriter]] = field(
        default_factory=dict[str, dict[str, ArtifactWriter]]
    )
    issues: list[ValidationIssue] = field(default_factory=list[ValidationIssue])


_NOTES = ReduceNode.model_validate(
    {"type": "reduce", "id": "review-notes", "from": "review-notes", "strategy": "concat"}
)
"""The writer of a gate's review notes (13.6): written when the gate is approved, so a router that
only some of its routes reach (a gate in a route that can be skipped) still has it visible
after it: the loop around it only ends on that approval."""

_RUN_INPUT = ReduceNode.model_validate(
    {"type": "reduce", "id": "run-input", "from": "run-input", "strategy": "concat"}
)
"""The writer of an artifact the run is given before its first step (`input_artifacts`, 7.7): it
has no typed output, so no port edge is drawn from it."""


def _walk_artifacts(root: Node, inputs: Collection[str] = ()) -> _ArtifactFlow:
    """Follow the run artifacts under `root` in run order. A read must have a writer that has
    always run before it: an earlier step, not a sibling branch of the same parallel, and not a
    later step of the same loop body (its first iteration would not have it). A map's body may not
    write (its ids repeat for every item), and two branches of one parallel may not write the same
    name. After a parallel, what its branches wrote is visible; after a router, what all its
    routes wrote. The artifacts in `inputs` are written before the first step, from the run's
    input (7.7), and no node may write them."""
    flow = _ArtifactFlow()

    def conflict(node: Node, path: str, why: str) -> None:
        message = f"{node.type} {node.id!r} at {path}: {why}"
        flow.issues.append(
            ValidationIssue(code="artifact_conflict", path=path, node_id=node.id, message=message)
        )

    def unknown(node: Node, path: str, name: str, verb: str) -> None:
        message = (
            f"{node.type} {node.id!r} at {path}: {verb} {name!r}, which no node writes before "
            "it; write it in an earlier step"
        )
        flow.issues.append(
            ValidationIssue(code="artifact_unknown", path=path, node_id=node.id, message=message)
        )

    def visit(node: Node, path: str, seen: dict[str, ArtifactWriter]) -> dict[str, ArtifactWriter]:
        match node:
            case AgentNode() | ToolNode():
                found: dict[str, ArtifactWriter] = {}
                for i, name in enumerate(node.reads):
                    if name in seen:
                        found[name] = seen[name]
                        continue
                    message = (
                        f"{node.type} {node.id!r} at {path}: reads {name!r}, which no node writes "
                        "before it; write it in an earlier step"
                    )
                    flow.issues.append(
                        ValidationIssue(
                            code="artifact_unknown",
                            path=f"{path}.reads[{i}]",
                            node_id=node.id,
                            message=message,
                        )
                    )
                if node.reads:
                    flow.writers[node.id] = found
                body_from = (
                    node.args.get("body_from")
                    if isinstance(node, ToolNode) and node.tool in BODY_FROM_TOOLS
                    else None
                )
                if isinstance(body_from, str) and body_from not in seen:
                    unknown(node, f"{path}.args.body_from", body_from, "takes its body from")
                notes_from = (
                    node.args.get("notes_from")
                    if isinstance(node, ToolNode) and node.tool in PUBLISH_TOOLS
                    else None
                )
                if isinstance(notes_from, str) and notes_from not in seen:
                    unknown(node, f"{path}.args.notes_from", notes_from, "takes its notes from")
                title_from = (
                    node.args.get("title_from")
                    if isinstance(node, ToolNode) and node.tool in PUBLISH_TOOLS
                    else None
                )
                if isinstance(title_from, str) and title_from not in seen:
                    unknown(node, f"{path}.args.title_from", title_from, "takes its title from")
                if isinstance(node, ToolNode) and node.args_from and node.args_from not in seen:
                    unknown(node, f"{path}.args_from", node.args_from, "takes its arguments from")
                spec_from = (
                    node.review.spec_from if isinstance(node, AgentNode) and node.review else None
                )
                if spec_from is not None and spec_from not in seen:
                    unknown(node, f"{path}.review.spec_from", spec_from, "reviews against")
                return {**seen, node.writes: node} if node.writes else seen
            case ReduceNode():
                return {**seen, node.writes: node} if node.writes else seen
            case OrchestratorNode():
                for inner_path, inner in iter_nodes(node.body, f"{path}.body"):
                    if isinstance(inner, AgentNode | ToolNode | ReduceNode) and inner.writes:
                        conflict(
                            inner,
                            inner_path,
                            f"writes {inner.writes!r} inside orchestrator {node.id!r}, which runs "
                            "it once per task; give the orchestrator `writes` instead",
                        )
                visit(node.body, f"{path}.body", seen)
                return {**seen, node.writes: _UNTYPED} if node.writes else seen
            case GateNode():
                evidence = node.evidence
                if (
                    evidence is not None
                    and evidence.checks.criteria != "off"
                    and evidence.criteria_from.endswith(".md")
                    and evidence.criteria_from not in seen
                ):
                    unknown(
                        node,
                        f"{path}.evidence.criteria_from",
                        evidence.criteria_from,
                        "reads its criteria from",
                    )
                if (
                    evidence is not None
                    and evidence.checks.features != "off"
                    and evidence.features_from.endswith(".json")
                    and evidence.features_from not in seen
                ):
                    unknown(
                        node,
                        f"{path}.evidence.features_from",
                        evidence.features_from,
                        "reads its features from",
                    )
                if node.review is not None and node.review.notes is not None:
                    # Approving writes the comments that were not dismissed to `notes`.
                    seen = {**seen, node.review.notes: _NOTES}
                if node.select is None:
                    return seen
                name = node.select.artifact
                if name not in seen:
                    unknown(node, f"{path}.select.artifact", name, "selects from")
                    return seen
                # The chosen items keep the artifact's shape, so its writer types them.
                return {**seen, node.writes: seen[name]} if node.writes else seen
            case SequenceNode():
                for i, step in enumerate(node.steps):
                    seen = visit(step, f"{path}.steps[{i}]", seen)
                return seen
            case LoopNode():
                return visit(node.body, f"{path}.body", seen)
            case MapNode():
                for inner_path, inner in iter_nodes(node.body, f"{path}.body"):
                    if isinstance(inner, AgentNode | ToolNode | ReduceNode) and inner.writes:
                        conflict(
                            inner,
                            inner_path,
                            f"writes {inner.writes!r} inside map {node.id!r}, which runs it once "
                            "per item; write it after the map (e.g. from a reduce)",
                        )
                visit(node.body, f"{path}.body", seen)
                return seen
            case ParallelNode():
                after = dict(seen)
                by_branch: dict[str, str] = {}
                for i, branch in enumerate(node.branches):
                    branch_path = f"{path}.branches[{i}]"
                    wrote = visit(branch, branch_path, seen)
                    for name, writer in wrote.items():
                        if seen.get(name) is writer:
                            continue
                        if name in by_branch:
                            conflict(
                                writer,
                                branch_path,
                                f"writes {name!r}, which branch {by_branch[name]!r} of parallel "
                                f"{node.id!r} also writes; branches run at the same time",
                            )
                            continue
                        by_branch[name] = branch.id
                        after[name] = writer
                return after
            case RouterNode():
                # One route runs: a name is written after the router when every route writes
                # it. Its typed producer is the routes' writer when they all type it alike;
                # otherwise a reader of it has none.
                wrote = [visit(r, at, seen) for _, at, r in router_routes(node, path)]
                if node.otherwise == "skip":
                    wrote.append({})  # skipped: no route wrote anything
                after = dict(seen)
                for name, writer in wrote[0].items():
                    writers = [w.get(name) for w in wrote]
                    if seen.get(name) is writer or any(w is None for w in writers):
                        continue
                    alike = all(
                        w is not None and output_schema(w) == output_schema(writer) for w in writers
                    )
                    after[name] = writer if alike else _UNTYPED
                for written in wrote:
                    after.update({n: w for n, w in written.items() if w is _NOTES})
                return after
            case SubflowNode():
                # The called workflow runs in this run: what it writes is the run's.
                return seen if node.call is None else visit(node.call, f"{path}.call", seen)

    for path, node in iter_nodes(root):
        writes = getattr(node, "writes", None)
        if writes is not None and writes in inputs:
            conflict(
                node,
                path,
                f"writes {writes!r}, which the run is given as its input; write another name",
            )
    visit(root, "root", dict.fromkeys(inputs, _RUN_INPUT))
    return flow


def artifact_issues(root: Node, inputs: Collection[str] = ()) -> list[ValidationIssue]:
    """Why the run artifacts under `root` cannot be exchanged, in run order: a read with no
    earlier writer (`artifact_unknown`, on the read), and a write that races
    (`artifact_conflict`, on the writer). The artifacts in `inputs` are the run's from its
    input (`input_artifacts`)."""
    return _walk_artifacts(root, inputs).issues


def artifact_writers(root: Node) -> dict[str, dict[str, ArtifactWriter]]:
    """For each node under `root` that reads run artifacts, the node that last wrote each of
    them before it (names with no earlier writer left out)."""
    return _walk_artifacts(root).writers


def port_edges(root: Node) -> list[tuple[PortProducer, PortConsumer, str]]:
    """Each place under `root` where one node's output is the next agent or tool node's input, as
    `(producer, consumer, consumer's path)` in run order: consecutive steps of a sequence (nested
    sequences flattened), looking through gates, which pass their input on unchanged. The producer
    is an agent or tool node, or a reduce that merges findings (its output is a findings report).
    A resolved subflow (6.6) is a consumer when its called workflow declares an `input_schema` (and
    it has no `input` expression of its own) and a producer when it declares an `output_schema`;
    an untyped one breaks the edge. A loop, map, parallel, router or other reduce between two
    steps breaks the edge: its output is not typed. A node that reads one run artifact takes it
    from the artifact's last writer instead (if that is a producer), and one that reads several
    has no producer."""
    edges: list[tuple[PortProducer, PortConsumer, str]] = []
    writers = artifact_writers(root)

    def steps(node: Node, path: str) -> Iterator[tuple[str, Node]]:
        if isinstance(node, SequenceNode):
            for i, step in enumerate(node.steps):
                yield from steps(step, f"{path}.steps[{i}]")
        else:
            yield path, node

    def visit(node: Node, path: str) -> None:
        previous: PortProducer | None = None
        for step_path, step in steps(node, path):
            match step:
                case AgentNode() | ToolNode():
                    if step.reads:
                        read = writers.get(step.id, {})
                        source = read.get(step.reads[0]) if len(step.reads) == 1 else None
                        if isinstance(source, AgentNode | ToolNode) or (
                            isinstance(source, ReduceNode) and source.merges
                        ):
                            edges.append((source, step, step_path))
                    elif previous is not None:
                        edges.append((previous, step, step_path))
                    previous = step
                case GateNode():
                    if step.select is not None:
                        previous = None  # it passes on the chosen items, not its input (6.7)
                case LoopNode() | MapNode() | OrchestratorNode():
                    previous = None
                    visit(step.body, f"{step_path}.body")
                case ParallelNode():
                    previous = None
                    for i, branch in enumerate(step.branches):
                        visit(branch, f"{step_path}.branches[{i}]")
                case RouterNode():
                    previous = None
                    for _, route_path, route in router_routes(step, step_path):
                        visit(route, route_path)
                case ReduceNode():
                    previous = step if step.merges else None
                case SubflowNode():
                    if previous is not None and step.input_schema is not None:
                        edges.append((previous, step, step_path))
                    previous = step if step.output_schema is not None else None
                    if step.call is not None:
                        visit(step.call, f"{step_path}.call")
                case SequenceNode():
                    previous = None

    visit(root, "root")
    return edges


def merge_sources(root: Node) -> list[tuple[ReduceNode, PortNode, str]]:
    """Each node whose output a `dedupe` or `vote` reduce under `root` merges, as
    `(reduce, source, source's path)`: the last step of a map's body or of each parallel branch
    (gates looked through), when it is an agent or tool node."""
    containers: dict[str, tuple[str, MapNode | ParallelNode | OrchestratorNode]] = {}
    found: list[tuple[ReduceNode, PortNode, str]] = []
    for path, node in iter_nodes(root):
        match node:
            case MapNode() | ParallelNode() | OrchestratorNode():
                containers[node.id] = (path, node)
            case ReduceNode() if node.merges and node.from_ in containers:
                at, source = containers[node.from_]
                if isinstance(source, MapNode | OrchestratorNode):
                    outputs = [(f"{at}.body", source.body)]
                else:
                    outputs = [(f"{at}.branches[{i}]", b) for i, b in enumerate(source.branches)]
                for out_path, out in outputs:
                    if last := _last_step(out, out_path):
                        found.append((node, last[1], last[0]))
            case _:
                pass
    return found


def _last_step(node: Node, path: str) -> tuple[str, PortNode] | None:
    """The agent or tool node whose output is `node`'s output, if there is one."""
    match node:
        case AgentNode() | ToolNode():
            return path, node
        case SequenceNode():
            for i in reversed(range(len(node.steps))):
                if not isinstance(node.steps[i], GateNode):
                    return _last_step(node.steps[i], f"{path}.steps[{i}]")
            return None
        case _:
            return None


def port_issues(root: Node) -> list[ValidationIssue]:
    """Why the typed ports under `root` cannot work, in run order: a schema that is not a port's
    schema (`invalid_schema`, on the field), and a consumer whose `input_schema` requires what the
    previous step's `output_schema` does not give (`port_mismatch`, on the consumer). The second
    check is light: required properties must be declared, with the same top-level type."""
    issues: list[ValidationIssue] = []
    broken: set[str] = set()
    for path, node in iter_nodes(root):
        if not isinstance(node, AgentNode | ToolNode):
            continue
        for side, schema in (("input", node.input_schema), ("output", node.output_schema)):
            if schema is None or (problem := schema_problem(schema)) is None:
                continue
            broken.add(node.id)
            issues.append(
                ValidationIssue(
                    code="invalid_schema",
                    path=f"{path}.{side}_schema",
                    node_id=node.id,
                    message=f"{node.type} {node.id!r} at {path}: {side}_schema: {problem}",
                )
            )
    for producer, consumer, path in port_edges(root):
        out, wanted = output_schema(producer), consumer.input_schema
        if out is None or wanted is None or {producer.id, consumer.id} & broken:
            continue
        if why := _port_mismatch(out, wanted, producer.id):
            message = f"{consumer.type} {consumer.id!r} at {path}: input_schema {why}"
            issues.append(
                ValidationIssue(
                    code="port_mismatch", path=path, node_id=consumer.id, message=message
                )
            )
    for reduce, source, path in merge_sources(root):
        if source.output_schema is None or source.id in broken:
            continue
        findings = _properties(source.output_schema).get("findings")
        if findings is None or (_types(findings) and "array" not in _types(findings)):
            message = (
                f"{source.type} {source.id!r} at {path}: reduce {reduce.id!r} merges its output "
                "as a findings report, but its output_schema has no `findings` array"
            )
            issues.append(
                ValidationIssue(code="port_mismatch", path=path, node_id=source.id, message=message)
            )
    return in_run_order(root, issues)


def _port_mismatch(
    out: dict[str, JsonValue], wanted: dict[str, JsonValue], producer: str
) -> str | None:
    given = _properties(out)
    expected = _properties(wanted)
    required = wanted.get("required")
    for name in required if isinstance(required, list) else []:
        if not isinstance(name, str):
            continue
        if name not in given:
            return f"requires {name!r}, which the output_schema of {producer!r} does not declare"
        has, needs = _types(given[name]), _types(expected.get(name))
        if "number" in needs:
            needs.add("integer")
        if has and needs and not has & needs:
            return (
                f"wants {name!r} as {' or '.join(sorted(needs))}, but the output_schema of "
                f"{producer!r} gives {' or '.join(sorted(has))}"
            )
    return None


def _properties(schema: dict[str, JsonValue]) -> dict[str, JsonValue]:
    properties = schema.get("properties")
    return properties if isinstance(properties, dict) else {}


def _types(schema: JsonValue) -> set[str]:
    """A property schema's top-level `type`s; empty when it does not say."""
    if not isinstance(schema, dict):
        return set()
    match schema.get("type"):
        case str() as one:
            return {one}
        case list() as many:
            return {t for t in many if isinstance(t, str)}
        case _:
            return set()


def structure_issues(
    root: Node,
    inputs: Collection[str] = (),
    input_kind: str = "text",
    repo_rules: bool = True,
    custom: CustomPins | None = None,
) -> list[ValidationIssue]:
    """Why the spec under `root` cannot run anywhere, in run order: duplicate node ids, the loop,
    map, parallel and router rules, references to other nodes, a gate before every publisher, the
    rules for creating the repo, typed ports and run artifacts (with `inputs`, the artifacts the
    run is given from its input: `input_artifacts`), and no flow that gives a model private data,
    untrusted input and a way out without a gate (`trifecta_issues`, with the `input_kind` and
    whether the run loads the repo's rule files)."""
    issues = duplicate_id_issues(root) + loop_issues(root) + map_issues(root)
    issues += parallel_issues(root) + router_issues(root) + orchestrator_issues(root)
    issues += publish_gate_issues(root) + create_repo_issues(root) + jira_write_issues(root)
    issues += commit_artifacts_issues(root) + build_tool_issues(root)
    issues += engine_only_args_issues(root)
    issues += trifecta_issues(root, input_kind, repo_rules, custom)
    issues += custom_write_issues(root, custom or {})
    issues += port_issues(root) + artifact_issues(root, inputs) + subflow_issues(root)
    issues += gate_issues(root) + start_from_issues(root) + review_issues(root)
    return in_run_order(root, issues)


def _loop_steps(root: Node) -> set[int]:
    """The nodes a run is sure to have been past when it leaves the root sequence (13.4): its
    steps, and everything in the body of a loop that is one of them, at any depth."""
    steps = root.steps if isinstance(root, SequenceNode) else [root]
    found = {id(step) for step in steps}
    for step in steps:
        if isinstance(step, LoopNode):
            found |= {id(inner) for _, inner in iter_nodes(step.body)}
    return found


def _ending_steps(root: Node) -> set[int]:
    """The steps where a gate's `on_reject: end` can end the run: those of the root sequence, and
    (7.8) those of a loop's body that is itself a step there, through nested sequences."""
    found: set[int] = set()

    def visit(node: Node) -> None:
        steps = node.steps if isinstance(node, SequenceNode) else [node]
        for step in steps:
            found.add(id(step))
            if isinstance(step, LoopNode):
                # A loop's body may be one sequence of steps: a gate there ends the run too.
                visit(step.body)

    visit(root)
    return found


def _evidence_issues(
    root: Node, path: str, node: GateNode, loop: LoopNode | None
) -> list[ValidationIssue]:
    """Why the evidence of the gate `node` (13.3) cannot run: the gate is not in a loop's body
    (`evidence_not_in_loop`), `node` is no writer that runs before it in that body
    (`evidence_unknown_writer`), or the checks or path are not usable
    (`invalid_evidence`)."""
    evidence = node.evidence
    if evidence is None:
        return []

    def issue(code: IssueCode, field: str, message: str) -> ValidationIssue:
        return ValidationIssue(
            code=code, path=f"{path}.evidence{field}", node_id=node.id, message=message
        )

    if loop is None:
        return [
            issue(
                "evidence_not_in_loop",
                "",
                f"gate {node.id!r} at {path}: evidence needs the gate to be in a loop's body, "
                "which the checks send the work back to",
            )
        ]
    found: list[ValidationIssue] = []
    before: list[str] = []
    for _, inner in iter_nodes(loop.body):
        if inner.id == node.id:
            break
        before.append(inner.id)
    writers = writer_node_ids(root) | task_writer_orchestrators(root)
    if evidence.node not in writers or evidence.node not in before:
        why = (
            "is not a writer or an orchestrator whose body writes"
            if evidence.node not in writers
            else f"does not run before the gate in the body of loop {loop.id!r}"
        )
        found.append(
            issue(
                "evidence_unknown_writer",
                ".node",
                f"gate {node.id!r} at {path}: evidence.node {evidence.node!r} {why}",
            )
        )
    checks = evidence.checks
    if all(
        mode == "off"
        for mode in (
            checks.build,
            checks.tests,
            checks.analyzers,
            checks.coverage,
            checks.criteria,
            checks.features,
        )
    ):
        found.append(
            issue("invalid_evidence", ".checks", f"gate {node.id!r} at {path}: every check is off")
        )
    if not 0 <= evidence.coverage_min <= 100:
        found.append(
            issue(
                "invalid_evidence",
                ".coverage_min",
                f"gate {node.id!r} at {path}: evidence.coverage_min is "
                f"{evidence.coverage_min}: use a percentage from 0 to 100",
            )
        )
    if checks.criteria != "off" and not evidence.criteria_from.endswith(".md"):
        found.append(
            issue(
                "invalid_evidence",
                ".criteria_from",
                f"gate {node.id!r} at {path}: evidence.criteria_from {evidence.criteria_from!r} "
                "must be a Markdown (.md) artifact with an `## Acceptance criteria` section",
            )
        )
    if checks.features != "off" and not evidence.features_from.endswith(".json"):
        found.append(
            issue(
                "invalid_evidence",
                ".features_from",
                f"gate {node.id!r} at {path}: evidence.features_from {evidence.features_from!r} "
                "must be a .json artifact",
            )
        )
    if evidence.path.startswith("/") or ".." in evidence.path.split("/"):
        found.append(
            issue(
                "invalid_evidence",
                ".path",
                f"gate {node.id!r} at {path}: evidence.path must stay inside the repository",
            )
        )
    return found


def _gate_review_issues(path: str, node: GateNode, loop: LoopNode | None) -> list[ValidationIssue]:
    """Why the review of the gate `node` (13.6) cannot run: the gate is not in a loop's body
    (`review_not_in_loop`), or `from` is not a `.json` artifact written before the gate in that
    body, typed as findings (`invalid_gate_review`)."""
    review = node.review
    if review is None:
        return []

    def issue(code: IssueCode, field: str, message: str) -> ValidationIssue:
        return ValidationIssue(
            code=code, path=f"{path}.review{field}", node_id=node.id, message=message
        )

    if loop is None:
        return [
            issue(
                "review_not_in_loop",
                "",
                f"gate {node.id!r} at {path}: review needs the gate to be in a loop's body, "
                "which its findings send the work back to",
            )
        ]
    name = review.from_
    writer: ArtifactWriter | None = None
    for _, inner in iter_nodes(loop.body):
        if inner.id == node.id:
            break
        if isinstance(inner, AgentNode | ToolNode | ReduceNode) and inner.writes == name:
            writer = inner
    if not name.endswith(".json") or writer is None:
        why = (
            "must be a .json artifact"
            if not name.endswith(".json")
            else f"is not written before the gate in the body of loop {loop.id!r}"
        )
        return [
            issue(
                "invalid_gate_review",
                ".from",
                f"gate {node.id!r} at {path}: review.from {name!r} {why}",
            )
        ]
    if output_schema(writer) != FINDINGS_SCHEMA:
        return [
            issue(
                "invalid_gate_review",
                ".from",
                f"gate {node.id!r} at {path}: review.from {name!r} is not typed as findings: "
                "write it from a `dedupe` or `vote` reduce, or an agent with the findings schema",
            )
        ]
    return []


def gate_issues(root: Node) -> list[ValidationIssue]:
    """Why the gates under `root` cannot run (6.7): a `select.preselect` that is not a valid
    condition over `item` (`invalid_expression`), and `on_reject: end` on a gate that is not a
    step of the root sequence or of a loop's body there (`invalid_gate`): only there does ending
    skip to the run's end. An
    `on_changes` (7.8) needs a gate in a loop's body, with fewer of them than the loop has
    passes (`invalid_gate`)."""
    top = _ending_steps(root)
    in_loop: dict[int, LoopNode] = {}
    for _, outer in iter_nodes(root):
        if isinstance(outer, LoopNode):
            for _, inner in iter_nodes(outer.body):
                if isinstance(inner, GateNode):
                    in_loop[id(inner)] = outer
    issues: list[ValidationIssue] = []
    for path, node in iter_nodes(root):
        if not isinstance(node, GateNode):
            continue
        if node.select is not None and node.select.preselect is not None:
            try:
                compile_item_condition(node.select.preselect)
            except ExpressionError as e:
                message = f"gate {node.id!r} at {path}: invalid select.preselect: {e}"
                issues.append(
                    ValidationIssue(
                        code="invalid_expression",
                        path=f"{path}.select.preselect",
                        node_id=node.id,
                        message=message,
                    )
                )
        if node.on_changes is not None:
            loop = in_loop.get(id(node))
            if loop is None:
                why = "needs the gate to be in a loop's body, which it sends the work back to"
            elif node.on_changes >= loop.max_iterations:
                why = (
                    f"is at least the {loop.max_iterations} passes of loop {loop.id!r}: it needs "
                    "a pass left to act on the comments"
                )
            else:
                why = ""
            if why:
                message = f"gate {node.id!r} at {path}: on_changes {why}"
                issues.append(
                    ValidationIssue(
                        code="invalid_gate",
                        path=f"{path}.on_changes",
                        node_id=node.id,
                        message=message,
                    )
                )
        issues.extend(_evidence_issues(root, path, node, in_loop.get(id(node))))
        issues.extend(_gate_review_issues(path, node, in_loop.get(id(node))))
        if node.on_reject == "end" and id(node) not in top:
            message = (
                f'gate {node.id!r} at {path}: on_reject "end" needs the gate to be a step of '
                'the root sequence; use "cancel" here'
            )
            issues.append(
                ValidationIssue(
                    code="invalid_gate", path=f"{path}.on_reject", node_id=node.id, message=message
                )
            )
    return issues


def subflow_issues(root: Node) -> list[ValidationIssue]:
    """Why the subflows under `root` cannot run, in run order, as far as their own fields say: an
    `input` that is not a valid expression (`invalid_expression`, on the `input`). What they call
    is checked once resolved (`expand_workflow`)."""
    issues: list[ValidationIssue] = []
    for path, node in iter_nodes(root):
        if not isinstance(node, SubflowNode) or node.input is None:
            continue
        try:
            compile_value(node.input)
        except ExpressionError as e:
            message = f"subflow {node.id!r} at {path}: invalid input: {e}"
            issues.append(
                ValidationIssue(
                    code="invalid_expression",
                    path=f"{path}.input",
                    node_id=node.id,
                    message=message,
                )
            )
    return issues


def in_run_order(root: Node, issues: list[ValidationIssue]) -> list[ValidationIssue]:
    """`issues` sorted by where their node runs under `root` (depth first); an issue on a node's
    field (`root.steps[1].output_schema`) sorts with its node. The sort is stable, and issues on
    no node come first."""
    order = {path: i for i, (path, _) in enumerate(iter_nodes(root))}

    def key(issue: ValidationIssue) -> int:
        return order.get(issue.path, order.get(issue.path.rpartition(".")[0], -1))

    return sorted(issues, key=key)


def writer_node_ids(root: Node, write_tools: Collection[str] = WRITE_TOOLS) -> set[str]:
    """The ids of the nodes under `root` that may call one of `write_tools` (each gets its own
    worktree and branch), but those in an orchestrator's body: they write per task
    (`task_writer_orchestrators`)."""
    tasked = task_node_ids(root)
    return {
        node.id
        for _, node in iter_nodes(root)
        if node.id not in tasked and any(tool in write_tools for tool in node_tools(node))
    }


def task_writer_orchestrators(root: Node, write_tools: Collection[str] = WRITE_TOOLS) -> set[str]:
    """The ids of the orchestrators under `root` whose body holds a node that may call one of
    `write_tools`: each task's writer gets its own worktree and branch, named by
    `task_writer_key`, made on its first call."""
    return {
        node.id
        for _, node in iter_nodes(root)
        if isinstance(node, OrchestratorNode)
        and any(set(write_tools) & set(node_tools(inner)) for _, inner in iter_nodes(node.body))
    }


class WorkflowInput(_Base):
    """What a run of the workflow is given to work on: the first step's input. A workflow that
    needs it (a change to make, a question to answer) says so with `required`, and `label`,
    `description` and `example` tell the person starting a run what to write."""

    required: bool = Field(default=False, description="A run cannot start with an empty input.")
    label: str = Field(
        min_length=1,
        max_length=80,
        description='What the input is, as a field label, e.g. "What should the team change?".',
    )
    description: str | None = Field(
        default=None, max_length=300, description="One more sentence of help under the field."
    )
    example: str | None = Field(
        default=None, max_length=300, description="An example input, shown in the empty field."
    )
    kind: Literal["text", "jira_issue", "spec_file"] = Field(
        default="text",
        description='What the input is: free text, the key of a Jira issue ("jira_issue", '
        '7.5), or a Markdown spec file ("spec_file", 7.7), uploaded or read from the repo. '
        "A run started by hand with an issue key is then told the issue, as a run a Jira "
        "trigger started is; a run given a spec file has it as the run artifact "
        "`spec-input.md` and every agent is told it.",
    )


SPEC_INPUT_ARTIFACT = "spec-input.md"
"""The run artifact that holds a run's spec file (7.7), written before its first step."""

INPUT_WRITER = "$input"
"""The writer an artifact the run is given from its input is stored under (7.7). No node id can
be it, so it names no step."""


def input_artifacts(input: "WorkflowInput | None") -> tuple[str, ...]:
    """The run artifacts a run of a workflow with `input` is given before its first step:
    `spec-input.md` for a spec file (7.7), else none."""
    return (SPEC_INPUT_ARTIFACT,) if input is not None and input.kind == "spec_file" else ()


class OnReview(_Base):
    """What a review comment on the workflow's pull request does (7.6): `@<app> fix this` from
    someone with write access starts a follow-up run, a rerun from the top-level step `from` of
    the latest run on the pull request, which pushes to the same pull request after its gate."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        json_schema_mode_override="validation",
        validate_by_name=True,
        serialize_by_alias=True,
    )

    from_: NodeId = Field(
        alias="from",
        description="The top-level step a follow-up starts at, before the gate and the "
        "`github.openPR` that publishes (a review loop, say).",
    )


def top_steps(root: Node) -> list[Node]:
    """The run's top-level steps: the root sequence's steps, nested sequences flattened, or the
    root alone (`agentic_engine.graph.steps.top_level_steps` on a spec)."""

    def flatten(node: Node) -> Iterator[Node]:
        if isinstance(node, SequenceNode):
            for step in node.steps:
                yield from flatten(step)
        else:
            yield node

    return list(flatten(root))


def on_review_issues(root: Node, on_review: OnReview | None) -> list[ValidationIssue]:
    """Why `on_review` cannot start a follow-up of the workflow under `root` (7.6): `from` is
    not a node (`reference`) or not a top-level step, the workflow has no `github.openPR` or
    more than one, the publish does not come after `from`, or no gate is between them
    (`on_review_invalid`). Empty without `on_review`."""
    if on_review is None:
        return []
    path = "on_review.from"
    source = on_review.from_

    def invalid(message: str, code: IssueCode = "on_review_invalid") -> list[ValidationIssue]:
        return [ValidationIssue(code=code, path=path, node_id=None, message=message)]

    ordered = [node for _, node in iter_nodes(root)]
    ids = [node.id for node in ordered]
    if source not in ids:
        return invalid(f"on_review: `from` {source!r} is not a node of the workflow", "reference")
    if source not in {step.id for step in top_steps(root)}:
        return invalid(
            f"on_review: `from` {source!r} must be a top-level step (a step of the root "
            "sequence), where a follow-up can start"
        )
    publishers = [
        i
        for i, node in enumerate(ordered)
        if isinstance(node, ToolNode) and node.tool in PUBLISH_TOOLS
    ]
    if len(publishers) != 1:
        return invalid(
            "on_review: a follow-up pushes to the pull request the workflow opened, so it needs "
            f"exactly one github.openPR (it has {len(publishers)})"
        )
    start, publish = ids.index(source), publishers[0]
    if publish <= start:
        return invalid(
            f"on_review: `from` {source!r} must come before the github.openPR "
            f"{ids[publish]!r}, so the follow-up publishes its work"
        )
    if not any(isinstance(node, GateNode) for node in ordered[start + 1 : publish]):
        return invalid(
            f"on_review: a gate must come between `from` {source!r} and the github.openPR "
            f"{ids[publish]!r}, so a human approves what a follow-up pushes"
        )
    return []


class ProtectPolicy(_Base):
    """Files no writer may change (13.5), on top of the platform's own list
    (`agentic_engine.protect.PLATFORM_PROTECTED`). `paths` are globs on repo-relative paths (`**`,
    `*`, `?`; case does not matter). `allow` names the writers that may change protected paths
    that match its globs; a gate must follow such a node, so a person approves the change."""

    paths: list[NonEmptyStr] = Field(
        default_factory=list[str],
        max_length=64,
        description="Globs on repo-relative paths that no writer may change.",
        examples=[["tests/**", "**/conftest.py"]],
    )
    allow: dict[NodeId, list[NonEmptyStr]] = Field(
        default_factory=dict[NodeId, list[str]],
        description="Per writer node: the protected paths it may change (globs), with a gate "
        "after it.",
    )


def protect_issues(root: Node, protect: ProtectPolicy | None) -> list[ValidationIssue]:
    """Why `protect` cannot work for the workflow under `root` (13.5): a malformed glob
    (`invalid_protect`), an `allow` on a node that is no writer (`allow_unknown_writer`), or no
    gate after an allowed node before a writer starts from it or something publishes
    (`protected_change_without_gate`). Empty without `protect`."""
    if protect is None:
        return []
    issues: list[ValidationIssue] = []

    def check(path: str, glob: str) -> None:
        if (problem := glob_problem(glob)) is not None:
            issues.append(
                ValidationIssue(
                    code="invalid_protect",
                    path=path,
                    message=f"protect: the pattern {glob!r} {problem}",
                )
            )

    for i, glob in enumerate(protect.paths):
        check(f"protect.paths[{i}]", glob)
    ordered = list(iter_nodes(root))
    tasked = task_node_ids(root)
    writers = {
        n.id: index
        for index, (_, n) in enumerate(ordered)
        if _writes(n) and (isinstance(n, OrchestratorNode) or n.id not in tasked)
    }
    for node_id, globs in protect.allow.items():
        for i, glob in enumerate(globs):
            check(f"protect.allow.{node_id}[{i}]", glob)
        if node_id not in writers:
            issues.append(
                ValidationIssue(
                    code="allow_unknown_writer",
                    path=f"protect.allow.{node_id}",
                    message=f"protect.allow: {node_id!r} is not a writer of this workflow; name "
                    "a node that can write the repo (for an orchestrator, the orchestrator)",
                )
            )
            continue
        end = _subtree_end(ordered, writers[node_id])
        for _, later in ordered[end + 1 :]:
            if isinstance(later, GateNode):
                break
            starts = isinstance(later, AgentNode | OrchestratorNode) and later.start_from == node_id
            if starts or (isinstance(later, ToolNode) and later.tool in PUBLISH_TOOLS):
                issues.append(
                    ValidationIssue(
                        code="protected_change_without_gate",
                        path=f"protect.allow.{node_id}",
                        node_id=node_id,
                        message=f"protect.allow: {node_id!r} may change protected paths, so a "
                        f"gate must follow it before {later.id!r}, where a person approves them",
                    )
                )
                break
    return issues


class BreakersSpec(_Base):
    """A workflow's own circuit-breaker thresholds (13.7), over its workspace's. Each field a
    workflow does not set keeps the workspace's. A value outside the platform range
    (`BREAKER_RANGES`) is a `breakers_out_of_range` issue; no field turns a breaker off."""

    repeat_calls: int | None = Field(
        default=None, description="Calls of one tool with the same arguments in one step (2-50)."
    )
    repeat_errors: int | None = Field(
        default=None, description="Errors with the same text from one tool in one step (2-50)."
    )
    cost_multiple: float | None = Field(
        default=None, description="A step's cost as a multiple of its node's average (1.5-20)."
    )
    cost_floor_usd: float | None = Field(
        default=None, description="USD a step must also cost above the average to trip (0-1000)."
    )
    flip_flops: int | None = Field(
        default=None, description="Times a step rewrites a file back to an earlier content (1-10)."
    )


type AdaptCheckpoint = Literal["step_failed", "reviewer_rejected", "plan_off_estimate"]

ADAPT_CHECKPOINTS: Final[tuple[AdaptCheckpoint, ...]] = (
    "step_failed",
    "reviewer_rejected",
    "plan_off_estimate",
)
"""The moments a run may pause for the Architect to propose a change (9.8), all detected by the
engine."""


class AdaptSettings(_Base):
    """Whether the Architect may adapt a run of this workflow at checkpoints (9.8), over the
    workspace's switch. Unset fields keep the workspace's."""

    enabled: bool | None = Field(
        default=None,
        description="Turns adaptation on or off for this workflow, over the workspace's setting.",
    )
    checkpoints: list[AdaptCheckpoint] | None = Field(
        default=None,
        description="The checkpoints that may pause a run; unset: all three.",
        min_length=1,
    )


class RunRecordSpec(_Base):
    """Whether a run of this workflow writes its record into the repo (14.5), over the
    workspace's setting. Unset fields keep the workspace's."""

    enabled: bool | None = Field(
        default=None,
        description="Turns the run record on or off for this workflow, over the workspace's.",
    )
    include_prompts: bool | None = Field(
        default=None,
        description="Includes each agent step's instructions and input and the approvers' "
        "comments in the record, over the workspace's setting.",
    )


class RepoRulesSpec(_Base):
    """Whether the run reads the repository's rule files (`AGENTS.md`, `CLAUDE.md`,
    `.github/copilot-instructions.md`) and tells its agents them as the repo's conventions
    (15.1). The workspace's own rules apply either way."""

    load: bool = Field(
        default=True,
        description="Read the repo's rule files at the run's base commit and give them to every "
        "agent, as data it follows for how it writes code and which commands it runs. Off, no "
        "agent is told any repo rule file.",
    )


def loads_repo_rules(repo_rules: RepoRulesSpec | None) -> bool:
    """Whether a run of a workflow with `repo_rules` reads the repo's rule files: on unless the
    workflow says `load: false`."""
    return repo_rules is None or repo_rules.load


def run_record_issues(run_record: RunRecordSpec | None) -> list[ValidationIssue]:
    """`invalid_run_record` when the workflow asks for prompts in a record it turns off."""
    if run_record is None or not (run_record.enabled is False and run_record.include_prompts):
        return []
    return [
        ValidationIssue(
            code="invalid_run_record",
            path="run_record.include_prompts",
            message="run_record: `include_prompts` is on, but `enabled` is off; turn the record "
            "on or `include_prompts` off",
        )
    ]


def paths_issues(root: Node) -> list[ValidationIssue]:
    """Why a node's `paths` (13.7) cannot work: a malformed glob (`invalid_paths`), or an agent
    with no write tool to limit (`paths_without_writes`)."""
    issues: list[ValidationIssue] = []
    for path, node in iter_nodes(root):
        if not isinstance(node, AgentNode) or node.paths is None:
            continue
        if not WRITE_TOOLS.intersection(node.tools):
            issues.append(
                ValidationIssue(
                    code="paths_without_writes",
                    path=f"{path}.paths",
                    node_id=node.id,
                    message=f"agent {node.id!r}: `paths` limits where it writes, but it has no "
                    "write tool (repo.write_file); remove `paths` or give it the tool",
                )
            )
        for i, glob in enumerate(node.paths):
            if (problem := glob_problem(glob)) is not None:
                issues.append(
                    ValidationIssue(
                        code="invalid_paths",
                        path=f"{path}.paths[{i}]",
                        node_id=node.id,
                        message=f"agent {node.id!r}: the pattern {glob!r} in `paths` {problem}",
                    )
                )
    return issues


def breakers_issues(breakers: BreakersSpec | None) -> list[ValidationIssue]:
    """`breakers_out_of_range` for each threshold of `breakers` outside its platform range."""
    if breakers is None:
        return []
    issues: list[ValidationIssue] = []
    for name, (low, high) in BREAKER_RANGES.items():
        value = getattr(breakers, name)
        if value is not None and not low <= value <= high:
            issues.append(
                ValidationIssue(
                    code="breakers_out_of_range",
                    path=f"breakers.{name}",
                    message=f"breakers: {name} must be between {low:g} and {high:g}, not {value:g}",
                )
            )
    return issues


class WorkflowSpec(_Base):
    """A versioned workflow document with a single root node."""

    spec_version: Literal["0"]
    id: NodeId
    name: NonEmptyStr
    description: str | None = None
    budget_usd: float | None = Field(
        default=None,
        ge=BUDGET_MIN_USD,
        le=BUDGET_MAX_USD,
        description="USD a run of this workflow may spend, a hard stop once reached. A run's own "
        "budget replaces it; unset, the workspace's default applies (or none).",
    )
    input: WorkflowInput | None = Field(
        default=None,
        description="What a run is given to work on, and whether it must be given; unset, the "
        "input is optional.",
    )
    input_schema: PortSchema | None = Field(
        default=None,
        description="The workflow's typed input (6.6): a subflow that calls it checks its input "
        "against this, and the step before it must declare what it requires.",
    )
    output_schema: PortSchema | None = Field(
        default=None,
        description="The workflow's typed output (6.6): a subflow that calls it checks the called "
        "workflow's output against this, and the step after it reads it as typed.",
    )
    provider: Provider | None = Field(
        default=None,
        description="The provider of every agent that names none of its own; unset means the "
        "workspace default (8.3).",
    )
    protect: ProtectPolicy | None = Field(
        default=None,
        description="Files no writer may change, besides the platform's own list (CI and "
        "analyzer config, always protected), and the writers allowed to change them (13.5).",
    )
    breakers: BreakersSpec | None = Field(
        default=None,
        description="Circuit-breaker thresholds of this workflow, over the workspace's, within "
        "the platform's ranges (13.7).",
    )
    on_review: OnReview | None = Field(
        default=None,
        description="Lets a review comment on the pull request the workflow opened "
        "(`@<app> fix this`) start a follow-up run (7.6); unset, comments start nothing.",
    )
    adapt: AdaptSettings | None = Field(
        default=None,
        description="Lets the Architect propose changes to a run at checkpoints (a step fails, a "
        "reviewer rejects twice, a plan is off the estimate), over the workspace's setting (9.8).",
    )
    run_record: RunRecordSpec | None = Field(
        default=None,
        description="Whether a run writes its record into the repo (`agentic/runs/v1`), over the "
        "workspace's setting (14.5).",
    )
    repo_rules: RepoRulesSpec | None = Field(
        default=None,
        description="Whether the run tells its agents the repo's rule files (`AGENTS.md`, "
        "`CLAUDE.md`, `.github/copilot-instructions.md`) as its conventions; on unless "
        "`load` is false (15.1).",
    )
    custom_tools: list[CustomToolRef] | None = Field(
        default=None,
        max_length=MAX_PINS,
        description="The team's own tools this workflow uses (15.4), each pinned to a published "
        "version, once for the whole workflow. Nodes name one `custom.<id>`.",
        examples=[[{"id": "lookup_owner", "version": 1}]],
    )
    root: Node

    @model_validator(mode="after")
    def _unique_custom_tools(self) -> Self:
        ids = [ref.id for ref in self.custom_tools or []]
        if len(set(ids)) != len(ids):
            raise ValueError("`custom_tools` pins a tool twice; pin each tool once")
        return self

    @model_validator(mode="after")
    def _can_run(self) -> Self:
        # A spec that calls other workflows (6.5) is checked once they are resolved, on the
        # expanded tree (`expand_workflow`): what it reads or publishes may come from them.
        if any(isinstance(node, SubflowNode) for _, node in iter_nodes(self.root)):
            return self
        inputs = input_artifacts(self.input)
        if issues := (
            structure_issues(
                self.root,
                inputs,
                self.input.kind if self.input else "text",
                loads_repo_rules(self.repo_rules),
            )
            + on_review_issues(self.root, self.on_review)
            + protect_issues(self.root, self.protect)
            + breakers_issues(self.breakers)
            + run_record_issues(self.run_record)
            + paths_issues(self.root)
        ):
            raise ValueError("; ".join(messages(issues)))
        return self


def planned_writes(root: Node, custom_writes: Collection[str] = ()) -> dict[str, list[str]]:
    """Each gate under `root` → the outward writes it shows a plan of (13.8), in run order.

    A gate plans every outward write that comes after it, up to the next gate that certainly runs
    before that write (the publish rules' scope: `_runs_in`, `within`), since from there on
    that gate is the one a person decides at. A write on a route the gate is not on is not
    planned by it: the two never run in one pass. A write may be planned by more than one gate,
    and at apply time the plans of the last gate that ran are used. A `wait_for` plans nothing: it
    is no decision.

    SDD's `approve_pr` sits in a route of a router in a loop, so it plans the pull request and
    both Jira writes, while `post_questions` plans only the comment that asks. `custom_writes`
    are the names of the pinned user tools that write (15.4): planned like any outward write."""
    nodes = list(iter_nodes(root))
    loops: set[str] = set()
    runs_at: list[str] = []
    for path, node in nodes:
        if isinstance(node, LoopNode):
            loops.add(path)
        runs_at.append(_runs_in(path, loops))

    def decides(node: Node) -> bool:
        return isinstance(node, GateNode) and not isinstance(node, WaitForNode)

    planned: dict[str, list[str]] = {}
    for at, (path, node) in enumerate(nodes):
        if not decides(node):
            continue
        for later, (write_path, write) in enumerate(nodes[at + 1 :], start=at + 1):
            if not (
                isinstance(write, ToolNode)
                and (write.tool in PLANNED_WRITE_TOOLS or write.tool in custom_writes)
            ):
                continue
            if _exclusive_routes(path, write_path):
                continue
            decided_between = any(
                decides(nodes[i][1])
                and within(write_path, scope_of(runs_at[i]))
                and not _exclusive_routes(nodes[i][0], write_path)
                for i in range(at + 1, later)
            )
            if not decided_between:
                planned.setdefault(node.id, []).append(write.id)
    return planned


def certain_nodes(root: Node) -> set[str]:
    """The ids of the nodes under `root` that every run reaches unless it stops first: those in no
    parallel branch, router route, or map body, a loop's body counting as at its loop's place (a
    loop runs its body at least once). A gate among them certainly runs before what follows it in
    the root sequence (14.5: the gate that plans the run record)."""
    loops: set[str] = set()
    found: set[str] = set()
    for path, node in iter_nodes(root):
        if isinstance(node, LoopNode):
            loops.add(path)
        if scope_of(_runs_in(path, loops)) == "":
            found.add(node.id)
    return found


_ROUTE = re.compile(r"\.(routes\[\d+\]\.then|default)")


def _exclusive_routes(left: str, right: str) -> bool:
    """Whether the nodes at `left` and `right` are on different routes of one router, so one
    pass runs at most one of them."""
    for match in _ROUTE.finditer(left):
        route = left[: match.end()]
        router = left[: match.start()]
        if (right == router or right.startswith((f"{router}.", f"{router}["))) and not within(
            right, route
        ):
            return True
    return False
