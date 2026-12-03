"""The Architect's drafts through the API (9.4): asking for one, reading it, cancelling it and
accepting it as a workflow. There is no worker here: the tests play its part through the store
(claim, finish), so what they assert is the API's contract and what it stores."""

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
from agentic_github import FakeGithubUserAuth
from agentic_secrets import generate_key_file
from agentic_store import (
    ARCHITECT_QUEUE,
    AuditEvent,
    ProviderSettings,
    append_draft_event,
    claim_draft,
    finish_draft,
    mark_github_user_needs_attention,
    put_provider_settings,
)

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


# On a blank base: the starter `agent_1` is replaced by one explained step.
BLANK_OPS: list[Any] = [
    {"op": "addNode", "node": node("write"), "at": {"after": "agent_1"}},
    {"op": "removeNode", "node_id": "agent_1"},
]
STORED: dict[str, Any] = {
    "spec_version": "0",
    "id": "docs",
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
EDIT_OPS: list[Any] = [{"op": "addNode", "node": node("review"), "at": {"after": "plan"}}]


@pytest.fixture
def github_user() -> FakeGithubUserAuth:
    return FakeGithubUserAuth("http://test")


@pytest.fixture
async def client(
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    github_user: FakeGithubUserAuth,
    sessions: Sessions,
) -> AsyncIterator[AsyncClient]:
    master_key = tmp_path / "master.key"
    generate_key_file(master_key)
    app = create_app(
        Settings(database_url=postgres_url, redis_url=redis_url, master_key_file=master_key)
    )
    app.state.github_user = github_user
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
    created = await client.post("/workspaces", json={"name": f"ad-{uuid4().hex[:8]}"})
    assert created.status_code == 201
    return UUID(created.json()["id"])


async def connect(client: AsyncClient, github_user: FakeGithubUserAuth, workspace: UUID) -> str:
    started = await client.post(f"/workspaces/{workspace}/connections/github-user/authorize")
    callback = await client.get(started.json()["authorize_url"].removeprefix("http://test"))
    assert "github_user=connected" in callback.headers["location"]
    listed = (await client.get(f"/workspaces/{workspace}/github-user")).json()["connections"]
    return next(c["id"] for c in listed if c["login"] == github_user.login)


async def ask(client: AsyncClient, workspace: UUID, **body: Any) -> Any:
    body = {"goal": "Document the public API", "repo": REPO, "base": {"name": "Docs flow"}, **body}
    return await client.post(
        "/architect/drafts", params={"workspace_id": str(workspace)}, json=body
    )


async def asked(client: AsyncClient, workspace: UUID, **body: Any) -> str:
    response = await ask(client, workspace, **body)
    assert response.status_code == 202, response.text
    return response.json()["id"]


async def finish(
    sessions: Sessions,
    workspace: UUID,
    draft_id: str,
    ops: list[Any],
    status: str = "valid",
    failure: str | None = None,
    **extra: Any,
) -> None:
    """Play the worker: claim the draft and end it with `ops` as its result (and `extra`)."""
    claimed = await claim_draft(sessions, UUID(draft_id), "test-worker", 300)
    assert claimed is not None
    result: dict[str, Any] = {
        "status": status,
        "ops": ops,
        "rounds": [{"round": 1, "op_count": len(ops), "valid": True, "issue_codes": []}],
        "usage": {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.02, "models": ["m"]},
        "final_text": "Done.",
        **extra,
    }
    done = await finish_draft(
        sessions,
        workspace,
        UUID(draft_id),
        "test-worker",
        status=status,
        failure=failure,
        result=result,
    )
    assert done


def at(workspace: UUID) -> dict[str, str]:
    return {"workspace_id": str(workspace)}


async def get(client: AsyncClient, workspace: UUID, draft_id: str) -> dict[str, Any]:
    response = await client.get(f"/architect/drafts/{draft_id}", params=at(workspace))
    assert response.status_code == 200
    return response.json()


async def accept(client: AsyncClient, workspace: UUID, draft_id: str, **body: Any) -> Any:
    return await client.post(
        f"/architect/drafts/{draft_id}/accept", params=at(workspace), json=body
    )


# --- asking ------------------------------------------------------------------------------------


async def test_asking_for_a_draft_is_accepted_queued_and_announced(
    client: AsyncClient, workspace: UUID, redis: Redis
) -> None:
    response = await ask(client, workspace)

    assert response.status_code == 202
    draft = response.json()
    assert (draft["status"], draft["mode"], draft["provider"]) == ("queued", "assisted", "claude")
    assert (draft["goal"], draft["repo"]) == ("Document the public API", REPO)
    assert draft["base"] == {"name": "Docs flow", "workflow_id": None, "base_version": None}
    assert draft["rounds"] == [] and draft["spec"] is None and draft["started_at"] is None
    queued: list[Any] = await redis.lrange(ARCHITECT_QUEUE, 0, -1)  # pyright: ignore
    assert draft["id"].encode() in queued


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"goal": "   "}, "goal_empty"),
        ({"goal": "x" * 4001}, "goal_too_long"),
        ({"repo": "not a repo"}, "repo_invalid"),
        ({"base": {"workflow_id": "ghost"}}, "workflow_not_found"),
        ({"provider": "copilot"}, "copilot_connection_required"),
        (
            {"provider": "copilot", "copilot_connection_id": str(uuid4())},
            "copilot_connection_not_found",
        ),
    ],
)
async def test_a_bad_request_is_a_422_with_its_code(
    client: AsyncClient, workspace: UUID, body: dict[str, Any], code: str
) -> None:
    response = await ask(client, workspace, **body)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == code


async def test_a_goal_of_the_longest_size_is_accepted(client: AsyncClient, workspace: UUID) -> None:
    assert (await ask(client, workspace, goal="x" * 4000)).status_code == 202


async def test_an_unknown_version_of_a_stored_workflow_is_a_422(
    client: AsyncClient, workspace: UUID
) -> None:
    await client.post("/workflows", params=at(workspace), json={"spec": STORED})

    response = await ask(client, workspace, base={"workflow_id": "docs", "base_version": 9})

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "workflow_not_found"
    assert "version 9" in response.json()["detail"]["message"]


async def test_a_base_must_be_a_name_or_a_workflow_not_both(
    client: AsyncClient, workspace: UUID
) -> None:
    both = await ask(client, workspace, base={"name": "x", "workflow_id": "docs"})
    neither = await ask(client, workspace, base={})

    assert both.status_code == neither.status_code == 422


async def test_an_edit_base_is_fixed_at_the_version_it_had_when_asked(
    client: AsyncClient, workspace: UUID
) -> None:
    await client.post("/workflows", params=at(workspace), json={"spec": STORED})
    patched = await client.patch(
        "/workflows/docs",
        params=at(workspace),
        json={"base_version": 1, "ops": [{"op": "removeNode", "node_id": "ship"}]},
    )
    assert patched.status_code == 201

    latest = await ask(client, workspace, base={"workflow_id": "docs"})
    pinned = await ask(client, workspace, base={"workflow_id": "docs", "base_version": 1})

    assert latest.json()["base"]["base_version"] == 2
    assert pinned.json()["base"]["base_version"] == 1


async def test_the_provider_is_the_workspaces_default_when_unset_and_copilot_needs_a_connection(
    client: AsyncClient,
    workspace: UUID,
    sessions: Sessions,
    github_user: FakeGithubUserAuth,
) -> None:
    await put_provider_settings(sessions, workspace, ProviderSettings(default_provider="copilot"))
    refused = await ask(client, workspace)
    connection = await connect(client, github_user, workspace)

    accepted = await ask(client, workspace, copilot_connection_id=connection)

    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "copilot_connection_required"
    assert accepted.status_code == 202
    assert (accepted.json()["provider"], accepted.json()["copilot_connection_id"]) == (
        "copilot",
        connection,
    )


async def test_an_explicit_provider_beats_the_workspaces_default(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await put_provider_settings(sessions, workspace, ProviderSettings(default_provider="copilot"))

    response = await ask(client, workspace, provider="claude")

    assert response.status_code == 202
    assert response.json()["provider"] == "claude"


async def test_a_connection_that_needs_attention_is_a_409(
    client: AsyncClient,
    workspace: UUID,
    sessions: Sessions,
    github_user: FakeGithubUserAuth,
) -> None:
    connection = await connect(client, github_user, workspace)
    await mark_github_user_needs_attention(sessions, workspace, UUID(connection), "invalid_grant")

    response = await ask(client, workspace, provider="copilot", copilot_connection_id=connection)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "copilot_needs_attention"


# --- reading -----------------------------------------------------------------------------------


async def test_another_workspaces_draft_is_not_found(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    other = (await client.post("/workspaces", json={"name": f"ad-{uuid4().hex[:8]}"})).json()["id"]
    draft_id = await asked(client, workspace)
    theirs = {"workspace_id": other}

    responses = [
        await client.get(f"/architect/drafts/{draft_id}", params=theirs),
        await client.get(f"/architect/drafts/{draft_id}/events", params=theirs),
        await client.post(f"/architect/drafts/{draft_id}/cancel", params=theirs),
        await client.post(f"/architect/drafts/{draft_id}/accept", params=theirs, json={}),
    ]

    assert [r.status_code for r in responses] == [404, 404, 404, 404]
    listed = await client.get("/architect/drafts", params=theirs)
    assert listed.json() == {"items": [], "next_cursor": None}


async def test_the_list_is_newest_first_with_a_cursor(client: AsyncClient, workspace: UUID) -> None:
    ids = [await asked(client, workspace, goal=f"goal {i}") for i in range(3)]

    first = (await client.get("/architect/drafts", params={**at(workspace), "limit": 2})).json()
    second = (
        await client.get(
            "/architect/drafts",
            params={**at(workspace), "limit": 2, "cursor": first["next_cursor"]},
        )
    ).json()

    assert [d["id"] for d in first["items"] + second["items"]] == list(reversed(ids))
    assert first["next_cursor"] is not None and second["next_cursor"] is None
    row = first["items"][0]
    assert set(row) >= {"goal", "repo", "status", "cost_usd", "created_at", "accepted_version"}
    bad = await client.get("/architect/drafts", params={**at(workspace), "cursor": "nope"})
    assert bad.status_code == 422


async def test_a_finished_draft_reads_back_with_its_rounds_cost_and_ops(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace)
    await finish(sessions, workspace, draft_id, BLANK_OPS)

    draft = await get(client, workspace, draft_id)

    assert draft["status"] == "valid" and draft["ops"] == BLANK_OPS
    assert [r["round"] for r in draft["rounds"]] == [1]
    assert draft["usage"]["cost_usd"] == 0.02 and draft["final_text"] == "Done."
    assert draft["active_ms"] is not None and draft["finished_at"] is not None
    listed = (await client.get("/architect/drafts", params=at(workspace))).json()["items"][0]
    assert (listed["status"], listed["rounds"], listed["cost_usd"]) == ("valid", 1, 0.02)


async def test_the_events_come_in_order_and_after_a_seq(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace)
    claimed = await claim_draft(sessions, UUID(draft_id), "w", 300)
    assert claimed is not None
    for n in range(3):
        await append_draft_event(
            sessions, workspace, UUID(draft_id), "w", "message", {"type": "message", "n": n}
        )

    everything = (
        await client.get(f"/architect/drafts/{draft_id}/events", params=at(workspace))
    ).json()
    later = (
        await client.get(
            f"/architect/drafts/{draft_id}/events", params={**at(workspace), "after_seq": 2}
        )
    ).json()

    assert [e["seq"] for e in everything["items"]] == [1, 2, 3]
    assert [e["seq"] for e in later["items"]] == [3]
    assert everything["items"][0]["payload"] == {"type": "message", "n": 0}


# --- cancel ------------------------------------------------------------------------------------


async def test_cancel_is_accepted_while_the_draft_is_live_and_a_409_once_it_finished(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace)

    first = await client.post(f"/architect/drafts/{draft_id}/cancel", params=at(workspace))
    again = await client.post(f"/architect/drafts/{draft_id}/cancel", params=at(workspace))

    assert (first.status_code, first.json()["status"]) == (202, "queued")
    assert again.status_code == 202
    assert (await get(client, workspace, draft_id))["cancel_requested"] is True

    await finish(sessions, workspace, draft_id, [], status="failed", failure="cancelled")
    late = await client.post(f"/architect/drafts/{draft_id}/cancel", params=at(workspace))
    assert late.status_code == 409
    assert late.json()["detail"]["code"] == "draft_finished"


# --- accept ------------------------------------------------------------------------------------


async def test_accepting_a_new_draft_stores_a_version_with_its_ops_that_validates_and_runs(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace)
    await finish(sessions, workspace, draft_id, BLANK_OPS)

    response = await accept(client, workspace, draft_id, name="Docs flow")

    assert response.status_code == 201, response.text
    accepted = response.json()
    assert accepted == {"workflow_id": "docs-flow", "version": 2}
    stored = (await client.get("/workflows/docs-flow", params=at(workspace))).json()
    assert (stored["version"], stored["base_version"], stored["ops"]) == (2, 1, BLANK_OPS)
    assert [s["id"] for s in stored["spec"]["root"]["steps"]] == ["write"]
    assert stored["spec"]["root"]["steps"][0]["rationale"] == "Why write."
    assert stored["issues"] == []
    validated = await client.post(
        "/workflows/docs-flow/validate",
        json={"workflow": stored["spec"], "workspace_id": str(workspace)},
    )
    assert validated.json()["valid"] is True
    started = await client.post(
        "/runs",
        json={
            "stored_workflow": {"id": "docs-flow"},
            "workspace_id": str(workspace),
            "input": "go",
        },
    )
    assert started.status_code == 202
    draft = await get(client, workspace, draft_id)
    assert (draft["accepted_workflow_id"], draft["accepted_version"]) == ("docs-flow", 2)
    assert draft["accepted_at"] is not None


async def test_the_accepted_workflow_is_called_what_the_person_named_it(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace, base={"name": "First name"})
    await finish(sessions, workspace, draft_id, BLANK_OPS)

    response = await accept(client, workspace, draft_id, name="Better name")

    assert response.json()["workflow_id"] == "better-name"
    stored = (await client.get("/workflows/better-name", params=at(workspace))).json()
    assert stored["spec"]["name"] == "Better name"


async def test_accepting_an_edit_applies_the_ops_to_the_base_version(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await client.post("/workflows", params=at(workspace), json={"spec": STORED})
    draft_id = await asked(client, workspace, base={"workflow_id": "docs"})
    await finish(sessions, workspace, draft_id, EDIT_OPS)

    response = await accept(client, workspace, draft_id)

    assert response.status_code == 201
    assert response.json() == {"workflow_id": "docs", "version": 2}
    stored = (await client.get("/workflows/docs", params=at(workspace))).json()
    assert (stored["base_version"], stored["ops"]) == (1, EDIT_OPS)
    ids = [s["id"] for s in stored["spec"]["root"]["steps"]]
    assert ids == ["plan", "review", "ship"]


async def test_accept_and_patch_give_the_same_spec(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace, base={"name": "Via accept"})
    await finish(sessions, workspace, draft_id, BLANK_OPS)
    await accept(client, workspace, draft_id)
    await client.post("/workflows", params=at(workspace), json={"blank": {"name": "Via patch"}})
    patched = await client.patch(
        "/workflows/via-patch", params=at(workspace), json={"base_version": 1, "ops": BLANK_OPS}
    )
    assert patched.status_code == 201

    by_accept = (await client.get("/workflows/via-accept", params=at(workspace))).json()
    by_patch = (await client.get("/workflows/via-patch", params=at(workspace))).json()

    assert by_accept["spec"]["root"] == by_patch["spec"]["root"]
    assert by_accept["ops"] == by_patch["ops"]


async def test_the_audit_entries_name_the_draft(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace)
    await finish(sessions, workspace, draft_id, BLANK_OPS)
    await accept(client, workspace, draft_id)

    async with sessions() as session:
        rows = list(
            await session.scalars(
                select(AuditEvent).where(
                    AuditEvent.workspace_id == workspace,
                    AuditEvent.action.in_(["workflow.created", "workflow.updated"]),
                )
            )
        )

    assert sorted(r.action for r in rows) == ["workflow.created", "workflow.updated"]
    assert all(r.details["draft_id"] == draft_id for r in rows)


async def test_a_draft_that_is_not_valid_is_not_accepted(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    queued = await asked(client, workspace)
    invalid = await asked(client, workspace)
    await finish(sessions, workspace, invalid, BLANK_OPS, status="invalid")

    for draft_id in (queued, invalid):
        response = await accept(client, workspace, draft_id)
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "draft_not_valid"


async def test_a_draft_is_accepted_once(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace)
    await finish(sessions, workspace, draft_id, BLANK_OPS)
    assert (await accept(client, workspace, draft_id)).status_code == 201

    again = await accept(client, workspace, draft_id, name="Another")

    assert again.status_code == 409
    detail = again.json()["detail"]
    assert (detail["code"], detail["workflow_id"], detail["version"]) == (
        "draft_already_accepted",
        "docs-flow",
        2,
    )
    other = await client.get("/workflows/another", params=at(workspace))
    assert other.status_code == 404


async def test_a_stale_base_is_a_409_and_nothing_is_stored(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await client.post("/workflows", params=at(workspace), json={"spec": STORED})
    draft_id = await asked(client, workspace, base={"workflow_id": "docs"})
    await finish(sessions, workspace, draft_id, EDIT_OPS)
    moved = await client.patch(
        "/workflows/docs",
        params=at(workspace),
        json={
            "base_version": 1,
            "ops": [{"op": "setParam", "node_id": "plan", "path": "role", "value": "X"}],
        },
    )
    assert moved.status_code == 201

    response = await accept(client, workspace, draft_id)

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert (detail["code"], detail["latest_version"]) == ("version_conflict", 2)
    assert (await get(client, workspace, draft_id))["accepted_workflow_id"] is None
    versions = (await client.get("/workflows/docs/versions", params=at(workspace))).json()
    assert [v["version"] for v in versions["items"]] == [2, 1]


async def test_a_draft_that_no_longer_validates_is_a_409_with_its_issues(
    client: AsyncClient,
    workspace: UUID,
    sessions: Sessions,
    github_user: FakeGithubUserAuth,
) -> None:
    # The draft puts an agent on Copilot; the person's connection is gone by the time it is
    # accepted, so the ops no longer validate.
    connection = await connect(client, github_user, workspace)
    draft_id = await asked(client, workspace)
    ops = [
        {"op": "addNode", "node": node("write", provider="copilot"), "at": {"after": "agent_1"}},
        {"op": "removeNode", "node_id": "agent_1"},
    ]
    await finish(sessions, workspace, draft_id, ops)
    removed = await client.delete(f"/workspaces/{workspace}/github-user/{connection}")
    assert removed.status_code in (200, 204)

    response = await accept(client, workspace, draft_id)

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "draft_no_longer_valid"
    assert [i["code"] for i in detail["issues"]] == ["copilot_connection_required"]
    assert (await get(client, workspace, draft_id))["accepted_workflow_id"] is None


async def test_a_draft_whose_node_has_no_rationale_is_not_accepted(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace)
    bare = {"type": "agent", "id": "write", "role": "W", "instructions": "Write."}
    ops = [
        {"op": "addNode", "node": bare, "at": {"after": "agent_1"}},
        {"op": "removeNode", "node_id": "agent_1"},
    ]
    await finish(sessions, workspace, draft_id, ops)

    response = await accept(client, workspace, draft_id)

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert [i["code"] for i in detail["issues"]] == ["missing_rationale"]


async def test_a_taken_workflow_id_is_a_409_and_a_new_name_works(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await client.post("/workflows", params=at(workspace), json={"blank": {"name": "Docs flow"}})
    draft_id = await asked(client, workspace)
    await finish(sessions, workspace, draft_id, BLANK_OPS)

    taken = await accept(client, workspace, draft_id)
    renamed = await accept(client, workspace, draft_id, name="Docs flow two")

    assert taken.status_code == 409
    assert taken.json()["detail"]["code"] == "workflow_exists"
    assert renamed.status_code == 201
    assert renamed.json()["workflow_id"] == "docs-flow-two"


# --- from a template, with an estimate (9.6) ----------------------------------------------------

ESTIMATE: dict[str, Any] = {
    "agents": {"min": 2, "max": 5},
    "cost_usd": {"low": 0.4, "high": 0.9},
    "active_ms": {"low": 60000, "high": 180000},
    "basis": "past_runs",
    "runs_used": 7,
    "based_on": "generate-docs",
    "unpriced_nodes": [],
    "estimator_version": 1,
}


def template_ops() -> list[Any]:
    """The ops of a draft from Generate docs: a rationale on each of the template's nodes."""
    from agentic_engine.templates import get_template
    from agentic_engine.templates.search import template_outline

    template = get_template("generate-docs")
    assert template is not None
    return [
        {"op": "setParam", "node_id": n.id, "path": "rationale", "value": f"Why {n.id}."}
        for n in template_outline(template)
    ]


async def test_the_view_of_a_draft_from_a_template_has_what_it_is_based_on_and_its_estimate(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace)
    await finish(
        sessions,
        workspace,
        draft_id,
        template_ops(),
        based_on={"template_id": "generate-docs", "parameters": {}},
        estimate=ESTIMATE,
    )

    view = await get(client, workspace, draft_id)

    assert view["based_on"] == {
        "template_id": "generate-docs",
        "template_name": "Generate docs",
        "parameters": {},
        "workflow": None,
    }
    assert view["estimate"] == ESTIMATE
    assert view["estimate_before"] is None and view["estimate_error"] is None


async def test_a_draft_with_no_template_or_estimate_has_nulls_and_a_failed_estimate_says_so(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    plain = await asked(client, workspace)
    await finish(sessions, workspace, plain, BLANK_OPS, estimate_error="estimate_failed")

    view = await get(client, workspace, plain)

    assert view["based_on"] is None and view["estimate"] is None
    assert view["estimate_error"] == "estimate_failed"


async def test_an_estimate_before_is_carried_for_a_draft_on_a_stored_workflow(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await client.post("/workflows", params=at(workspace), json={"spec": STORED})
    draft_id = await asked(client, workspace, base={"workflow_id": "docs"})
    before = {**ESTIMATE, "agents": {"min": 2, "max": 2}}
    await finish(sessions, workspace, draft_id, EDIT_OPS, estimate=ESTIMATE, estimate_before=before)

    view = await get(client, workspace, draft_id)

    assert view["estimate_before"] == before and view["estimate"] == ESTIMATE


async def test_accepting_a_draft_from_a_template_stores_its_spec_then_the_ops(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace)
    ops = template_ops()
    await finish(
        sessions,
        workspace,
        draft_id,
        ops,
        based_on={"template_id": "generate-docs", "parameters": {}},
    )

    response = await accept(client, workspace, draft_id, name="Docs flow")

    assert response.status_code == 201, response.text
    assert response.json() == {"workflow_id": "docs-flow", "version": 2}
    first = (
        await client.get("/workflows/docs-flow", params={**at(workspace), "version": 1})
    ).json()
    latest = (await client.get("/workflows/docs-flow", params=at(workspace))).json()
    from agentic_engine.templates import get_template

    template = get_template("generate-docs")
    assert template is not None
    # Version 1 is the template's spec under the new workflow's id and name; version 2 the ops.
    assert first["spec"]["root"]["id"] == template.build_spec({}).root.id
    assert first["spec"]["name"] == "Docs flow" and first["spec"]["id"] == "docs-flow"
    assert (latest["version"], latest["base_version"], latest["ops"]) == (2, 1, ops)
    assert latest["spec"]["root"]["rationale"] == f"Why {latest['spec']['root']['id']}."
    assert latest["issues"] == []
    async with sessions() as session:
        rows = list(
            await session.scalars(
                select(AuditEvent).where(
                    AuditEvent.workspace_id == workspace,
                    AuditEvent.action.in_(["workflow.created", "workflow.updated"]),
                )
            )
        )
    # The same audit entries as a blank base, each naming the draft.
    assert sorted(r.action for r in rows) == ["workflow.created", "workflow.updated"]
    assert all(r.details["draft_id"] == draft_id for r in rows)


async def test_a_draft_whose_template_no_longer_builds_is_a_409(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    draft_id = await asked(client, workspace)
    await finish(
        sessions,
        workspace,
        draft_id,
        template_ops(),
        based_on={"template_id": "generate-docs", "parameters": {"no_such_option": 1}},
    )
    gone = await asked(client, workspace)
    await finish(
        sessions,
        workspace,
        gone,
        template_ops(),
        based_on={"template_id": "removed-template", "parameters": {}},
    )

    for id_ in (draft_id, gone):
        response = await accept(client, workspace, id_)
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "draft_no_longer_valid"
        assert (await get(client, workspace, id_))["accepted_workflow_id"] is None


# --- from a workspace template (9.9) -----------------------------------------------------------


def explain_ops(*node_ids: str) -> list[Any]:
    return [
        {"op": "setParam", "node_id": i, "path": "rationale", "value": f"Why {i}."}
        for i in node_ids
    ]


async def workspace_based_on(
    client: AsyncClient, workspace: UUID, workflow_id: str = "docs", version: int = 1
) -> dict[str, Any]:
    spec = {**STORED, "id": workflow_id}
    stored = await client.post("/workflows", params=at(workspace), json={"spec": spec})
    assert stored.status_code == 201, stored.text
    return {
        "template_id": f"workspace:{workflow_id}",
        "parameters": {},
        "template_name": "Docs",
        "workflow": {"id": workflow_id, "version": version},
    }


async def test_accepting_a_draft_from_a_workspace_template_starts_at_that_versions_spec(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    based_on = await workspace_based_on(client, workspace)
    # The workflow moves on after the template's version: the draft still starts from version 1.
    newer = {**STORED, "name": "Docs, newer"}
    await client.put("/workflows/docs", params=at(workspace), json={"spec": newer})
    draft_id = await asked(client, workspace)
    await finish(
        sessions,
        workspace,
        draft_id,
        explain_ops("main", "plan", "ship"),
        based_on=based_on,
    )

    view = await get(client, workspace, draft_id)
    response = await accept(client, workspace, draft_id, name="Docs copy")

    assert view["based_on"]["workflow"] == {"id": "docs", "version": 1}
    assert response.status_code == 201, response.text
    assert response.json() == {"workflow_id": "docs-copy", "version": 2}
    first = (
        await client.get("/workflows/docs-copy", params={**at(workspace), "version": 1})
    ).json()
    assert first["spec"]["name"] == "Docs copy" and first["spec"]["id"] == "docs-copy"
    assert [s["id"] for s in first["spec"]["root"]["steps"]] == ["plan", "ship"]


async def test_a_workspace_template_that_is_no_longer_offered_still_accepts(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    """The draft records the version it was made from: withdrawing or hiding the template later
    does not break it."""
    based_on = await workspace_based_on(client, workspace)
    await client.post(
        "/workspace-templates/docs/hide", params=at(workspace), json={"version": 1}
    )  # a 404 here is fine: it was never offered
    draft_id = await asked(client, workspace)
    await finish(
        sessions, workspace, draft_id, explain_ops("main", "plan", "ship"), based_on=based_on
    )

    response = await accept(client, workspace, draft_id, name="Docs copy")

    assert response.status_code == 201, response.text


async def test_a_draft_whose_workspace_template_is_gone_is_a_409(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await workspace_based_on(client, workspace)
    missing_workflow = {
        "template_id": "workspace:nope",
        "parameters": {},
        "template_name": "Nope",
        "workflow": {"id": "nope", "version": 1},
    }
    missing_version = {**missing_workflow, "template_id": "workspace:docs"}
    missing_version["workflow"] = {"id": "docs", "version": 9}

    for based_on in (missing_workflow, missing_version):
        draft_id = await asked(client, workspace)
        await finish(sessions, workspace, draft_id, explain_ops("main"), based_on=based_on)
        response = await accept(client, workspace, draft_id)
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "draft_no_longer_valid"
        assert (await get(client, workspace, draft_id))["accepted_workflow_id"] is None
