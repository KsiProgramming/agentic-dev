"""The lethal trifecta check (13.9): a flow where a model reads private data and untrusted input
and a later step sends data out, with no gate after the reads, is `lethal_trifecta`."""

from typing import Any

import pytest

from agentic_engine.policy import PLATFORM_POLICY
from agentic_engine.spec import (
    AgentNode,
    SequenceNode,
    ValidationIssue,
    resolve_from,
    subflow_key,
    validate_workflow,
)
from agentic_engine.spec.models import trifecta_issues
from agentic_engine.templates import TEMPLATES
from agentic_engine.tool_manifests import TOOL_MANIFESTS, ToolManifest

READER: dict[str, Any] = {
    "type": "agent",
    "id": "spec_writer",
    "role": "Spec writer",
    "instructions": "Read the issue and the code, and write the comment to post.",
    "tools": ["jira.getIssue", "repo.read_file"],
    "writes": "spec.md",
}
GATE: dict[str, Any] = {"type": "gate", "id": "review", "title": "Post this comment?"}
POST: dict[str, Any] = {
    "type": "tool",
    "id": "post",
    "tool": "jira.comment",
    "args": {"issue_from": "request", "body_from": "spec.md"},
}
NO_RULES: dict[str, Any] = {"repo_rules": {"load": False}}
"""A workflow that tells its agents no repo rule file: they add no leg of their own (15.1)."""
INPUT: dict[str, Any] = {"label": "Issue", "required": True, "example": "PROJ-12"}


def document(root: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {
        "spec_version": "0",
        "id": "answer",
        "name": "Answer",
        "input": INPUT,
        "root": root,
        **fields,
    }


def sequence(*steps: dict[str, Any], id: str = "main") -> dict[str, Any]:
    return {"type": "sequence", "id": id, "steps": list(steps)}


def trifecta(raw: dict[str, Any]) -> list[ValidationIssue]:
    issues = validate_workflow(
        raw, policy=PLATFORM_POLICY, priced=lambda _: True, default_model="default"
    )
    return [issue for issue in issues if issue.code == "lethal_trifecta"]


def flagged(*steps: dict[str, Any], **fields: Any) -> list[str | None]:
    return [issue.node_id for issue in trifecta(document(sequence(*steps), **fields))]


# --- the Done-when flow -------------------------------------------------------------------------


def test_an_agent_that_reads_jira_and_the_repo_then_a_comment_is_flagged_naming_the_tools() -> None:
    [issue] = trifecta(document(sequence(READER, POST)))

    assert issue.node_id == "post"
    assert issue.path == "root.steps[1]"
    for name in ("jira.getIssue", "repo.read_file", "jira.comment"):
        assert name in issue.message
    assert "'spec_writer'" in issue.message
    assert "put a gate after 'spec_writer' and before 'post'" in issue.message


def test_a_gate_between_the_agent_and_the_comment_clears_it() -> None:
    assert flagged(READER, GATE, POST) == []


def test_a_gate_before_the_reads_does_not_clear_it() -> None:
    assert flagged(GATE, READER, POST) == ["post"]


# --- scope --------------------------------------------------------------------------------------


def test_a_gate_on_another_route_of_a_router_does_not_clear_it() -> None:
    router = {
        "type": "router",
        "id": "choose",
        "routes": [
            {"id": "yes", "when": "true", "then": sequence(GATE, id="ask")},
            {"id": "no", "when": "false", "then": sequence(POST, id="send")},
        ],
    }

    assert flagged(READER, router) == ["post"]


def test_a_gate_on_the_same_route_clears_it() -> None:
    router = {
        "type": "router",
        "id": "choose",
        "routes": [{"id": "yes", "when": "true", "then": sequence(GATE, POST, id="send")}],
        "otherwise": "skip",
    }

    assert flagged(READER, router) == []


def test_a_gate_before_a_subflow_call_does_not_clear_reads_inside_it() -> None:
    inner = {**document(sequence(READER)), "id": "inner"}
    call = {"type": "subflow", "id": "call", "workflow": {"id": "inner", "version": 1}}
    raw = document(sequence(GATE, call, POST))
    issues = validate_workflow(
        raw,
        policy=PLATFORM_POLICY,
        priced=lambda _: True,
        default_model="default",
        resolve=resolve_from({subflow_key("inner", 1): inner}),
    )

    assert [i.node_id for i in issues if i.code == "lethal_trifecta"] == ["post"]


def test_a_gate_in_a_loop_body_that_the_loops_until_reads_gates_what_follows_the_loop() -> None:
    body = sequence(READER, GATE, id="pass")
    loop = {
        "type": "loop",
        "id": "rounds",
        "body": body,
        "until": 'results.review.data.decision == "approve"',
        "max_iterations": 2,
    }
    unread = {**loop, "until": 'last == "done"'}

    assert flagged(loop, POST) == []
    assert flagged(unread, POST) == []  # the gate is after the reads, in the body's own scope
    router_body = {
        "type": "router",
        "id": "maybe",
        "routes": [{"id": "ok", "when": "true", "then": sequence(GATE, id="ask")}],
        "otherwise": "skip",
    }
    in_route = {**loop, "body": sequence(READER, router_body, id="pass")}
    not_read = {**in_route, "until": 'last == "done"'}

    assert flagged(in_route, POST) == []  # the loop cannot end before the gate answered
    assert flagged(not_read, POST) == ["post"]  # a gate on a route the loop does not wait for


# --- the run's context --------------------------------------------------------------------------


def test_a_jira_issue_input_counts_as_both_legs() -> None:
    reads_repo = {**READER, "tools": ["repo.read_file"]}

    assert flagged(reads_repo, POST, input={**INPUT, "kind": "jira_issue"}) == ["post"]


def test_a_jira_issue_input_alone_is_named() -> None:
    thinker: dict[str, Any] = {**READER, "tools": [], "id": "thinker"}
    [issue] = trifecta(document(sequence(thinker, POST), input={**INPUT, "kind": "jira_issue"}))

    assert "the run's input" in issue.message


def test_a_text_input_with_an_agent_that_only_reads_the_repo_is_flagged_by_the_repo_alone() -> None:
    # The repo carries both legs (principle 5), so this holds without a Jira input too.
    reads_repo = {**READER, "tools": ["repo.read_file"]}

    assert flagged(reads_repo, POST) == ["post"]


# --- what adds no leg, and what is exempt --------------------------------------------------------


def test_a_flow_of_tool_nodes_is_not_flagged() -> None:
    get = {"type": "tool", "id": "get", "tool": "jira.getIssue", "args": {"issue": "PROJ-1"}}
    write: dict[str, Any] = {"type": "tool", "id": "write", "tool": "repo.write_file", "args": {}}

    assert flagged(get, write, POST) == []


def test_build_restore_after_an_agent_that_read_jira_is_not_flagged() -> None:
    restore: dict[str, Any] = {"type": "tool", "id": "restore", "tool": "build.restore", "args": {}}

    assert flagged(READER, restore) == []


def test_list_transitions_alone_adds_no_untrusted_leg() -> None:
    transitions = {**READER, "tools": ["jira.listTransitions"]}

    assert flagged(transitions, POST, **NO_RULES) == []


def test_an_artifact_reader_adds_no_leg() -> None:
    artifacts = {**READER, "tools": ["artifacts.read"]}

    assert flagged(artifacts, POST, **NO_RULES) == []


# --- the repo's rule files (15.1) ----------------------------------------------------------------

BLIND: dict[str, Any] = {
    "type": "agent",
    "id": "writer",
    "role": "Writer",
    "instructions": "Write the comment to post from the request.",
    "writes": "comment.md",
}
BLIND_POST: dict[str, Any] = {
    "type": "tool",
    "id": "post",
    "tool": "jira.comment",
    "args": {"issue_from": "request", "body_from": "comment.md"},
}


def test_the_repo_rule_files_are_a_repo_read_in_the_context_of_every_agent() -> None:
    [issue] = trifecta(document(sequence(BLIND, BLIND_POST)))

    assert issue.node_id == "post"
    assert "repo rule files" in issue.message and "repo.read_file" in issue.message


def test_a_gate_before_the_write_clears_the_rule_files_leg() -> None:
    assert flagged(BLIND, GATE, BLIND_POST) == []


def test_a_workflow_that_loads_no_rule_files_has_no_such_leg() -> None:
    assert flagged(BLIND, BLIND_POST, **NO_RULES) == []
    assert flagged(BLIND, BLIND_POST, repo_rules={"load": True}) == ["post"]


# --- an agent that holds the whole trifecta -----------------------------------------------------


def test_an_agent_that_holds_all_three_legs_is_flagged_on_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stand_in = ToolManifest(
        name="x.everything",
        description="A stand-in tool with every leg.",
        reads_private=True,
        reads_untrusted=True,
        sends_out=True,
    )
    monkeypatch.setitem(TOOL_MANIFESTS, stand_in.name, stand_in)
    agent = AgentNode(
        type="agent", id="all", role="All", instructions="Do it.", tools=["x.everything"]
    )

    [issue] = trifecta_issues(SequenceNode(type="sequence", id="main", steps=[agent]))

    assert issue.node_id == "all"
    assert issue.code == "lethal_trifecta"
    assert "x.everything" in issue.message
    assert "tool node after a gate" in issue.message


# --- the built-in templates ---------------------------------------------------------------------


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.id)
def test_no_built_in_template_has_a_trifecta_issue(template: Any) -> None:
    spec = template.build_spec({})

    assert trifecta(spec.model_dump(mode="json", by_alias=True, exclude_none=True)) == []


def test_a_skill_after_the_gate_is_a_private_leg_the_gate_did_not_cover() -> None:
    """15.3: `skills.load` is private data (workspace content), so an agent with skills adds a
    leg like any read; a gate before it no longer sits after the last node that added a leg."""
    tidy: dict[str, Any] = {
        "type": "agent",
        "id": "tidy",
        "role": "Editor",
        "instructions": "Tidy the comment.",
        "reads": ["spec.md"],
        "writes": "final.md",
    }
    post = {**POST, "args": {"issue_from": "request", "body_from": "final.md"}}
    skilled = {**tidy, "skills": [{"id": "style", "version": 1}]}

    assert flagged(READER, GATE, tidy, post) == []
    assert flagged(READER, GATE, skilled, post) == ["post"]
