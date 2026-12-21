"""The `github` MCP server over a run's sandbox (once it has one) and its repo on GitHub, and
`open_github_tools`, which connects a run to it."""

import contextlib
from collections.abc import AsyncGenerator, Collection
from uuid import UUID

from mcp import Client

from agentic_github import push_bundle, push_record
from agentic_sandbox import Sandbox
from agentic_tools.github.server import (
    CREATE_TOOLS,
    PUBLISH_TOOLS,
    RECORD_TOOLS,
    SERVER_NAME,
    CreatedRepoOut,
    GithubPublisher,
    GithubTarget,
    PullRequestOut,
    PullRequestTarget,
    PushBranch,
    PushRecord,
    RecordOut,
    RunRecordFiles,
    RunRecordSource,
    build_github_server,
    review_reply,
)
from agentic_tools.mcp_bridge import McpToolExecutor

PUBLISH_TOOL_NAMES = frozenset(f"{SERVER_NAME}.{tool}" for tool in PUBLISH_TOOLS)
"""The platform names of the publishing tools (`github.openPR`)."""

CREATE_TOOL_NAMES = frozenset(f"{SERVER_NAME}.{tool}" for tool in CREATE_TOOLS)
"""The platform names of the tools that create the run's repo (`github.createRepo`)."""


@contextlib.asynccontextmanager
async def open_github_tools(
    github: GithubPublisher,
    target: GithubTarget,
    sandbox: Sandbox | None,
    *,
    run_id: UUID,
    writers: Collection[str],
    push: PushBranch = push_bundle,
    record: RunRecordSource | None = None,
    push_run_record: PushRecord = push_record,
) -> AsyncGenerator[McpToolExecutor]:
    """The `github.*` tools for one run, connected in memory; only `github.createRepo` without a
    sandbox. With `record`, `github.pushRunRecord` too (14.5). The client closes on exit, before
    the caller closes the sandbox."""
    server = build_github_server(
        github,
        target,
        sandbox,
        run_id=run_id,
        writers=writers,
        push=push,
        record=record,
        push_run_record=push_run_record,
    )
    async with Client(server) as client:
        yield await McpToolExecutor.connect(client, SERVER_NAME)


RECORD_TOOL_NAMES = frozenset(f"{SERVER_NAME}.{tool}" for tool in RECORD_TOOLS)
"""The platform name of the run record's push (`github.pushRunRecord`, 14.5)."""


__all__ = [
    "CREATE_TOOLS",
    "CREATE_TOOL_NAMES",
    "PUBLISH_TOOLS",
    "PUBLISH_TOOL_NAMES",
    "RECORD_TOOLS",
    "RECORD_TOOL_NAMES",
    "SERVER_NAME",
    "CreatedRepoOut",
    "GithubPublisher",
    "GithubTarget",
    "PullRequestOut",
    "PullRequestTarget",
    "PushBranch",
    "PushRecord",
    "RecordOut",
    "RunRecordFiles",
    "RunRecordSource",
    "build_github_server",
    "open_github_tools",
    "review_reply",
]
