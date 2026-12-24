"""What the engine asks a runtime to run. Independent of the workflow spec models."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agentic_runtime.mcp_resources import READ_RESOURCE_TOOL, ResourceGrant
from agentic_runtime.skills import SkillIndexEntry

NonEmptyStr = Annotated[str, Field(min_length=1)]

Provider = Literal["claude", "copilot"]
"""A provider an agent may run on: the values of a spec's `provider` (8.3)."""


class AgentRequest(BaseModel):
    """One agent turn.

    `input` is the data the agent works on (previous outputs, repo content). It is kept apart from
    `instructions` so it is never treated as instructions. `context` is what the platform says
    about the run, such as the repository it works on: written by the engine from the run's own
    settings, never from model or repo output.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    node_id: NonEmptyStr
    role: NonEmptyStr
    instructions: NonEmptyStr
    input: str = ""
    provider: Provider = Field(
        default="claude", description="The runtime that runs the turn (8.3)."
    )
    model: NonEmptyStr | None = Field(default=None, description="Unset means the provider default.")
    tools: list[str] = Field(default_factory=list[str])
    context: str = Field(default="", description="The run's context from the platform, if any.")
    workspace_rules: str = Field(
        default="",
        description="The workspace's rules for its agents (15.1), written by its team: they go "
        "in the system prompt as instructions, before the run's context.",
    )
    skills: list[SkillIndexEntry] = Field(
        default_factory=list[SkillIndexEntry],
        description="The skills the node is pinned to (15.3): the system prompt lists each one, "
        "and `skills.load` / `skills.read_file` (in `tools`) read them. Written from stored "
        "versions, never from model output.",
    )
    resources: list[ResourceGrant] = Field(
        default_factory=list[ResourceGrant],
        description="The MCP resources the node may read (15.9) with `resources.read` (in "
        "`tools`): the system prompt lists each one. The descriptions are the workflow author's, "
        "never the server's.",
    )
    resource_node: str | None = Field(
        default=None,
        description="The node whose grants `resources.read` checks. `node_id` routes a call to "
        "a checkout, which readers may share; grants are never shared.",
    )
    output_schema: dict[str, JsonValue] | None = Field(
        default=None,
        description="The JSON Schema the answer must match, if the node is typed (4.2); its "
        "instructions already say so. The engine checks the answer; a fake runtime may fit its "
        "answer to it (6.8).",
    )

    def caller_of(self, tool: str) -> str:
        """The id a tool call goes out as: the node's own for `resources.read` (15.9), whose
        grants readers never share, else `node_id`."""
        if tool == READ_RESOURCE_TOOL and self.resource_node is not None:
            return self.resource_node
        return self.node_id
