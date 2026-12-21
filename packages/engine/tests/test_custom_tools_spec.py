"""Checking the user tools a spec pins and names (15.4)."""

from typing import Any

import pytest

from agentic_engine.policy import PLATFORM_POLICY
from agentic_engine.spec import (
    WorkflowSpec,
    parse_spec,
    planned_writes,
    validate_workflow,
)
from agentic_engine.tool_manifests import CustomCatalogue, CustomEntry, custom_manifest

READ_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"path": {"type": "string"}},
    "required": ["path"],
    "additionalProperties": False,
}


def entry(
    name: str,
    *,
    writes: bool = False,
    private: bool = False,
    untrusted: bool = False,
    sends_out: bool = False,
    attachable: bool = True,
) -> CustomEntry:
    return CustomEntry(
        manifest=custom_manifest(name, "d", private, untrusted, sends_out or writes),
        writes=writes,
        input_schema=READ_SCHEMA,
        attachable=attachable,
    )


CATALOGUE: CustomCatalogue = {
    ("lookup", 1): entry("custom.lookup", private=True),
    ("leaky", 1): entry("custom.leaky", sends_out=True),
    ("post", 1): entry("custom.post", writes=True),
    ("draft", 2): entry("custom.draft", attachable=False),
}


def doc(steps: list[dict[str, Any]], pins: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "spec_version": "0",
        "id": "wf",
        "name": "Wf",
        "custom_tools": pins
        if pins is not None
        else [{"id": "lookup", "version": 1}, {"id": "post", "version": 1}],
        "root": {"type": "sequence", "id": "main", "steps": steps},
    }


def agent(id: str, tools: list[str], **more: Any) -> dict[str, Any]:
    return {"type": "agent", "id": id, "role": "R", "instructions": "Go.", "tools": tools, **more}


def tool(id: str, name: str, **more: Any) -> dict[str, Any]:
    return {"type": "tool", "id": id, "tool": name, **more}


GATE = {"type": "gate", "id": "approve", "title": "Go?"}


def issues(raw: dict[str, Any], catalogue: CustomCatalogue | None = None) -> list[tuple[str, str]]:
    found = validate_workflow(
        raw,
        policy=PLATFORM_POLICY,
        priced=lambda _m: True,
        default_model="m",
        custom_tools=CATALOGUE if catalogue is None else catalogue,
    )
    return [(i.code, i.path) for i in found]


def test_a_pinned_read_tool_is_granted_to_an_agent_and_called_by_a_tool_node() -> None:
    raw = doc(
        [
            agent("a", ["custom.lookup"], writes="notes.json"),
            GATE,
            tool("t", "custom.post", args_from="notes.json"),
        ]
    )
    assert issues(raw) == []


def test_a_node_that_names_a_tool_the_workflow_does_not_pin_is_unpinned() -> None:
    raw = doc([agent("a", ["custom.lookup"])], pins=[])
    assert issues(raw) == [("custom_tool_unpinned", "root.steps[0]")]


def test_a_pin_the_workspace_does_not_have_is_unknown() -> None:
    raw = doc([agent("a", ["custom.lookup"])], pins=[{"id": "lookup", "version": 9}])
    assert ("unknown_custom_tool", "custom_tools[0]") in issues(raw)


def test_a_draft_of_a_published_tool_cannot_be_pinned() -> None:
    raw = doc([agent("a", ["custom.draft"])], pins=[{"id": "draft", "version": 2}])
    assert ("custom_tool_unpublished", "custom_tools[0]") in issues(raw)


def test_a_writing_tool_is_not_for_an_agent() -> None:
    raw = doc([GATE, agent("a", ["custom.post"])])
    assert ("custom_write_not_tool_node", "root.steps[1]") in issues(raw)


def test_a_writing_tool_node_needs_a_gate_before_it() -> None:
    raw = doc([tool("t", "custom.post", args={"path": "x"})])
    assert ("custom_write_without_gate", "root.steps[0]") in issues(raw)


@pytest.mark.parametrize(
    ("wrap", "code"),
    [
        ({"type": "loop", "id": "l", "max_iterations": 2, "until": "true"}, "not_allowed_in_loop"),
        ({"type": "map", "id": "m", "over": "[1]", "max_concurrency": 1}, "not_allowed_in_map"),
    ],
)
def test_a_write_in_a_loop_or_map_would_repeat_after_one_approval(
    wrap: dict[str, Any], code: str
) -> None:
    inner = tool("t", "custom.post", args={"path": "x"})
    raw = doc([GATE, {**wrap, "body": inner}])
    assert code in [c for c, _ in issues(raw)]


def test_a_write_in_a_parallel_branch_is_refused() -> None:
    inner = tool("t", "custom.post", args={"path": "x"})
    raw = doc(
        [GATE, {"type": "parallel", "id": "p", "branches": [inner, agent("b", [])], "join": "all"}]
    )
    assert "not_allowed_in_parallel" in [c for c, _ in issues(raw)]


def test_static_args_must_match_the_pinned_input_schema() -> None:
    raw = doc([tool("t", "custom.lookup", args={"nope": 1})])
    assert ("invalid_args", "root.steps[0].args") in issues(raw)
    ok = doc([tool("t", "custom.lookup", args={"path": "src"})])
    assert issues(ok) == []


def test_args_from_needs_an_earlier_json_artifact() -> None:
    raw = doc([GATE, tool("t", "custom.post", args_from="notes.json")])
    assert ("artifact_unknown", "root.steps[1].args_from") in issues(raw)


def test_a_spec_cannot_set_the_engine_only_arguments_of_a_user_tool() -> None:
    raw = doc([tool("t", "custom.lookup", args={"path": "x", "plan": True})])
    assert ("reference", "root.steps[0].args.plan") in issues(raw)


def test_args_from_is_for_user_tools_only() -> None:
    raw = doc([tool("t", "repo.read_file", args_from="notes.json")])
    with pytest.raises(ValueError, match="args_from"):
        WorkflowSpec.model_validate(raw)


def test_a_tool_is_pinned_once() -> None:
    raw = doc([], pins=[{"id": "lookup", "version": 1}, {"id": "lookup", "version": 1}])
    raw["root"]["steps"] = [agent("a", [])]
    with pytest.raises(ValueError, match="twice"):
        WorkflowSpec.model_validate(raw)


def repo_agent(id: str, tools: list[str]) -> dict[str, Any]:
    return agent(id, ["repo.read_file", *tools])


def test_a_user_tool_that_sends_out_counts_in_the_trifecta() -> None:
    # The agent reads the repo (private and untrusted) and is granted a tool declared to send out.
    pins = [{"id": "leaky", "version": 1}]
    raw = doc([repo_agent("a", ["custom.leaky"])], pins=pins)
    found = validate_workflow(
        raw,
        policy=PLATFORM_POLICY,
        priced=lambda _m: True,
        default_model="m",
        custom_tools=CATALOGUE,
    )
    [issue] = [i for i in found if i.code == "lethal_trifecta"]
    assert "custom.leaky" in issue.message


def test_a_user_tool_declared_without_sends_out_passes_the_trifecta() -> None:
    raw = doc([repo_agent("a", ["custom.lookup"])], pins=[{"id": "lookup", "version": 1}])
    assert "lethal_trifecta" not in [c for c, _ in issues(raw)]


def test_a_writing_user_tool_is_planned_by_the_gate_before_it() -> None:
    spec = parse_spec(doc([GATE, tool("t", "custom.post", args={"path": "x"})]))
    assert planned_writes(spec.root) == {}
    assert planned_writes(spec.root, {"custom.post"}) == {"approve": ["t"]}
