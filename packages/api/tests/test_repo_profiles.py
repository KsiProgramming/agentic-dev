"""`GET /workspaces/{id}/repo-profiles` (9.1)."""

from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_store import ProfileKey, Workspace, insert_facts, set_summary

pytestmark = pytest.mark.integration

SHA = "a" * 40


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
        session.add(Workspace(id=workspace_id, name=f"profiles-{workspace_id.hex[:6]}"))
    return workspace_id


async def test_a_stored_profile_is_returned_by_commit_or_newest(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    older = ProfileKey(workspace, "acme/api", SHA, 1)
    newer = ProfileKey(workspace, "acme/api", "b" * 40, 1)
    await insert_facts(sessions, older, {"sha": SHA}, None)
    await insert_facts(sessions, newer, {"sha": "b" * 40}, None)
    await set_summary(sessions, older, "A service.", "claude", "claude-haiku-5-5")

    at = await client.get(
        f"/workspaces/{workspace}/repo-profiles", params={"repo": "acme/api", "sha": SHA}
    )
    latest = await client.get(f"/workspaces/{workspace}/repo-profiles", params={"repo": "acme/api"})

    assert at.status_code == 200
    body = at.json()
    assert (body["sha"], body["summary"], body["summary_model"]) == (
        SHA,
        "A service.",
        "claude-haiku-5-5",
    )
    assert body["facts"] == {"sha": SHA} and body["built_by_run_id"] is None
    assert latest.json()["sha"] == "b" * 40 and latest.json()["summary"] is None


async def test_no_profile_is_profile_not_found(client: AsyncClient, workspace: UUID) -> None:
    response = await client.get(
        f"/workspaces/{workspace}/repo-profiles", params={"repo": "acme/none", "sha": SHA}
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "profile_not_found"


async def test_another_workspace_s_profile_is_not_found(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    await insert_facts(sessions, ProfileKey(workspace, "acme/api", SHA, 1), {}, None)
    other = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other, name=f"other-{other.hex[:6]}"))

    response = await client.get(f"/workspaces/{other}/repo-profiles", params={"repo": "acme/api"})

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "profile_not_found"


async def test_an_unknown_workspace_is_404(client: AsyncClient) -> None:
    response = await client.get(f"/workspaces/{uuid4()}/repo-profiles", params={"repo": "a/b"})

    assert response.status_code == 404
    assert "not found" in response.json()["detail"]


async def test_a_sha_must_be_a_full_commit_id(client: AsyncClient, workspace: UUID) -> None:
    response = await client.get(
        f"/workspaces/{workspace}/repo-profiles", params={"repo": "a/b", "sha": "abc"}
    )

    assert response.status_code == 422
