"""Manual and Autonomous modes through the API (9.7): the three refusals, the budget a draft is
given, threads that may be Manual but never Autonomous, the workspace switch, and how a run an
Architect draft started shows up. There is no worker: a test plays its part through the store."""

from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_engine.spec import GraphOp
from agentic_secrets import generate_key_file
from agentic_store import (
    AuditEvent,
    claim_draft,
    finish_draft,
    get_draft,
    launch_draft,
)

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
REPO = "acme/api"
STORED: dict[str, Any] = {
    "spec_version": "0",
    "name": "Docs",
    "root": {
        "type": "sequence",
        "id": "main",
        "steps": [{"type": "agent", "id": "plan", "role": "P", "instructions": "Plan."}],
    },
}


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
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c,
    ):
        yield c


@pytest.fixture
async def workspace(client: AsyncClient) -> UUID:
    created = await client.post("/workspaces", json={"name": f"modes-{uuid4().hex[:8]}"})
    assert created.status_code == 201
    return UUID(created.json()["id"])


def at(workspace: UUID) -> dict[str, str]:
    return {"workspace_id": str(workspace)}


async def allow(client: AsyncClient, workspace: UUID, **more: Any) -> None:
    put = await client.put(
        f"/workspaces/{workspace}/policy", json={"allow_autonomous": True, **more}
    )
    assert put.status_code == 200, put.text


async def ask(client: AsyncClient, workspace: UUID, **body: Any) -> Any:
    body = {
        "goal": "Document every module",
        "repo": REPO,
        "base": {"name": "Docs flow"},
        "mode": "autonomous",
        **body,
    }
    return await client.post("/architect/drafts", params=at(workspace), json=body)


async def drafts_of(client: AsyncClient, workspace: UUID) -> list[Any]:
    return (await client.get("/architect/drafts", params=at(workspace))).json()["items"]


async def stored_workflow(client: AsyncClient, workspace: UUID) -> str:
    workflow_id = f"modes-{uuid4().hex[:8]}"
    created = await client.post(
        "/workflows", params=at(workspace), json={"spec": {**STORED, "id": workflow_id}}
    )
    assert created.status_code == 201, created.text
    return workflow_id


# --- the workspace switch ----------------------------------------------------------------------


async def test_the_switch_is_off_by_default_and_round_trips_with_an_audit_entry(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    before = (await client.get(f"/workspaces/{workspace}/policy")).json()
    assert before["overrides"]["allow_autonomous"] is False

    await allow(client, workspace)
    after = (await client.get(f"/workspaces/{workspace}/policy")).json()
    assert after["overrides"]["allow_autonomous"] is True
    assert after["effective"] == before["effective"]  # a switch, not a limit

    reset = await client.put(f"/workspaces/{workspace}/policy", json={})
    assert reset.json()["overrides"]["allow_autonomous"] is False
    async with sessions() as session:
        audited = list(
            await session.scalars(
                select(AuditEvent)
                .where(AuditEvent.workspace_id == workspace, AuditEvent.action == "policy.updated")
                .order_by(AuditEvent.id)
            )
        )
    after = [cast(dict[str, Any], e.details)["after"] for e in audited]
    assert [a["allow_autonomous"] for a in after] == [True, False]


# --- the three refusals ------------------------------------------------------------------------


async def test_autonomous_is_refused_while_the_workspace_has_not_allowed_it(
    client: AsyncClient, workspace: UUID
) -> None:
    response = await ask(client, workspace, budget_usd=2)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "autonomous_disabled"
    assert await drafts_of(client, workspace) == []


async def test_autonomous_never_edits_a_stored_workflow(
    client: AsyncClient, workspace: UUID
) -> None:
    await allow(client, workspace)
    workflow_id = await stored_workflow(client, workspace)

    response = await ask(client, workspace, base={"workflow_id": workflow_id}, budget_usd=2)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "autonomous_needs_new_base"
    assert await drafts_of(client, workspace) == []


async def test_autonomous_needs_a_budget_from_the_request_or_the_workspace(
    client: AsyncClient, workspace: UUID
) -> None:
    await allow(client, workspace)

    response = await ask(client, workspace)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "autonomous_needs_budget"
    assert await drafts_of(client, workspace) == []


async def test_the_refusals_are_checked_in_order(client: AsyncClient, workspace: UUID) -> None:
    workflow_id = await stored_workflow(client, workspace)

    off = await ask(client, workspace, base={"workflow_id": workflow_id})
    await allow(client, workspace)
    on = await ask(client, workspace, base={"workflow_id": workflow_id})

    assert off.json()["detail"]["code"] == "autonomous_disabled"
    assert on.json()["detail"]["code"] == "autonomous_needs_new_base"


# --- an Autonomous draft -----------------------------------------------------------------------


async def test_an_autonomous_draft_is_stored_with_the_budget_of_the_request(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await allow(client, workspace, budget_usd=5)

    response = await ask(client, workspace, budget_usd=2.5)

    assert response.status_code == 202, response.text
    draft = response.json()
    assert (draft["mode"], draft["budget_usd"], draft["status"]) == ("autonomous", 2.5, "queued")
    assert (draft["launch"], draft["run"]) == (None, None)
    stored = await get_draft(sessions, workspace, UUID(draft["id"]))
    assert stored is not None and stored.budget_usd == Decimal("2.5")


async def test_the_workspace_budget_is_the_default(client: AsyncClient, workspace: UUID) -> None:
    await allow(client, workspace, budget_usd=3)

    response = await ask(client, workspace)

    assert response.status_code == 202, response.text
    assert response.json()["budget_usd"] == 3.0


async def test_an_assisted_draft_has_no_budget_whatever_is_sent(
    client: AsyncClient, workspace: UUID
) -> None:
    response = await ask(client, workspace, mode="assisted", budget_usd=2)

    assert response.status_code == 202, response.text
    assert (response.json()["mode"], response.json()["budget_usd"]) == ("assisted", None)


async def test_a_draft_that_started_a_run_says_so_and_the_run_names_the_draft(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await allow(client, workspace)
    draft = (await ask(client, workspace, budget_usd=2)).json()
    draft_id = UUID(draft["id"])
    assert await claim_draft(sessions, draft_id, "w1", 300) is not None
    await finish_draft(sessions, workspace, draft_id, "w1", status="valid", failure=None, result={})
    ops = TypeAdapter(list[GraphOp]).validate_python(
        [{"op": "setParam", "path": "description", "value": "Docs"}]
    )
    launched = await launch_draft(
        sessions,
        workspace,
        draft_id,
        ops=ops,
        based_on={"template_id": "generate-docs", "parameters": {}},
    )

    view = (await client.get(f"/architect/drafts/{draft_id}", params=at(workspace))).json()
    assert view["launch"] == {"started": True, "reason": None}
    assert view["run"] == {"id": str(launched.run_id)}
    assert view["accepted_workflow_id"] == launched.workflow_id

    run = (await client.get(f"/runs/{launched.run_id}", params=at(workspace))).json()
    assert (run["trigger"], run["architect_draft_id"]) == ("architect", str(draft_id))
    listed = (await client.get("/runs", params=at(workspace))).json()["items"]
    row = next(r for r in listed if r["id"] == str(launched.run_id))
    assert (row["trigger"], row["architect_draft_id"]) == ("architect", str(draft_id))


# --- threads -----------------------------------------------------------------------------------


async def start_thread(client: AsyncClient, workspace: UUID, workflow_id: str, **more: Any) -> Any:
    return await client.post(
        "/architect/threads",
        params=at(workspace),
        json={
            "workflow_id": workflow_id,
            "repo": REPO,
            "message": "What would you change?",
            "base": {"workflow_id": workflow_id, "base_version": 1},
            **more,
        },
    )


async def test_a_thread_is_never_autonomous(client: AsyncClient, workspace: UUID) -> None:
    await allow(client, workspace)
    workflow_id = await stored_workflow(client, workspace)

    response = await start_thread(client, workspace, workflow_id, mode="autonomous")

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "autonomous_disabled"


async def test_a_manual_thread_keeps_its_mode_on_every_turn(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    workflow_id = await stored_workflow(client, workspace)

    first = await start_thread(client, workspace, workflow_id, mode="manual")

    assert first.status_code == 202, first.text
    turn = first.json()
    assert turn["mode"] == "manual"
    thread = (
        await client.get(f"/architect/threads/{turn['thread_id']}", params=at(workspace))
    ).json()
    assert thread["mode"] == "manual"
    claimed = await claim_draft(sessions, UUID(turn["id"]), "w1", 300)
    assert claimed is not None
    await finish_draft(
        sessions, workspace, UUID(turn["id"]), "w1", status="answered", failure=None, result={}
    )
    second = await client.post(
        f"/architect/drafts/{turn['id']}/messages",
        params=at(workspace),
        json={"message": "And now?", "base": {"workflow_id": workflow_id, "base_version": 1}},
    )
    assert second.status_code == 202, second.text
    assert second.json()["mode"] == "manual"
    listed = (
        await client.get("/architect/threads", params={**at(workspace), "workflow_id": workflow_id})
    ).json()["items"]
    assert [t["mode"] for t in listed] == ["manual"]


async def test_a_thread_is_assisted_unless_it_says_otherwise(
    client: AsyncClient, workspace: UUID
) -> None:
    workflow_id = await stored_workflow(client, workspace)

    response = await start_thread(client, workspace, workflow_id)

    assert response.status_code == 202, response.text
    assert response.json()["mode"] == "assisted"
