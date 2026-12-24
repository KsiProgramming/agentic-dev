"""A run with MCP resource grants and team prompts (15.9): what each agent receives (lessons 1),
what the engine reports, and that neither changes anything about tools or gates."""

import json
from typing import Any

from pydantic import JsonValue

from agentic_engine.agent import to_request
from agentic_engine.artifacts import InMemoryArtifactStore
from agentic_engine.events import RESOURCE_READ, InMemoryEventSink
from agentic_engine.graph import run_workflow
from agentic_engine.spec import AgentNode, WorkflowSpec, parse_spec
from agentic_runtime import AgentRequest, AgentRun, Message, ToolDefinition, ToolOutput
from agentic_runtime.claude import system_prompt
from agentic_runtime.fake import ECHO_USAGE, CallTool, FakeRuntime
from agentic_runtime.mcp_resources import PinnedResources, ResourceGrant
from agentic_runtime.prompts import PinnedPrompts, PromptArgument, PromptRef, PromptVersionData

from .test_gate import saver
from .test_orchestrator import HUB, Team, orchestrator, plan
from .test_orchestrator import spec as orchestrated

GRANT = ResourceGrant(connection="team", uri="docs://guide", description="The guide.")
TEXT = "Review {{area}} for {{focus}}. {{unknown}} stays."


def resources(*nodes: str) -> PinnedResources:
    return PinnedResources({n: [GRANT] for n in nodes})


def prompts(*nodes: str, area: str = "docs {{focus}}") -> PinnedPrompts:
    version = PromptVersionData(
        prompt_id="review",
        version=1,
        text=TEXT,
        arguments=(
            PromptArgument(name="area", required=True),
            PromptArgument(name="focus"),
        ),
    )
    ref = PromptRef(prompt="review", version=1, arguments={"area": area, "focus": "style"})
    return PinnedPrompts({n: ref for n in nodes}, [version])


FILLED = "Review docs {{focus}} for style. {{unknown}} stays."


def agent(id: str, **fields: Any) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "agent", "id": id, "role": "R", **fields}
    if "instructions_from" not in node:
        node.setdefault("instructions", "Do it.")
    return node


def seq(*steps: dict[str, Any]) -> WorkflowSpec:
    root = {"type": "sequence", "id": "main", "steps": list(steps)}
    return parse_spec({"spec_version": "0", "id": "wf", "name": "Wf", "root": root})


class Tools:
    """`resources.read` that records who it was called as, and reports as the real one does."""

    def __init__(self, pins: PinnedResources) -> None:
        self.pins = pins
        self.calls: list[str | None] = []

    def definitions(self) -> list[ToolDefinition]:
        return [ToolDefinition(name="repo.read_file"), ToolDefinition(name="resources.read")]

    async def call(
        self, name: str, arguments: dict[str, JsonValue], *, node_id: str | None = None
    ) -> ToolOutput:
        self.calls.append(node_id)
        granted = self.pins.granted(node_id)
        if node_id is not None and granted:
            info: dict[str, JsonValue] = {"connection": "team", "uri": "docs://guide", "code": "ok"}
            await self.pins.read(node_id, name, arguments, info)
        return ToolOutput(text="secret content" if granted else "resource_not_granted")


class Recorder:
    def __init__(self, scripts: dict[str, list[Any]], tools: Tools) -> None:
        self.requests: list[AgentRequest] = []
        self._scripts, self._tools = scripts, tools

    def start(self, request: AgentRequest) -> AgentRun:
        self.requests.append(request)
        script = self._scripts.get(request.node_id, [Message(text="done"), ECHO_USAGE])
        return FakeRuntime({request.node_id: script}, tools=self._tools).start(request)

    def of(self, node_id: str) -> list[AgentRequest]:
        return [r for r in self.requests if r.node_id == node_id]


async def run(
    spec: WorkflowSpec,
    runtime: Any,
    res: PinnedResources | None = None,
    pinned: PinnedPrompts | None = None,
) -> tuple[Any, InMemoryEventSink]:
    sink = InMemoryEventSink()
    result = await run_workflow(
        spec,
        runtime,
        "go",
        run_id=__import__("uuid").uuid4(),
        sink=sink,
        checkpointer=saver(),
        artifacts=InMemoryArtifactStore(),
        resources=res,
        prompts=pinned,
    )
    return result, sink


GRANTED = {
    "resources": [{"connection": "team", "uri": "docs://guide", "description": "The guide."}]
}
READ = [
    CallTool("resources.read", {"connection": "team", "uri": "docs://guide"}),
    Message(text="done"),
    ECHO_USAGE,
]


async def test_an_agent_with_grants_is_told_them_and_given_the_tool() -> None:
    res = resources("writer")
    runtime = Recorder({"writer": READ}, Tools(res))

    result, sink = await run(seq(agent("writer", **GRANTED), agent("other")), runtime, res)

    assert result.status == "completed"
    [writer] = runtime.of("writer")
    assert writer.tools == ["resources.read"]
    assert [g.target for g in writer.resources] == ["docs://guide"]
    assert "# Resources" in system_prompt(writer)
    # A node with only the resource tool is not told it has no tools.
    assert "You have no tools" not in writer.instructions
    [other] = runtime.of("other")
    assert other.tools == [] and other.resources == [] and "# Resources" not in system_prompt(other)

    starts = {e.node_id: e.payload for e in sink.events if e.type == "node_started"}
    assert starts["writer"]["resources"] == [{"connection": "team", "uri": "docs://guide"}]
    assert "resources" not in starts["other"]
    [read] = [e for e in sink.events if e.type == RESOURCE_READ]
    [call] = [e for e in sink.events if e.type == "tool_call" and e.node_id == "writer"]
    assert read.node_id == "writer" and read.payload["call_id"] == call.payload["call_id"]
    assert "secret content" not in json.dumps(read.payload)


async def test_a_prompts_filled_text_is_the_nodes_instructions() -> None:
    pinned = prompts("writer")
    runtime = Recorder({}, Tools(PinnedResources()))
    spec = seq(
        agent(
            "writer",
            instructions_from={"prompt": "review", "version": 1, "arguments": {}},
            tools=["repo.read_file"],
        )
    )

    result, sink = await run(spec, runtime, pinned=pinned)

    assert result.status == "completed"
    [writer] = runtime.of("writer")
    # One pass: the slot inside `area`'s value is not filled again.
    assert writer.instructions.startswith(f"{FILLED}\n\n")
    assert system_prompt(writer).startswith(f"Your role: R\n\n{FILLED}")
    [start] = [e for e in sink.events if e.type == "node_started"]
    assert start.payload["prompt"] == {"id": "review", "version": 1}


async def test_every_run_of_a_node_gets_its_grants_and_prompt() -> None:
    res, pinned = resources("item"), prompts("item")
    ref: dict[str, Any] = {"prompt": "review", "version": 1, "arguments": {}}
    body = agent("item", instructions_from=ref, **GRANTED)
    mapped = {"type": "map", "id": "m", "over": "['a', 'b']", "body": body, "max_concurrency": 2}
    looped = {
        "type": "loop",
        "id": "l",
        "body": body,
        "until": "iteration >= 2",
        "max_iterations": 3,
    }
    for step, times in ((mapped, 2), (looped, 2)):
        runtime = Recorder({}, Tools(res))
        result, _ = await run(seq(step), runtime, res, pinned)
        assert result.status == "completed", result
        requests = runtime.of("item")
        assert len(requests) == times
        assert all(r.tools == ["resources.read"] for r in requests)
        assert all(r.instructions.startswith(FILLED) for r in requests)


async def test_an_orchestrator_worker_takes_its_nodes_grants_and_reads_as_its_task() -> None:
    res = resources("worker")
    tools = Tools(res)
    team = Team(plan("api"))
    workers: list[AgentRequest] = []

    class Runtime:
        def start(self, request: AgentRequest) -> AgentRun:
            if request.node_id == HUB:
                assert request.resources == [] and "resources.read" not in request.tools
                return team.start(request)
            workers.append(request)
            return FakeRuntime({request.node_id: READ}, tools=tools).start(request)

    spec = orchestrated(orchestrator(agent("worker", **GRANTED)))
    result, sink = await run(spec, Runtime(), res)

    assert result.status == "completed"
    assert [r.tools for r in workers] == [["resources.read"]]
    [read] = [e for e in sink.events if e.type == RESOURCE_READ]
    assert read.node_id == "worker"


async def test_a_called_workflows_agent_takes_its_grants_under_the_id_it_runs_as() -> None:
    from agentic_engine.spec import expand_workflow, resolve_from, subflow_key
    from agentic_engine.spec.mcp_resources import resource_grants

    child: dict[str, Any] = {
        "spec_version": "0",
        "id": "child",
        "name": "Child",
        "root": {"type": "sequence", "id": "c", "steps": [agent("inner", **GRANTED)]},
    }
    parent = seq({"type": "subflow", "id": "call", "workflow": {"id": "child", "version": 1}})
    expanded = expand_workflow(parent, resolve_from({subflow_key("child", 1): child})).spec
    [(node_id, grants)] = resource_grants(expanded.root).items()
    res = PinnedResources({node_id: [ResourceGrant.model_validate(g) for g in grants]})
    runtime = Recorder({}, Tools(res))

    await run(expanded, runtime, res)

    assert [r.tools for r in runtime.of(node_id)] == [["resources.read"]]


async def test_readers_that_share_a_checkout_never_share_grants() -> None:
    """After an orchestrator, every reader's calls go out as the orchestrator (13.1), so their
    grants must not: each reads as its own node."""
    res = PinnedResources(
        {
            "a": [ResourceGrant(connection="team", uri="docs://public")],
            "b": [ResourceGrant(connection="team", uri="docs://secret")],
        }
    )
    requests = [
        to_request(
            AgentNode.model_validate(
                agent(node_id, resources=[{"connection": "team", "uri": f"docs://{uri}"}])
            ),
            "go",
            route_as=HUB,
            resources=res,
        )
        for node_id, uri in (("a", "public"), ("b", "secret"))
    ]
    tools = Tools(res)

    for request in requests:
        script = [CallTool("resources.read", {"connection": "team", "uri": "x://y"}), ECHO_USAGE]
        async for _ in FakeRuntime({request.node_id: script}, tools=tools).start(request):
            pass

    assert [r.node_id for r in requests] == [HUB, HUB]
    assert [r.caller_of("repo.read_file") for r in requests] == [HUB, HUB]
    assert tools.calls == ["a", "b"]
