"""The Architect's chat through the API (9.5): threads, chat turns, decisions, and the audit entry
of a version that holds accepted turns. There is no worker: the tests play its part through the
store (claim, finish), so what they assert is the API's contract and what it stores."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_secrets import generate_key_file
from agentic_store import ARCHITECT_QUEUE, AuditEvent, claim_draft, finish_draft

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
REPO = "acme/api"


def node(node_id: str, **fields: Any) -> dict[str, Any]:
    return {
        "type": "agent",
        "id": node_id,
        "role": "Writer",
        "instructions": "Write.",
        "rationale": f"Why {node_id}.",
        **fields,
    }


def stored(workflow_id: str) -> dict[str, Any]:
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Docs",
        "root": {
            "type": "sequence",
            "id": "main",
            "steps": [
                {"type": "agent", "id": "plan", "role": "P", "instructions": "Plan."},
                {"type": "agent", "id": "ship", "role": "S", "instructions": "Ship."},
            ],
        },
    }


REVIEW: list[Any] = [{"op": "addNode", "node": node("review"), "at": {"after": "plan"}}]
DROP_SHIP: list[Any] = [{"op": "removeNode", "node_id": "ship"}]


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
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    yield client
    await client.aclose()


@pytest.fixture
async def workspace(client: AsyncClient) -> UUID:
    created = await client.post("/workspaces", json={"name": f"chat-{uuid4().hex[:8]}"})
    assert created.status_code == 201
    return UUID(created.json()["id"])


def at(workspace: UUID) -> dict[str, str]:
    return {"workspace_id": str(workspace)}


async def make_workflow(client: AsyncClient, workspace: UUID) -> str:
    workflow_id = f"chat-{uuid4().hex[:8]}"
    created = await client.post(
        "/workflows", params=at(workspace), json={"spec": stored(workflow_id)}
    )
    assert created.status_code == 201, created.text
    return workflow_id


async def play_worker(
    sessions: Sessions,
    workspace: UUID,
    draft_id: str,
    *,
    status: str = "valid",
    ops: list[Any] | None = None,
) -> None:
    claimed = await claim_draft(sessions, UUID(draft_id), "test-worker", 300)
    assert claimed is not None
    ops = ops if ops is not None else []
    result: dict[str, Any] = {
        "status": status,
        "ops": ops,
        "rounds": [{"round": 1, "op_count": len(ops), "valid": True, "issue_codes": []}],
        "usage": {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.02, "models": ["m"]},
        "final_text": "Done.",
    }
    done = await finish_draft(
        sessions,
        workspace,
        UUID(draft_id),
        "test-worker",
        status=status,
        failure=None,
        result=result,
    )
    assert done


async def goal_draft(client: AsyncClient, workspace: UUID, workflow_id: str, **base: Any) -> str:
    response = await client.post(
        "/architect/drafts",
        params=at(workspace),
        json={
            "goal": "Add a review step",
            "repo": REPO,
            "base": {"workflow_id": workflow_id, **base},
        },
    )
    assert response.status_code == 202, response.text
    return response.json()["id"]


async def say(
    client: AsyncClient,
    workspace: UUID,
    draft_id: str,
    workflow_id: str,
    message: str = "add a reviewer",
    **base: Any,
) -> Any:
    return await client.post(
        f"/architect/drafts/{draft_id}/messages",
        params=at(workspace),
        json={
            "message": message,
            "base": {"workflow_id": workflow_id, "base_version": 1, **base},
        },
    )


# --- a draft belongs to a thread ---------------------------------------------------------------


async def test_a_draft_has_a_thread_and_a_kind(client: AsyncClient, workspace: UUID) -> None:
    workflow_id = await make_workflow(client, workspace)

    draft_id = await goal_draft(client, workspace, workflow_id)

    draft = (await client.get(f"/architect/drafts/{draft_id}", params=at(workspace))).json()
    assert draft["kind"] == "goal" and draft["decision"] is None and draft["pending_ops"] is None
    thread = (
        await client.get(f"/architect/threads/{draft['thread_id']}", params=at(workspace))
    ).json()
    assert [t["id"] for t in thread["turns"]] == [draft_id]
    assert thread["workflow_id"] == workflow_id and thread["repo"] == REPO


async def test_a_goal_draft_with_unsaved_edits_keeps_them_and_refuses_bad_ones(
    client: AsyncClient, workspace: UUID
) -> None:
    workflow_id = await make_workflow(client, workspace)

    draft_id = await goal_draft(client, workspace, workflow_id, pending_ops=DROP_SHIP)

    draft = (await client.get(f"/architect/drafts/{draft_id}", params=at(workspace))).json()
    assert draft["pending_ops"] == DROP_SHIP
    bad = await client.post(
        "/architect/drafts",
        params=at(workspace),
        json={
            "goal": "g",
            "repo": REPO,
            "base": {
                "workflow_id": workflow_id,
                "pending_ops": [{"op": "removeNode", "node_id": "ghost"}],
            },
        },
    )
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "pending_ops_invalid"
    blank = await client.post(
        "/architect/drafts",
        params=at(workspace),
        json={"goal": "g", "repo": REPO, "base": {"name": "N", "pending_ops": DROP_SHIP}},
    )
    assert blank.status_code == 422


# --- messages ----------------------------------------------------------------------------------


async def test_a_message_is_a_queued_turn_on_the_thread_with_its_base(
    client: AsyncClient, workspace: UUID, sessions: Sessions, redis: Redis
) -> None:
    workflow_id = await make_workflow(client, workspace)
    first = await goal_draft(client, workspace, workflow_id)
    await play_worker(sessions, workspace, first, ops=REVIEW)

    response = await say(client, workspace, first, workflow_id, pending_ops=DROP_SHIP)

    assert response.status_code == 202, response.text
    turn = response.json()
    assert (turn["kind"], turn["status"], turn["goal"]) == ("message", "queued", "add a reviewer")
    assert turn["pending_ops"] == DROP_SHIP
    assert turn["base"] == {"name": None, "workflow_id": workflow_id, "base_version": 1}
    first_view = (await client.get(f"/architect/drafts/{first}", params=at(workspace))).json()
    assert turn["thread_id"] == first_view["thread_id"]
    assert (turn["provider"], turn["repo"]) == (first_view["provider"], REPO)
    queued: list[Any] = await redis.lrange(ARCHITECT_QUEUE, 0, -1)  # pyright: ignore
    assert turn["id"].encode() in queued


async def test_only_one_turn_runs_at_a_time(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    workflow_id = await make_workflow(client, workspace)
    first = await goal_draft(client, workspace, workflow_id)

    refused = await say(client, workspace, first, workflow_id)  # the goal draft is still queued

    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "turn_in_progress"
    await play_worker(sessions, workspace, first, ops=REVIEW)
    second = await say(client, workspace, first, workflow_id)
    assert second.status_code == 202
    again = await say(client, workspace, first, workflow_id)
    assert again.status_code == 409 and again.json()["detail"]["code"] == "turn_in_progress"
    await play_worker(sessions, workspace, second.json()["id"], status="answered")
    assert (await say(client, workspace, first, workflow_id)).status_code == 202


@pytest.mark.parametrize(
    ("message", "code"),
    [("   ", "message_empty"), ("x" * 4001, "message_too_long")],
)
async def test_a_bad_message_is_a_422_with_its_code(
    client: AsyncClient, workspace: UUID, sessions: Sessions, message: str, code: str
) -> None:
    workflow_id = await make_workflow(client, workspace)
    first = await goal_draft(client, workspace, workflow_id)
    await play_worker(sessions, workspace, first, ops=REVIEW)

    response = await say(client, workspace, first, workflow_id, message)

    assert response.status_code == 422 and response.json()["detail"]["code"] == code


async def test_a_message_on_a_missing_workflow_or_with_bad_unsaved_edits_is_a_422(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    workflow_id = await make_workflow(client, workspace)
    first = await goal_draft(client, workspace, workflow_id)
    await play_worker(sessions, workspace, first, ops=REVIEW)

    ghost = await say(client, workspace, first, "ghost")
    version = await client.post(
        f"/architect/drafts/{first}/messages",
        params=at(workspace),
        json={"message": "hi", "base": {"workflow_id": workflow_id, "base_version": 9}},
    )
    stale = await say(
        client,
        workspace,
        first,
        workflow_id,
        pending_ops=[{"op": "removeNode", "node_id": "ghost"}],
    )
    junk = await say(client, workspace, first, workflow_id, pending_ops=[{"op": "nonsense"}])

    for response, code in (
        (ghost, "workflow_not_found"),
        (version, "workflow_not_found"),
        (stale, "pending_ops_invalid"),
        (junk, "pending_ops_invalid"),
    ):
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == code
    assert "do not apply" in stale.json()["detail"]["message"]


async def test_a_thread_belongs_to_one_workflow(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    mine = await make_workflow(client, workspace)
    other = await make_workflow(client, workspace)
    first = await goal_draft(client, workspace, mine)
    await play_worker(sessions, workspace, first, ops=REVIEW)

    response = await say(client, workspace, first, other)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "thread_other_workflow"


async def test_another_workspaces_draft_and_thread_are_not_found(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    workflow_id = await make_workflow(client, workspace)
    first = await goal_draft(client, workspace, workflow_id)
    await play_worker(sessions, workspace, first, ops=REVIEW)
    thread_id = (await client.get(f"/architect/drafts/{first}", params=at(workspace))).json()[
        "thread_id"
    ]
    stranger = (await client.post("/workspaces", json={"name": f"s-{uuid4().hex[:8]}"})).json()[
        "id"
    ]

    message = await client.post(
        f"/architect/drafts/{first}/messages",
        params={"workspace_id": stranger},
        json={"message": "hi", "base": {"workflow_id": workflow_id, "base_version": 1}},
    )
    thread = await client.get(f"/architect/threads/{thread_id}", params={"workspace_id": stranger})
    decision = await client.post(
        f"/architect/drafts/{first}/decision",
        params={"workspace_id": stranger},
        json={"outcome": "rejected", "changes": []},
    )

    assert (message.status_code, thread.status_code, decision.status_code) == (404, 404, 404)


# --- threads -----------------------------------------------------------------------------------


async def test_a_thread_starts_from_the_canvas_and_is_listed_for_its_workflow(
    client: AsyncClient, workspace: UUID, redis: Redis
) -> None:
    workflow_id = await make_workflow(client, workspace)

    response = await client.post(
        "/architect/threads",
        params=at(workspace),
        json={
            "workflow_id": workflow_id,
            "repo": REPO,
            "message": "why two steps?",
            "base": {"workflow_id": workflow_id, "base_version": 1, "pending_ops": DROP_SHIP},
        },
    )

    assert response.status_code == 202, response.text
    turn = response.json()
    assert (turn["kind"], turn["status"], turn["provider"]) == ("message", "queued", "claude")
    queued: list[Any] = await redis.lrange(ARCHITECT_QUEUE, 0, -1)  # pyright: ignore
    assert turn["id"].encode() in queued
    listed = (
        await client.get("/architect/threads", params={**at(workspace), "workflow_id": workflow_id})
    ).json()["items"]
    assert [(t["id"], t["turns"], t["first_message"]) for t in listed] == [
        (turn["thread_id"], 1, "why two steps?")
    ]
    thread = (
        await client.get(f"/architect/threads/{turn['thread_id']}", params=at(workspace))
    ).json()
    assert thread["workflow_id"] == workflow_id and [t["id"] for t in thread["turns"]] == [
        turn["id"]
    ]


async def test_a_thread_checks_the_repo_the_provider_and_the_workflow(
    client: AsyncClient, workspace: UUID
) -> None:
    workflow_id = await make_workflow(client, workspace)
    base = {"workflow_id": workflow_id, "base_version": 1}

    async def start(**more: Any) -> Any:
        body = {"workflow_id": workflow_id, "repo": REPO, "message": "hi", "base": base, **more}
        return await client.post("/architect/threads", params=at(workspace), json=body)

    repo = await start(repo="not a repo")
    copilot = await start(provider="copilot")
    ghost = await start(workflow_id="ghost", base={"workflow_id": "ghost", "base_version": 1})
    empty = await start(message=" ")
    different = await start(base={"workflow_id": "other", "base_version": 1})

    assert repo.json()["detail"]["code"] == "repo_invalid"
    assert copilot.json()["detail"]["code"] == "copilot_connection_required"
    assert ghost.json()["detail"]["code"] == "workflow_not_found"
    assert empty.json()["detail"]["code"] == "message_empty"
    assert different.status_code == 422
    listed = (
        await client.get("/architect/threads", params={**at(workspace), "workflow_id": workflow_id})
    ).json()["items"]
    assert listed == []  # no refused request left a thread behind


async def test_accepting_a_goal_draft_binds_its_thread_to_the_workflow_it_made(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    created = await client.post(
        "/architect/drafts",
        params=at(workspace),
        json={"goal": "Docs", "repo": REPO, "base": {"name": "Bound flow"}},
    )
    draft_id = created.json()["id"]
    await play_worker(
        sessions,
        workspace,
        draft_id,
        ops=[
            {"op": "addNode", "node": node("write"), "at": {"after": "agent_1"}},
            {"op": "removeNode", "node_id": "agent_1"},
        ],
    )

    accepted = await client.post(
        f"/architect/drafts/{draft_id}/accept", params=at(workspace), json={}
    )

    assert accepted.status_code == 201, accepted.text
    thread = (
        await client.get(f"/architect/threads/{created.json()['thread_id']}", params=at(workspace))
    ).json()
    assert thread["workflow_id"] == "bound-flow"
    follow = await say(client, workspace, draft_id, "bound-flow", "and a reviewer?")
    assert follow.status_code == 202, follow.text
    assert follow.json()["thread_id"] == created.json()["thread_id"]
    await play_worker(sessions, workspace, follow.json()["id"], status="answered")
    elsewhere = await say(client, workspace, draft_id, await make_workflow(client, workspace))
    assert elsewhere.status_code == 409
    assert elsewhere.json()["detail"]["code"] == "thread_other_workflow"


async def test_accepting_a_goal_draft_made_on_unsaved_edits_stores_them_first(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    workflow_id = await make_workflow(client, workspace)
    draft_id = await goal_draft(client, workspace, workflow_id, pending_ops=DROP_SHIP)
    await play_worker(sessions, workspace, draft_id, ops=REVIEW)

    accepted = await client.post(
        f"/architect/drafts/{draft_id}/accept", params=at(workspace), json={}
    )

    assert accepted.status_code == 201, accepted.text
    version = (await client.get(f"/workflows/{workflow_id}", params=at(workspace))).json()
    assert version["ops"] == [*DROP_SHIP, *REVIEW]


async def test_a_chat_turn_is_not_accepted_as_a_workflow(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    workflow_id = await make_workflow(client, workspace)
    first = await goal_draft(client, workspace, workflow_id)
    await play_worker(sessions, workspace, first, ops=REVIEW)
    turn = (await say(client, workspace, first, workflow_id)).json()["id"]
    await play_worker(sessions, workspace, turn, ops=REVIEW)

    response = await client.post(f"/architect/drafts/{turn}/accept", params=at(workspace), json={})

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "draft_not_valid"


# --- decisions ---------------------------------------------------------------------------------

PARTIAL = {
    "outcome": "partial",
    "changes": [
        {"id": "add:review", "accepted": True},
        {"id": "remove:ship", "accepted": False},
    ],
}


async def decide(client: AsyncClient, workspace: UUID, draft_id: str, body: Any) -> Any:
    return await client.post(
        f"/architect/drafts/{draft_id}/decision", params=at(workspace), json=body
    )


async def test_a_decision_is_recorded_once_and_read_back_with_the_thread(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    workflow_id = await make_workflow(client, workspace)
    first = await goal_draft(client, workspace, workflow_id)
    await play_worker(sessions, workspace, first, ops=REVIEW)

    recorded = await decide(client, workspace, first, PARTIAL)
    again = await decide(client, workspace, first, PARTIAL)

    assert recorded.status_code == 204 and recorded.content == b""
    assert again.status_code == 409 and again.json()["detail"]["code"] == "decision_recorded"
    view = (await client.get(f"/architect/drafts/{first}", params=at(workspace))).json()
    assert view["decision"]["outcome"] == "partial"
    assert view["decision"]["changes"] == PARTIAL["changes"]
    assert view["decision"]["decided_at"] is not None


async def test_a_turn_with_no_proposal_has_nothing_to_decide(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    workflow_id = await make_workflow(client, workspace)
    first = await goal_draft(client, workspace, workflow_id)
    await play_worker(sessions, workspace, first, status="answered", ops=[])
    running = (await say(client, workspace, first, workflow_id)).json()["id"]

    answered = await decide(client, workspace, first, {"outcome": "rejected", "changes": []})
    queued = await decide(client, workspace, running, {"outcome": "rejected", "changes": []})

    assert answered.status_code == 409 and answered.json()["detail"]["code"] == "no_proposal"
    assert queued.status_code == 409 and queued.json()["detail"]["code"] == "no_proposal"


@pytest.mark.parametrize(
    "body",
    [
        {"outcome": "rejected", "changes": [{"id": "add:x", "accepted": True}]},
        {"outcome": "accepted", "changes": [{"id": "add:x", "accepted": False}]},
        {"outcome": "partial", "changes": [{"id": "add:x", "accepted": True}]},
        {"outcome": "maybe", "changes": []},
    ],
)
async def test_an_inconsistent_decision_is_a_422(
    client: AsyncClient, workspace: UUID, sessions: Sessions, body: Any
) -> None:
    workflow_id = await make_workflow(client, workspace)
    first = await goal_draft(client, workspace, workflow_id)
    await play_worker(sessions, workspace, first, ops=REVIEW)

    assert (await decide(client, workspace, first, body)).status_code == 422


# --- PATCH with architect_turns ----------------------------------------------------------------


async def test_a_version_saved_with_accepted_turns_names_them_in_the_audit_entry(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    workflow_id = await make_workflow(client, workspace)
    first = await goal_draft(client, workspace, workflow_id)
    await play_worker(sessions, workspace, first, ops=REVIEW)
    turn = (await say(client, workspace, first, workflow_id)).json()["id"]
    await play_worker(sessions, workspace, turn, ops=REVIEW)

    patched = await client.patch(
        f"/workflows/{workflow_id}",
        params=at(workspace),
        json={"base_version": 1, "ops": REVIEW, "architect_turns": [turn]},
    )

    assert patched.status_code == 201, patched.text
    async with sessions() as session:
        rows = list(
            await session.scalars(
                select(AuditEvent).where(
                    AuditEvent.workspace_id == workspace, AuditEvent.action == "workflow.updated"
                )
            )
        )
    assert [r.details["architect_turns"] for r in rows] == [[turn]]


async def test_an_unknown_turn_stores_nothing(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    workflow_id = await make_workflow(client, workspace)
    stranger = (await client.post("/workspaces", json={"name": f"s-{uuid4().hex[:8]}"})).json()[
        "id"
    ]
    other = await client.post(
        "/architect/drafts",
        params={"workspace_id": stranger},
        json={"goal": "g", "repo": REPO, "base": {"name": "Theirs"}},
    )

    for turn in (str(uuid4()), other.json()["id"]):
        refused = await client.patch(
            f"/workflows/{workflow_id}",
            params=at(workspace),
            json={"base_version": 1, "ops": REVIEW, "architect_turns": [turn]},
        )
        assert refused.status_code == 422
        assert refused.json()["detail"]["code"] == "unknown_turn"
    latest = (await client.get(f"/workflows/{workflow_id}", params=at(workspace))).json()
    assert latest["version"] == 1
