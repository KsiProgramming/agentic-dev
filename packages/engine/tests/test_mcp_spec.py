"""MCP resource grants and team prompts on agent nodes (15.9): the spec fields, the validation
issues, the trifecta legs, the pins a run keeps and template parameters."""

from typing import Any, cast

import pytest

from agentic_engine.policy import PLATFORM_POLICY
from agentic_engine.spec import (
    ValidationIssue,
    parse_spec,
    resolve_from,
    subflow_key,
    validate_workflow,
)
from agentic_engine.spec.mcp_resources import resource_grants
from agentic_engine.spec.prompts import PromptEntry, prompt_pins, prompt_refs
from agentic_engine.templates.parameters import (
    ParameterTarget,
    Refusal,
    TemplateParameter,
    bind,
    bindable_kind,
    check_parameters,
)

type Doc = dict[str, Any]


def agent(id: str = "writer", **fields: Any) -> Doc:
    base: Doc = {"type": "agent", "id": id, "role": "R"}
    if "instructions_from" not in fields:
        base["instructions"] = "Go."
    return base | fields


def grant(**kw: Any) -> Doc:
    return {"connection": "team", **(kw or {"uri": "docs://guide"})}


def from_prompt(version: int = 1, prompt: str = "review", **arguments: str) -> Doc:
    return {"prompt": prompt, "version": version, "arguments": arguments}


def workflow(*steps: Doc, id: str = "main") -> Doc:
    root = {"type": "sequence", "id": f"{id}_root", "steps": list(steps)}
    return {"spec_version": "0", "id": id, "name": id.title(), "root": root}


CONNECTIONS = {"team": "mcp", "api": "http"}
PROMPTS = {
    ("review", 1): PromptEntry(arguments=(("area", True), ("focus", False))),
    ("review", 2): PromptEntry(published=False),
}


def check(raw: Doc, **kw: Any) -> list[ValidationIssue]:
    kw.setdefault("connections", CONNECTIONS)
    kw.setdefault("prompts", PROMPTS)
    return validate_workflow(
        raw, policy=PLATFORM_POLICY, priced=lambda _: True, default_model="m", **kw
    )


def codes(raw: Doc, **kw: Any) -> list[str]:
    return [i.code for i in check(raw, **kw)]


def test_a_node_takes_resources_and_a_prompt() -> None:
    raw = workflow(
        agent(resources=[grant()], instructions_from=from_prompt(area="docs", focus="style"))
    )

    assert check(raw) == []
    node = parse_spec(raw).root
    assert resource_grants(node) == {"writer": [grant()]}
    assert prompt_pins(node) == {
        "writer": {
            "prompt": "review",
            "version": 1,
            "arguments": {"area": "docs", "focus": "style"},
        }
    }
    assert list(prompt_refs(raw)) == [("review", 1)]


@pytest.mark.parametrize(
    "node",
    [
        {"type": "agent", "id": "a", "role": "R"},
        agent("a", instructions="Go.", instructions_from=from_prompt()),
        agent("a", resources=[{"connection": "team"}]),
        agent("a", resources=[grant(uri="a:b", uri_template="a:{b}")]),
        agent("a", resources=[grant(uri=f"a:{i}") for i in range(9)]),
        agent("a", review={}, resources=[grant()]),
        {"type": "agent", "id": "a", "role": "R", "review": {}, "instructions_from": from_prompt()},
    ],
)
def test_a_malformed_node_is_a_schema_issue(node: Doc) -> None:
    assert set(codes(workflow(node))) == {"schema"}


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        (
            {"resources": [grant(uri="docs://x") | {"connection": "nope"}]},
            "unknown_tool_connection",
        ),
        ({"resources": [grant() | {"connection": "api"}]}, "connection_not_mcp"),
        ({"resources": [grant(uri="guide")]}, "resource_uri_invalid"),
        ({"resources": [grant(uri_template="{+x}")]}, "resource_uri_invalid"),
        ({"resources": [grant(), grant()]}, "duplicate_resource"),
        ({"instructions_from": from_prompt(prompt="nope")}, "unknown_prompt"),
        ({"instructions_from": from_prompt(9)}, "unknown_prompt"),
        ({"instructions_from": from_prompt(2)}, "prompt_unpublished"),
        ({"instructions_from": from_prompt()}, "prompt_argument_missing"),
        ({"instructions_from": from_prompt(area="  ")}, "prompt_argument_missing"),
        ({"instructions_from": from_prompt(area="x", other="y")}, "prompt_argument_unknown"),
    ],
)
def test_each_issue_is_reported_wherever_the_node_is(fields: Doc, code: str) -> None:
    node = agent("w", **fields)
    wrapped = {
        "plain": node,
        "loop": {
            "type": "loop",
            "id": "l",
            "body": node,
            "until": "iteration > 1",
            "max_iterations": 2,
        },
        "map": {"type": "map", "id": "m", "over": "['a']", "body": node, "max_concurrency": 2},
        "orchestrator": {
            "type": "orchestrator",
            "id": "team",
            "hub": {"role": "Lead", "instructions": "Plan."},
            "body": node,
            "max_workers": 2,
            "max_concurrency": 2,
        },
    }
    for where, step in wrapped.items():
        assert code in codes(workflow(step)), where
    child = workflow(node, id="child")
    parent = workflow({"type": "subflow", "id": "call", "workflow": {"id": "child", "version": 1}})
    found = check(parent, resolve=resolve_from({subflow_key("child", 1): child}))
    assert [(i.code, i.node_id) for i in found] == [(code, "call")]


def test_a_check_with_no_catalogue_fails_closed() -> None:
    raw = workflow(agent(resources=[grant()]), agent("b", instructions_from=from_prompt(area="a")))

    assert codes(raw, connections=None, prompts=None) == [
        "unknown_tool_connection",
        "unknown_prompt",
    ]


def test_the_resource_tool_cannot_be_granted_by_hand() -> None:
    assert codes(workflow(agent(tools=["resources.read"]))) == ["unknown_tool"]


def test_a_grant_counts_in_the_trifecta_and_a_gate_clears_it() -> None:
    publish = {
        "type": "tool",
        "id": "publish",
        "tool": "jira.comment",
        "args": {"issue": "PROJ-1", "body": "Done."},
    }
    reader = agent("reader", resources=[grant()])

    def flow(*steps: Doc) -> Doc:
        return workflow(*steps) | {"repo_rules": {"load": False}}

    plain = agent("reader")

    issues = [i for i in check(flow(reader, publish)) if i.code == "lethal_trifecta"]
    assert len(issues) == 1 and "resources.read" in issues[0].message
    assert "lethal_trifecta" not in codes(flow(plain, publish))
    gate = {"type": "gate", "id": "ok", "prompt": "Publish?"}
    assert "lethal_trifecta" not in codes(flow(reader, gate, publish))


def test_a_template_binds_a_prompts_arguments_and_not_its_instructions() -> None:
    spec = workflow(agent("w", instructions_from=from_prompt(area="docs")))
    kind = bindable_kind(
        spec, ParameterTarget(node_id="w", path="instructions_from.arguments.area")
    )
    assert not isinstance(kind, Refusal) and kind.kind == "long_text"

    for path in ("instructions", "instructions_from.version", "instructions_from.prompt"):
        assert isinstance(bindable_kind(spec, ParameterTarget(node_id="w", path=path)), Refusal)
    plain = workflow(agent("w"))
    target = ParameterTarget(node_id="w", path="instructions_from.arguments.area")
    assert isinstance(bindable_kind(plain, target), Refusal)


def test_an_argument_with_a_dot_or_hyphen_in_its_name_can_be_a_parameter() -> None:
    spec = workflow(
        agent(instructions_from={"prompt": "review", "version": 1, "arguments": {"area": "a"}})
    )
    node_id = spec["root"]["steps"][0]["id"]
    parameters = [
        TemplateParameter(
            key=key,
            title=key,
            targets=[ParameterTarget(node_id=node_id, path=f"instructions_from.arguments.{name}")],
        )
        for key, name in (("path", "file-path"), ("repo", "repo.name"))
    ]

    assert check_parameters(spec, parameters) == []
    bound = bind(spec, parameters, {"path": "a.py", "repo": "x"})
    ref = cast(dict[str, Any], bound)["root"]["steps"][0]["instructions_from"]
    assert ref["arguments"] == {"area": "a", "file-path": "a.py", "repo.name": "x"}
