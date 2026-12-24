"""What each provider is given for an agent with MCP resource grants (15.9, lessons 1): the
"# Resources" section in its system prompt and the `resources.read` tool, on Claude and Copilot."""

from agentic_runtime import AgentRequest
from agentic_runtime.claude import ClaudeRuntime, system_prompt
from agentic_runtime.copilot import AssistantMessage, CopilotRuntime, SessionIdle
from agentic_runtime.copilot_fake import FakeCopilotConnector
from agentic_runtime.mcp_resources import ResourceGrant
from agentic_runtime.testing import (
    MockClaude,
    ScriptedToolExecutor,
    collect_and_check,
    text_reply,
)

GRANTS = [
    ResourceGrant(connection="team", uri="docs://guide", description="The team's\nguide."),
    ResourceGrant(connection="team", uri_template="notes://{topic}"),
]


def request(*, granted: bool = True) -> AgentRequest:
    return AgentRequest(
        node_id="writer",
        role="Writer",
        instructions="Write.",
        input="",
        tools=["resources.read"] if granted else [],
        resources=GRANTS if granted else [],
    )


def tools() -> ScriptedToolExecutor:
    return ScriptedToolExecutor({"resources.read": "x"})


def test_the_prompt_lists_the_grants_and_none_without_them() -> None:
    prompt = system_prompt(request())

    assert "# Resources" in prompt and "`resources.read`" in prompt
    assert "- connection `team`, URI `docs://guide`: The team's guide." in prompt
    assert "- connection `team`, URI template `notes://{topic}`" in prompt
    assert "# Resources" not in system_prompt(request(granted=False))


async def test_claude_is_given_the_section_and_a_tool_name_the_api_takes() -> None:
    mock = MockClaude([text_reply("a")])

    await collect_and_check(ClaudeRuntime(mock.client, tools=tools()), request())

    [sent] = mock.requests
    assert "# Resources" in str(sent["system"])
    # `mcp__` is reserved by the API, which is why the tool is not `mcp.read_resource`.
    assert [t["name"] for t in sent["tools"]] == ["resources__read"]


async def test_copilot_is_given_the_section_and_the_same_tool() -> None:
    connector = FakeCopilotConnector([AssistantMessage("hi"), SessionIdle()])

    await collect_and_check(CopilotRuntime(connector, secrets=["gho_x"], tools=tools()), request())

    spec = connector.sessions[0].spec
    assert "# Resources" in spec.system_prompt
    assert [t.name for t in spec.tools] == ["resources__read"]
