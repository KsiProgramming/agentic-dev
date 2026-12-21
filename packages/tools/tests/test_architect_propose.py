"""`architect.propose_ops` (9.3): the draft session, its rounds and its refusals. Called through a
real in-memory MCP client, on the migrated test database."""

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from mcp import Client
from pydantic import JsonValue, TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.architect_goal_file import outline
from agentic_engine.nodes import blank_spec
from agentic_engine.spec import GraphOp
from agentic_engine.tool_manifests import ARCHITECT_TOOLS
from agentic_store import WorkflowNotFoundError, create_workflow, create_workspace, update_workflow
from agentic_tools.architect import (
    DRAFT_SPENT,
    DRAFT_VALID,
    MAX_ROUNDS,
    NO_EXTRACT,
    OPS_REFERENCE,
    DraftBase,
    DraftSession,
    build_architect_server,
)

pytestmark = pytest.mark.integration

_GRAPH_OPS = TypeAdapter[list[GraphOp]](list[GraphOp])
FIXTURES = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "architect"


def agent(node_id: str) -> dict[str, JsonValue]:
    return {"type": "agent", "id": node_id, "role": node_id, "instructions": f"Do {node_id}."}


def explained(node_id: str, **fields: JsonValue) -> dict[str, JsonValue]:
    """A node a draft adds: it says why it is there."""
    return {**agent(node_id), "rationale": f"Why {node_id}.", **fields}


def workflow(workflow_id: str) -> dict[str, JsonValue]:
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Docs",
        "root": {"type": "sequence", "id": "main", "steps": [agent("plan"), agent("write")]},
    }


Ops = list[dict[str, JsonValue]]
GOOD: Ops = [
    {"op": "addNode", "node": explained("review"), "at": {"after": "agent_1"}},
    {"op": "removeNode", "node_id": "agent_1"},
]
BAD_TOOL: Ops = [
    {"op": "setParam", "node_id": "agent_1", "path": "tools", "value": ["no.such_tool"]},
]
BAD_NODE: Ops = [{"op": "removeNode", "node_id": "ghost"}]


async def new_workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    return (await create_workspace(sessions, f"propose-{uuid4().hex[:8]}")).id


async def blank(sessions: async_sessionmaker[AsyncSession], workspace_id: UUID) -> DraftSession:
    return await DraftSession.open(sessions, workspace_id, DraftBase(name="Docs"))


async def propose(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft: DraftSession,
    ops: list[dict[str, JsonValue]],
    **extra: Any,
) -> tuple[bool, Any]:
    """(is_error, the answer's JSON, or the error's text)."""
    async with Client(build_architect_server(sessions, workspace_id, draft)) as client:
        result = await client.call_tool("propose_ops", {"ops": ops, **extra})
    text = "\n".join(c.text for c in result.content if c.type == "text")
    if result.is_error:
        return True, text.removeprefix("Error executing tool propose_ops: ")
    return False, json.loads(text)


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


async def test_a_valid_first_round_closes_the_draft(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    is_error, found = await propose(sessions, workspace_id, draft, GOOD)

    assert not is_error
    assert {k: v for k, v in found.items() if k != "estimate"} == fixture("propose-valid.json")
    assert found["estimate"] == draft.estimate
    assert draft.closed == "valid"
    assert draft.last_ops == GOOD
    assert [r["valid"] for r in draft.rounds] == [True]


async def test_the_starter_agent_can_be_replaced_in_one_batch_on_a_blank_base(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    _, found = await propose(sessions, workspace_id, draft, GOOD)

    assert (found["added"], found["removed"]) == (["review"], ["agent_1"])


async def test_an_op_error_names_its_index(sessions: async_sessionmaker[AsyncSession]) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)
    ops: Ops = [
        {"op": "setParam", "node_id": "agent_1", "path": "role", "value": "x"},
        *BAD_NODE,
    ]

    _, found = await propose(sessions, workspace_id, draft, ops)

    assert found == fixture("propose-op-error.json")
    assert found["op_error"]["op_index"] == 1
    assert draft.closed is None
    assert draft.rounds[0]["op_error_code"] == "unknown_node"


async def test_a_malformed_op_is_a_schema_error(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    _, found = await propose(sessions, workspace_id, draft, [{"op": "explode"}])

    assert (found["op_error"]["code"], found["op_error"]["op_index"]) == ("schema", 0)
    assert OPS_REFERENCE in found["op_error"]["message"]  # the agent is told the real shapes
    assert found["rounds_left"] == MAX_ROUNDS - 1


async def test_issues_then_valid(sessions: async_sessionmaker[AsyncSession]) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    _, first = await propose(sessions, workspace_id, draft, BAD_TOOL)
    _, second = await propose(sessions, workspace_id, draft, GOOD)

    expected = fixture("propose-issues.json")
    stored = [dict(i) for i in first["issues"]]  # the message goes on to list every tool
    for issue in stored:
        issue["message"] = issue["message"][: len(expected["issues"][0]["message"])]
    assert {**first, "issues": stored} == expected
    assert first["valid"] is False and first["issues"]
    assert "propose_ops again" in first["next"]
    assert (second["valid"], second["round"], second["rounds_left"]) == (True, 2, 1)
    assert draft.closed == "valid"
    assert [r["valid"] for r in draft.rounds] == [False, True]


async def test_three_failed_rounds_close_the_draft_and_a_fourth_is_not_applied(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    found: Any = None
    for number in range(1, MAX_ROUNDS + 1):
        _, found = await propose(sessions, workspace_id, draft, BAD_TOOL)
        assert (found["valid"], found["round"]) == (False, number)
    assert draft.closed == "invalid"
    assert found["rounds_left"] == 0 and DRAFT_SPENT in found["next"]

    is_error, text = await propose(sessions, workspace_id, draft, GOOD)

    assert (is_error, text) == (True, DRAFT_SPENT)
    assert len(draft.rounds) == MAX_ROUNDS
    assert draft.last_ops == BAD_TOOL  # the fourth was never applied


async def test_a_call_after_a_valid_draft_is_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)
    await propose(sessions, workspace_id, draft, GOOD)

    is_error, text = await propose(sessions, workspace_id, draft, BAD_TOOL)

    assert (is_error, text) == (True, DRAFT_VALID)
    assert len(draft.rounds) == 1
    assert fixture("propose-closed.json") == {"error": DRAFT_VALID}


async def test_extract_and_an_empty_batch_are_refused_and_cost_no_round(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)
    extract: dict[str, JsonValue] = {"op": "extract", "node_ids": ["agent_1"], "name": "Sub"}

    assert await propose(sessions, workspace_id, draft, [extract]) == (True, NO_EXTRACT)
    is_error, _ = await propose(sessions, workspace_id, draft, [])
    assert is_error
    assert draft.rounds == []


async def test_each_round_applies_to_the_base_not_to_the_last_proposal(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)
    await propose(sessions, workspace_id, draft, BAD_TOOL)

    # `agent_1` exists in the base: had round 2 been applied on round 1's result, the same
    # `addNode` id would not clash, and `removeNode agent_1` would still find it.
    _, found = await propose(sessions, workspace_id, draft, GOOD)

    assert (found["valid"], found["added"], found["removed"]) == (True, ["review"], ["agent_1"])


async def test_an_edit_base_is_pinned_or_the_latest(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("docs"))
    add = _GRAPH_OPS.validate_python(
        [{"op": "addNode", "node": agent("ship"), "at": {"after": "write"}}]
    )
    await update_workflow(sessions, workspace_id, "docs", 1, add)
    ops: list[dict[str, JsonValue]] = [{"op": "removeNode", "node_id": "ship"}]

    pinned = await DraftSession.open(
        sessions, workspace_id, DraftBase(workflow_id="docs", base_version=1)
    )
    latest = await DraftSession.open(sessions, workspace_id, DraftBase(workflow_id="docs"))

    assert (pinned.base_version, latest.base_version) == (1, 2)
    _, on_pinned = await propose(sessions, workspace_id, pinned, ops)
    _, on_latest = await propose(sessions, workspace_id, latest, ops)
    assert on_pinned["op_error"]["code"] == "unknown_node"
    assert (on_latest["valid"], on_latest["removed"]) == (True, ["ship"])


async def test_an_unknown_workflow_is_refused_when_the_session_is_built(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)

    with pytest.raises(WorkflowNotFoundError):
        await DraftSession.open(sessions, workspace_id, DraftBase(workflow_id="ghost"))


async def test_another_workspaces_workflow_is_not_found(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    mine, theirs = await new_workspace(sessions), await new_workspace(sessions)
    await create_workflow(sessions, theirs, workflow("docs"))

    with pytest.raises(WorkflowNotFoundError):
        await DraftSession.open(sessions, mine, DraftBase(workflow_id="docs"))


def test_a_base_is_a_name_or_a_workflow() -> None:
    with pytest.raises(ValueError):
        DraftBase()
    with pytest.raises(ValueError):
        DraftBase(name="x", workflow_id="y")
    with pytest.raises(ValueError):
        DraftBase(name="x", base_version=1)


async def test_a_draft_session_has_no_validate_and_a_plain_one_has_no_propose_ops(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    async with Client(build_architect_server(sessions, workspace_id, draft)) as client:
        in_draft = {t.name for t in (await client.list_tools()).tools}
        propose_tool = next(t for t in (await client.list_tools()).tools if t.name == "propose_ops")
    async with Client(build_architect_server(sessions, workspace_id)) as client:
        plain = {t.name for t in (await client.list_tools()).tools}

    assert in_draft == {
        "list_primitives",
        "list_custom_nodes",
        "list_skills",
        "list_tools",
        "get_repo_profile",
        "search_templates",
        "search_runs",
        "propose_ops",
    }
    assert plain == {t.removeprefix("architect.") for t in ARCHITECT_TOOLS} - {"propose_ops"}
    assert propose_tool.input_schema["additionalProperties"] is False
    assert propose_tool.input_schema["examples"]
    assert len(propose_tool.description or "") > 80
    schema = json.dumps(propose_tool.input_schema)
    assert '\\"at\\"' in schema or "`at`" in schema  # the field names an agent kept guessing
    # The base is fixed by the caller: no argument names a workflow or a spec.
    assert set(propose_tool.input_schema["properties"]) == {"ops", "from_template", "description"}
    is_error, _ = await propose(sessions, workspace_id, draft, GOOD, workflow_id="other")
    assert is_error


# 9.4: a draft's nodes say why they are there.
UNEXPLAINED: Ops = [
    {"op": "addNode", "node": agent("review"), "at": {"after": "agent_1"}},
    {"op": "removeNode", "node_id": "agent_1"},
]


async def test_a_node_without_a_rationale_fails_its_round_and_the_corrected_batch_passes(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    _, first = await propose(sessions, workspace_id, draft, UNEXPLAINED)
    _, second = await propose(sessions, workspace_id, draft, GOOD)

    assert first == fixture("propose-missing-rationale.json")
    assert [i["node_id"] for i in first["issues"]] == ["review"]
    assert (second["valid"], second["round"], second["rounds_left"]) == (True, 2, 1)
    assert draft.closed == "valid"
    assert draft.rounds[0]["issue_codes"] == ["missing_rationale"]


async def test_validate_does_not_ask_for_a_rationale(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    spec = blank_spec("Docs").model_dump(mode="json", exclude_defaults=True)

    async with Client(build_architect_server(sessions, workspace_id)) as client:
        result = await client.call_tool("validate", {"spec": spec, "ops": UNEXPLAINED})

    answer = json.loads("\n".join(c.text for c in result.content if c.type == "text"))
    assert (answer["valid"], answer["issues"]) == (True, [])


async def test_every_node_inside_an_added_container_is_checked(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)
    group: dict[str, JsonValue] = {
        "type": "sequence",
        "id": "group",
        "rationale": "Keeps the pair together.",
        "steps": [explained("one"), agent("two")],
    }
    ops: Ops = [{"op": "addNode", "node": group, "at": {"after": "agent_1"}}]

    _, found = await propose(sessions, workspace_id, draft, ops)

    assert [(i["code"], i["node_id"], i["path"]) for i in found["issues"]] == [
        ("missing_rationale", "two", "root.steps[1].steps[1]")
    ]


async def test_the_container_a_wrap_makes_is_checked(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)
    wrap: dict[str, JsonValue] = {
        "op": "wrap",
        "node_ids": ["agent_1"],
        "with": {"type": "sequence", "id": "wrapped"},
    }

    _, found = await propose(sessions, workspace_id, draft, [wrap])

    assert [(i["code"], i["node_id"]) for i in found["issues"]] == [
        ("missing_rationale", "wrapped")
    ]
    wrap["with"] = {"type": "sequence", "id": "wrapped", "rationale": "Groups the start."}
    _, again = await propose(sessions, workspace_id, draft, [wrap])
    assert again["valid"] is True


async def test_a_node_the_base_already_had_needs_no_rationale(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("docs"))
    draft = await DraftSession.open(sessions, workspace_id, DraftBase(workflow_id="docs"))
    ops: Ops = [{"op": "setParam", "node_id": "plan", "path": "role", "value": "Planner"}]

    _, found = await propose(sessions, workspace_id, draft, ops)

    assert found["valid"] is True


def test_the_reference_names_the_rationale() -> None:
    assert "rationale" in OPS_REFERENCE and "200 characters" in OPS_REFERENCE


# 9.11: a draft with a goal file cites its sections.
OUTLINE = outline("# Spec\n\n## Goals\n\n## Tests\n", "spec.md")


def cited(node_id: str, section: str) -> dict[str, JsonValue]:
    return explained(node_id, rationale=f"{section}: why {node_id}.")


async def test_a_rationale_without_a_citation_fails_its_round_and_the_cited_batch_passes(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)
    draft.goal_outline = OUTLINE
    cited_ops: Ops = [
        {"op": "addNode", "node": cited("review", "§1.2"), "at": {"after": "agent_1"}},
        {"op": "removeNode", "node_id": "agent_1"},
    ]

    _, first = await propose(sessions, workspace_id, draft, GOOD)
    _, unknown = await propose(
        sessions,
        workspace_id,
        draft,
        [{"op": "addNode", "node": cited("review", "§7"), "at": {"after": "agent_1"}}, GOOD[1]],
    )
    _, third = await propose(sessions, workspace_id, draft, cited_ops)

    assert first == fixture("propose-missing-citation.json")
    assert [i["code"] for i in unknown["issues"]] == ["unknown_section"]
    assert (third["valid"], third["round"]) == (True, 3)
    assert draft.rounds[0]["issue_codes"] == ["missing_citation"]


async def test_no_outline_means_no_citation_check(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    _, answer = await propose(sessions, workspace_id, draft, GOOD)

    assert answer["valid"] is True


async def test_every_node_of_a_template_draft_is_checked_for_a_citation(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)
    draft.goal_outline = OUTLINE

    _, answer = await propose(
        sessions, workspace_id, draft, [], from_template={"id": "generate-docs"}
    )

    codes = {i["code"] for i in answer["issues"]}
    assert "missing_rationale" in codes  # the template's own nodes have none, and `require_all`


async def test_the_description_of_propose_ops_says_how_to_cite_when_there_is_a_file(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    plain = await blank(sessions, workspace_id)
    filed = await blank(sessions, workspace_id)
    filed.goal_outline = OUTLINE

    async def description(draft: DraftSession) -> str:
        async with Client(build_architect_server(sessions, workspace_id, draft)) as client:
            tools = (await client.list_tools()).tools
        return next(t.description or "" for t in tools if t.name == "propose_ops")

    assert "goal file" not in await description(plain)
    assert "§2.1, §3:" in await description(filed)
