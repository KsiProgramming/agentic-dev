"""The `run` MCP server over one run's record, and `open_run_record_tools`, which connects an
agent to it (14.4)."""

import contextlib
from collections.abc import AsyncGenerator
from uuid import UUID

from mcp import Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_tools.mcp_bridge import McpToolExecutor
from agentic_tools.run_record.server import (
    MAX_ANSWER_CHARS,
    SERVER_NAME,
    TOOLS,
    RecordSession,
    build_run_record_server,
)

RUN_RECORD_TOOL_NAMES = frozenset(f"{SERVER_NAME}.{tool}" for tool in TOOLS)
"""The names of the run tools (`run.read_turn`, ...): `RUN_RECORD_TOOLS`."""


@contextlib.asynccontextmanager
async def open_run_record_tools(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    run_id: UUID,
    as_of_seq: int,
    session: RecordSession,
) -> AsyncGenerator[McpToolExecutor]:
    """The `run.*` tools for one run, connected in memory. The client closes on exit."""
    server = build_run_record_server(sessions, workspace_id, run_id, as_of_seq, session)
    async with Client(server) as client:
        yield await McpToolExecutor.connect(client, SERVER_NAME)


__all__ = [
    "MAX_ANSWER_CHARS",
    "RUN_RECORD_TOOL_NAMES",
    "SERVER_NAME",
    "TOOLS",
    "RecordSession",
    "build_run_record_server",
    "open_run_record_tools",
]
