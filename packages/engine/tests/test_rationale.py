"""The `rationale` of a node (9.4): one line for the person reading the flow. The engine never
reads it, so it never reaches what an agent receives (principle 5: it is written from repo
content and must not steer a run)."""

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from agentic_engine.graph import run_workflow
from agentic_engine.spec import (
    AgentNode,
    GraphOp,
    SequenceNode,
    WorkflowSpec,
    apply_ops,
    parse_spec,
)
from agentic_engine.spec.models import MAX_RATIONALE, Node
from agentic_runtime import AgentRequest, AgentRun, Message
from agentic_runtime.fake import ECHO_USAGE, FakeRuntime

FIXTURES = Path(__file__).parent / "fixtures" / "specs" / "valid"
SECRET = "RATIONALE-MARKER-9f3a"


def agent(id: str, **fields: object) -> dict[str, object]:
    return {"type": "agent", "id": id, "role": "R", "instructions": "Go.", **fields}


def steps_of(spec: WorkflowSpec) -> list[Node]:
    assert isinstance(spec.root, SequenceNode)
    return list(spec.root.steps)


def document(*steps: dict[str, object]) -> dict[str, object]:
    root = {"type": "sequence", "id": "main", "steps": list(steps)}
    return {"spec_version": "0", "id": "why", "name": "Why", "root": root}


class Recorder:
    def __init__(self, answers: dict[str, str] | None = None) -> None:
        self.requests: list[AgentRequest] = []
        self._answers = answers or {}

    def start(self, request: AgentRequest) -> AgentRun:
        self.requests.append(request)
        text = self._answers.get(request.node_id, f"{request.node_id} done")
        return FakeRuntime({request.node_id: [Message(text=text), ECHO_USAGE]}).start(request)


def test_a_node_takes_a_one_line_rationale() -> None:
    spec = parse_spec(document(agent("a", rationale="  Reads the repo first.  ")))
    node = steps_of(spec)[0]
    assert isinstance(node, AgentNode)
    assert node.rationale == "Reads the repo first."


def test_a_rationale_is_optional_and_a_blank_one_is_unset() -> None:
    spec = parse_spec(document(agent("a"), agent("b", rationale="   ")))
    assert [s.rationale for s in steps_of(spec)] == [None, None]


@pytest.mark.parametrize("text", ["two\nlines", "carriage\rreturn", "x" * (MAX_RATIONALE + 1)])
def test_a_long_or_multi_line_rationale_is_refused(text: str) -> None:
    with pytest.raises(ValidationError):
        parse_spec(document(agent("a", rationale=text)))


def test_a_rationale_of_the_longest_size_is_accepted() -> None:
    parse_spec(document(agent("a", rationale="x" * MAX_RATIONALE)))


@pytest.mark.parametrize(
    "node",
    [
        {"type": "tool", "id": "t", "tool": "repo.list_files"},
        {"type": "gate", "id": "g", "title": "Approve", "prompt": "Check."},
        {"type": "sequence", "id": "s", "steps": [agent("inner")]},
        {"type": "router", "id": "r", "routes": [{"id": "x", "when": "true", "then": agent("y")}]},
    ],
)
def test_every_node_kind_takes_one(node: dict[str, object]) -> None:
    parse_spec(document({**node, "rationale": "Because."}))


def test_older_specs_without_one_still_load() -> None:
    for path in sorted(FIXTURES.glob("*.json")):
        parse_spec(json.loads(path.read_text(encoding="utf-8")))


def test_set_param_sets_and_clears_it_on_any_node() -> None:
    doc = document(agent("a"))
    ops = TypeAdapter(list[GraphOp])
    set_it = ops.validate_python(
        [{"op": "setParam", "node_id": "a", "path": "rationale", "value": "Why a."}]
    )
    changed = apply_ops(doc, set_it)
    assert steps_of(parse_spec(changed))[0].rationale == "Why a."

    clear = ops.validate_python(
        [{"op": "setParam", "node_id": "a", "path": "rationale", "value": None}]
    )
    assert steps_of(parse_spec(apply_ops(changed, clear)))[0].rationale is None


async def test_no_request_contains_a_rationale() -> None:
    routed = parse_spec(
        document(
            agent("writer", rationale=SECRET),
            {
                "type": "router",
                "id": "pick",
                "rationale": SECRET,
                "routes": [
                    {"id": "x", "description": "Any.", "then": agent("on_x", rationale=SECRET)}
                ],
                "classifier": {"instructions": "Pick."},
            },
            {
                "type": "orchestrator",
                "id": "fix",
                "rationale": SECRET,
                "hub": {"role": "Lead", "instructions": "Plan."},
                "body": agent("worker", rationale=SECRET),
                "max_workers": 2,
                "max_concurrency": 2,
            },
        )
    )
    plan = json.dumps(
        {"tasks": [{"id": "t1", "title": "T", "instructions": "Do t1."}], "reason": "One."}
    )
    choice = json.dumps({"route": "x", "reason": "Only one."})
    runtime = Recorder({"pick": choice, "fix": plan})

    result = await _run(routed, runtime)

    assert result.status == "completed", (
        result.stopped_at,
        result.text,
        [r.node_id for r in runtime.requests],
    )
    # The writer, the classifier, the route, the hub and its worker all ran.
    assert {"writer", "pick", "on_x", "fix"} <= {r.node_id for r in runtime.requests}
    for request in runtime.requests:
        assert SECRET not in request.model_dump_json(), request.node_id


async def _run(spec: WorkflowSpec, runtime: Recorder):
    from langgraph.checkpoint.memory import InMemorySaver

    from agentic_engine.artifacts import InMemoryArtifactStore
    from agentic_engine.graph import checkpoint_serde

    return await run_workflow(
        spec,
        runtime,
        "brief",
        checkpointer=InMemorySaver(serde=checkpoint_serde()),
        artifacts=InMemoryArtifactStore(),
    )
