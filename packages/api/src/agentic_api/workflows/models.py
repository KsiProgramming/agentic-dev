"""Checking workflow specs before they run, and storing them as versions changed by graph
operations (5.1), restored from an older version (5.7), published as composites (6.6)."""

from datetime import datetime
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from agentic_api.definitions.from_draft import FromDraftIn
from agentic_api.runs.models import TemplateRun
from agentic_api.workflows.evaluation_models import GateOverride, GateRecordOut, HeldVersionOut
from agentic_api.workspaces.models import RunLimits, budget_field
from agentic_engine.nodes import blank_spec
from agentic_engine.spec import MAX_OPS, GraphOp, NodeId, OpErrorCode, ValidationIssue
from agentic_engine.templates import Requirement
from agentic_engine.templates.parameters import (
    MAX_PARAMETERS,
    ParameterIssue,
    TemplateIcon,
    TemplateParameter,
)
from agentic_runtime import Provider


class ValidateWorkflowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow: dict[str, JsonValue] = Field(
        description="The workflow spec to check, as `POST /runs` takes it. It is not parsed "
        "first, so a spec that does not match the schema is answered with its issues."
    )
    workspace_id: UUID | None = Field(
        default=None,
        description="The workspace whose run limits and prices apply. Default: the default "
        "workspace.",
    )
    budget_usd: float | None = budget_field(
        "The budget a run would set. Unset: the workflow's own `budget_usd`, else the workspace's "
        "default budget."
    )


class ValidateWorkflowResponse(BaseModel):
    """Whether the workflow could run in the workspace now; `issues` names every problem."""

    valid: bool
    issues: list[ValidationIssue] = Field(
        description="Each problem with its code, path, node and what to change, in run order. "
        "While the spec does not match the schema, only `schema` issues are listed."
    )
    policy: RunLimits = Field(description="The limits the workflow was checked against.")


class BlankWorkflow(BaseModel):
    """A new workflow with one starter agent, for the builder to grow (5.8)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    id: NodeId | None = Field(
        default=None, description="Default: the name as a slug (`release-notes`)."
    )
    description: str | None = Field(default=None, max_length=2000)
    provider: Provider | None = Field(
        default=None,
        description="The workflow's own `provider` (8.3): every agent that names none runs on "
        "it, the starter agent and those added later. Unset means the workspace default.",
    )


class CreateWorkflowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec: dict[str, JsonValue] | None = Field(
        default=None,
        description="The workflow spec, stored as version 1 under its `id`. It must match the "
        "schema; other issues are returned with it.",
    )
    template: TemplateRun | None = Field(
        default=None,
        description="Instead of `spec`: a template (`GET /templates`) whose spec, built from "
        "`parameters` (its defaults when unset), is stored as version 1 (5.2).",
    )
    blank: BlankWorkflow | None = Field(
        default=None,
        description="Instead of `spec`: a new workflow whose root is a sequence with one "
        "starter agent (5.8).",
    )

    @model_validator(mode="after")
    def _one_spec(self) -> Self:
        given = [b for b in (self.spec, self.template, self.blank) if b is not None]
        if len(given) != 1:
            raise ValueError("give one of `spec`, `template` or `blank`")
        if self.template is not None:
            self.spec = self.template.build_spec().model_dump(mode="json", exclude_none=True)
        if self.blank is not None:
            b = self.blank
            spec = blank_spec(b.name, id=b.id, description=b.description, provider=b.provider)
            self.spec = spec.model_dump(mode="json", exclude_defaults=True)
        return self


class UpdateWorkflowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version: int = Field(
        ge=1, description="The version the ops were made against; it must be the latest."
    )
    ops: list[GraphOp] = Field(
        min_length=1,
        max_length=MAX_OPS,
        description="Graph operations, applied in order, all or nothing.",
    )
    architect_turns: list[UUID] = Field(
        default_factory=list[UUID],
        max_length=50,
        description="The Architect turns (9.5) whose accepted changes these ops hold; each must "
        "be a draft of this workspace. They are kept in the audit entry.",
    )


class PublishWorkflowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, description="The version to publish; it must be able to run.")
    override: GateOverride | None = Field(
        default=None,
        description="Publish although the golden cases refuse it (17.3). Only after an evaluation.",
    )


class ExtractedWorkflowRef(BaseModel):
    """The workflow an `extract` stored (6.6), as version 1."""

    workflow_id: str
    version: int


class RestoreWorkflowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version: int = Field(ge=1, description="The latest version, as the client knows it.")
    version: int = Field(ge=1, description="The older version whose spec becomes the latest.")


class WorkflowVersionResponse(BaseModel):
    """One version of a stored workflow, with what keeps it from running now."""

    workflow_id: str
    version: int
    base_version: int | None = Field(description="The version it was made from; unset for 1.")
    created_at: datetime
    spec: dict[str, JsonValue]
    ops: list[JsonValue] | None = Field(
        description="The graph operations that made it from `base_version`; unset for 1 and "
        "for a restore."
    )
    restored_from: int | None = Field(
        description="The version a restore copied; unset unless a restore made it."
    )
    published_at: datetime | None = Field(
        default=None, description="When this version was published (6.6); unset for a draft."
    )
    published_version: int | None = Field(
        default=None,
        description="The workflow's latest published version (6.6); unset when it was never "
        "published, i.e. it is not a composite.",
    )
    extracted: ExtractedWorkflowRef | None = Field(
        default=None,
        description="With an `extract` op (6.6): the workflow it stored as version 1, which the "
        "new subflow calls.",
    )
    valid: bool = Field(description="Whether it could run in the workspace now.")
    issues: list[ValidationIssue] = Field(
        description="Why it could not run now, as `POST /workflows/{id}/validate` gives them. "
        "A version is stored with its issues; a run of it is refused until they are fixed."
    )


class WorkflowVersionItem(BaseModel):
    version: int
    base_version: int | None
    created_at: datetime
    op_count: int = Field(
        description="Graph operations that made it; 0 for version 1 and a restore."
    )
    restored_from: int | None = Field(description="The version a restore copied, if one did.")
    published_at: datetime | None = Field(
        default=None, description="When it was published (6.6); unset for a draft."
    )
    gate: GateRecordOut | None = Field(
        default=None,
        description="What the golden cases said when it was published (17.3); unset when the "
        "workflow had none.",
    )


class WorkflowVersionsResponse(BaseModel):
    """Every version of a workflow, newest first."""

    items: list[WorkflowVersionItem]


class WorkflowSummary(BaseModel):
    workflow_id: str
    name: str = Field(description="The latest version's name.")
    description: str | None = Field(description="The latest version's description.")
    latest_version: int
    created_at: datetime
    updated_at: datetime = Field(description="When the latest version was made.")
    published_version: int | None = Field(
        default=None,
        description="Its latest published version (6.6); unset when it is not a composite.",
    )


class WorkflowCallerItem(BaseModel):
    """A workflow whose latest version calls the composite (6.6)."""

    workflow_id: str
    name: str
    latest_version: int
    calls_version: int = Field(description="The composite's version it calls.")


class WorkflowCallersResponse(BaseModel):
    """The workflows whose latest version calls this one, by name (6.6)."""

    items: list[WorkflowCallerItem]


class WorkflowsResponse(BaseModel):
    """The workspace's workflows, the most recently changed first (5.8)."""

    items: list[WorkflowSummary]


class OpErrorDetail(BaseModel):
    """The `detail` of a batch of graph operations that cannot apply: the op at `op_index` (unset
    when it is the batch's result: a node left detached, an empty slot, a spec off the schema)
    and the node it is about. Nothing was stored."""

    code: OpErrorCode
    message: str
    op_index: int | None
    node_id: str | None


class WorkflowErrorDetail(BaseModel):
    """The `detail` of a refused create or update: `workflow_exists` (create, or an `extract`
    whose workflow id is taken), `version_conflict` (`base_version` is not the latest, which
    `latest_version` names), `schema` (a spec that does not match the schema, with its
    `issues`), `already_latest` (a restore of the latest version), `already_published` and
    `cannot_publish` (a version that could not run, with its `issues`; 6.6)."""

    code: Literal[
        "workflow_exists",
        "version_conflict",
        "schema",
        "already_latest",
        "already_published",
        "cannot_publish",
    ]
    message: str
    workflow_id: str | None = Field(
        default=None, description="With `workflow_exists`: the workflow that already exists."
    )
    latest_version: int | None = None
    issues: list[ValidationIssue] = Field(default_factory=list[ValidationIssue])


class InvalidParametersDetail(BaseModel):
    """The `detail` of a publish whose parameters cannot be bound to the version (15.2)."""

    code: Literal["invalid_parameters"] = "invalid_parameters"
    message: str
    parameter_issues: list[ParameterIssue] = Field(
        description="Why each parameter cannot be bound: its place in the list, the field, a "
        "code (`parameter_path_not_allowed`, `parameter_kinds_differ`, ...) and a sentence."
    )


class PublishTemplateRequest(BaseModel):
    """Offer a saved version as a template of the workspace (15.2)."""

    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, description="The version to offer; it must be able to run.")
    name: str = Field(min_length=1, max_length=80, description="Shown in the gallery.")
    description: str = Field(default="", max_length=500, description="Shown in the gallery.")
    icon: TemplateIcon
    parameters: list[TemplateParameter] = Field(
        default_factory=list[TemplateParameter],
        max_length=MAX_PARAMETERS,
        description="What a person fills in when they start it, each bound by path to the "
        "version's spec (`setParam`'s addressing). Refused with `invalid_parameters`.",
    )

    override: GateOverride | None = Field(
        default=None,
        description="Publish although the golden cases refuse it (17.3). Only after an evaluation.",
    )
    from_draft: FromDraftIn | None = Field(
        default=None,
        description="The draft whose publishing details this saves (15.5): marked saved.",
    )

    @field_validator("name", mode="before")
    @classmethod
    def _stripped_name(cls, value: object) -> object:
        """A name of spaces is no name."""
        return value.strip() if isinstance(value, str) else value


class TemplateReplaces(BaseModel):
    """The template a publish replaced."""

    version: int = Field(description="The workflow version it offered.")
    template_version: int | None = Field(
        description="Its template version; `null` for a template the learning rule promoted."
    )


class PublishedTemplateOut(BaseModel):
    """A workflow version published as a template (15.2)."""

    workflow_id: str
    version: int = Field(description="The workflow version it offers.")
    template_version: int = Field(description="1 for the first publish, then 2, 3, ...")
    name: str
    description: str
    icon: str
    parameters: list[TemplateParameter]
    parameters_schema: dict[str, Any] = Field(
        description="The JSON Schema of `parameters`, as `GET /templates` gives it."
    )
    requires: list[Requirement] = Field(description="The connections its spec needs.")
    published_at: datetime
    replaces: TemplateReplaces | None = Field(
        default=None, description="The template this publish replaced, if there was one."
    )


class TemplateHistoryItem(BaseModel):
    """One published template version of a workflow."""

    template_version: int
    version: int = Field(description="The workflow version it offered.")
    name: str
    published_at: datetime
    withdrawn_at: datetime | None = None
    withdrawn_reason: str | None = Field(
        default=None,
        description="`replaced` (a newer publish), `unpublished`, or why the learning rule "
        "withdrew it. `null` while it is live.",
    )
    replaced_by: int | None = Field(
        default=None, description="The template version that replaced it."
    )
    gate: GateRecordOut | None = Field(default=None, description="The golden cases' say (17.3).")


class VersionEvidence(BaseModel):
    """What the version's runs say, as the gallery's evidence line does: the dialog warns when
    none completed."""

    runs: int = Field(description="Ended runs of the version, those a person cancelled left out.")
    completed: int


class WorkflowTemplateResponse(BaseModel):
    """A workflow's published template and its history (15.2)."""

    live: PublishedTemplateOut | None = Field(description="What the gallery offers now, if any.")
    history: list[TemplateHistoryItem] = Field(description="Every published version, newest first.")
    evidence: VersionEvidence | None = Field(
        default=None, description="With `?version=`: that version's counted runs."
    )
    held: HeldVersionOut | None = Field(
        default=None,
        description="A highly rated version the golden cases keep from replacing the offered "
        "template (17.3).",
    )
