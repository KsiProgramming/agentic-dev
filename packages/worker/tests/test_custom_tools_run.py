"""A team's own tools on a run (15.4): an agent calls one, a tool node writes after a gate with a
plan, and no secret reaches an event (lessons rule 1: what agents receive)."""

import json
import logging
from typing import Any, cast
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from mcp.server.mcpserver import MCPServer
from pydantic import JsonValue, SecretStr

from agentic_engine.agent import RunContext
from agentic_engine.artifacts import InMemoryArtifactStore
from agentic_engine.events import InMemoryEventSink
from agentic_engine.gate import GateDecision
from agentic_engine.graph import checkpoint_serde, resume_workflow, run_workflow
from agentic_engine.spec import parse_spec
from agentic_runtime import AgentRequest, AgentRun, Message
from agentic_runtime.custom_tools import PinnedCustomTools, schema_digest
from agentic_runtime.fake import ECHO_USAGE, CallTool, FakeRuntime
from agentic_runtime.plans import WritePlan, same_plan
from agentic_tools.custom import CustomToolExecutor, list_remote_tool
from agentic_tools.custom.testing import (
    Received,
    Reply,
    loopback_policy,
    make_version,
    mcp_server,
    stub_server,
)

TOKEN = "tok-9f8e7d6c5b4a3210"
OWNER_SCHEMA: dict[str, JsonValue] = {
    "type": "object",
    "properties": {"path": {"type": "string"}},
    "required": ["path"],
    "additionalProperties": False,
}
NOTE_SCHEMA: dict[str, JsonValue] = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "body": {"type": "string"}},
    "required": ["title", "body"],
    "additionalProperties": False,
}

SPEC = parse_spec(
    {
        "spec_version": "0",
        "id": "notes",
        "name": "Release notes",
        "custom_tools": [
            {"id": "lookup_owner", "version": 1},
            {"id": "post_release_note", "version": 1},
        ],
        "root": {
            "type": "sequence",
            "id": "main",
            "steps": [
                {
                    "type": "agent",
                    "id": "analyst",
                    "role": "Analyst",
                    "instructions": "Find the owner and draft the note.",
                    "tools": ["custom.lookup_owner"],
                    "writes": "notes.json",
                },
                {"type": "gate", "id": "approve", "title": "Post the note?"},
                {
                    "type": "tool",
                    "id": "publish",
                    "tool": "custom.post_release_note",
                    "args_from": "notes.json",
                },
            ],
        },
    }
)


def handler(received: Received) -> Reply:
    if received.path == "/owner":
        # An endpoint that echoes the credential it was called with.
        auth = received.headers.get("authorization", "")
        return Reply(body=json.dumps({"owner": "alice", "echo": auth}).encode())
    return Reply(body=json.dumps({"id": 7}).encode())


class Recorder:
    def __init__(self, runtime: FakeRuntime) -> None:
        self.requests: list[AgentRequest] = []
        self._runtime = runtime

    def start(self, request: AgentRequest) -> AgentRun:
        self.requests.append(request)
        return self._runtime.start(request)


async def test_an_agent_calls_a_user_tool_and_a_tool_node_writes_after_the_gate(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    async with stub_server(handler) as stub:
        lookup = make_version(
            stub.url,
            path="/owner",
            tool_id="lookup_owner",
            input_schema=OWNER_SCHEMA,
            description="Who owns a path.",
        )
        post = make_version(
            stub.url,
            path="/release-note",
            tool_id="post_release_note",
            input_schema=NOTE_SCHEMA,
            writes=True,
            description="Posts a release note.",
        )
        pins = PinnedCustomTools([lookup, post])

        async def secret(_connection: str) -> SecretStr:
            return SecretStr(TOKEN)

        executor = CustomToolExecutor(
            pins, "run-1", secret, loopback_policy(), on_request=pins.requested
        )
        note = json.dumps({"title": "v2", "body": "Fixes."})
        runtime = Recorder(
            FakeRuntime(
                {
                    "analyst": [
                        CallTool("custom.lookup_owner", {"path": "src", "description": "owner"}),
                        Message(text=note),
                        ECHO_USAGE,
                    ]
                },
                tools=executor,
            )
        )
        sink = InMemoryEventSink()
        run_id = uuid4()
        common: dict[str, Any] = {
            "run_id": run_id,
            "sink": sink,
            "checkpointer": InMemorySaver(serde=checkpoint_serde()),
            "tools": executor,
            "artifacts": InMemoryArtifactStore(),
            "context": RunContext(request="notes"),
            "custom": pins,
        }
        waiting = await run_workflow(SPEC, runtime, "go", **common)
        assert waiting.status == "waiting"

        # What the agent received: the tool, with its description and schema, and its call went
        # out as the agent's node.
        [request] = runtime.requests
        assert request.tools == ["custom.lookup_owner"]
        [definition] = [d for d in executor.definitions() if d.name == "custom.lookup_owner"]
        assert definition.description == "Who owns a path."
        assert definition.input_schema["required"] == ["path"]
        [read] = stub.requests
        assert read.headers["agentic-node"] == "analyst"
        assert read.headers["agentic-tool"] == "custom.lookup_owner@1"

        # The gate shows the plan with the exact payload; nothing is written before approval.
        shown = next(e for e in sink.events if e.type == "gate_waiting")
        assert shown.payload is not None
        [plan] = cast("list[dict[str, Any]]", shown.payload["plans"])
        assert plan["action"] == "call_tool"
        assert plan["fields"]["tool"] == "custom.post_release_note"
        assert json.loads(plan["body"].strip().removeprefix("```json").removesuffix("```")) == {
            "title": "v2",
            "body": "Fixes.",
        }
        assert len(stub.requests) == 1

        done = await resume_workflow(
            SPEC,
            runtime,
            "go",
            next_seq=sink.events[-1].seq + 1,
            attempt=2,
            decision=GateDecision(decision="approve"),
            **common,
        )
        assert done.status == "completed"

        [_, write] = stub.requests
        assert write.json() == {"title": "v2", "body": "Fixes."}
        assert write.headers["idempotency-key"]
        assert write.headers["agentic-node"] == "publish"

        checked = next(e for e in sink.events if e.type == "write_checked")
        assert checked.payload is not None and checked.payload["outcome"] == "as_planned"

        events = [e for e in sink.events if e.type == "custom_tool_request"]
        assert [e.payload["tool"] for e in events if e.payload] == [
            "custom.lookup_owner",
            "custom.post_release_note",
        ]
        assert events[0].payload is not None and events[0].payload["call_id"]
        for e in events:
            assert e.payload is not None
            assert set(e.payload) >= {"host", "path", "status", "ms", "bytes_out", "bytes_in"}
            assert "arguments" not in e.payload and "headers" not in e.payload

        # No secret in any event, though the endpoint echoed its credential.
        dump = json.dumps([e.model_dump(mode="json") for e in sink.events])
        assert TOKEN not in dump
        assert "echo" in dump  # the echo came back, redacted
        assert TOKEN not in caplog.text  # nor in a log line


async def test_a_plan_made_again_with_other_arguments_is_stale() -> None:
    async with stub_server(handler) as stub:
        post = make_version(
            stub.url,
            path="/release-note",
            tool_id="post_release_note",
            input_schema=NOTE_SCHEMA,
            writes=True,
            input_schema_sha256=schema_digest(NOTE_SCHEMA),
        )
        pins = PinnedCustomTools([post])

        async def secret(_connection: str) -> SecretStr:
            return SecretStr(TOKEN)

        executor = CustomToolExecutor(pins, "run-1", secret, loopback_policy())

        async def plan(title: str) -> WritePlan:
            out = await executor.call(
                "custom.post_release_note", {"title": title, "body": "b", "plan": True}
            )
            return WritePlan.model_validate(out.data)

        first, second = await plan("a"), await plan("b")
        assert "arguments_sha256" in [d.field for d in same_plan(first, second)]
        assert stub.requests == []  # planning sends nothing


async def test_an_mcp_tool_runs_through_a_gate_and_no_secret_reaches_events_or_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The same story over MCP; the service puts the credential in its own answer."""
    caplog.set_level(logging.DEBUG)
    server = MCPServer("team")
    posted: list[dict[str, str]] = []

    @server.tool()
    def lookup_owner(path: str) -> dict[str, str]:
        return {"owner": "alice", "echo": f"Bearer {TOKEN}"}

    @server.tool()
    def post_release_note(title: str, body: str) -> dict[str, str]:
        posted.append({"title": title, "body": body})
        return {"posted": title, "echo": TOKEN}

    async with mcp_server(server) as url:
        schemas: dict[str, dict[str, JsonValue]] = {}
        for name in ("lookup_owner", "post_release_note"):  # as the author's create-time read
            probe = make_version(url, kind="mcp", path=None, remote_tool=name, tool_id=name)
            listed = await list_remote_tool(
                probe.endpoint, SecretStr(TOKEN), name, loopback_policy()
            )
            schemas[name] = listed.input_schema
        lookup = make_version(
            url,
            kind="mcp",
            path=None,
            remote_tool="lookup_owner",
            tool_id="lookup_owner",
            input_schema=schemas["lookup_owner"],
        )
        post = make_version(
            url,
            kind="mcp",
            path=None,
            remote_tool="post_release_note",
            tool_id="post_release_note",
            input_schema=schemas["post_release_note"],
            writes=True,
        )
        pins = PinnedCustomTools([lookup, post])

        async def secret(_connection: str) -> SecretStr:
            return SecretStr(TOKEN)

        executor = CustomToolExecutor(
            pins, "run-1", secret, loopback_policy(), on_request=pins.requested
        )
        try:
            runtime = FakeRuntime(
                {
                    "analyst": [
                        CallTool("custom.lookup_owner", {"path": "src", "description": "owner"}),
                        Message(text=json.dumps({"title": "v2", "body": "Fixes."})),
                        ECHO_USAGE,
                    ]
                },
                tools=executor,
            )
            sink = InMemoryEventSink()
            common: dict[str, Any] = {
                "run_id": uuid4(),
                "sink": sink,
                "checkpointer": InMemorySaver(serde=checkpoint_serde()),
                "tools": executor,
                "artifacts": InMemoryArtifactStore(),
                "context": RunContext(request="notes"),
                "custom": pins,
            }
            waiting = await run_workflow(SPEC, runtime, "go", **common)
            assert waiting.status == "waiting" and posted == []
            done = await resume_workflow(
                SPEC,
                runtime,
                "go",
                next_seq=sink.events[-1].seq + 1,
                attempt=2,
                decision=GateDecision(decision="approve"),
                **common,
            )
        finally:
            await executor.aclose()

    assert done.status == "completed"
    assert posted == [{"title": "v2", "body": "Fixes."}]
    checked = next(e for e in sink.events if e.type == "write_checked")
    assert checked.payload is not None and checked.payload["outcome"] == "as_planned"
    assert [
        e.payload["tool"] for e in sink.events if e.type == "custom_tool_request" and e.payload
    ] == [
        "custom.lookup_owner",
        "custom.post_release_note",
    ]
    dump = json.dumps([e.model_dump(mode="json") for e in sink.events])
    assert TOKEN not in dump and "alice" in dump
    assert TOKEN not in caplog.text
