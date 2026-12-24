"""MCP resources and team prompts on a run (15.9): the agent reads its granted resource through
the worker's guarded client, its instructions are the published text whatever the server does
later, and a resume and a rerun tell the same (what agents receive, lessons rule 1)."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from mcp.server.mcpserver import MCPServer
from pydantic import SecretStr
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import agentic_worker.adapt
from agentic_engine.gate import GateDecision
from agentic_engine.graph import checkpoint_serde
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_runtime import AgentRequest, Message, ToolExecutor
from agentic_runtime.fake import ECHO_USAGE, CallTool, FakeRuntime
from agentic_runtime.mcp_resources import READ_RESOURCE_TOOL, PinnedResources, ResourceGrant
from agentic_runtime.prompts import PinnedPrompts, PromptArgument, PromptSource
from agentic_secrets import LocalKeyProvider, generate_key_file
from agentic_store import (
    RerunFromStep,
    Run,
    ToolConnectionNotUsableError,
    Workspace,
    create_rerun,
    create_run,
    get_run,
    list_run_events,
    record_approval,
)
from agentic_store.custom_tools import create_connection
from agentic_store.prompts import (
    NewPromptVersion,
    add_prompt_version,
    create_prompt,
    publish_prompt_version,
)
from agentic_store.record_inputs import record_inputs
from agentic_tools.custom import McpSessions
from agentic_tools.custom.testing import loopback_policy, mcp_server
from agentic_worker import main
from agentic_worker.adapt import Adapted
from agentic_worker.errors import RunSetupError
from agentic_worker.mcp import load_prompts, load_resources

from .test_skills import queue
from .test_worker import wait_for_status, worker

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
SECRET = "s3cret-token-value-123456"
V1 = "Review {{area}} and end with the line MARK-V1."
V2 = "Review {{area}} and end with the line MARK-V2."


@pytest.fixture(autouse=True)
def loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USER_TOOLS_ALLOWED_NETWORKS", "127.0.0.0/8")


def server() -> MCPServer:
    mcp = MCPServer("team")

    @mcp.resource("docs://guide", name="guide")
    def guide() -> str:
        return "GUIDE-TEXT: keep it short."

    return mcp


def spec(version: int = 1) -> WorkflowSpec:
    grant = [{"connection": "team", "uri": "docs://guide"}]
    told = {"prompt": "review", "version": version, "arguments": {"area": "docs"}}
    agent: dict[str, Any] = {"type": "agent", "role": "R", "instructions_from": told}
    return parse_spec(
        {
            "spec_version": "0",
            "id": "mcp",
            "name": "Mcp",
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [
                    agent | {"id": "writer", "resources": grant},
                    {"type": "gate", "id": "approve", "title": "Approve"},
                    agent | {"id": "reviewer", "resources": grant},
                    {"type": "agent", "id": "plain", "role": "P", "instructions": "Close."},
                ],
            },
        }
    )


class Agents:
    """Agents echo, and those with a grant read it first; their requests are kept."""

    def __init__(self) -> None:
        self.requests: list[AgentRequest] = []

    def __call__(self, tools: ToolExecutor | None) -> FakeRuntime:
        read: list[Any] = [
            CallTool("resources.read", {"connection": "team", "uri": "docs://guide"}),
            Message(text="ok"),
            ECHO_USAGE,
        ]
        runtime = FakeRuntime({"writer": read, "reviewer": read}, tools=tools)
        runtime.requests = self.requests
        return runtime

    def of(self, node_id: str) -> list[AgentRequest]:
        return [r for r in self.requests if r.node_id == node_id]


def version(text: str) -> NewPromptVersion:
    return NewPromptVersion(
        description="How we review.",
        text=text,
        arguments=(PromptArgument(name="area", required=True),),
        source=PromptSource(connection="team", prompt="review", captured_at=datetime.now(UTC)),
    )


async def setup(sessions: Sessions, url: str, key_file: Path) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"ws-{workspace_id.hex[:6]}"))
    await create_connection(
        sessions,
        LocalKeyProvider.from_file(key_file),
        workspace_id,
        connection_id="team",
        name="Team",
        kind="mcp",
        base_url=url,
        auth="bearer",
        header_name=None,
        secret=SecretStr(SECRET),
    )
    await create_prompt(sessions, workspace_id, "review", version(V1))
    await publish_prompt_version(sessions, workspace_id, "review", 1)
    return workspace_id


async def test_a_run_reads_its_grant_and_keeps_the_published_text(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    key_file = tmp_path / "master.key"
    generate_key_file(key_file)
    agents = Agents()
    checkpointer = InMemorySaver(serde=checkpoint_serde())

    def working() -> Any:
        return worker(
            postgres_url,
            redis_url,
            make_runtime=agents,
            checkpointer=checkpointer,
            master_key_file=key_file,
        )

    async with mcp_server(server()) as url:
        workspace_id = await setup(sessions, url, key_file)
        async with working():
            run_id = await create_run(sessions, spec(), "go", None, workspace_id=workspace_id)
            await queue(redis_url, run_id)
            await wait_for_status(sessions, run_id, "waiting")
            # A newer version is published while the run waits.
            await add_prompt_version(sessions, workspace_id, "review", version(V2))
            await publish_prompt_version(sessions, workspace_id, "review", 2)
    # The server is gone from here on: nothing may need it for the instructions.
    async with working():
        await record_approval(sessions, run_id, "approve", GateDecision(decision="approve"))
        await queue(redis_url, run_id)
        await wait_for_status(sessions, run_id, "completed")
        again = await create_rerun(sessions, run_id, from_step=RerunFromStep(node_id="reviewer"))
        await queue(redis_url, again)
        await wait_for_status(sessions, again, "completed")
        fresh = await create_run(sessions, spec(), "go", None, workspace_id=workspace_id)
        await queue(redis_url, fresh)
        await wait_for_status(sessions, fresh, "waiting")

    for request in (*agents.of("writer"), *agents.of("reviewer")):
        assert request.instructions.startswith("Review docs and end with the line MARK-V1.")
        assert request.tools == ["resources.read"]
        assert [g.target for g in request.resources] == ["docs://guide"]
    assert len(agents.of("reviewer")) == 2
    [plain, _] = agents.of("plain")
    assert plain.tools == [] and plain.resources == []

    events = list(await list_run_events(sessions, run_id))
    reads = {e.node_id: e.payload for e in events if e.type == "resource_read"}
    assert reads["writer"]["code"] == "ok"
    assert reads["reviewer"]["code"] == "connect_failed"  # the step went on
    [answer] = [
        str(e.payload["output"])
        for e in events
        if e.type == "tool_result" and e.node_id == "writer"
    ]
    assert "GUIDE-TEXT" in answer
    everything = json.dumps([e.payload for e in events])
    assert SECRET not in everything
    assert "GUIDE-TEXT" not in json.dumps([e.payload for e in events if e.type == "resource_read"])
    [started] = [e for e in events if e.type == "node_started" and e.node_id == "writer"]
    assert started.payload["prompt"] == {"id": "review", "version": 1}
    assert started.payload["resources"] == [{"connection": "team", "uri": "docs://guide"}]

    async with sessions() as session:
        stored = await session.get(Run, run_id)
    assert stored is not None
    pin = {"prompt": "review", "version": 1, "arguments": {"area": "docs"}}
    assert stored.prompts == {"writer": pin, "reviewer": pin}
    assert stored.mcp_resources is not None and set(stored.mcp_resources) == {"writer", "reviewer"}
    recorded = await record_inputs(sessions, run_id)
    told = [s.instructions for s in recorded.steps if s.instructions]
    assert "Review docs and end with the line MARK-V1." in told


async def test_a_pinned_prompt_that_is_not_stored_and_a_secret_that_is_missing(
    sessions: Sessions, tmp_path: Path
) -> None:
    key_file = tmp_path / "master.key"
    generate_key_file(key_file)
    workspace_id = await setup(sessions, "http://127.0.0.1:1/mcp", key_file)
    run_id = await create_run(sessions, spec(7), "x", None, workspace_id=workspace_id)
    stored = await get_run(sessions, run_id)
    assert stored is not None
    with pytest.raises(RunSetupError, match="version 7"):
        await load_prompts(sessions, stored)

    async with sessions.begin() as session:
        from sqlalchemy import update

        from agentic_store.models import ToolConnection

        await session.execute(
            update(ToolConnection)
            .where(ToolConnection.workspace_id == workspace_id)
            .values(secret_nonce=None, secret_ciphertext=None)
        )
    with pytest.raises(ToolConnectionNotUsableError):
        await create_run(sessions, spec(), "x", None, workspace_id=workspace_id)


async def test_an_approved_change_to_the_spec_revokes_a_grant_and_moves_a_prompt(
    sessions: Sessions, tmp_path: Path
) -> None:
    key_file = tmp_path / "master.key"
    generate_key_file(key_file)
    workspace_id = await setup(sessions, "https://mcp.example.com/mcp", key_file)
    await add_prompt_version(sessions, workspace_id, "review", version(V2))
    await publish_prompt_version(sessions, workspace_id, "review", 2)
    run_id = await create_run(sessions, spec(), "go", None, workspace_id=workspace_id)
    # What an approved adaptation writes: a current spec with no grant and the newer version.
    changed = spec(version=2).model_dump(mode="json", exclude_none=True)
    for step in changed["root"]["steps"]:
        step.pop("resources", None)
    async with sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == run_id).values(current_spec=changed))

    stored = await get_run(sessions, run_id)
    assert stored is not None
    assert load_resources(stored) is None
    prompts = await load_prompts(sessions, stored)
    assert prompts is not None
    assert (prompts.instructions("writer") or "").endswith("MARK-V2.")


async def test_an_adaptation_applied_within_an_attempt_reloads_grants_and_prompts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The attempt goes on in place after a change (9.8), so what it loaded at its start must not
    outlive the spec it was read from."""
    before = PinnedResources({"reader": [ResourceGrant(connection="team", uri="docs://guide")]})
    told = PinnedPrompts()
    seen: list[tuple[object, tuple[ResourceGrant, ...]]] = []

    async def graph(*args: Any, **kwargs: Any) -> Any:
        seen.append((kwargs["prompts"], kwargs["resources"].of("reader")))
        first = len(seen) == 1
        return SimpleNamespace(
            status="waiting" if first else "completed", checkpoint="c" if first else None
        )

    async def adapted(*args: Any) -> Any:
        decision: Any = SimpleNamespace(outcome="applied")
        return Adapted(decision=decision, spec=spec())

    revised = PinnedPrompts()

    async def reload(*args: Any) -> PinnedPrompts:
        return revised

    async def seq(*args: Any) -> int:
        return 0

    monkeypatch.setattr(main, "_graph", graph)

    def on(run: object) -> object:
        return object()

    def none(run: object) -> None:
        return None  # the grant was removed

    monkeypatch.setattr(main, "run_adaptation", on)
    monkeypatch.setattr(main, "load_prompts", reload)
    monkeypatch.setattr(main, "load_resources", none)
    monkeypatch.setattr(main, "max_event_seq", seq)
    monkeypatch.setattr(agentic_worker.adapt, "adapt_at_checkpoint", adapted)

    @dataclass
    class Stored:
        id: str = "r"
        spec: object = None
        spec_revision: int = 0
        adaptations: int = 0

    await main._workflow(  # pyright: ignore[reportPrivateUsage]
        SimpleNamespace(sessions=None),  # pyright: ignore[reportArgumentType]
        Stored(),  # pyright: ignore[reportArgumentType]
        None,  # pyright: ignore[reportArgumentType]
        0,
        None,  # pyright: ignore[reportArgumentType]
        None,
        None,
        None,
        None,
        None,
        None,  # pyright: ignore[reportArgumentType]
        first=True,
        readable=None,
        protected=None,
        prompts=told,
        resources=before,
    )

    assert seen[0][0] is told and [g.uri for g in seen[0][1]] == ["docs://guide"]
    assert seen[1][0] is revised and seen[1][1] == ()


async def test_a_grant_added_by_a_revision_can_be_read_in_the_same_attempt(
    sessions: Sessions, tmp_path: Path
) -> None:
    """A run that starts with no grant has the tool and its connections ready for one (9.8)."""
    key_file = tmp_path / "master.key"
    generate_key_file(key_file)
    async with mcp_server(server()) as url:
        workspace_id = await setup(sessions, url, key_file)
        host: Any = SimpleNamespace(sessions=sessions, keys=LocalKeyProvider.from_file(key_file))
        stored: Any = SimpleNamespace(workspace_id=workspace_id)
        granted = PinnedResources()
        clients = McpSessions(loopback_policy(), run_id="r")
        try:
            executor = await main._resource_tools(host, stored, granted, clients)  # pyright: ignore[reportPrivateUsage]
            granted.replace(
                PinnedResources({"writer": [ResourceGrant(connection="team", uri="docs://guide")]})
            )
            out = await executor.call(
                READ_RESOURCE_TOOL,
                {"connection": "team", "uri": "docs://guide"},
                node_id="writer",
            )
        finally:
            await clients.aclose()

    assert not out.is_error and "GUIDE-TEXT" in out.text
