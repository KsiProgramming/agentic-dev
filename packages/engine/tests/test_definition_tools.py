"""`definitions.submit` (15.5) is the drafting agent's alone: never a workflow tool."""

from agentic_engine.nodes import AGENT_TOOLS
from agentic_engine.policy import PLATFORM_POLICY
from agentic_engine.spec import PLATFORM_TOOLS, validate_workflow
from agentic_engine.tool_manifests import DEFINITION_TOOLS, TOOL_MANIFESTS


def test_the_definitions_tool_is_not_a_workflow_tool() -> None:
    assert {"definitions.submit"} == DEFINITION_TOOLS
    assert not DEFINITION_TOOLS & set(PLATFORM_TOOLS)
    assert not DEFINITION_TOOLS & set(AGENT_TOOLS)
    assert not DEFINITION_TOOLS & set(TOOL_MANIFESTS)


def test_a_spec_that_grants_it_has_an_unknown_tool_issue() -> None:
    node = {"type": "tool", "id": "t", "tool": "definitions.submit"}
    spec = {"spec_version": "0", "id": "demo", "name": "Demo", "root": node}

    issues = validate_workflow(
        spec, policy=PLATFORM_POLICY, priced=lambda _: True, default_model="m"
    )

    assert [i.code for i in issues] == ["unknown_tool"]
