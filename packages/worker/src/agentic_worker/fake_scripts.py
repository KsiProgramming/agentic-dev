"""Test-only scripts for the stack's fake agents (13.7, 9.4, e2e).

An agent whose instructions start with `[fake:write-notes]` writes `NOTES.md` and commits it
(17.3, e2e): a stored workflow whose run changes a file.

An agent whose instructions start with `[fake:repeat-failing-call]` reads a file that does not
exist, again and again, until a circuit breaker stops it. Once a person resumed the run, the
agent has been told why it was paused ("# Paused before" in its context), and it answers instead:
that is what the e2e test checks the resumed agent received. Any other agent is the wrapped
runtime's.

The Architect (9.4) on the fake stack hands in a canned draft through `architect.propose_ops`:
a blank base gets two explained steps in place of the starter agent, a stored workflow one
explained review step after its first step. A goal that contains `[fake:repair]` first hands in a
step with no `rationale`, so the draft shows the platform sending it back.

A goal that contains `every module` (9.6) is a goal a template fits: the Architect first calls
`architect.search_templates` with it, then starts from Generate docs with `from_template`, giving
each of the template's nodes a rationale. Every valid round carries the platform's own estimate.

A Manual turn (9.7, a request with `architect.validate` and no `architect.propose_ops`) calls
`architect.validate` on the base workflow and answers in text, saying what the check found; it
proposes nothing.

A chat turn (9.5, a request with a `<message>`) is answered by message: one that ends with `?` gets
a plain answer and no ops, any other gets a canned proposal of three changes on the base it was
given: a reviewer after the first step, a new instruction for that first step, and a report step
after the reviewer (which depends on it). `schemas/fixtures/architect/chat-proposal.json` holds
that proposal, and a test keeps it equal to what this module makes.
"""

import json
from typing import Any, Final, cast

from pydantic import JsonValue

from agentic_engine.templates import get_template
from agentic_engine.templates.search import template_outline
from agentic_runtime import AgentRequest, AgentRun, AgentRuntime, Completed, Message
from agentic_runtime.fake import ECHO_USAGE, CallTool, FakeRun, Step
from agentic_runtime.tools import ToolExecutor
from agentic_worker.repo_profile import SUMMARY_NODE_ID

REPEAT_FAILING_CALL: Final = "[fake:repeat-failing-call]"
WRITE_NOTES: Final = "[fake:write-notes]"
NOTES_PATH: Final = "NOTES.md"
MISSING_PATH: Final = "docs/does-not-exist.md"
REPAIR_GOAL: Final = "[fake:repair]"
PROPOSE_OPS: Final = "architect.propose_ops"
VALIDATE: Final = "architect.validate"
SEARCH_TEMPLATES: Final = "architect.search_templates"
TEMPLATE_GOAL: Final = "every module"
TEMPLATE_ID: Final = "generate-docs"
_BASE_OPEN: Final = "<base-workflow>"
_BASE_CLOSE: Final = "</base-workflow>"
_MESSAGE_OPEN: Final = "<message>"
_MESSAGE_CLOSE: Final = "</message>"


class RepeatingFakeRuntime:
    """`inner`, except for agents that ask for `REPEAT_FAILING_CALL`."""

    def __init__(self, inner: AgentRuntime, tools: ToolExecutor | None) -> None:
        self._inner = inner
        self._tools = tools

    def start(self, request: AgentRequest) -> AgentRun:
        if request.node_id == SUMMARY_NODE_ID:
            # The repo profile's summary (9.x): echoing its whole input a word at a time takes
            # longer than its timeout, which stalled the first step of every run on the stack.
            text = "A repository profile, summarised by the stack's fake agent."
            return FakeRun(
                [Message(text=text), ECHO_USAGE, Completed()], self._tools, node_id=request.node_id
            )
        if request.instructions.startswith(WRITE_NOTES):
            return FakeRun(
                [
                    CallTool("repo.write_file", {"path": NOTES_PATH, "content": "# Notes\n"}),
                    CallTool("repo.commit", {"message": "notes"}),
                    Message(text=f"Wrote {NOTES_PATH}."),
                    ECHO_USAGE,
                    Completed(),
                ],
                self._tools,
                node_id=request.node_id,
            )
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


def _on_blank_base(request: AgentRequest) -> bool:
    """Whether the base is the blank workflow of a new draft (its first step is `agent_1`)."""
    found = (_base_root(request) or {}).get("steps")
    steps = cast(list[Any], found) if isinstance(found, list) else []
    head = steps[0] if steps else None
    return isinstance(head, dict) and cast(dict[str, Any], head).get("id") == "agent_1"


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


def template_ops() -> list[JsonValue]:
    """The ops of a draft from Generate docs: a rationale on each of the template's nodes."""
    template = get_template(TEMPLATE_ID)
    assert template is not None
    return [
        {
            "op": "setParam",
            "node_id": node.id,
            "path": "rationale",
            "value": f"Part of Generate docs: {node.role or node.kind}.",
        }
        for node in template_outline(template)
    ]


def _goal(request: AgentRequest) -> str:
    start = request.input.find("<goal>")
    end = request.input.find("</goal>")
    return request.input[start + 6 : end].strip() if 0 <= start < end else ""


def _message(request: AgentRequest) -> str | None:
    """The person's message of a chat turn, from the `<message>` block of the request."""
    start = request.input.find(_MESSAGE_OPEN)
    end = request.input.find(_MESSAGE_CLOSE)
    if start < 0 or end < 0:
        return None
    return request.input[start + len(_MESSAGE_OPEN) : end].strip()


def _free_id(taken: set[str], wanted: str) -> str:
    """`wanted`, or `wanted_2`, `wanted_3`... when the base already has a node of that id."""
    found, n = wanted, 1
    while found in taken:
        n += 1
        found = f"{wanted}_{n}"
    return found


def _ids(value: Any) -> set[str]:
    """The ids of the nodes (objects with a `type` and an `id`) in a decoded spec."""
    if isinstance(value, list):
        found: set[str] = set()
        for v in cast(list[Any], value):
            found |= _ids(v)
        return found
    if isinstance(value, dict):
        node = cast(dict[str, Any], value)
        own: set[str] = (
            {node["id"]} if "type" in node and isinstance(node.get("id"), str) else set()
        )
        for v in node.values():
            own |= _ids(v)
        return own
    return set()


def canned_chat_ops(request: AgentRequest) -> list[JsonValue]:
    """The fake Architect's proposal for a chat turn: three changes on the base in `request`.
    The new nodes take free ids, so asking again on a workflow that has them stays valid."""
    root = _base_root(request) or {}
    taken = _ids(root)
    reviewer = _free_id(taken, "reviewer")
    report = _free_id(taken | {reviewer}, "report")
    found = root.get("steps")
    steps = cast(list[Any], found) if isinstance(found, list) else []
    head = steps[0] if steps else None
    first = cast(dict[str, Any], head).get("id") if isinstance(head, dict) else None
    return [
        {
            "op": "addNode",
            "node": _step(
                reviewer,
                "Reviewer",
                "Review the change before it goes on.",
                "Checks the change before the pull request, as the message asks.",
            ),
            "at": {"after": first or "main"},
        },
        {
            "op": "setParam",
            "node_id": first or "main",
            "path": "instructions",
            "value": "Do this step carefully, and say what the reviewer should look at.",
        },
        {
            "op": "addNode",
            "node": _step(
                report,
                "Reporter",
                "Summarise the review for the person.",
                "Tells the person what the reviewer found, in one place.",
            ),
            "at": {"after": reviewer},
        },
    ]


class ArchitectFakeRuntime:
    """`inner`, except for the Flow Architect (9.4): it calls `architect.propose_ops` with a
    canned draft, then says so."""

    def __init__(self, inner: AgentRuntime, tools: ToolExecutor | None) -> None:
        self._inner = inner
        self._tools = tools

    def start(self, request: AgentRequest) -> AgentRun:
        if VALIDATE in request.tools and PROPOSE_OPS not in request.tools:
            return self._manual(request)
        if PROPOSE_OPS not in request.tools:
            return self._inner.start(request)
        steps: list[Step] = []
        message = _message(request)
        if message is not None:
            if message.endswith("?"):
                text = "Because the goal needed those steps. I changed nothing."
                steps = [Message(text=text), ECHO_USAGE, Completed()]
            else:
                steps = [
                    CallTool(PROPOSE_OPS, {"ops": canned_chat_ops(request)}),
                    Message(text="I added a reviewer and a report step, and reworded the first."),
                    ECHO_USAGE,
                    Completed(),
                ]
            return FakeRun(steps, self._tools, node_id=request.node_id)
        goal = _goal(request)
        if TEMPLATE_GOAL in goal and _on_blank_base(request):
            steps = [
                CallTool(SEARCH_TEMPLATES, {"query": goal, "intent": "document"}),
                CallTool(
                    PROPOSE_OPS,
                    {"ops": template_ops(), "from_template": {"id": TEMPLATE_ID}},
                ),
                Message(text="I started from the Generate docs template."),
                ECHO_USAGE,
                Completed(),
            ]
            return FakeRun(steps, self._tools, node_id=request.node_id)
        if REPAIR_GOAL in request.input:
            steps.append(CallTool(PROPOSE_OPS, {"ops": canned_ops(request, explained=False)}))
        steps.append(CallTool(PROPOSE_OPS, {"ops": canned_ops(request, explained=True)}))
        steps += [Message(text="A draft that follows the goal."), ECHO_USAGE, Completed()]
        return FakeRun(steps, self._tools, node_id=request.node_id)

    def _manual(self, request: AgentRequest) -> AgentRun:
        """A Manual turn: check the base workflow, then say what the check found."""
        start = request.input.find(_BASE_OPEN)
        end = request.input.find(_BASE_CLOSE)
        spec: Any = None
        if 0 <= start < end:
            try:
                spec = json.loads(request.input[start + len(_BASE_OPEN) : end])
            except ValueError:
                spec = None
        text = "I checked the workflow with validate. I changed nothing; the suggestions are yours."
        steps: list[Step] = [
            CallTool(VALIDATE, {"spec": spec}),
            Message(text=text),
            ECHO_USAGE,
            Completed(),
        ]
        return FakeRun(steps, self._tools, node_id=request.node_id)
