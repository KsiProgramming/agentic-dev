"""The primitive catalog the Architect reads (9.2) and the Architect's tool manifests."""

import json
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import TypeAdapter

from agentic_engine.architect_catalog import (
    first_sentence,
    known_kinds,
    primitive_catalog,
    primitive_detail,
)
from agentic_engine.nodes import AGENT_TOOLS, NODE_MANIFESTS, blank_spec
from agentic_engine.policy import PLATFORM_POLICY
from agentic_engine.spec import (
    PLATFORM_TOOLS,
    READ_TOOLS,
    GraphOp,
    apply_graph_ops,
    validate_workflow,
)
from agentic_engine.tool_manifests import (
    ARCHITECT_MANIFESTS,
    ARCHITECT_TOOLS,
    TOOL_MANIFESTS,
    legs,
)

FIXTURES = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "architect"
MAX_CATALOG_BYTES = 16 * 1024
"""The target of the plan: the compact catalog is cheap to give a model on every call."""


def _fixture(name: str) -> object:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_every_manifest_is_in_the_catalog_in_palette_order() -> None:
    catalog = primitive_catalog()

    assert [e["kind"] for e in catalog] == [m.kind for m in NODE_MANIFESTS]
    assert known_kinds() == [m.kind for m in NODE_MANIFESTS]
    for entry, manifest in zip(catalog, NODE_MANIFESTS, strict=True):
        assert entry["label"] == manifest.label
        assert entry["description"] == manifest.description
        assert entry["category"] == manifest.category
        assert entry["slots"] == manifest.slots


def test_params_name_each_parameter_with_its_type_and_choices() -> None:
    agent = next(e for e in primitive_catalog() if e["kind"] == "agent")
    params = {p["name"]: p for p in agent["params"]}  # type: ignore[index, union-attr]

    assert params["role"] == {"name": "role", "type": "string", "required": True}
    assert params["provider"]["enum"] == ["claude", "copilot"]
    assert params["tools"]["type"] == "array of string"
    assert params["tools"]["enum"] == list(AGENT_TOOLS)
    assert params["provider"]["description"] == "Unset means the workspace default."


def test_a_parameter_description_is_one_short_line() -> None:
    for entry in primitive_catalog():
        for param in cast(list[dict[str, Any]], entry["params"]):
            description = cast(str, param.get("description", ""))
            assert "\n" not in description
            assert len(description) <= 160


def test_first_sentence() -> None:
    assert first_sentence(None) is None
    assert first_sentence("  ") is None
    assert first_sentence("One. Two.") == "One."
    assert first_sentence("No stop\nacross lines") == "No stop across lines"
    cut = first_sentence("x" * 500, 20)
    assert cut is not None and len(cut) == 20 and cut.endswith("…")


def test_the_catalog_is_the_fixture() -> None:
    """Regenerate it with `scripts/export_workflow_schema.py` when a manifest changes."""
    assert _fixture("primitives.json") == primitive_catalog()


def test_the_catalog_stays_small() -> None:
    size = len(json.dumps(primitive_catalog(), separators=(",", ":")).encode())

    assert size < MAX_CATALOG_BYTES


@pytest.mark.parametrize("manifest", NODE_MANIFESTS, ids=lambda m: m.kind)
def test_each_kind_in_full_is_its_manifest(manifest: object) -> None:
    detail = primitive_detail(manifest.kind)  # type: ignore[attr-defined]
    full = manifest.model_dump(mode="json")  # type: ignore[attr-defined]

    assert detail is not None
    assert detail["parameters"] == full["parameters"]
    assert detail["default"] == full["default"]
    assert detail["tools"] == full["tools"]
    assert detail["slots"] == full["slots"]


def test_the_agent_in_full_is_the_fixture() -> None:
    assert _fixture("primitive-agent.json") == primitive_detail("agent")


def test_an_unknown_kind_has_no_detail() -> None:
    assert primitive_detail("no_such_kind") is None


def test_the_agent_in_full_lists_the_tools_it_may_be_granted_with_their_legs() -> None:
    detail = primitive_detail("agent")
    assert detail is not None
    tools = {t["name"]: t for t in cast(list[dict[str, Any]], detail["tools"])}

    assert set(tools) == set(AGENT_TOOLS)
    assert tools["repo.read_file"]["reads_private"] is True


def test_the_architect_tools_are_nine_and_have_manifests() -> None:
    assert {
        "architect.list_primitives",
        "architect.list_custom_nodes",
        "architect.list_skills",
        "architect.list_tools",
        "architect.get_repo_profile",
        "architect.search_templates",
        "architect.search_runs",
        "architect.validate",
        "architect.estimate",
        "architect.propose_ops",
    } == ARCHITECT_TOOLS
    assert all(name == m.name for name, m in ARCHITECT_MANIFESTS.items())


def test_the_architect_tools_have_the_planned_legs() -> None:
    def of(name: str) -> tuple[bool, bool, bool]:
        m = ARCHITECT_MANIFESTS[name]
        return m.reads_private, m.reads_untrusted, m.sends_out

    assert of("architect.get_repo_profile") == (True, True, False)
    assert of("architect.list_custom_nodes") == (True, False, False)
    assert of("architect.list_primitives") == (False, False, False)
    assert of("architect.validate") == (False, False, False)
    assert of("architect.propose_ops") == (False, False, False)
    # The workspace's own templates are its private data (9.9); the platform's are not.
    assert of("architect.search_templates") == (True, False, False)
    assert of("architect.estimate") == (False, False, False)
    assert of("architect.search_runs") == (True, True, False)


def test_the_architect_tools_are_not_workflow_tools() -> None:
    names = set(ARCHITECT_TOOLS)

    assert not names & PLATFORM_TOOLS
    assert not names & set(AGENT_TOOLS)
    assert not names & READ_TOOLS
    assert not names & set(TOOL_MANIFESTS)
    assert not names & {t for m in NODE_MANIFESTS for t in (x.name for x in m.tools)}
    # They add no leg to a workflow: only the platform's own tools are counted there.
    assert legs(names).private == []


@pytest.mark.parametrize("tool", sorted(ARCHITECT_TOOLS))
def test_a_spec_that_grants_an_architect_tool_has_an_unknown_tool_issue(tool: str) -> None:
    node = {"type": "tool", "id": "t", "tool": tool}
    spec = {"spec_version": "0", "id": "demo", "name": "Demo", "root": node}

    issues = validate_workflow(
        spec, policy=PLATFORM_POLICY, priced=lambda _: True, default_model="m"
    )

    assert [i.code for i in issues] == ["unknown_tool"]


def test_the_starter_agent_of_a_blank_spec_is_replaced_in_one_batch() -> None:
    """9.3: a draft on a blank base adds its steps after `agent_1`, then removes it."""
    blank = blank_spec("Docs").model_dump(mode="json", exclude_defaults=True)
    step = {"type": "agent", "id": "write", "role": "Writer", "instructions": "Write."}
    ops = TypeAdapter(list[GraphOp]).validate_python(
        [
            {"op": "addNode", "node": step, "at": {"after": "agent_1"}},
            {"op": "removeNode", "node_id": "agent_1"},
        ]
    )

    spec = apply_graph_ops(blank, ops).spec

    assert [s["id"] for s in spec["root"]["steps"]] == ["write"]  # pyright: ignore[reportIndexIssue, reportUnknownVariableType]
