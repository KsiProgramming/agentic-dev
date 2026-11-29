"""The `architect` MCP server over one workspace, and `open_architect_tools`, which connects an
agent to it (9.2)."""

import contextlib
from collections.abc import AsyncGenerator
from uuid import UUID

from mcp import Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_tools.architect.server import (
    MAX_ANSWER_CHARS,
    NO_PROFILE,
    SERVER_NAME,
    TOOLS,
    build_architect_server,
)
from agentic_tools.mcp_bridge import McpToolExecutor

ARCHITECT_TOOL_NAMES = frozenset(f"{SERVER_NAME}.{tool}" for tool in TOOLS)
"""The names of the architect tools (`architect.validate`, ...): `ARCHITECT_TOOLS`."""


@contextlib.asynccontextmanager
async def open_architect_tools(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID
) -> AsyncGenerator[McpToolExecutor]:
    """The `architect.*` tools for one workspace, connected in memory. The client closes on exit."""
    async with Client(build_architect_server(sessions, workspace_id)) as client:
        yield await McpToolExecutor.connect(client, SERVER_NAME)


__all__ = [
    "ARCHITECT_TOOL_NAMES",
    "MAX_ANSWER_CHARS",
    "NO_PROFILE",
    "SERVER_NAME",
    "TOOLS",
    "build_architect_server",
    "open_architect_tools",
]
