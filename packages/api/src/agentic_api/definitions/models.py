"""The requests and answers of definitions drafted from a Markdown file (15.5)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from agentic_api.spec_files import SpecFileSource
from agentic_engine.definition_drafts import (
    DefinitionKind,
    DraftedSkill,
    DraftedTemplate,
    DraftedTool,
    NotDrafted,
    RejectedTool,
    SaidAbout,
)
from agentic_runtime import Provider

MAX_NOTE_CHARS = 300

DefinitionStatus = Literal["queued", "running", "ready", "nothing_found", "failed"]


class DraftWorkflowRef(BaseModel):
    """The stored workflow version a template draft fills the publishing details of."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1, le=2_147_483_647)


class DefinitionCreate(BaseModel):
    """A file to draft a definition from. Nothing is created from it: a person edits the draft and
    saves it through the usual forms."""

    model_config = ConfigDict(extra="forbid")

    kind: DefinitionKind
    file: SpecFileSource = Field(description="A `.md` file of at most 64 KB as UTF-8.")
    repo: str | None = Field(
        default=None, max_length=200, description="`owner/name`, for a file from the repo."
    )
    note: str | None = Field(
        default=None,
        max_length=MAX_NOTE_CHARS,
        description="What to draft, such as `only the refund endpoints`.",
    )
    workflow: DraftWorkflowRef | None = Field(
        default=None, description="Required for a template: the version being published."
    )
    provider: Provider | None = Field(default=None, description="Default: the workspace's.")
    model: str | None = Field(default=None, max_length=128)
    copilot_connection_id: UUID | None = None


class DefinitionErrorDetail(BaseModel):
    code: str
    message: str


class DefinitionFile(BaseModel):
    """The file a draft read, without its text."""

    source: Literal["upload", "repo"]
    name: str
    path: str | None = None
    ref: str | None = None
    repo: str | None = None
    size: int = Field(description="Bytes of the redacted text, as UTF-8.")
    sha256: str
    redactions: int = Field(description="Token-shaped strings replaced before it was stored.")


class DefinitionFileText(BaseModel):
    name: str
    text: str = Field(description="The redacted text. Data written by people: render it as such.")


class DefinitionUsage(BaseModel):
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cost_complete: bool
    models: list[str]
    seconds: float
    rounds: int


class MatchedConnection(BaseModel):
    """The HTTP connection whose base URL the tool's URL starts with, and the path left."""

    id: str
    name: str
    base_url: str
    path: str


class SaidAboutOut(SaidAbout):
    verbatim: bool = Field(description="Whether the file has these words; else a paraphrase.")


class DraftedToolOut(DraftedTool):
    said_about: list[SaidAboutOut] = Field(  # pyright: ignore[reportIncompatibleVariableOverride]
        default_factory=list[SaidAboutOut]
    )
    connection: MatchedConnection | None = None
    fields_not_in_file: list[str] = Field(
        default_factory=list[str],
        description="Property names of the schemas the file never writes, dotted when nested.",
    )


class ToolSetOut(BaseModel):
    tools: list[DraftedToolOut]
    not_drafted: list[NotDrafted]
    rejected: list[RejectedTool]


class SavedItem(BaseModel):
    """What a person's save made of a drafted item."""

    kind: DefinitionKind
    id: str
    version: int


class DefinitionView(BaseModel):
    id: UUID
    kind: DefinitionKind
    status: DefinitionStatus
    failure: str | None = None
    file: DefinitionFile
    note: str
    workflow: DraftWorkflowRef | None = None
    provider: Provider
    model: str | None = None
    usage: DefinitionUsage | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    cancel_requested: bool
    tools: ToolSetOut | None = Field(default=None, description="For a `tool` draft.")
    skill: DraftedSkill | None = None
    template: DraftedTemplate | None = None
    saved: dict[str, SavedItem] = Field(description="Drafted item (tool id, `skill`, `template`).")


class DefinitionSummary(BaseModel):
    id: UUID
    kind: DefinitionKind
    status: DefinitionStatus
    failure: str | None = None
    name: str = Field(description="The file's name.")
    created_at: datetime
    finished_at: datetime | None = None
    cost_usd: float | None = None
    cost_complete: bool = True
    items: list[str] = Field(description="The names of what was drafted.")
    saved: int = Field(description="How many of them were saved.")
    workflow: DraftWorkflowRef | None = Field(
        default=None, description="For a template draft, the version it was drafted for."
    )


class DefinitionsResponse(BaseModel):
    items: list[DefinitionSummary]


class DefinitionEvent(BaseModel):
    seq: int
    type: str
    payload: dict[str, object]
    created_at: datetime


class DefinitionEventsResponse(BaseModel):
    items: list[DefinitionEvent]
