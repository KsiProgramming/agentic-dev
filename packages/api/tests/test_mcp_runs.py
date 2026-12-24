"""MCP resources and team prompts through the API (15.9): what `POST /runs`, `/workflows/validate`
and a rerun refuse, and what a created run keeps."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_secrets import generate_key_file
from agentic_store import Run, Workspace
from agentic_store.models import RunEventRow, ToolConnection

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
async def client(
    postgres_url: str, redis_url: str, tmp_path: Path, sessions: Sessions
) -> AsyncIterator[AsyncClient]:
    master_key = tmp_path / "master.key"
    generate_key_file(master_key)
    app = create_app(
        Settings(database_url=postgres_url, redis_url=redis_url, master_key_file=master_key)
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
async def workspace(sessions: Sessions) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"mcp-{workspace_id.hex[:6]}"))
    return workspace_id


def params(workspace: UUID) -> dict[str, str]:
    return {"workspace_id": str(workspace)}


async def connect(client: AsyncClient, workspace: UUID, id: str, kind: str) -> None:
    response = await client.post(
        "/tool-connections",
        params=params(workspace),
        json={
            "connection_id": id,
            "name": id,
            "kind": kind,
            "base_url": "https://mcp.example.com/mcp",
            "auth": "bearer",
            "secret": "tok-0123456789abcdef",
        },
    )
    assert response.status_code == 201, response.text


async def publish_prompt(client: AsyncClient, workspace: UUID) -> None:
    body = {
        "id": "review",
        "description": "Review",
        "text": "Review {{area}}.",
        "arguments": [{"name": "area", "required": True}],
        "source": {
            "connection": "team",
            "prompt": "review",
            "captured_at": datetime.now(UTC).isoformat(),
        },
    }
    created = await client.post("/prompts", params=params(workspace), json=body)
    assert created.status_code == 201, created.text
    published = await client.post(
        "/prompts/review/publish", params=params(workspace), json={"version": 1}
    )
    assert published.status_code == 200, published.text


def document(**writer: Any) -> dict[str, Any]:
    agent: dict[str, Any] = {"type": "agent", "id": "writer", "role": "W", **writer}
    if "instructions_from" not in writer:
        agent["instructions"] = "Go."
    return {
        "spec_version": "0",
        "id": "mcp",
        "name": "Mcp",
        "root": {"type": "sequence", "id": "main", "steps": [agent]},
    }


GRANT = {"connection": "team", "uri": "docs://guide"}
TOLD = {"prompt": "review", "version": 1, "arguments": {"area": "docs"}}


async def run(client: AsyncClient, workspace: UUID, **writer: Any) -> Any:
    return await client.post(
        "/runs",
        json={"workflow": document(**writer), "input": "go", **params(workspace)},
    )


def codes(response: Any) -> list[str]:
    return [i["code"] for i in response.json()["detail"]["issues"]]


async def test_a_run_keeps_its_grants_and_pins_and_refuses_what_cannot_run(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await connect(client, workspace, "team", "mcp")
    await connect(client, workspace, "api", "http")
    await publish_prompt(client, workspace)

    created = await run(client, workspace, resources=[GRANT], instructions_from=TOLD)
    assert created.status_code == 202, created.text
    async with sessions() as session:
        row = await session.get(Run, UUID(created.json()["run_id"]))
        assert row is not None
        assert row.mcp_resources == {"writer": [GRANT]}
        assert row.prompts == {"writer": TOLD}
    # The check the Architect and the canvas use accepts a workflow that uses both.
    both = await client.post(
        "/workflows/mcp/validate",
        json={
            "workflow": document(resources=[GRANT], instructions_from=TOLD),
            **params(workspace),
        },
    )
    assert both.status_code == 200 and both.json()["valid"] is True, both.text

    for writer, code in [
        ({"resources": [GRANT | {"connection": "api"}]}, "connection_not_mcp"),
        ({"resources": [GRANT | {"connection": "nope"}]}, "unknown_tool_connection"),
        ({"instructions_from": TOLD | {"version": 9}}, "unknown_prompt"),
        ({"instructions_from": TOLD | {"arguments": {}}}, "prompt_argument_missing"),
    ]:
        refused = await run(client, workspace, **writer)
        assert refused.status_code == 422 and codes(refused) == [code], refused.text
        checked = await client.post(
            "/workflows/mcp/validate",
            json={"workflow": document(**writer), **params(workspace)},
        )
        assert code in checked.text, checked.text

    async with sessions.begin() as session:
        await session.execute(
            update(ToolConnection)
            .where(ToolConnection.workspace_id == workspace)
            .values(secret_nonce=None, secret_ciphertext=None)
        )
    blocked = await run(client, workspace, resources=[GRANT])
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "tool_connection_not_usable"


async def test_a_rerun_from_a_step_checks_an_edited_grant_and_prompt(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await connect(client, workspace, "team", "mcp")
    await publish_prompt(client, workspace)
    created = await run(client, workspace, instructions_from=TOLD)
    run_id = created.json()["run_id"]
    async with sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == UUID(run_id)).values(status="completed"))
        session.add(
            RunEventRow(
                run_id=UUID(run_id),
                seq=1,
                type="node_started",
                node_id="writer",
                payload={},
                created_at=datetime.now(UTC),
            )
        )

    async def rerun(path: str, value: Any) -> Any:
        return await client.post(
            f"/runs/{run_id}/rerun",
            params=params(workspace),
            json={"from": {"node_id": "writer", "set_params": [{"path": path, "value": value}]}},
        )

    bad = await rerun("resources", [GRANT | {"connection": "nope"}])
    assert bad.status_code == 422 and "unknown_tool_connection" in bad.text, bad.text
    bad = await rerun("instructions_from", TOLD | {"version": 3})
    assert bad.status_code == 422 and "unknown_prompt" in bad.text, bad.text

    # Switching a step from written instructions to a team prompt, as the rerun sheet sends it.
    written = await run(client, workspace)
    async with sessions.begin() as session:
        other = UUID(written.json()["run_id"])
        await session.execute(update(Run).where(Run.id == other).values(status="completed"))
        session.add(
            RunEventRow(
                run_id=other,
                seq=1,
                type="node_started",
                node_id="writer",
                payload={},
                created_at=datetime.now(UTC),
            )
        )
    switched = await client.post(
        f"/runs/{other}/rerun",
        params=params(workspace),
        json={
            "from": {
                "node_id": "writer",
                "set_params": [
                    {"path": "instructions", "value": None},
                    {"path": "instructions_from", "value": TOLD},
                ],
            }
        },
    )
    assert switched.status_code == 202, switched.text
    async with sessions() as session:
        row = await session.get(Run, UUID(switched.json()["run_id"]))
        assert row is not None and row.prompts == {"writer": TOLD}
