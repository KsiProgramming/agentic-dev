"""The `architect` MCP server (9.2): read-only tools over one workspace. Called through a real
in-memory MCP client, on the migrated test database."""

import json
import os
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from mcp import Client
from pydantic import JsonValue, TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.architect_catalog import known_kinds, primitive_catalog, primitive_detail
from agentic_engine.spec import PLATFORM_TOOLS, GraphOp
from agentic_engine.tool_manifests import ARCHITECT_MANIFESTS, ARCHITECT_TOOLS
from agentic_runtime.skills import parse_skill_md
from agentic_secrets import KEY_BYTES, LocalKeyProvider
from agentic_store import (
    AuditEvent,
    NewToolVersion,
    ProfileKey,
    WorkflowVersion,
    add_tool_version,
    create_connection,
    create_tool,
    create_workflow,
    create_workspace,
    insert_facts,
    publish_tool_version,
    publish_workflow,
    set_summary,
    update_workflow,
)
from agentic_store.skills import add_version, create_skill, publish_version
from agentic_tools.architect import (
    ARCHITECT_TOOL_NAMES,
    MAX_ANSWER_CHARS,
    NO_PROFILE,
    DraftBase,
    DraftSession,
    PendingOpsError,
    build_architect_server,
    open_architect_tools,
)
from agentic_tools.architect import server as architect_server

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "architect"
SHA = "a" * 40
NEWER = "b" * 40
_GRAPH_OPS = TypeAdapter[list[GraphOp]](list[GraphOp])


def agent(node_id: str) -> dict[str, JsonValue]:
    return {"type": "agent", "id": node_id, "role": node_id, "instructions": f"Do {node_id}."}


def workflow(workflow_id: str, name: str = "Docs", **extra: JsonValue) -> dict[str, JsonValue]:
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": name,
        "root": {"type": "sequence", "id": "main", "steps": [agent("plan"), agent("write")]},
        **extra,
    }


async def new_workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    return (await create_workspace(sessions, f"architect-{uuid4().hex[:8]}")).id


async def call(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, tool: str, **arguments: Any
) -> tuple[bool, Any]:
    """(is_error, the answer's JSON, or the error's text)."""
    async with Client(build_architect_server(sessions, workspace_id)) as client:
        result = await client.call_tool(tool, arguments)
    text = "\n".join(c.text for c in result.content if c.type == "text")
    if result.is_error:
        return True, text.removeprefix(f"Error executing tool {tool}: ")
    return False, json.loads(text)


async def answer(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, tool: str, **arguments: Any
) -> Any:
    is_error, found = await call(sessions, workspace_id, tool, **arguments)
    assert not is_error, found
    return found


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# --- the registry


async def test_the_server_has_exactly_the_architect_tools(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with Client(build_architect_server(sessions, uuid4())) as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}

    assert {f"architect.{name}" for name in listed} == ARCHITECT_TOOLS - {"architect.propose_ops"}
    assert ARCHITECT_TOOLS == ARCHITECT_TOOL_NAMES
    assert all(f"architect.{name}" in ARCHITECT_MANIFESTS for name in listed)
    assert not ARCHITECT_TOOLS & PLATFORM_TOOLS
    for tool in listed.values():
        # Each says when to use it, takes the intent and refuses what it does not know.
        assert tool.description and len(tool.description) > 80
        assert tool.input_schema["additionalProperties"] is False
        assert "description" in tool.input_schema["properties"]
        assert tool.input_schema["examples"]


async def test_the_executor_offers_the_dotted_names(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with open_architect_tools(sessions, uuid4()) as tools:
        assert {d.name for d in tools.definitions()} == ARCHITECT_TOOLS - {"architect.propose_ops"}
    draft = await DraftSession.open(sessions, uuid4(), DraftBase(name="Docs"))
    async with open_architect_tools(sessions, uuid4(), draft) as tools:
        assert {d.name for d in tools.definitions()} == ARCHITECT_TOOLS - {
            "architect.validate",
            "architect.estimate",
        }


async def test_unknown_arguments_are_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)

    for tool, arguments in (
        ("list_primitives", {"kinds": "agent"}),
        ("list_custom_nodes", {"workspace": str(workspace_id)}),
        ("get_repo_profile", {"repo": "acme/api", "branch": "main"}),
        ("validate", {"spec": workflow("w"), "workspace": "x"}),
    ):
        is_error, _ = await call(sessions, workspace_id, tool, **arguments)
        assert is_error, tool


# --- list_primitives


async def test_the_catalog_is_compact_and_in_palette_order(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    found = await answer(sessions, uuid4(), "list_primitives")

    assert found == {"primitives": primitive_catalog(), "truncated": False}
    assert [p["kind"] for p in found["primitives"]] == known_kinds()


async def test_one_kind_comes_in_full(sessions: async_sessionmaker[AsyncSession]) -> None:
    found = await answer(sessions, uuid4(), "list_primitives", kind="agent")

    assert found == {"primitive": primitive_detail("agent"), "truncated": False}
    assert found["primitive"] == fixture("primitive-agent.json")


async def test_an_unknown_kind_gets_a_fixed_text_listing_the_kinds(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    is_error, text = await call(sessions, uuid4(), "list_primitives", kind="no_such_kind")

    assert is_error
    assert text == f"unknown kind 'no_such_kind'; the kinds are: {', '.join(known_kinds())}"


# --- list_skills (15.3)

ADR_MD = (
    "---\nname: adr\ndescription: How we write architecture decision records. Use it when asked "
    "for an ADR.\n---\n\n{body}\n"
)


async def test_only_published_skills_are_listed_at_their_latest_published_version(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    mine, other = await new_workspace(sessions), await new_workspace(sessions)
    assert (await answer(sessions, mine, "list_skills")) == {"skills": [], "truncated": False}
    for n in (1, 2, 3):
        parsed = parse_skill_md(ADR_MD.format(body=f"Version {n}."), [])
        if n == 1:
            await create_skill(sessions, mine, parsed, ["repo.read_file"])
        else:
            await add_version(sessions, mine, "adr", parsed, ["repo.read_file"])
    await publish_version(sessions, mine, "adr", 1)
    await publish_version(sessions, mine, "adr", 2)  # version 3 stays a draft
    draft_only = parse_skill_md(
        ADR_MD.replace("name: adr", "name: draft-only").format(body="x"), []
    )
    await create_skill(sessions, mine, draft_only, [])
    await create_skill(sessions, other, parse_skill_md(ADR_MD.format(body="x"), []), [])

    found = await answer(sessions, mine, "list_skills")

    assert found == fixture("list-skills.json")
    assert "Version" not in json.dumps(found)  # the body is loaded by the agent, never listed
    assert (await answer(sessions, other, "list_skills"))["skills"] == []


async def test_a_draft_that_attaches_an_unknown_skill_fails_its_round(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ops = [
        {
            "op": "setParam",
            "node_id": "plan",
            "path": "skills",
            "value": [{"id": "ghost", "version": 1}],
        }
    ]

    found = await answer(
        sessions, await new_workspace(sessions), "validate", spec=workflow("w"), ops=ops
    )

    assert found["valid"] is False
    assert [i["code"] for i in found["issues"]] == ["unknown_skill"]


# --- list_tools (15.4)


async def test_only_published_tools_are_listed_at_their_latest_published_version(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    mine, other = await new_workspace(sessions), await new_workspace(sessions)
    assert (await answer(sessions, mine, "list_tools")) == {"tools": [], "truncated": False}
    schema = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}
    for workspace_id in (mine, other):
        await create_connection(
            sessions,
            LocalKeyProvider(os.urandom(KEY_BYTES)),
            workspace_id,
            connection_id="team-api",
            name="Team API",
            kind="http",
            base_url="https://tools.example.com/v1/",
            auth="none",
            header_name=None,
            secret=None,
        )

    def new(description: str) -> NewToolVersion:
        return NewToolVersion.model_validate(
            {
                "connection_id": "team-api",
                "path": "/owner",
                "description": description,
                "input_schema": schema,
                "writes": False,
                "reads_private": True,
                "reads_untrusted": False,
                "sends_out": False,
            }
        )

    await create_tool(sessions, mine, tool_id="lookup_owner", version=new("Who owns a path."))
    await add_tool_version(sessions, mine, "lookup_owner", new("Who owns a path, v2."))
    await add_tool_version(sessions, mine, "lookup_owner", new("A draft."))
    await publish_tool_version(sessions, mine, "lookup_owner", 1)
    await publish_tool_version(sessions, mine, "lookup_owner", 2)  # version 3 stays a draft
    await create_tool(sessions, mine, tool_id="draft_only", version=new("Never published."))
    await create_tool(sessions, other, tool_id="theirs", version=new("Not mine."))
    await publish_tool_version(sessions, other, "theirs", 1)

    found = await answer(sessions, mine, "list_tools")

    assert found == fixture("list-tools.json")
    assert (await answer(sessions, other, "list_tools"))["tools"][0]["tool_id"] == "theirs"
    assert "A draft." not in json.dumps(found)


async def test_a_draft_that_pins_an_unpublished_tool_fails_its_round(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    found = await answer(
        sessions,
        await new_workspace(sessions),
        "validate",
        spec=workflow("w"),
        ops=[
            {
                "op": "setParam",
                "path": "custom_tools",
                "value": [{"id": "ghost", "version": 1}],
            }
        ],
    )

    assert found["valid"] is False
    assert [i["code"] for i in found["issues"]] == ["unknown_custom_tool"]


# --- list_custom_nodes


async def test_no_composites_is_an_empty_list(sessions: async_sessionmaker[AsyncSession]) -> None:
    found = await answer(sessions, await new_workspace(sessions), "list_custom_nodes")

    assert found == {"custom_nodes": [], "truncated": False}


async def test_a_published_composite_is_listed_and_a_draft_is_not(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    ports: dict[str, JsonValue] = {
        "input_schema": {"type": "object", "properties": {"repo": {}}, "required": ["repo"]},
        "output_schema": {"type": "object", "properties": {"report": {}}},
    }
    await create_workflow(
        sessions,
        workspace_id,
        workflow("security-review", "Security review", description="Checks for leaks.", **ports),
    )
    await publish_workflow(sessions, workspace_id, "security-review", 1)
    await create_workflow(sessions, workspace_id, workflow("work-in-progress", "Draft"))

    found = await answer(sessions, workspace_id, "list_custom_nodes")

    assert found == {
        "custom_nodes": [
            {
                "workflow_id": "security-review",
                "version": 1,
                "label": "Security review",
                "description": "Checks for leaks.",
                "input_schema": ports["input_schema"],
                "output_schema": ports["output_schema"],
                "subflow": {
                    "type": "subflow",
                    "id": "subflow",
                    "workflow": {"id": "security-review", "version": 1},
                },
            }
        ],
        "truncated": False,
    }


async def test_only_the_workspaces_own_composites_are_listed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    mine, other = await new_workspace(sessions), await new_workspace(sessions)
    await create_workflow(sessions, other, workflow("theirs", "Theirs"))
    await publish_workflow(sessions, other, "theirs", 1)

    assert (await answer(sessions, mine, "list_custom_nodes"))["custom_nodes"] == []
    assert len((await answer(sessions, other, "list_custom_nodes"))["custom_nodes"]) == 1


# --- get_repo_profile


async def store_profile(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    sha: str,
    summary: str | None,
    repo: str = "acme/api",
) -> None:
    key = ProfileKey(workspace_id, repo, sha, 1)
    await insert_facts(sessions, key, {"sha": sha, "modules": []}, None)
    if summary:
        await set_summary(sessions, key, summary, "copilot", "gpt-x")


async def test_the_newest_profile_is_read_by_default_and_one_at_a_sha_on_request(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await store_profile(sessions, workspace_id, SHA, "Old.")
    await store_profile(sessions, workspace_id, NEWER, "New.")

    newest = await answer(sessions, workspace_id, "get_repo_profile", repo="acme/api")
    at = await answer(sessions, workspace_id, "get_repo_profile", repo="acme/api", sha=SHA)

    assert newest == {
        "repo": "acme/api",
        "sha": NEWER,
        "summary": "New.",
        "summary_model": "gpt-x",
        "facts": {"sha": NEWER, "modules": []},
        "truncated": False,
    }
    assert (at["sha"], at["summary"]) == (SHA, "Old.")


async def test_a_profile_of_another_workspace_is_not_found(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    mine, other = await new_workspace(sessions), await new_workspace(sessions)
    await store_profile(sessions, other, SHA, "Theirs.")

    for arguments in ({"repo": "acme/api"}, {"repo": "acme/api", "sha": SHA}):
        assert await call(sessions, mine, "get_repo_profile", **arguments) == (True, NO_PROFILE)


async def test_no_profile_gets_the_fixed_text(sessions: async_sessionmaker[AsyncSession]) -> None:
    workspace_id = await new_workspace(sessions)
    await store_profile(sessions, workspace_id, SHA, None)

    assert await call(sessions, workspace_id, "get_repo_profile", repo="acme/other") == (
        True,
        NO_PROFILE,
    )
    assert await call(sessions, workspace_id, "get_repo_profile", repo="acme/api", sha=NEWER) == (
        True,
        NO_PROFILE,
    )
    # A profile whose summary is not written yet is still read, with no summary.
    assert (await answer(sessions, workspace_id, "get_repo_profile", repo="acme/api"))[
        "summary"
    ] is None


# --- validate


async def test_a_valid_spec(sessions: async_sessionmaker[AsyncSession]) -> None:
    found = await answer(sessions, await new_workspace(sessions), "validate", spec=workflow("w"))

    assert found == {
        "valid": True,
        "issues": [],
        "node_count": 3,
        "added": [],
        "removed": [],
        "truncated": False,
    }


async def test_a_spec_with_issues_names_each(sessions: async_sessionmaker[AsyncSession]) -> None:
    spec = workflow("w")
    spec["root"] = {"type": "tool", "id": "t", "tool": "architect.validate"}

    found = await answer(sessions, await new_workspace(sessions), "validate", spec=spec)

    assert found["valid"] is False
    assert [i["code"] for i in found["issues"]] == ["unknown_tool"]
    # The message goes on to list every platform tool: the fixture keeps its start.
    expected = fixture("validate-issues.json")
    for issue in found["issues"]:
        issue["message"] = issue["message"][: len(expected["issues"][0]["message"])]
    assert found == expected


async def test_ops_that_apply_are_validated(sessions: async_sessionmaker[AsyncSession]) -> None:
    ops = [
        {"op": "addNode", "node": agent("review"), "at": {"after": "write"}},
        {"op": "removeNode", "node_id": "plan"},
    ]

    found = await answer(
        sessions, await new_workspace(sessions), "validate", spec=workflow("w"), ops=ops
    )

    assert found["valid"] is True
    assert (found["node_count"], found["added"], found["removed"]) == (3, ["review"], ["plan"])
    assert "spec" not in found  # the spec is never read back


async def test_ops_that_apply_to_an_invalid_result_report_its_issues(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ops = [{"op": "setParam", "node_id": "plan", "path": "tools", "value": ["no.such_tool"]}]

    found = await answer(
        sessions, await new_workspace(sessions), "validate", spec=workflow("w"), ops=ops
    )

    assert found["valid"] is False
    assert found["issues"]


async def test_ops_that_fail_answer_the_op_error_with_its_index_and_store_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("w"))
    ops = [
        {"op": "setParam", "node_id": "plan", "path": "role", "value": "Planner"},
        {"op": "setParam", "node_id": "write", "path": "role", "value": "Writer"},
        {"op": "removeNode", "node_id": "ghost"},
    ]

    found = await answer(sessions, workspace_id, "validate", workflow_id="w", ops=ops)

    assert found == fixture("validate-op-error.json")
    assert found["op_error"]["op_index"] == 2
    assert "issues" not in found
    versions = await count_rows(sessions, WorkflowVersion, workspace_id)
    assert versions == 1


async def test_ops_that_are_not_graph_ops_are_an_op_error_too(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ops = [{"op": "setParam", "node_id": "plan", "path": "role", "value": "x"}, {"op": "explode"}]

    found = await answer(
        sessions, await new_workspace(sessions), "validate", spec=workflow("w"), ops=ops
    )

    assert found["valid"] is False
    assert (found["op_error"]["code"], found["op_error"]["op_index"]) == ("schema", 1)


async def test_a_stored_workflow_uses_the_latest_version_unless_one_is_named(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("w"))
    await update_workflow(
        sessions,
        workspace_id,
        "w",
        1,
        _GRAPH_OPS.validate_python([{"op": "removeNode", "node_id": "write"}]),
    )
    add = [{"op": "addNode", "node": agent("review"), "at": {"after": "plan"}}]

    latest = await answer(sessions, workspace_id, "validate", workflow_id="w", ops=add)
    first = await answer(
        sessions, workspace_id, "validate", workflow_id="w", base_version=1, ops=add
    )

    assert latest["node_count"] == 3  # sequence, plan, review: version 2 had lost `write`
    assert first["node_count"] == 4


async def test_an_unknown_workflow_or_version_gets_its_fixed_text(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("w"))
    ops = [{"op": "removeNode", "node_id": "plan"}]

    assert await call(sessions, workspace_id, "validate", workflow_id="nope", ops=ops) == (
        True,
        "no workflow 'nope' in this workspace",
    )
    assert await call(
        sessions, workspace_id, "validate", workflow_id="w", base_version=9, ops=ops
    ) == (True, "workflow 'w' has no version 9 in this workspace")
    # Another workspace's workflow is not found either.
    other = await new_workspace(sessions)
    assert (await call(sessions, other, "validate", workflow_id="w", ops=ops))[0] is True


async def test_a_wrong_combination_of_arguments_gets_the_fixed_text(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    ops = [{"op": "removeNode", "node_id": "plan"}]

    for arguments in (
        {},
        {"ops": ops},
        {"spec": workflow("w"), "workflow_id": "w"},
        {"workflow_id": "w"},
        {"spec": workflow("w"), "base_version": 1},
    ):
        assert await call(sessions, workspace_id, "validate", **arguments) == (
            True,
            architect_server.BAD_VALIDATE_ARGS,
        )


async def test_a_composite_call_is_resolved(sessions: async_sessionmaker[AsyncSession]) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("helper", "Helper"))
    await publish_workflow(sessions, workspace_id, "helper", 1)
    call_node: dict[str, JsonValue] = {
        "type": "subflow",
        "id": "call",
        "workflow": {"id": "helper", "version": 1},
    }
    spec = workflow("w")
    spec["root"] = {"type": "sequence", "id": "main", "steps": [agent("plan"), call_node]}

    found = await answer(sessions, workspace_id, "validate", spec=spec)
    # The same call in a workspace without the composite is an issue.
    elsewhere = await answer(sessions, await new_workspace(sessions), "validate", spec=spec)

    assert found["valid"] is True
    assert [i["code"] for i in elsewhere["issues"]] == ["subflow_unknown"]


async def count_rows(
    sessions: async_sessionmaker[AsyncSession], model: Any, workspace_id: UUID
) -> int:
    async with sessions() as session:
        return cast(
            int,
            await session.scalar(
                select(func.count()).select_from(model).where(model.workspace_id == workspace_id)
            ),
        )


async def test_validate_writes_no_version_and_no_audit_entry(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("w"))
    versions = await count_rows(sessions, WorkflowVersion, workspace_id)
    audits = await count_rows(sessions, AuditEvent, workspace_id)
    ops = [{"op": "addNode", "node": agent("review"), "at": {"after": "write"}}]

    await answer(sessions, workspace_id, "validate", workflow_id="w", ops=ops)
    await answer(sessions, workspace_id, "validate", spec=workflow("x"), ops=ops)
    await call(sessions, workspace_id, "validate", workflow_id="w", ops=[{"op": "explode"}])

    assert await count_rows(sessions, WorkflowVersion, workspace_id) == versions
    assert await count_rows(sessions, AuditEvent, workspace_id) == audits


# --- the cap


async def test_an_answer_over_the_cap_is_cut_and_says_so(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(architect_server, "MAX_ANSWER_CHARS", 500)

    found = await answer(sessions, uuid4(), "list_primitives")

    assert found["truncated"] is True
    assert len(found["text"]) == 500
    assert found["text"].startswith('{"primitives":[')


def test_the_cap_is_the_artifacts_read_cap() -> None:
    assert MAX_ANSWER_CHARS == 256 * 1024


# --- pending ops: the unsaved edits of a chat turn's base (9.5) ---------------------------------


def _ops(*raw: dict[str, Any]) -> tuple[GraphOp, ...]:
    return tuple(_GRAPH_OPS.validate_python(list(raw)))


async def test_pending_ops_are_applied_to_the_stored_version(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("pend"))
    pending = _ops({"op": "removeNode", "node_id": "write"})

    draft = await DraftSession.open(
        sessions, workspace_id, DraftBase(workflow_id="pend", pending_ops=pending)
    )

    root = cast(dict[str, Any], draft.base_spec["root"])
    assert [step["id"] for step in root["steps"]] == ["plan"]
    assert draft.base_version == 1


async def test_pending_ops_that_do_not_apply_are_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("pend-bad"))
    pending = _ops({"op": "removeNode", "node_id": "ghost"})

    with pytest.raises(PendingOpsError) as e:
        await DraftSession.open(
            sessions, workspace_id, DraftBase(workflow_id="pend-bad", pending_ops=pending)
        )

    assert e.value.error.op_index == 0


def test_pending_ops_go_with_a_workflow() -> None:
    with pytest.raises(ValueError, match="pending_ops"):
        DraftBase(name="Docs", pending_ops=_ops({"op": "removeNode", "node_id": "x"}))
