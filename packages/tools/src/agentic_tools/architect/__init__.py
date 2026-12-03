"""The `architect` MCP server over one workspace, and `open_architect_tools`, which connects an
agent to it (9.2)."""

import contextlib
from collections.abc import AsyncGenerator
from uuid import UUID

from mcp import Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_tools.architect.server import (
    DRAFT_SPENT,
    DRAFT_VALID,
    ESTIMATE_FAILED,
    FROM_TEMPLATE_REFERENCE,
    MANUAL_TOOLS,
    MAX_ANSWER_CHARS,
    MAX_ROUNDS,
    NO_EXTRACT,
    NO_PROFILE,
    OPS_REFERENCE,
    SERVER_NAME,
    TEMPLATE_REFUSED,
    TOOLS,
    AdaptCheck,
    DraftBase,
    DraftSession,
    PendingOpsError,
    build_architect_server,
    check_ops,
)
from agentic_tools.mcp_bridge import McpToolExecutor

ARCHITECT_TOOL_NAMES = frozenset(f"{SERVER_NAME}.{tool}" for tool in TOOLS)
"""The names of the architect tools (`architect.validate`, ...): `ARCHITECT_TOOLS`."""


@contextlib.asynccontextmanager
async def open_architect_tools(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft: DraftSession | None = None,
) -> AsyncGenerator[McpToolExecutor]:
    """The `architect.*` tools for one workspace, connected in memory (the draft's six, with a
    `draft`; see `build_architect_server`). The client closes on exit."""
    async with Client(build_architect_server(sessions, workspace_id, draft)) as client:
        yield await McpToolExecutor.connect(client, SERVER_NAME)


__all__ = [
    "ARCHITECT_TOOL_NAMES",
    "DRAFT_SPENT",
    "DRAFT_VALID",
    "ESTIMATE_FAILED",
    "FROM_TEMPLATE_REFERENCE",
    "MANUAL_TOOLS",
    "MAX_ANSWER_CHARS",
    "MAX_ROUNDS",
    "NO_EXTRACT",
    "NO_PROFILE",
    "OPS_REFERENCE",
    "SERVER_NAME",
    "TEMPLATE_REFUSED",
    "TOOLS",
    "AdaptCheck",
    "DraftBase",
    "DraftSession",
    "PendingOpsError",
    "build_architect_server",
    "check_ops",
    "open_architect_tools",
]
