"""The `run` tools (14.4) are the question agent's alone: never a workflow tool."""

import pytest

from agentic_engine.nodes import AGENT_TOOLS, NODE_MANIFESTS
from agentic_engine.policy import PLATFORM_POLICY
from agentic_engine.spec import PLATFORM_TOOLS, READ_TOOLS, validate_workflow
from agentic_engine.tool_manifests import (
    RUN_RECORD_MANIFESTS,
    RUN_RECORD_TOOLS,
    TOOL_MANIFESTS,
    legs,
)


def test_the_run_record_tools_are_seven_and_have_manifests() -> None:
    assert {
        "run.list_steps",
        "run.list_turns",
        "run.read_turn",
        "run.read_output",
        "run.read_diff",
        "run.file_history",
        "run.search_events",
    } == RUN_RECORD_TOOLS
    assert all(name == m.name for name, m in RUN_RECORD_MANIFESTS.items())
    assert all(m.reads_private and m.reads_untrusted for m in RUN_RECORD_MANIFESTS.values())
    assert not any(m.sends_out for m in RUN_RECORD_MANIFESTS.values())


def test_the_run_record_tools_are_not_workflow_tools() -> None:
    names = set(RUN_RECORD_TOOLS)

    assert not names & set(PLATFORM_TOOLS)
    assert not names & set(AGENT_TOOLS)
    assert not names & set(READ_TOOLS)
    assert not names & set(TOOL_MANIFESTS)
    assert not names & {t for m in NODE_MANIFESTS for t in (x.name for x in m.tools)}
    assert legs(names).private == []


@pytest.mark.parametrize("tool", sorted(RUN_RECORD_TOOLS))
def test_a_spec_that_grants_a_run_tool_has_an_unknown_tool_issue(tool: str) -> None:
    node = {"type": "tool", "id": "t", "tool": tool}
    spec = {"spec_version": "0", "id": "demo", "name": "Demo", "root": node}

    issues = validate_workflow(
        spec, policy=PLATFORM_POLICY, priced=lambda _: True, default_model="m"
    )

    assert [i.code for i in issues] == ["unknown_tool"]
