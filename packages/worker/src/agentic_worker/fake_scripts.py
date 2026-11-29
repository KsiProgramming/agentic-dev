"""Test-only scripts for the stack's fake agents (13.7, 9.4, e2e).

An agent whose instructions start with `[fake:repeat-failing-call]` reads a file that does not
exist, again and again, until a circuit breaker stops it. Once a person resumed the run, the
agent has been told why it was paused ("# Paused before" in its context), and it answers instead:
that is what the e2e test checks the resumed agent received. Any other agent is the wrapped
runtime's.

The Architect (9.4) on the fake stack hands in a canned draft through `architect.propose_ops`:
a blank base gets two explained steps in place of the starter agent, a stored workflow one
explained review step after its first step. A goal that contains `[fake:repair]` first hands in a
step with no `rationale`, so the draft shows the platform sending it back.
"""

import json
from typing import Any, Final, cast

from pydantic import JsonValue

from agentic_runtime import AgentRequest, AgentRun, AgentRuntime, Completed, Message
from agentic_runtime.fake import ECHO_USAGE, CallTool, FakeRun, Step
from agentic_runtime.tools import ToolExecutor

REPEAT_FAILING_CALL: Final = "[fake:repeat-failing-call]"
MISSING_PATH: Final = "docs/does-not-exist.md"
REPAIR_GOAL: Final = "[fake:repair]"
PROPOSE_OPS: Final = "architect.propose_ops"
_BASE_OPEN: Final = "<base-workflow>"
_BASE_CLOSE: Final = "</base-workflow>"


class RepeatingFakeRuntime:
    """`inner`, except for agents that ask for `REPEAT_FAILING_CALL`."""

    def __init__(self, inner: AgentRuntime, tools: ToolExecutor | None) -> None:
        self._inner = inner
        self._tools = tools

    def start(self, request: AgentRequest) -> AgentRun:
        if not request.instructions.startswith(REPEAT_FAILING_CALL):
            return self._inner.start(request)
        if "# Paused before" in request.context:
            steps: list[Step] = [
                Message(text=f"{MISSING_PATH} does not exist, so I stop reading it."),
                ECHO_USAGE,
                Completed(),
            ]
        else:
            steps = [
                *(CallTool("repo.read_file", {"path": MISSING_PATH}) for _ in range(30)),
                ECHO_USAGE,
                Completed(),
            ]
        return FakeRun(steps, self._tools, node_id=request.node_id)


def _step(node_id: str, role: str, instructions: str, rationale: str | None) -> dict[str, Any]:
    node: dict[str, Any] = {
        "type": "agent",
        "id": node_id,
        "role": role,
        "instructions": instructions,
    }
    if rationale is not None:
        node["rationale"] = rationale
    return node


def _base_root(request: AgentRequest) -> dict[str, Any] | None:
    """The base workflow's root node, read from the `<base-workflow>` block of the request."""
    start = request.input.find(_BASE_OPEN)
    end = request.input.find(_BASE_CLOSE)
    if start < 0 or end < 0:
        return None
    try:
        spec = json.loads(request.input[start + len(_BASE_OPEN) : end])
    except ValueError:
        return None
    root = cast(dict[str, Any], spec).get("root") if isinstance(spec, dict) else None
    return cast(dict[str, Any], root) if isinstance(root, dict) else None


def canned_ops(request: AgentRequest, *, explained: bool) -> list[JsonValue]:
    """The ops of the fake Architect's draft for the base in `request`. `explained` False leaves
    its first new step without a rationale."""
    root = _base_root(request) or {}
    found = root.get("steps")
    steps = cast(list[Any], found) if isinstance(found, list) else []
    head = steps[0] if steps else None
    first = cast(dict[str, Any], head).get("id") if isinstance(head, dict) else None
    if first == "agent_1":
        return [
            {
                "op": "addNode",
                "node": _step(
                    "scan",
                    "Repo scanner",
                    "Read the repository and list what needs documenting.",
                    "Reads the repo first, so the later steps work from facts."
                    if explained
                    else None,
                ),
                "at": {"after": "agent_1"},
            },
            {
                "op": "addNode",
                "node": _step(
                    "write",
                    "Technical writer",
                    "Write the documentation from the scan.",
                    "Turns what the scan found into the docs the goal asks for.",
                ),
                "at": {"after": "scan"},
            },
            {"op": "removeNode", "node_id": "agent_1"},
        ]
    review = _step(
        "review",
        "Reviewer",
        "Review the change before it goes on.",
        "Checks the change before the pull request, as the goal asks." if explained else None,
    )
    return [{"op": "addNode", "node": review, "at": {"after": first or "main"}}]


class ArchitectFakeRuntime:
    """`inner`, except for the Flow Architect (9.4): it calls `architect.propose_ops` with a
    canned draft, then says so."""

    def __init__(self, inner: AgentRuntime, tools: ToolExecutor | None) -> None:
        self._inner = inner
        self._tools = tools

    def start(self, request: AgentRequest) -> AgentRun:
        if PROPOSE_OPS not in request.tools:
            return self._inner.start(request)
        steps: list[Step] = []
        if REPAIR_GOAL in request.input:
            steps.append(CallTool(PROPOSE_OPS, {"ops": canned_ops(request, explained=False)}))
        steps.append(CallTool(PROPOSE_OPS, {"ops": canned_ops(request, explained=True)}))
        steps += [Message(text="A draft that follows the goal."), ECHO_USAGE, Completed()]
        return FakeRun(steps, self._tools, node_id=request.node_id)
