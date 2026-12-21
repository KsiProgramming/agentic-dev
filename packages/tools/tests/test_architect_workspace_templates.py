"""The Architect reads the workspace's own templates (9.9): `search_templates` ranks them beside
the platform's, `id` reads one, and `from_template` starts a draft from one. Called through a real
in-memory MCP client, on the migrated test database."""

import json
from typing import Any
from uuid import UUID, uuid4

import pytest
from mcp import Client
from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_store import create_workflow, create_workspace, publish_template
from agentic_store.models import WorkspaceTemplate
from agentic_tools.architect import DraftBase, DraftSession, build_architect_server

pytestmark = pytest.mark.integration

Ops = list[dict[str, JsonValue]]
EVIDENCE: dict[str, JsonValue] = {
    "runs": 6,
    "completed": 4,
    "cancelled_by_person": 1,
    "ups": 3,
    "downs": 0,
}


def explained(node_id: str, extra: dict[str, JsonValue] | None = None) -> dict[str, JsonValue]:
    return {
        "type": "agent",
        "id": node_id,
        "role": node_id,
        "instructions": f"Do {node_id}.",
        "rationale": f"Why {node_id}.",
        **(extra or {}),
    }


def digest_spec(workflow_id: str) -> dict[str, JsonValue]:
    """A stored workflow the Architect's own drafts would have made: every node says why."""
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Release notes digest",
        "description": "Collects the merged pull requests and writes the release notes digest.",
        "root": {
            "type": "sequence",
            "id": "main",
            "rationale": "Runs the two steps in order.",
            "steps": [explained("collect"), explained("write")],
        },
    }


async def a_workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    return (await create_workspace(sessions, f"templates-{uuid4().hex[:8]}")).id


async def promoted(sessions: async_sessionmaker[AsyncSession], workspace_id: UUID) -> str:
    """A stored workflow the workspace offers as a template."""
    workflow_id = f"digest-{uuid4().hex[:8]}"
    await create_workflow(sessions, workspace_id, digest_spec(workflow_id))
    async with sessions.begin() as session:
        session.add(
            WorkspaceTemplate(
                workspace_id=workspace_id, workflow_id=workflow_id, version=1, evidence=EVIDENCE
            )
        )
    return workflow_id


async def call(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    tool: str,
    draft: DraftSession | None = None,
    **arguments: Any,
) -> tuple[bool, Any]:
    async with Client(build_architect_server(sessions, workspace_id, draft)) as client:
        result = await client.call_tool(tool, arguments)
    text = "\n".join(c.text for c in result.content if c.type == "text")
    if result.is_error:
        return True, text.removeprefix(f"Error executing tool {tool}: ")
    return False, json.loads(text)


async def search(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, **arguments: Any
) -> Any:
    is_error, found = await call(sessions, workspace_id, "search_templates", **arguments)
    assert not is_error, found
    return found


GOAL = "write the release notes digest for each release"


async def test_a_goal_that_fits_finds_the_workspace_template_first_with_why_it_is_offered(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await a_workspace(sessions)
    workflow_id = await promoted(sessions, workspace_id)

    found = await search(sessions, workspace_id, query=GOAL)

    top = found["templates"][0]
    assert top["id"] == f"workspace:{workflow_id}"
    assert (top["name"], top["source"]) == ("Release notes digest", "workspace")
    assert top["workflow"] == {"id": workflow_id, "version": 1}
    # Runs a person cancelled are left out of the count, as the gallery shows it.
    assert top["evidence"] == {"runs": 5, "completed": 4, "ups": 3, "downs": 0}
    assert top["requires"] == ["claude"] and top["parameters"] == []
    assert [n["id"] for n in top["outline"]] == ["main", "collect", "write"]
    assert {"count", "succeeded", "median_usd", "median_active_ms"} == set(top["runs"])
    # The platform's own templates answer as before: no source, no workflow.
    for builtin in found["templates"][1:]:
        assert not {"source", "workflow", "evidence"} & set(builtin)


async def test_a_goal_that_does_not_fit_still_matches_the_platforms_templates(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await a_workspace(sessions)
    workflow_id = await promoted(sessions, workspace_id)

    found = await search(sessions, workspace_id, query="document every module of this repo")

    by_id = {t["id"]: t for t in found["templates"]}
    assert by_id["generate-docs"]["matched"] and not by_id[f"workspace:{workflow_id}"]["matched"]


async def test_another_workspace_sees_none_of_it(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    mine, other = await a_workspace(sessions), await a_workspace(sessions)
    workflow_id = await promoted(sessions, mine)

    found = await search(sessions, other, query=GOAL)
    assert all(not t["id"].startswith("workspace:") for t in found["templates"])
    is_error, text = await call(sessions, other, "search_templates", id=f"workspace:{workflow_id}")
    assert is_error and "unknown template" in text


async def test_one_workspace_template_comes_in_full_by_id(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await a_workspace(sessions)
    workflow_id = await promoted(sessions, workspace_id)

    found = await search(sessions, workspace_id, id=f"workspace:{workflow_id}")

    template = found["template"]
    assert template["id"] == f"workspace:{workflow_id}"
    assert template["workflow"] == {"id": workflow_id, "version": 1}
    assert [n["id"] for n in template["outline"]] == ["main", "collect", "write"]
    assert template["spec"]["name"] == "Release notes digest"
    assert template["evidence"]["completed"] == 4


async def test_an_unknown_id_lists_the_workspaces_templates_too(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await a_workspace(sessions)
    workflow_id = await promoted(sessions, workspace_id)

    is_error, text = await call(sessions, workspace_id, "search_templates", id="workspace:nope")

    assert is_error and "unknown template 'workspace:nope'" in text
    assert f"workspace:{workflow_id}" in text and "generate-docs" in text


async def test_a_draft_starts_from_a_workspace_template_and_records_the_version(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await a_workspace(sessions)
    workflow_id = await promoted(sessions, workspace_id)
    draft = await DraftSession.open(sessions, workspace_id, DraftBase(name="Digest"))
    change: Ops = [
        {
            "op": "setParam",
            "node_id": "write",
            "path": "instructions",
            "value": "Write the digest, shortest first.",
        }
    ]

    is_error, found = await call(
        sessions,
        workspace_id,
        "propose_ops",
        draft,
        ops=change,
        from_template={"id": f"workspace:{workflow_id}"},
    )

    assert not is_error, found
    assert found["valid"] is True
    assert draft.based_on == {
        "template_id": f"workspace:{workflow_id}",
        "parameters": {},
        "template_name": "Release notes digest",
        "workflow": {"id": workflow_id, "version": 1},
    }
    # The ops were applied to the version's spec, not to a blank workflow.
    assert draft.last_base is not None and draft.last_base["description"]
    assert found["estimate"] is not None


async def test_a_workspace_template_takes_no_parameters(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await a_workspace(sessions)
    workflow_id = await promoted(sessions, workspace_id)
    draft = await DraftSession.open(sessions, workspace_id, DraftBase(name="Digest"))

    is_error, found = await call(
        sessions,
        workspace_id,
        "propose_ops",
        draft,
        ops=[],
        from_template={"id": f"workspace:{workflow_id}", "parameters": {"depth": 2}},
    )

    assert not is_error
    assert found["valid"] is False and found["op_error"]["code"] == "template"
    assert draft.based_on is None


async def test_a_template_the_workspace_does_not_offer_is_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    mine, other = await a_workspace(sessions), await a_workspace(sessions)
    workflow_id = await promoted(sessions, mine)
    draft = await DraftSession.open(sessions, other, DraftBase(name="Digest"))

    is_error, text = await call(
        sessions,
        other,
        "propose_ops",
        draft,
        ops=[],
        from_template={"id": f"workspace:{workflow_id}"},
    )

    assert is_error and "unknown template" in text
    assert draft.rounds == []  # a refusal is not a round


# --- published templates and their parameters (15.2) ------------------------------------------

DIGEST_PARAMETERS: list[dict[str, JsonValue]] = [
    {
        "key": "focus",
        "title": "What to write about",
        "description": "The subject of the digest.",
        "required": True,
        "targets": [{"node_id": "write", "path": "instructions"}],
    },
    {
        "key": "who",
        "title": "Who works",
        "required": False,
        "targets": [
            {"node_id": "collect", "path": "role"},
            {"node_id": "write", "path": "role"},
        ],
    },
]


async def published(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    parameters: list[dict[str, JsonValue]] | None = None,
) -> str:
    """A stored workflow a person published as a template, named and described on its own."""
    workflow_id = f"digest-{uuid4().hex[:8]}"
    await create_workflow(sessions, workspace_id, digest_spec(workflow_id))
    async with sessions.begin() as session:
        await publish_template(
            session,
            workspace_id,
            workflow_id,
            1,
            name="Team digest",
            description="Writes the weekly digest of merged pull requests for the team.",
            icon="book-open",
            parameters=DIGEST_PARAMETERS if parameters is None else parameters,
        )
    return workflow_id


async def test_a_published_template_is_found_by_its_own_name_and_lists_its_parameters(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await a_workspace(sessions)
    workflow_id = await published(sessions, workspace_id)

    found = await search(sessions, workspace_id, query="weekly digest of merged pull requests")

    top = found["templates"][0]
    assert top["id"] == f"workspace:{workflow_id}"
    assert (top["name"], top["source"]) == ("Team digest", "workspace")
    assert top["description"].startswith("Writes the weekly digest")
    assert top["parameters"] == [
        {
            "key": "focus",
            "title": "What to write about",
            "kind": "long_text",
            "required": True,
            "description": "The subject of the digest.",
            "default": "Do write.",
        },
        {"key": "who", "title": "Who works", "kind": "text", "default": "collect"},
    ]
    full = (await search(sessions, workspace_id, id=f"workspace:{workflow_id}"))["template"]
    assert set(full["parameters_schema"]["properties"]) == {"focus", "who"}
    assert [n["id"] for n in full["outline"]] == ["main", "collect", "write"]


async def test_a_draft_starts_from_a_published_template_with_its_parameters(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await a_workspace(sessions)
    workflow_id = await published(sessions, workspace_id)
    draft = await DraftSession.open(sessions, workspace_id, DraftBase(name="Digest"))

    is_error, found = await call(
        sessions,
        workspace_id,
        "propose_ops",
        draft,
        ops=[],
        from_template={
            "id": f"workspace:{workflow_id}",
            "parameters": {"focus": "Security fixes only.", "who": "Sam"},
        },
    )

    assert not is_error, found
    assert found["valid"] is True, found
    assert draft.last_base is not None
    steps = draft.last_base["root"]["steps"]  # type: ignore[index]
    assert steps[1]["instructions"] == "Security fixes only."
    assert (steps[0]["role"], steps[1]["role"]) == ("Sam", "Sam")
    assert draft.based_on is not None
    assert draft.based_on["parameters"] == {"focus": "Security fixes only.", "who": "Sam"}
    assert draft.based_on["workflow"] == {"id": workflow_id, "version": 1}
    assert [b["key"] for b in draft.based_on["bindings"]] == ["focus", "who"]  # type: ignore[union-attr, index]


@pytest.mark.parametrize(
    ("parameters", "key"),
    [
        ({"who": "Sam"}, "focus"),  # required, not given
        ({"focus": 3}, "focus"),  # not text
        ({"focus": "x", "who": "a\nb"}, "who"),  # not one line
        ({"focus": "x", "depth": 2}, "depth"),  # not a parameter
    ],
)
async def test_a_value_that_does_not_fit_is_an_op_error_naming_the_parameter(
    sessions: async_sessionmaker[AsyncSession], parameters: dict[str, JsonValue], key: str
) -> None:
    workspace_id = await a_workspace(sessions)
    workflow_id = await published(sessions, workspace_id)
    draft = await DraftSession.open(sessions, workspace_id, DraftBase(name="Digest"))

    is_error, found = await call(
        sessions,
        workspace_id,
        "propose_ops",
        draft,
        ops=[],
        from_template={"id": f"workspace:{workflow_id}", "parameters": parameters},
    )

    assert not is_error
    assert found["valid"] is False and found["op_error"]["code"] == "template"
    assert key in found["op_error"]["message"]
    assert draft.based_on is None


async def test_a_published_template_without_parameters_takes_none(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await a_workspace(sessions)
    workflow_id = await published(sessions, workspace_id, parameters=[])
    draft = await DraftSession.open(sessions, workspace_id, DraftBase(name="Digest"))

    is_error, found = await call(
        sessions,
        workspace_id,
        "propose_ops",
        draft,
        ops=[],
        from_template={"id": f"workspace:{workflow_id}", "parameters": {"focus": "x"}},
    )

    assert not is_error and found["op_error"]["code"] == "template"
