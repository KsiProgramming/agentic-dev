"""Rating a run and the workspace templates it promotes over HTTP (9.9)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_engine.events import RunEvent
from agentic_engine.spec import parse_spec
from agentic_store import (
    PostgresEventSink,
    Workspace,
    create_run,
    create_workflow,
    max_event_seq,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def client(
    postgres_url: str, redis_url: str, sessions: async_sessionmaker[AsyncSession]
) -> AsyncIterator[AsyncClient]:
    """`sessions` migrates the database first."""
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
        session.add(Workspace(id=workspace_id, name=f"learn-{workspace_id.hex[:6]}"))
    return workspace_id


def flow_spec(workflow_id: str) -> dict[str, JsonValue]:
    agent = {"type": "agent", "role": "R", "instructions": "Go."}
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Weekly report",
        "description": "Writes the weekly report.",
        "root": {"type": "sequence", "id": "main", "steps": [{**agent, "id": "a"}]},
    }


async def a_workflow(sessions: async_sessionmaker[AsyncSession], workspace: UUID) -> str:
    workflow_id = f"report-{uuid4().hex[:8]}"
    await create_workflow(sessions, workspace, flow_spec(workflow_id))
    return workflow_id


async def a_run(
    sessions: async_sessionmaker[AsyncSession],
    workspace: UUID,
    workflow_id: str | None,
    end: str | None = "run_completed",
) -> UUID:
    """A run of version 1 that ended (or did not, with `end=None`)."""
    spec = parse_spec(flow_spec(workflow_id or "ad-hoc"))
    run_id = await create_run(
        sessions,
        spec,
        "go",
        workspace_id=workspace,
        workflow_version=(workflow_id, 1) if workflow_id else None,
    )
    if end is not None:
        sink = PostgresEventSink(sessions)
        now = datetime.now(UTC)
        await sink.emit(RunEvent(run_id=run_id, seq=1, type="run_started", created_at=now))
        seq = await max_event_seq(sessions, run_id)
        await sink.emit(RunEvent(run_id=run_id, seq=seq + 1, type=end, created_at=now))
    return run_id


async def promoted_workflow(
    sessions: async_sessionmaker[AsyncSession], client: AsyncClient, workspace: UUID
) -> tuple[str, list[UUID]]:
    """A workflow with three completed runs, two rated up through the API."""
    workflow_id = await a_workflow(sessions, workspace)
    runs = [await a_run(sessions, workspace, workflow_id) for _ in range(3)]
    for run_id in runs[:2]:
        response = await client.put(
            f"/runs/{run_id}/rating", params={"workspace_id": str(workspace)}, json={"value": "up"}
        )
        assert response.status_code == 200, response.text
    return workflow_id, runs


def ws(workspace: UUID) -> dict[str, str]:
    return {"workspace_id": str(workspace)}


# --- rating ------------------------------------------------------------------------------------


async def test_a_run_is_rated_changed_and_cleared(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    run_id = await a_run(sessions, workspace, None)
    assert (await client.get(f"/runs/{run_id}")).json()["rating"] is None

    put = await client.put(
        f"/runs/{run_id}/rating", params=ws(workspace), json={"value": "up", "note": " Useful. "}
    )
    assert put.status_code == 200
    assert (put.json()["value"], put.json()["note"]) == ("up", "Useful.")
    detail = (await client.get(f"/runs/{run_id}")).json()
    assert detail["rating"]["value"] == "up" and detail["rating"]["note"] == "Useful."

    again = await client.put(f"/runs/{run_id}/rating", params=ws(workspace), json={"value": "down"})
    assert again.status_code == 200 and again.json()["note"] is None
    assert (await client.get(f"/runs/{run_id}")).json()["rating"]["value"] == "down"

    assert (await client.delete(f"/runs/{run_id}/rating", params=ws(workspace))).status_code == 204
    assert (await client.delete(f"/runs/{run_id}/rating", params=ws(workspace))).status_code == 204
    assert (await client.get(f"/runs/{run_id}")).json()["rating"] is None


async def test_rating_answers(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    live = await a_run(sessions, workspace, None, end=None)
    ended = await a_run(sessions, workspace, None)
    for call in (
        client.put(f"/runs/{live}/rating", params=ws(workspace), json={"value": "up"}),
        client.delete(f"/runs/{live}/rating", params=ws(workspace)),
    ):
        response = await call
        assert response.status_code == 409
        assert response.json()["detail"].startswith("run_not_ended")

    unknown = uuid4()
    for call in (
        client.put(f"/runs/{unknown}/rating", params=ws(workspace), json={"value": "up"}),
        client.delete(f"/runs/{unknown}/rating", params=ws(workspace)),
        # a run of another workspace is unknown to this one
        client.put(f"/runs/{ended}/rating", json={"value": "up"}),
        client.delete(f"/runs/{ended}/rating"),
    ):
        assert (await call).status_code == 404

    too_long = await client.put(
        f"/runs/{ended}/rating", params=ws(workspace), json={"value": "up", "note": "x" * 501}
    )
    assert too_long.status_code == 422
    bad = await client.put(f"/runs/{ended}/rating", params=ws(workspace), json={"value": "meh"})
    assert bad.status_code == 422
    assert (await client.get(f"/runs/{ended}")).json()["rating"] is None


async def test_the_audit_log_reads_the_value_and_never_the_note(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    run_id = await a_run(sessions, workspace, None)
    await client.put(
        f"/runs/{run_id}/rating", params=ws(workspace), json={"value": "down", "note": "SECRET"}
    )
    await client.delete(f"/runs/{run_id}/rating", params=ws(workspace))
    log = (await client.get(f"/workspaces/{workspace}/audit")).json()
    entries = [e for e in log["items"] if e["action"].startswith("run.rat")]
    assert sorted((e["action"], e["details"]["value"]) for e in entries) == [
        ("run.rated", "down"),
        ("run.rating_cleared", "down"),
    ]
    assert "SECRET" not in str(log)


# --- templates ---------------------------------------------------------------------------------


async def test_without_a_workspace_only_the_built_in_templates_are_listed(
    client: AsyncClient,
) -> None:
    listed: list[dict[str, Any]] = (await client.get("/templates")).json()
    assert listed and all(t["source"] == "builtin" for t in listed)
    assert all(t["workflow"] is None and t["evidence"] is None for t in listed)


async def test_a_promoted_workflow_follows_the_built_in_templates(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    builtin: list[dict[str, Any]] = (await client.get("/templates")).json()
    workflow_id = await a_workflow(sessions, workspace)
    for _ in range(3):
        await a_run(sessions, workspace, workflow_id)
    assert (await client.get("/templates", params=ws(workspace))).json() == builtin

    workflow_id, runs = await promoted_workflow(sessions, client, workspace)

    listed: list[dict[str, Any]] = (await client.get("/templates", params=ws(workspace))).json()
    assert listed[: len(builtin)] == builtin
    [ours] = listed[len(builtin) :]
    assert ours["id"] == f"workspace:{workflow_id}"
    assert (ours["source"], ours["name"], ours["description"]) == (
        "workspace",
        "Weekly report",
        "Writes the weekly report.",
    )
    assert ours["workflow"] == {"id": workflow_id, "version": 1}
    assert ours["requires"] == ["claude"]
    assert ours["evidence"] == {"runs": 3, "completed": 3, "ups": 2, "downs": 0}
    assert ours["parameters"] == {"type": "object", "properties": {}}
    assert ours["input"] is None

    # Another workspace's gallery shows none of it.
    elsewhere = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=elsewhere, name=f"learn-{elsewhere.hex[:6]}"))
    assert (await client.get("/templates", params=ws(elsewhere))).json() == builtin

    # A down rating that breaks the rule takes it out again.
    for run_id in runs[:2]:
        await client.put(f"/runs/{run_id}/rating", params=ws(workspace), json={"value": "down"})
    after: list[dict[str, Any]] = (await client.get("/templates", params=ws(workspace))).json()
    assert after == builtin


async def test_hiding_a_template(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    workflow_id, _ = await promoted_workflow(sessions, client, workspace)
    path = f"/workspace-templates/{workflow_id}/hide"

    wrong_version = await client.post(path, params=ws(workspace), json={"version": 2})
    assert wrong_version.status_code == 404
    assert (await client.post(path, params=ws(uuid4()), json={"version": 1})).status_code == 404
    assert (
        await client.post(
            "/workspace-templates/nope/hide", params=ws(workspace), json={"version": 1}
        )
    ).status_code == 404
    assert (await client.post(path, params=ws(workspace), json={"version": 0})).status_code == 422

    hidden = await client.post(path, params=ws(workspace), json={"version": 1})
    assert hidden.status_code == 204
    listed = (await client.get("/templates", params=ws(workspace))).json()
    assert all(t["source"] == "builtin" for t in listed)
    again = await client.post(path, params=ws(workspace), json={"version": 1})
    assert again.status_code == 404  # no longer the one offered


async def test_an_unknown_workspace_is_404(client: AsyncClient) -> None:
    assert (
        await client.get("/templates", params={"workspace_id": str(uuid4())})
    ).status_code == 404
