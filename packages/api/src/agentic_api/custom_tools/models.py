"""Request and response models of the user tools API (15.4)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr

from agentic_runtime.custom_tools import (
    CONNECTION_ID_PATTERN,
    DESCRIPTION_CAP,
    MAX_VERSION,
    NAME_CAP,
    REMOTE_TOOL_PATTERN,
    TIMEOUT_DEFAULT_S,
    TIMEOUT_MAX_S,
    TOOL_ID_PATTERN,
    ConnectionKind,
)

AuthKind = Literal["none", "bearer", "header"]


class ToolErrorDetail(BaseModel):
    """The `detail` of a refusal. `code` is fixed: a store refusal (`connection_id_invalid`,
    `base_url_invalid`, `secret_required`, `path_invalid`, `input_schema_invalid`,
    `writes_need_sends_out`, `connection_mismatch`, ...), `connection_exists`, `tool_exists`,
    `already_published`, `write_not_confirmed`, `remote_tool_not_listed`, or a call's own code
    (`address_refused`, `timeout`, `connect_failed`, `tls_error`) when listing an MCP server."""

    code: str
    message: str


class CreateConnectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: str = Field(pattern=CONNECTION_ID_PATTERN, description="A slug, never changed.")
    name: str = Field(min_length=1, max_length=NAME_CAP)
    kind: ConnectionKind
    base_url: str = Field(
        max_length=2_048,
        description="`https://host[:port][/prefix]`; plain `http` only inside the deployment's "
        "allowed networks. It never changes: another host is another connection.",
    )
    auth: AuthKind = "none"
    header_name: str | None = Field(default=None, description="With `auth: header`.")
    secret: SecretStr | None = Field(
        default=None, description="The credential; required unless `auth` is `none`."
    )


class SetSecretRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    secret: SecretStr


class ToolConnectionResponse(BaseModel):
    """A connection: never its secret, only the last characters (`key_hint`)."""

    connection_id: str
    name: str
    kind: ConnectionKind
    base_url: str
    auth: AuthKind
    header_name: str | None
    key_hint: str | None
    has_secret: bool
    created_at: datetime
    updated_at: datetime


class ToolConnectionsResponse(BaseModel):
    items: list[ToolConnectionResponse] = Field(description="By id.")


class RemoteToolOut(BaseModel):
    """A tool an MCP server lists: its name, description, schemas and annotations as the server
    gave them (data written by the team, shown as text)."""

    name: str
    description: str | None
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue] | None
    annotations: dict[str, JsonValue] | None


class RemoteToolsResponse(BaseModel):
    items: list[RemoteToolOut] = Field(description="In the order the server lists them.")


class ToolVersionRequest(BaseModel):
    """The definition of a version. `writes` and the three legs are required: the platform never
    assumes a tool is harmless. For an MCP connection `remote_tool` names the tool on the server,
    whose listed schemas and annotations are stored; `description` may override the listed one and
    `input_schema` is ignored."""

    model_config = ConfigDict(extra="forbid")

    connection_id: str = Field(pattern=CONNECTION_ID_PATTERN)
    path: str | None = Field(default=None, description="HTTP: the path under `base_url`.")
    remote_tool: str | None = Field(default=None, pattern=REMOTE_TOOL_PATTERN)
    description: str | None = Field(
        default=None,
        max_length=DESCRIPTION_CAP,
        description="What it does and when to use it; required for HTTP.",
    )
    input_schema: dict[str, JsonValue] | None = Field(
        default=None,
        description="HTTP: a JSON Schema (object root, local `$ref`s, at most 16 KB).",
    )
    output_schema: dict[str, JsonValue] | None = None
    writes: bool
    reads_private: bool
    reads_untrusted: bool
    sends_out: bool
    timeout_s: int = Field(default=TIMEOUT_DEFAULT_S, ge=1, le=TIMEOUT_MAX_S)


class CreateToolRequest(ToolVersionRequest):
    tool_id: str = Field(pattern=TOOL_ID_PATTERN, description="Nodes name it `custom.<tool_id>`.")


class PublishToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, le=MAX_VERSION)


class ToolEndpointOut(BaseModel):
    connection_id: str
    kind: ConnectionKind
    base_url: str
    auth: AuthKind
    header_name: str | None


class ToolVersionResponse(BaseModel):
    tool_id: str
    version: int
    endpoint: ToolEndpointOut
    path: str | None
    remote_tool: str | None
    description: str
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue] | None
    annotations: dict[str, JsonValue] | None
    writes: bool
    reads_private: bool
    reads_untrusted: bool
    sends_out: bool
    timeout_s: int
    input_schema_sha256: str
    created_at: datetime
    published_at: datetime | None = Field(description="Null for a draft.")
    published: bool = Field(description="Whether a workflow may pin this version.")
    warnings: list[str] = Field(
        default_factory=list,
        description="MCP: `writes` is false but the server does not say the tool is read-only.",
    )


class ToolVersionsResponse(BaseModel):
    items: list[ToolVersionResponse] = Field(description="Newest first.")


class ToolSummaryOut(BaseModel):
    tool_id: str
    connection_id: str
    description: str
    latest_version: int
    published_version: int | None
    writes: bool
    reads_private: bool
    reads_untrusted: bool
    sends_out: bool
    updated_at: datetime


class ToolsResponse(BaseModel):
    items: list[ToolSummaryOut] = Field(description="By id.")


class TestToolRequest(BaseModel):
    """A test call: really calls the endpoint."""

    __test__ = False
    model_config = ConfigDict(extra="forbid")

    arguments: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    write: bool = Field(
        default=False, description="Required to test a tool that writes: it really writes."
    )


class TestToolResponse(BaseModel):
    """What the call did; the output is redacted."""

    __test__ = False
    ok: bool
    status: int | None
    ms: int
    code: str | None = Field(description="The fixed error code, when it failed.")
    text: str
    data: JsonValue
    input_valid: bool
    input_problem: str | None
    output_checked: bool
    output_valid: bool | None
    output_problem: str | None
    bytes_out: int
    bytes_in: int
