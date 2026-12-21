"""Skills on agent nodes (15.3): the spec field, the validation issues and the trifecta leg."""

from typing import Any

import pytest

from agentic_engine.policy import PLATFORM_POLICY
from agentic_engine.spec import (
    AgentNode,
    SkillEntry,
    ValidationIssue,
    WorkflowSpec,
    expand_workflow,
    iter_nodes,
    parse_spec,
    resolve_from,
    skill_pins,
    skill_refs,
    subflow_key,
    validate_workflow,
)
from agentic_engine.tool_manifests import SKILL_MANIFESTS, SKILL_TOOLS, legs
from agentic_runtime.skills import SKILL_TOOL_NAMES

type Doc = dict[str, Any]


def agent(id: str = "writer", **fields: Any) -> Doc:
    return {"type": "agent", "id": id, "role": "R", "instructions": "Go.", **fields}


def workflow(*steps: Doc, id: str = "main") -> Doc:
    root = {"type": "sequence", "id": f"{id}_root", "steps": list(steps)}
    return {"spec_version": "0", "id": id, "name": id.title(), "root": root}


def pin(skill: str = "adr", version: int = 1) -> Doc:
    return {"id": skill, "version": version}


CATALOGUE = {
    ("adr", 1): SkillEntry(tools=("repo.read_file",)),
    ("adr", 2): SkillEntry(tools=("repo.read_file",), attachable=False),
    ("plain", 1): SkillEntry(),
}


def check(raw: Doc, catalogue: Any = CATALOGUE, **kw: Any) -> list[ValidationIssue]:
    return validate_workflow(
        raw,
        policy=PLATFORM_POLICY,
        priced=lambda _: True,
        default_model="m",
        skills=catalogue,
        **kw,
    )


def codes(issues: list[ValidationIssue]) -> list[tuple[str, str]]:
    return [(i.code, i.path) for i in issues]


def test_an_agent_takes_pinned_skills_and_a_spec_without_them_is_unchanged() -> None:
    spec = parse_spec(workflow(agent(skills=[pin(), pin("plain", 3)])))

    [node] = [n for _, n in iter_nodes(spec.root) if isinstance(n, AgentNode)]
    assert [(s.id, s.version) for s in node.skills or []] == [("adr", 1), ("plain", 3)]
    bare = parse_spec(workflow(agent()))
    assert "skills" not in bare.model_dump(mode="json", exclude_none=True)["root"]["steps"][0]


@pytest.mark.parametrize(
    "skills",
    [
        [{"id": "adr"}],  # no "latest": a version is required
        [{"id": "adr", "version": 0}],
        [{"id": "Not A Name", "version": 1}],
        [{"id": "adr", "version": 1, "extra": 1}],
        [pin(f"s{i}") for i in range(9)],  # at most 8
    ],
)
def test_a_malformed_pin_is_a_schema_issue(skills: list[Doc]) -> None:
    issues = check(workflow(agent(skills=skills)))

    assert {i.code for i in issues} == {"schema"}


def test_a_valid_attachment_has_no_issue() -> None:
    raw = workflow(agent(tools=["repo.read_file"], skills=[pin(), pin("plain")]))

    assert check(raw) == []


def test_an_unknown_skill_or_version_is_unknown_skill() -> None:
    raw = workflow(agent(skills=[pin("missing"), pin("adr", 9)]))

    assert codes(check(raw)) == [
        ("unknown_skill", "root.steps[0].skills[0]"),
        ("unknown_skill", "root.steps[0].skills[1]"),
    ]


def test_a_spec_checked_with_no_catalogue_has_only_unknown_skills() -> None:
    assert [i.code for i in check(workflow(agent(skills=[pin()])), None)] == ["unknown_skill"]


def test_a_draft_of_a_published_skill_is_skill_unpublished() -> None:
    raw = workflow(agent(tools=["repo.read_file"], skills=[pin("adr", 2)]))

    assert codes(check(raw)) == [("skill_unpublished", "root.steps[0].skills[0]")]


def test_a_draft_of_a_never_published_skill_is_accepted() -> None:
    catalogue = {("new", 4): SkillEntry(attachable=True)}

    assert check(workflow(agent(skills=[pin("new", 4)])), catalogue) == []


def test_a_skill_attached_twice_is_duplicate_skill_whatever_the_versions() -> None:
    raw = workflow(agent(tools=["repo.read_file"], skills=[pin("adr", 1), pin("adr", 2), pin()]))

    assert codes(check(raw)) == [
        ("duplicate_skill", "root.steps[0].skills[1]"),
        ("duplicate_skill", "root.steps[0].skills[2]"),
    ]


def test_a_skill_never_grants_a_tool_and_the_message_names_both() -> None:
    raw = workflow(agent(skills=[pin()]))

    [issue] = check(raw)

    assert (issue.code, issue.path, issue.node_id) == (
        "skill_tool_not_granted",
        "root.steps[0].skills[0]",
        "writer",
    )
    assert "'adr'" in issue.message and "repo.read_file" in issue.message


def test_the_skill_tools_cannot_be_granted_by_hand() -> None:
    raw = workflow(agent(tools=["skills.load", "skills.read_file"]))

    assert [i.code for i in check(raw)] == ["unknown_tool", "unknown_tool"]


def test_an_orchestrator_worker_is_checked_like_any_agent() -> None:
    raw = workflow(
        {
            "type": "orchestrator",
            "id": "team",
            "hub": {"role": "Lead", "instructions": "Plan."},
            "body": agent("worker", skills=[pin("missing")]),
            "max_workers": 2,
            "max_concurrency": 2,
        }
    )

    assert ("unknown_skill", "root.steps[0].body.skills[0]") in codes(check(raw))


def test_a_skill_in_a_called_workflow_is_reported_on_the_outermost_call() -> None:
    child: Doc = {
        "spec_version": "0",
        "id": "child",
        "name": "Child",
        "root": {"type": "sequence", "id": "c", "steps": [agent("inner", skills=[pin("missing")])]},
    }
    parent = workflow({"type": "subflow", "id": "call", "workflow": {"id": "child", "version": 1}})

    issues = check(parent, resolve=resolve_from({subflow_key("child", 1): child}))

    assert [(i.code, i.path, i.node_id) for i in issues] == [
        ("unknown_skill", "root.steps[0]", "call")
    ]
    assert "child" in issues[0].message


def test_expanding_a_spec_checks_its_skills_with_or_without_a_call() -> None:
    spec: WorkflowSpec = parse_spec(workflow(agent(skills=[pin("missing")])))

    assert expand_workflow(spec, resolve_from({})).issues == []  # no catalogue: not checked
    found = expand_workflow(spec, resolve_from({}), skills=CATALOGUE).issues
    assert [i.code for i in found] == ["unknown_skill"]


def test_the_skills_a_document_names_are_found_before_the_check() -> None:
    raw = workflow(agent(skills=[pin(), pin("plain", 2)]), agent("b", skills=[pin("adr", 5)]))

    assert sorted(skill_refs(raw)) == [("adr", 1), ("adr", 5), ("plain", 2)]
    assert list(skill_refs({"type": "agent", "skills": "nope"})) == []


def test_a_run_keeps_the_pins_of_each_agent_by_its_id() -> None:
    spec = parse_spec(
        workflow(agent(skills=[pin()]), agent("b"), agent("c", skills=[pin("plain")]))
    )

    assert skill_pins(spec.root) == {
        "writer": [{"id": "adr", "version": 1}],
        "c": [{"id": "plain", "version": 1}],
    }


def test_the_skill_tools_have_a_private_leg_only() -> None:
    assert set(SKILL_MANIFESTS) == SKILL_TOOLS == set(SKILL_TOOL_NAMES)
    for manifest in SKILL_MANIFESTS.values():
        assert (manifest.reads_private, manifest.reads_untrusted, manifest.sends_out) == (
            True,
            False,
            False,
        )
    held = legs(SKILL_TOOLS, "writer")
    assert [t for t, _ in held.private] == sorted(SKILL_TOOLS)
    assert held.untrusted == [] and held.sends_out == []
