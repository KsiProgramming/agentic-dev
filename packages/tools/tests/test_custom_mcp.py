"""A remote MCP user tool: listing at version create, the guarded call, `tool_changed`."""

import asyncio
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, SecretStr

from agentic_runtime.custom_tools import schema_digest
from agentic_runtime.plans import WritePlan
from agentic_tools.custom import CallError, CustomToolExecutor, list_remote_tool, probe_version
from agentic_tools.custom.mcp import McpSession
from agentic_tools.custom.testing import loopback_policy, make_version, mcp_server, pins

TOKEN = "mcp-secret-0123456789"


class Owner(BaseModel):
    owner: str
    asked: str


def _server(calls: list[str] | None = None) -> MCPServer:
    server = MCPServer("team")

    @server.tool(description="Find the owner of a service.")
    def owners(q: str) -> Owner:
        if calls is not None:
            calls.append(q)
        return Owner(owner="team-a", asked=q)

    @server.tool()
    def boom(q: str) -> str:
        raise ToolError(f"cannot do {q} with {TOKEN}")

    @server.tool()
    def plain(q: str) -> str:
        return f"hello {q}"

    return server


async def _secret(_connection: str) -> SecretStr:
    return SecretStr(TOKEN)


async def _listed(url: str, name: str) -> Any:
    version = make_version(url, kind="mcp", path=None, remote_tool=name)
    return await list_remote_tool(version.endpoint, SecretStr(TOKEN), name, loopback_policy())


async def test_listing_returns_the_schema_description_and_annotations() -> None:
    async with mcp_server(_server()) as url:
        tool = await _listed(url, "owners")
    assert tool.name == "owners"
    assert tool.description == "Find the owner of a service."
    assert tool.input_schema["properties"] == {"q": {"title": "Q", "type": "string"}}
    assert tool.output_schema is not None
    assert "owner" in tool.output_schema["properties"]


async def test_a_tool_the_server_does_not_list_is_remote_tool_not_listed() -> None:
    async with mcp_server(_server()) as url:
        with pytest.raises(CallError) as raised:
            await _listed(url, "missing")
    assert raised.value.code == "remote_tool_not_listed"


async def test_a_call_returns_structured_content_as_data_and_text_as_text() -> None:
    calls: list[str] = []
    async with mcp_server(_server(calls)) as url:
        listed = await _listed(url, "owners")
        plain = await _listed(url, "plain")
        owners = make_version(
            url,
            kind="mcp",
            path=None,
            remote_tool="owners",
            input_schema=listed.input_schema,
            tool_id="owners",
        )
        text_tool = make_version(
            url,
            kind="mcp",
            path=None,
            remote_tool="plain",
            input_schema=plain.input_schema,
            tool_id="plain",
        )
        executor = CustomToolExecutor(pins(owners, text_tool), "run-1", _secret, loopback_policy())
        try:
            out = await executor.call("custom.owners", {"q": "svc"}, node_id="n1")
            again = await executor.call("custom.owners", {"q": "svc2"}, node_id="n1")
            text = await executor.call("custom.plain", {"q": "you"}, node_id="n1")
        finally:
            await executor.aclose()
    assert not out.is_error, out.text
    assert out.data == {"owner": "team-a", "asked": "svc"}
    assert again.data == {"owner": "team-a", "asked": "svc2"}
    assert calls == ["svc", "svc2"]
    assert text.text == "hello you"
    assert not text.is_error


async def test_the_first_call_checks_the_listing_and_a_changed_schema_is_tool_changed() -> None:
    calls: list[str] = []
    async with mcp_server(_server(calls)) as url:
        listed = await _listed(url, "owners")
        stale = make_version(
            url,
            kind="mcp",
            path=None,
            remote_tool="owners",
            input_schema=listed.input_schema,
            input_schema_sha256=schema_digest({"type": "object", "properties": {}}),
        )
        executor = CustomToolExecutor(pins(stale), "run-1", _secret, loopback_policy())
        try:
            out = await executor.call("custom.owners", {"q": "svc"})
        finally:
            await executor.aclose()
        missing = make_version(
            url, kind="mcp", path=None, remote_tool="gone", input_schema=listed.input_schema
        )
        executor = CustomToolExecutor(pins(missing), "run-1", _secret, loopback_policy())
        try:
            gone = await executor.call("custom.owners", {"q": "svc"})
        finally:
            await executor.aclose()
    assert out.is_error
    assert out.text.startswith("tool_changed: ")
    assert gone.text.startswith("tool_changed: ")
    assert calls == []  # the tool was never called


async def test_an_mcp_error_result_stays_an_error_and_is_redacted() -> None:
    async with mcp_server(_server()) as url:
        listed = await _listed(url, "boom")
        version = make_version(
            url, kind="mcp", path=None, remote_tool="boom", input_schema=listed.input_schema
        )
        executor = CustomToolExecutor(pins(version), "run-1", _secret, loopback_policy())
        try:
            out = await executor.call("custom.owners", {"q": "x"})
        finally:
            await executor.aclose()
    assert out.is_error
    assert TOKEN not in out.text
    assert "cannot do x" in out.text


async def test_invalid_mcp_arguments_never_reach_the_server() -> None:
    calls: list[str] = []
    async with mcp_server(_server(calls)) as url:
        listed = await _listed(url, "owners")
        version = make_version(
            url, kind="mcp", path=None, remote_tool="owners", input_schema=listed.input_schema
        )
        executor = CustomToolExecutor(pins(version), "run-1", _secret, loopback_policy())
        try:
            out = await executor.call("custom.owners", {"q": 3})
        finally:
            await executor.aclose()
    assert out.text.startswith("input_invalid: ")
    assert calls == []


async def test_an_mcp_write_has_a_plan_and_reports_what_was_sent() -> None:
    async with mcp_server(_server()) as url:
        listed = await _listed(url, "owners")
        version = make_version(
            url,
            kind="mcp",
            path=None,
            remote_tool="owners",
            input_schema=listed.input_schema,
            writes=True,
        )
        events: list[dict[str, Any]] = []

        async def hook(_n: str | None, _t: str, _a: dict[str, Any], info: dict[str, Any]) -> None:
            events.append(info)

        executor = CustomToolExecutor(
            pins(version), "run-1", _secret, loopback_policy(), on_request=hook
        )
        try:
            planned = await executor.call("custom.owners", {"q": "a", "plan": True})
            assert events == []  # plan mode calls nothing
            done = await executor.call("custom.owners", {"q": "a"}, node_id="n")
        finally:
            await executor.aclose()
    plan = WritePlan.model_validate(planned.data)
    assert plan.summary == f"Call `custom.owners` v1: tools/call owners on {url}"
    assert plan.fields["method"] == "tools/call"
    assert plan.fields["remote_tool"] == "owners"
    assert plan.fields["url"] == url
    assert done.data is not None
    assert done.data["method"] == "tools/call"
    assert done.data["url"] == url
    assert done.data["status"] == 200
    assert done.data["arguments_sha256"] == plan.fields["arguments_sha256"]
    assert len(events) == 1
    assert events[0]["kind"] == "mcp"
    assert events[0]["method"] == "tools/call"
    assert events[0]["path"] == "owners"
    assert events[0]["status"] == 200


async def test_probe_version_calls_an_mcp_tool() -> None:
    async with mcp_server(_server()) as url:
        listed = await _listed(url, "owners")
        version = make_version(
            url, kind="mcp", path=None, remote_tool="owners", input_schema=listed.input_schema
        )
        result = await probe_version(
            version, SecretStr(TOKEN), {"q": "svc"}, loopback_policy(), "probe"
        )
    assert result.ok, result.text
    assert result.data == {"owner": "team-a", "asked": "svc"}
    assert result.status == 200


async def test_an_mcp_endpoint_outside_the_allowed_networks_is_refused() -> None:
    from agentic_tools.custom import GuardPolicy

    async with mcp_server(_server()) as url:
        version = make_version(url, kind="mcp", path=None, remote_tool="owners")
        with pytest.raises(CallError) as raised:
            await list_remote_tool(version.endpoint, None, "owners", GuardPolicy(()))
    assert raised.value.code == "address_refused"


async def test_a_call_may_run_longer_than_the_session_default() -> None:
    """The tool's own `timeout_s` bounds a call, not the 10 s a session opens with."""
    server = MCPServer("team")

    @server.tool()
    async def slow(q: str) -> str:
        await asyncio.sleep(1.5)
        return f"done {q}"

    async with mcp_server(server) as url:
        version = make_version(url, kind="mcp", path=None, remote_tool="slow", tool_id="slow")
        session = McpSession(version.endpoint, SecretStr(TOKEN), loopback_policy(), timeout_s=1)
        try:
            answer = await session.call_tool("slow", {"q": "x"}, 5)
        finally:
            await session.aclose()
    assert "done x" in str(answer)
