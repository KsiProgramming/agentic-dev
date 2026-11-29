"""A draft of the Architect (9.3) through the API: the ops `propose_ops` accepted are the ops
`PATCH /workflows/{id}` stores, and the two report the same issues. The ops come from the
architect server's own `propose_ops` tool, so the API stores exactly what the Architect proposed."""

import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from mcp import Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_store import Workspace
from agentic_tools.architect import DraftBase, DraftSession, build_architect_server

pytestmark = pytest.mark.integration

STEP = {
    "type": "agent",
    "id": "write",
    "role": "Writer",
    "instructions": "Write the docs.",
    "rationale": "Writes the docs the goal asks for.",
}
GOOD: list[Any] = [
    {"op": "addNode", "node": STEP, "at": {"after": "agent_1"}},
    {"op": "removeNode", "node_id": "agent_1"},
]
BAD_TOOL: list[Any] = [
    {"op": "setParam", "node_id": "agent_1", "path": "tools", "value": ["no.such_tool"]}
]


@pytest.fixture
async def client(
    postgres_url: str, redis_url: str, sessions: async_sessionmaker[AsyncSession]
) -> AsyncIterator[AsyncClient]:
    app = create_app(Settings(database_url=postgres_url, redis_url=redis_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
async def workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"draft-{workspace_id.hex[:6]}"))
    return workspace_id


async def propose(
    sessions: async_sessionmaker[AsyncSession], workspace: UUID, base: DraftBase, ops: list[Any]
) -> dict[str, Any]:
    """The answer of `propose_ops` to `ops`, on a fresh draft session over `base`."""
    draft = await DraftSession.open(sessions, workspace, base)
    async with Client(build_architect_server(sessions, workspace, draft)) as architect:
        result = await architect.call_tool("propose_ops", {"ops": ops})
    assert not result.is_error
    return json.loads("\n".join(c.text for c in result.content if c.type == "text"))


async def patch(client: AsyncClient, workspace: UUID, workflow_id: str, ops: list[Any]) -> Any:
    return await client.patch(
        f"/workflows/{workflow_id}",
        params={"workspace_id": str(workspace)},
        json={"base_version": 1, "ops": ops},
    )


async def revalidate(client: AsyncClient, workspace: UUID, spec: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(
        f"/workflows/{spec['id']}/validate",
        json={"workflow": spec, "workspace_id": str(workspace)},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_valid_draft_on_a_blank_workflow_is_stored_as_version_two(
    client: AsyncClient, workspace: UUID, sessions: async_sessionmaker[AsyncSession]
) -> None:
    created = await client.post(
        "/workflows", params={"workspace_id": str(workspace)}, json={"blank": {"name": "Docs"}}
    )
    assert created.status_code == 201, created.text
    answer = await propose(sessions, workspace, DraftBase(name="Docs"), GOOD)
    assert answer["valid"] is True

    stored = await patch(client, workspace, "docs", GOOD)

    assert stored.status_code == 201, stored.text
    body = stored.json()
    assert (body["version"], body["valid"]) == (2, True)
    assert [s["id"] for s in body["spec"]["root"]["steps"]] == ["write"]
    assert (await revalidate(client, workspace, body["spec"]))["issues"] == []


async def test_a_valid_draft_on_a_stored_workflow_is_stored_as_the_next_version(
    client: AsyncClient, workspace: UUID, sessions: async_sessionmaker[AsyncSession]
) -> None:
    spec = {
        "spec_version": "0",
        "id": "docs",
        "name": "Docs",
        "root": {
            "type": "sequence",
            "id": "main",
            "steps": [{"type": "agent", "id": "plan", "role": "P", "instructions": "Plan."}],
        },
    }
    created = await client.post(
        "/workflows", params={"workspace_id": str(workspace)}, json={"spec": spec}
    )
    assert created.status_code == 201, created.text
    ops: list[Any] = [{"op": "addNode", "node": STEP, "at": {"after": "plan"}}]
    answer = await propose(sessions, workspace, DraftBase(workflow_id="docs"), ops)
    assert answer["valid"] is True

    stored = await patch(client, workspace, "docs", ops)

    body = stored.json()
    assert (stored.status_code, body["version"], body["valid"]) == (201, 2, True)
    assert (await revalidate(client, workspace, body["spec"]))["issues"] == []


async def test_an_invalid_draft_has_the_same_issues_through_patch(
    client: AsyncClient, workspace: UUID, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await client.post(
        "/workflows", params={"workspace_id": str(workspace)}, json={"blank": {"name": "Docs"}}
    )
    answer = await propose(sessions, workspace, DraftBase(name="Docs"), BAD_TOOL)
    assert answer["valid"] is False

    stored = await patch(client, workspace, "docs", BAD_TOOL)

    body = stored.json()
    assert (stored.status_code, body["valid"]) == (201, False)

    def key(issues: list[dict[str, Any]]) -> list[tuple[str, str, str | None]]:
        return [(i["code"], i["path"], i.get("node_id")) for i in issues]

    assert key(body["issues"]) == key(answer["issues"]) != []
