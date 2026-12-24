"""The `definitions` MCP server and `open_definitions_tools`, which connects the drafting agent to
it (15.5)."""

import contextlib
from collections.abc import AsyncGenerator

from mcp import Client

from agentic_tools.definitions.server import (
    MAX_ROUNDS,
    SERVER_NAME,
    TOOLS,
    DefinitionSession,
    build_definitions_server,
)
from agentic_tools.mcp_bridge import McpToolExecutor

DEFINITION_TOOL_NAMES = frozenset(f"{SERVER_NAME}.{tool}" for tool in TOOLS)
"""`definitions.submit`: `DEFINITION_TOOLS`."""


@contextlib.asynccontextmanager
async def open_definitions_tools(session: DefinitionSession) -> AsyncGenerator[McpToolExecutor]:
    """The one tool of a draft, connected in memory. The client closes on exit."""
    async with Client(build_definitions_server(session)) as client:
        yield await McpToolExecutor.connect(client, SERVER_NAME)


__all__ = [
    "DEFINITION_TOOL_NAMES",
    "MAX_ROUNDS",
    "SERVER_NAME",
    "TOOLS",
    "DefinitionSession",
    "build_definitions_server",
    "open_definitions_tools",
]
