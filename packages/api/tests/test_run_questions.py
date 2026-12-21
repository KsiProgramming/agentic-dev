"""Asking a run why (14.4): `POST /runs/{id}/questions` and what is read back, every refusal,
the conversation's provider, cancel, and the workspace's spend. The run's own figures never move."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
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
from agentic_engine.events import RunEvent
from agentic_engine.spec import parse_spec
from agentic_github import FakeGithubUserAuth
from agentic_secrets import generate_key_file
from agentic_store import (
    QUESTION_QUEUE,
    AuditEvent,
    PostgresEventSink,
    append_question_event,
    claim_question,
    create_run,
    finish_question,
    mark_github_user_needs_attention,
)

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]

SPEC = (
    Path(__file__).resolve().parents[2]
    / "engine"
    / "tests"
    / "fixtures"
    / "specs"
    / "valid"
    / "single-agent.json"
)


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
    settings = Settings(
        database_url=postgres_url,
        redis_url=redis_url,
        master_key_file=master_key,
        web_base_url="http://web.test/",
    )
    app = create_app(settings)
    app.state.github_user = github_user
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c,
    ):
        redis: Redis = app.state.redis
        await redis.delete(QUESTION_QUEUE)
        yield c


async def new_workspace(client: AsyncClient) -> UUID:
    created = await client.post("/workspaces", json={"name": f"q-{uuid4().hex[:8]}"})
    assert created.status_code == 201
    return UUID(created.json()["id"])


async def connect(client: AsyncClient, github_user: FakeGithubUserAuth, workspace: UUID) -> str:
    started = await client.post(f"/workspaces/{workspace}/connections/github-user/authorize")
    callback = await client.get(started.json()["authorize_url"].removeprefix("http://test"))
    assert "github_user=connected" in callback.headers["location"]
    listed = (await client.get(f"/workspaces/{workspace}/github-user")).json()["connections"]
    return next(c["id"] for c in listed if c["login"] == github_user.login)


async def started_run(sessions: Sessions, workspace: UUID, events: int = 2) -> UUID:
    run_id = await create_run(
        sessions, parse_spec(json.loads(SPEC.read_text("utf-8"))), "go", workspace_id=workspace
    )
    for seq in range(1, events + 1):
        await PostgresEventSink(sessions).emit(
            RunEvent(
                run_id=run_id,
                seq=seq,
                type="message",
                node_id="w",
                payload={"text": "x"},
                created_at=datetime.now(UTC),
            )
        )
    return run_id


async def ask(client: AsyncClient, run_id: UUID, **body: Any) -> Any:
    return await client.post(f"/runs/{run_id}/questions", json={"question": "Why?", **body})


def code(response: Any) -> str:
    return response.json()["detail"]["code"]


async def test_a_question_is_queued_announced_and_read_back(
    client: AsyncClient, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    run_id = await started_run(sessions, workspace)
    anchor = {"path": "src/a.py", "start_line": 4, "end_line": 9}

    response = await ask(client, run_id, question="  Why did w write a.py?  ", anchor=anchor)

    assert response.status_code == 202
    view = response.json()
    assert (view["position"], view["status"], view["provider"]) == (1, "queued", "claude")
    assert view["question"] == "Why did w write a.py?" and view["anchor"] == anchor
    assert view["answer"] is None and view["citations"] == [] and view["usage"] is None
    redis: Redis = client._transport.app.state.redis  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType, reportPrivateUsage]
    queued: list[Any] = await redis.lrange(QUESTION_QUEUE, 0, -1)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    assert [bytes(q).decode() for q in queued] == [view["id"]]  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
    listed = (await client.get(f"/runs/{run_id}/questions")).json()["items"]
    assert [q["id"] for q in listed] == [view["id"]]
    assert (await client.get(f"/runs/{run_id}/questions/{view['id']}")).json()["id"] == view["id"]


async def test_every_refusal_has_its_code(client: AsyncClient, sessions: Sessions) -> None:
    workspace = await new_workspace(client)
    run_id = await started_run(sessions, workspace)

    cases: list[tuple[dict[str, Any], int, str]] = [
        ({"question": "   "}, 422, "question_empty"),
        ({"question": "x" * 2001}, 422, "question_too_long"),
        (
            {"anchor": {"path": "a", "start_line": 9, "end_line": 4}},
            422,
            "anchor_invalid",
        ),
        ({"provider": "copilot"}, 422, "copilot_connection_required"),
        (
            {"provider": "copilot", "copilot_connection_id": str(uuid4())},
            422,
            "copilot_connection_not_found",
        ),
    ]
    for body, http_status, expected in cases:
        response = await ask(client, run_id, **body)
        assert (response.status_code, code(response)) == (http_status, expected), body
    bad = await client.post(
        f"/runs/{run_id}/questions",
        json={"question": "Why?", "anchor": {"path": "a", "start_line": 0, "end_line": 1}},
    )
    assert bad.status_code == 422

    assert (await ask(client, run_id)).status_code == 202
    again = await ask(client, run_id)
    assert (again.status_code, code(again)) == (409, "question_in_progress")

    fresh = await started_run(sessions, workspace, events=0)
    not_started = await ask(client, fresh)
    assert (not_started.status_code, code(not_started)) == (409, "run_not_started")
    assert (await ask(client, uuid4())).status_code == 404


async def test_a_connection_that_needs_attention_is_refused(
    client: AsyncClient, github_user: FakeGithubUserAuth, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    connection = await connect(client, github_user, workspace)
    run_id = await started_run(sessions, workspace)
    await mark_github_user_needs_attention(sessions, workspace, UUID(connection), "invalid_grant")

    response = await ask(client, run_id, provider="copilot", copilot_connection_id=connection)

    assert (response.status_code, code(response)) == (409, "copilot_needs_attention")


async def test_a_followup_keeps_the_conversations_provider_and_never_touches_the_run(
    client: AsyncClient, github_user: FakeGithubUserAuth, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    connection = await connect(client, github_user, workspace)
    run_id = await started_run(sessions, workspace)
    before = (await client.get(f"/runs/{run_id}")).json()

    first = (await ask(client, run_id, provider="copilot", copilot_connection_id=connection)).json()
    assert first["provider"] == "copilot"
    claimed = await claim_question(sessions, UUID(first["id"]), "w1", 30)
    assert claimed is not None and claimed.as_of_seq == 2
    await append_question_event(
        sessions, workspace, UUID(first["id"]), "w1", "tool_call", {"type": "tool_call"}
    )
    await finish_question(
        sessions,
        workspace,
        UUID(first["id"]),
        "w1",
        status="answered",
        answer="Because [turn 1].",
        citations=[{"seq": 1, "step": "w"}],
        turns_read=[{"seq": 1, "step": "w"}],
        dropped_citations=1,
        usage={
            "input_tokens": 100,
            "output_tokens": 20,
            "cost_usd": 0.25,
            "unpriced": True,
            "tool_calls": 3,
            "seconds": 12.5,
            "models": ["gpt-test"],
        },
    )

    second = await ask(client, run_id, provider="claude", model="other")
    assert second.status_code == 202
    assert (second.json()["provider"], second.json()["position"]) == ("copilot", 2)

    done = (await client.get(f"/runs/{run_id}/questions/{first['id']}")).json()
    assert (done["status"], done["answer"], done["citations"]) == (
        "answered",
        "Because [turn 1].",
        [{"seq": 1, "step": "w"}],
    )
    assert done["dropped_citations"] == 1 and done["turns_read"] == [{"seq": 1, "step": "w"}]
    assert done["usage"] == {
        "input_tokens": 100,
        "output_tokens": 20,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "estimated_usd": 0.25,
        "cost_complete": False,
        "tool_calls": 3,
        "seconds": 12.5,
        "models": ["gpt-test"],
    }
    events = (await client.get(f"/runs/{run_id}/questions/{first['id']}/events")).json()["items"]
    assert [e["seq"] for e in events] == [1]
    after_it = await client.get(f"/runs/{run_id}/questions/{first['id']}/events?after_seq=1")
    assert after_it.json()["items"] == []

    after = (await client.get(f"/runs/{run_id}")).json()
    for key in ("estimated_usd", "usage", "edit_counts", "status"):
        assert after.get(key) == before.get(key), key

    async with sessions() as session:
        audit = (
            await session.scalars(
                select(AuditEvent).where(
                    AuditEvent.run_id == run_id, AuditEvent.action == "run.question_asked"
                )
            )
        ).all()
    assert len(audit) == 2 and all("question" not in a.details for a in audit)


async def test_cancel_is_accepted_until_the_question_finishes_and_is_scoped_to_its_run(
    client: AsyncClient, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    run_id = await started_run(sessions, workspace)
    other = await started_run(sessions, workspace)
    question = (await ask(client, run_id)).json()

    wrong = await client.post(f"/runs/{other}/questions/{question['id']}/cancel")
    assert wrong.status_code == 404
    for _ in range(2):  # asking again is accepted
        response = await client.post(f"/runs/{run_id}/questions/{question['id']}/cancel")
        assert response.status_code == 202 and response.json()["status"] == "queued"
    assert (await client.get(f"/runs/{run_id}/questions/{question['id']}")).json()[
        "cancel_requested"
    ] is True

    await claim_question(sessions, UUID(question["id"]), "w1", 30)
    await finish_question(
        sessions, workspace, UUID(question["id"]), "w1", status="failed", failure="cancelled"
    )
    finished = await client.post(f"/runs/{run_id}/questions/{question['id']}/cancel")
    assert (finished.status_code, code(finished)) == (409, "question_finished")
    assert (await client.get(f"/runs/{other}/questions/{question['id']}")).status_code == 404


async def test_the_spend_sums_the_month_in_the_zone_and_all_time(
    client: AsyncClient, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    run_id = await started_run(sessions, workspace)
    for cost in (0.25, 0.5):
        question = (await ask(client, run_id)).json()
        await claim_question(sessions, UUID(question["id"]), "w1", 30)
        await finish_question(
            sessions,
            workspace,
            UUID(question["id"]),
            "w1",
            status="answered",
            usage={"cost_usd": cost, "unpriced": cost == 0.5},
        )

    spend = (await client.get(f"/workspaces/{workspace}/question-spend")).json()
    assert spend["all_time"] == {"questions": 2, "cost_usd": 0.75, "unpriced": 1}
    assert spend["this_month"]["questions"] == 2
    paris = await client.get(
        f"/workspaces/{workspace}/question-spend", params={"time_zone": "Europe/Paris"}
    )
    assert paris.status_code == 200
    bad = await client.get(
        f"/workspaces/{workspace}/question-spend", params={"time_zone": "Mars/Olympus"}
    )
    assert bad.status_code == 422
    assert (await client.get(f"/workspaces/{uuid4()}/question-spend")).status_code == 404
