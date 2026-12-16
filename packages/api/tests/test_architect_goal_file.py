"""A Markdown goal file on an Architect draft or chat turn through the API (9.11): upload or repo
intake with 7.7's checks, the 64 KB cap, `goal` optional with a file, the file in effect across
the turns of a thread, and its views. No worker here: the tests read what the API stores."""

import hashlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_github import FAKE_ACCOUNT, FAKE_INSTALLATION_ID, FakeGithubApp
from agentic_secrets import generate_key_file
from agentic_store import goal_file_in_effect, put_github_connection
from agentic_store.architect_drafts import get_draft

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
REPO = f"{FAKE_ACCOUNT}/docs-demo"
TEXT = "# CSV export\n\n## Goals\n\nAdmins download every order as CSV.\n\n## Tests\n\nCover it.\n"


@pytest.fixture
def github() -> FakeGithubApp:
    return FakeGithubApp("http://test")


@pytest.fixture
async def client(
    postgres_url: str, redis_url: str, tmp_path: Path, github: FakeGithubApp, sessions: Sessions
) -> AsyncIterator[AsyncClient]:
    master_key = tmp_path / "master.key"
    generate_key_file(master_key)
    app = create_app(
        Settings(database_url=postgres_url, redis_url=redis_url, master_key_file=master_key)
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c,
    ):
        app.state.github = github
        yield c


@pytest.fixture
async def workspace(client: AsyncClient, sessions: Sessions) -> UUID:
    created = await client.post("/workspaces", json={"name": f"gf-{uuid4().hex[:8]}"})
    assert created.status_code == 201
    workspace_id = UUID(created.json()["id"])
    await put_github_connection(sessions, workspace_id, FAKE_INSTALLATION_ID, FAKE_ACCOUNT)
    return workspace_id


def at(workspace: UUID) -> dict[str, str]:
    return {"workspace_id": str(workspace)}


def upload(name: str = "csv-export.md", content: str = TEXT) -> dict[str, Any]:
    return {"source": "upload", "name": name, "content": content}


async def ask(client: AsyncClient, workspace: UUID, **body: Any) -> Any:
    body = {"repo": REPO, "base": {"name": "Docs flow"}, **body}
    return await client.post("/architect/drafts", params=at(workspace), json=body)


async def make_workflow(client: AsyncClient, workspace: UUID) -> str:
    workflow_id = f"gf-{uuid4().hex[:8]}"
    spec = {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Docs",
        "root": {
            "type": "sequence",
            "id": "main",
            "steps": [{"type": "agent", "id": "plan", "role": "P", "instructions": "Plan."}],
        },
    }
    created = await client.post("/workflows", params=at(workspace), json={"spec": spec})
    assert created.status_code == 201, created.text
    return workflow_id


async def test_an_uploaded_file_is_the_goal_and_its_outline_is_numbered(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    response = await ask(client, workspace, goal_file=upload())

    assert response.status_code == 202, response.text
    view = response.json()
    assert view["goal"] == ""
    assert view["goal_file"] == {
        "source": "upload",
        "name": "csv-export.md",
        "path": None,
        "ref": None,
        "size": len(TEXT.encode()),
        "sha256": hashlib.sha256(TEXT.encode()).hexdigest(),
    }
    assert [(s["id"], s["title"]) for s in view["outline"]] == [
        ("§1", "CSV export"),
        ("§1.1", "Goals"),
        ("§1.2", "Tests"),
    ]
    stored = await get_draft(sessions, workspace, UUID(view["id"]))
    assert stored is not None and stored.goal_file is not None
    assert stored.goal_file["text"] == TEXT  # the text is kept, never in the view
    assert "text" not in view["goal_file"]


async def test_a_goal_line_may_go_with_the_file_but_neither_is_refused(
    client: AsyncClient, workspace: UUID
) -> None:
    both = await ask(client, workspace, goal="Build the export", goal_file=upload())
    neither = await ask(client, workspace)
    blank = await ask(client, workspace, goal="   ")

    assert both.status_code == 202 and both.json()["goal"] == "Build the export"
    for refused in (neither, blank):
        assert refused.status_code == 422
        assert refused.json()["detail"]["code"] == "goal_empty"


async def test_a_file_from_the_repo_is_read_at_the_default_branch(
    client: AsyncClient, workspace: UUID, github: FakeGithubApp
) -> None:
    github.files[(REPO, "docs/spec.md")] = TEXT

    response = await ask(client, workspace, goal_file={"source": "repo", "path": "/docs/spec.md"})

    assert response.status_code == 202, response.text
    file = response.json()["goal_file"]
    assert (file["source"], file["name"], file["path"], file["ref"]) == (
        "repo",
        "spec.md",
        "docs/spec.md",
        None,
    )
    text = await client.get(
        f"/architect/drafts/{response.json()['id']}/goal-file", params=at(workspace)
    )
    assert text.json()["text"] == TEXT


@pytest.mark.parametrize(
    ("file", "code"),
    [
        (upload("notes.txt"), "spec_file_invalid"),
        (upload("a/b.md"), "spec_file_invalid"),
        (upload(content="  \n"), "spec_file_invalid"),
        (upload(content="x" * (64 * 1024 + 1)), "goal_file_too_large"),
        ({"source": "repo", "path": "../secrets.md"}, "path_invalid"),
        ({"source": "repo", "path": "docs/missing.md"}, "path_not_found"),
        ({"source": "repo", "path": "docs/folder.md"}, "not_a_file"),
        ({"source": "repo", "path": "docs/big.md"}, "goal_file_too_large"),
        ({"source": "repo", "path": "docs/notes.txt"}, "spec_file_invalid"),
    ],
)
async def test_every_refusal_of_a_goal_file_is_a_422_with_its_code(
    client: AsyncClient,
    workspace: UUID,
    github: FakeGithubApp,
    file: dict[str, Any],
    code: str,
) -> None:
    github.files[(REPO, "docs/folder.md/one.md")] = TEXT  # a folder named like a file
    github.files[(REPO, "docs/big.md")] = "x" * (64 * 1024 + 1)
    github.files[(REPO, "docs/notes.txt")] = TEXT

    response = await ask(client, workspace, goal_file=file)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == code


async def test_a_file_from_the_repo_needs_the_github_app(
    client: AsyncClient, sessions: Sessions
) -> None:
    created = await client.post("/workspaces", json={"name": f"gf-{uuid4().hex[:8]}"})
    bare = UUID(created.json()["id"])

    response = await ask(client, bare, goal_file={"source": "repo", "path": "docs/spec.md"})

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "github_not_connected"
    assert (await ask(client, bare, goal_file=upload())).status_code == 202  # an upload needs none


async def test_the_text_is_read_only_through_its_own_route_and_a_draft_without_one_has_none(
    client: AsyncClient, workspace: UUID
) -> None:
    plain = (await ask(client, workspace, goal="Document it")).json()
    filed = (await ask(client, workspace, goal_file=upload())).json()

    none = await client.get(f"/architect/drafts/{plain['id']}/goal-file", params=at(workspace))
    found = await client.get(f"/architect/drafts/{filed['id']}/goal-file", params=at(workspace))

    assert none.status_code == 404 and none.json()["detail"]["code"] == "no_goal_file"
    assert found.status_code == 200
    assert found.json()["file"]["name"] == "csv-export.md" and found.json()["text"] == TEXT
    assert plain["goal_file"] is None and plain["outline"] == []


async def test_another_workspaces_draft_and_file_are_not_found(
    client: AsyncClient, workspace: UUID
) -> None:
    filed = (await ask(client, workspace, goal_file=upload())).json()
    other = (await client.post("/workspaces", json={"name": f"gf-{uuid4().hex[:8]}"})).json()["id"]

    assert (
        await client.get(
            f"/architect/drafts/{filed['id']}/goal-file", params={"workspace_id": other}
        )
    ).status_code == 404
    assert (
        await client.get(f"/architect/drafts/{filed['id']}", params={"workspace_id": other})
    ).status_code == 404


async def test_the_latest_file_attached_in_a_thread_stays_in_effect(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    from agentic_store import claim_draft, finish_draft

    workflow_id = await make_workflow(client, workspace)
    first = await client.post(
        "/architect/threads",
        params=at(workspace),
        json={
            "workflow_id": workflow_id,
            "repo": REPO,
            "message": "plan from the spec",
            "goal_file": upload("one.md", "# One\n"),
            "base": {"workflow_id": workflow_id, "base_version": 1},
        },
    )
    assert first.status_code == 202, first.text

    async def end(draft_id: str) -> None:
        assert await claim_draft(sessions, UUID(draft_id), "w", 300) is not None
        await finish_draft(
            sessions, workspace, UUID(draft_id), "w", status="answered", failure=None, result={}
        )

    await end(first.json()["id"])
    second = await client.post(
        f"/architect/drafts/{first.json()['id']}/messages",
        params=at(workspace),
        json={"message": "now the tests", "base": {"workflow_id": workflow_id, "base_version": 1}},
    )
    assert second.status_code == 202, second.text
    assert second.json()["goal_file"] is None  # the turn itself attached nothing
    stored = await get_draft(sessions, workspace, UUID(second.json()["id"]))
    assert stored is not None
    effect = await goal_file_in_effect(sessions, stored)
    assert effect is not None and effect["name"] == "one.md"  # turn 1's file

    await end(second.json()["id"])
    third = await client.post(
        f"/architect/drafts/{first.json()['id']}/messages",
        params=at(workspace),
        json={
            "message": "use this one instead",
            "goal_file": upload("two.md", "# Two\n"),
            "base": {"workflow_id": workflow_id, "base_version": 1},
        },
    )
    assert third.status_code == 202, third.text

    thread = (
        await client.get(f"/architect/threads/{first.json()['thread_id']}", params=at(workspace))
    ).json()
    assert thread["goal_file"]["name"] == "two.md"
    assert [t["goal_file"] and t["goal_file"]["name"] for t in thread["turns"]] == [
        "one.md",
        None,
        "two.md",
    ]
    file = await client.get(
        f"/architect/drafts/{second.json()['id']}/goal-file", params=at(workspace)
    )
    assert file.json()["file"]["name"] == "one.md"  # the file in effect on turn 2


async def test_a_chat_turn_refuses_a_bad_file_like_a_draft(
    client: AsyncClient, workspace: UUID
) -> None:
    workflow_id = await make_workflow(client, workspace)

    response = await client.post(
        "/architect/threads",
        params=at(workspace),
        json={
            "workflow_id": workflow_id,
            "repo": REPO,
            "message": "plan",
            "goal_file": upload("notes.txt"),
            "base": {"workflow_id": workflow_id, "base_version": 1},
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "spec_file_invalid"
