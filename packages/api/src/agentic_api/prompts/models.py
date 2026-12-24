"""Request and response models of the team prompts API (15.9)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agentic_runtime.prompts import (
    ARGUMENT_VALUE_MAX,
    DESCRIPTION_MAX,
    MAX_VERSION,
    OmittedContent,
    PromptArgument,
    PromptId,
    PromptSource,
)

SERVER_NAME_MAX = 256


class PromptArgumentIn(BaseModel):
    """An argument as a saved version declares it. Its name is checked by the route, so that a
    bad one is refused with a code."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    required: bool = False


class PromptContentIn(BaseModel):
    """What a version holds, as `POST /prompts/{id}/versions` takes it."""

    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=DESCRIPTION_MAX)
    text: str = Field(
        min_length=1,
        description="The instructions, with a `{{name}}` slot wherever an argument's value goes. "
        "At most 32,000 characters.",
    )
    arguments: list[PromptArgumentIn] = Field(
        default_factory=lambda: list[PromptArgumentIn](), description="At most 20."
    )
    source: PromptSource


class CreatePromptRequest(PromptContentIn):
    id: PromptId


class PublishPromptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, le=MAX_VERSION, description="The version to publish.")


class CapturePromptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(
        min_length=1, max_length=SERVER_NAME_MAX, description="The prompt's name on the server."
    )
    samples: dict[str, str] = Field(
        default_factory=dict[str, str],
        max_length=64,
        description=f"Values to send for arguments that refuse a marker, at most "
        f"{ARGUMENT_VALUE_MAX} characters each. An empty one counts as not sent.",
    )


class CapturedArgumentOut(BaseModel):
    name: str
    description: str | None
    required: bool
    status: Literal["placed", "not_found", "sample", "refused"]


class CaptureRefusalOut(BaseModel):
    """Why the server would not render the prompt, in its own words (redacted and capped): for
    the person only."""

    code: str
    message: str


class PromptCaptureResponse(BaseModel):
    prompt: str
    description: str | None
    arguments: list[CapturedArgumentOut]
    text: str
    omitted: list[OmittedContent]
    refusal: CaptureRefusalOut | None
    captured_at: datetime


class PromptErrorDetail(BaseModel):
    """The `detail` of a refused request. `code` is one of `prompt_exists`, `already_published`,
    `hidden_text`, `prompt_too_large`, `prompt_too_many_arguments`, `prompt_argument_name_invalid`,
    `prompt_argument_duplicate`, `unknown_tool_connection`, `connection_not_mcp`,
    `tool_connection_not_usable` or, for a capture, a call's fixed code."""

    code: str
    message: str
    prompt_id: str | None = None


class PromptVersionResponse(BaseModel):
    """One version of a team prompt."""

    prompt_id: str
    version: int
    description: str
    text: str
    arguments: list[PromptArgument]
    source: PromptSource
    created_at: datetime
    published: bool
    published_at: datetime | None = Field(
        description="When this version was published; null for a draft."
    )


class PromptVersionsResponse(BaseModel):
    items: list[PromptVersionResponse] = Field(description="Newest first.")


class PromptSummaryOut(BaseModel):
    """A team prompt in the workspace's list: the latest version's description and source."""

    id: str
    description: str
    latest_version: int
    published_version: int | None = Field(
        description="The highest published version; null while none is."
    )
    updated_at: datetime = Field(description="When the latest version was saved.")
    source: PromptSource


class PromptResponse(PromptSummaryOut):
    latest: PromptVersionResponse
    published: PromptVersionResponse | None = Field(
        description="The highest published version; null while none is."
    )


class PromptsResponse(BaseModel):
    items: list[PromptSummaryOut] = Field(description="By id.")


class PromptUseNodeOut(BaseModel):
    node_id: str
    version: int = Field(description="The version the node pins.")


class PromptUseOut(BaseModel):
    """A workflow whose latest version uses the prompt."""

    workflow_id: str
    name: str
    latest_version: int
    nodes: list[PromptUseNodeOut]


class PromptUsesResponse(BaseModel):
    items: list[PromptUseOut] = Field(
        description="By name. Only each workflow's latest version is counted."
    )
