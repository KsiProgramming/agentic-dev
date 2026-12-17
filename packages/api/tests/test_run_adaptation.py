"""The Architect's proposal at a checkpoint through the API (9.8): the run's gate view shows it,
accepting takes all or some of its ops and adds a revision of the run's spec, and the revisions
are listed. There is no worker: a test plays its part through the store."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_engine.events import RunEvent
from agentic_engine.spec import parse_spec
from agentic_secrets import generate_key_file
from agentic_store import (
    PostgresEventSink,
    Run,
    create_adaptation_draft,
    create_run,
    finish_draft,
    max_event_seq,
)
from agentic_store.models import DEFAULT_WORKSPACE_ID

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
WORKER = "worker-1"
AGENT: dict[str, Any] = {"type": "agent", "role": "R", "instructions": "Go."}
TWEAK = {"op": "setParam", "node_id": "b", "path": "instructions", "value": "Go, carefully."}
ADD = {
    "op": "addNode",
    "node": {**AGENT, "id": "c", "rationale": "Checks what b produced."},
    "at": {"after": "b"},
}
AGAIN = {"op": "setParam", "node_id": "a", "path": "instructions", "value": "Changed."}


@pytest.fixture
async def client(postgres_url: str, redis_url: str, tmp_path: Path) -> AsyncIterator[AsyncClient]:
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


async def waiting_run(sessions: Sessions, ops: list[dict[str, Any]]) -> tuple[UUID, UUID]:
    """A run paused at `step_failed` on `b` with the Architect's proposal `ops` waiting."""
    spec = parse_spec(
        {
            "spec_version": "0",
            "id": "adapting",
            "name": "Adapting",
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [{**AGENT, "id": "a"}, {**AGENT, "id": "b"}],
            },
        }
    )
    run_id = await create_run(sessions, spec, "go")
    async with sessions.begin() as session:
        await session.execute(
            update(Run).where(Run.id == run_id).values(worker_id=WORKER, status="running")
        )
    checkpoint = {
        "kind": "step_failed",
        "node_id": "b",
        "details": {"error": "boom"},
        "open": ["b"],
    }
    draft = await create_adaptation_draft(
        sessions,
        DEFAULT_WORKSPACE_ID,
        run_id=run_id,
        run_name="Adapting",
        goal="step 'b' failed",
        repo="acme/web",
        checkpoint=checkpoint,  # pyright: ignore[reportArgumentType]
        provider="claude",
        model=None,
        copilot_connection_id=None,
        worker_id=WORKER,
        ttl_s=60,
    )
    await finish_draft(
        sessions,
        DEFAULT_WORKSPACE_ID,
        draft.id,
        WORKER,
        status="valid",
        failure=None,
        result={"ops": ops, "final_text": "Sharpened step b."},  # pyright: ignore[reportArgumentType]
    )
    sink = PostgresEventSink(sessions)
    seq = await max_event_seq(sessions, run_id)
    now = datetime.now(UTC)
    for i, (kind, payload) in enumerate(
        [  # pyright: ignore[reportUnknownArgumentType]
            ("run_started", {}),
            ("checkpoint_reached", {k: v for k, v in checkpoint.items() if k != "open"}),
            (
                "gate_waiting",
                {
                    "title": "The Architect proposes a change",
                    "expires_at": (now + timedelta(hours=1)).isoformat(),
                    "adaptation": {
                        "draft_id": str(draft.id),
                        "class": "structural",
                        "kind": "step_failed",
                    },
                },
            ),
        ],
        start=seq + 1,
    ):
        await sink.emit(
            RunEvent(
                run_id=run_id,
                seq=i,
                type=kind,
                node_id=None if kind == "run_started" else "b",
                payload=payload,  # pyright: ignore[reportArgumentType]
                created_at=now,
            )
        )
    return run_id, draft.id


async def test_the_gate_view_and_the_run_show_the_proposal(
    client: AsyncClient, sessions: Sessions
) -> None:
    run_id, draft_id = await waiting_run(sessions, [TWEAK, ADD])
    run = (await client.get(f"/runs/{run_id}")).json()
    assert run["waiting_gate"]["adaptation"] == {
        "draft_id": str(draft_id),
        "change_class": "structural",
        "kind": "step_failed",
    }
    assert (run["spec_revision"], run["adaptations"]) == (1, 0)
    gate = (await client.get(f"/runs/{run_id}/gate")).json()
    proposal = gate["adaptation"]
    assert proposal["checkpoint"]["text"] == "step 'b' failed"
    assert proposal["checkpoint"]["details"] == {"error": "boom"}
    assert proposal["ops"] == [TWEAK, ADD] and proposal["revision"] == 1
    assert proposal["summary"] == "Sharpened step b."


async def test_accepting_all_the_ops_adds_a_revision_and_queues_the_run(
    client: AsyncClient, sessions: Sessions
) -> None:
    run_id, _ = await waiting_run(sessions, [TWEAK, ADD])
    answer = await client.post(
        f"/runs/{run_id}/approvals", json={"node_id": "b", "decision": "approve"}
    )
    assert answer.status_code == 202, answer.text
    run = (await client.get(f"/runs/{run_id}")).json()
    assert (run["status"], run["spec_revision"], run["adaptations"]) == ("queued", 2, 1)
    ids = [s["id"] for s in run["spec"]["root"]["steps"]]
    assert ids == ["a", "b", "c"]
    revisions = (await client.get(f"/runs/{run_id}/spec-revisions")).json()
    assert [r["revision"] for r in revisions] == [1, 2]
    assert revisions[1]["source"] == "person" and revisions[1]["ops"] == [TWEAK, ADD]
    assert revisions[0]["source"] is None
    only = (await client.get(f"/runs/{run_id}/spec-revisions", params={"revision": 1})).json()
    assert [r["revision"] for r in only] == [1]
    assert (await client.get(f"/runs/{run_id}/spec-revisions?revision=9")).status_code == 404


async def test_accepting_some_of_the_ops_takes_only_those(
    client: AsyncClient, sessions: Sessions
) -> None:
    run_id, _ = await waiting_run(sessions, [TWEAK, ADD])
    answer = await client.post(
        f"/runs/{run_id}/approvals",
        json={"node_id": "b", "decision": "approve", "adaptation": {"ops": [0]}},
    )
    assert answer.status_code == 202, answer.text
    run = (await client.get(f"/runs/{run_id}")).json()
    assert [s["id"] for s in run["spec"]["root"]["steps"]] == ["a", "b"]
    assert run["spec"]["root"]["steps"][1]["instructions"] == "Go, carefully."


@pytest.mark.parametrize("ops", [[], [5], [0, 0], [-1]])
async def test_ops_that_are_not_the_proposals_are_refused(
    client: AsyncClient, sessions: Sessions, ops: list[int]
) -> None:
    run_id, _ = await waiting_run(sessions, [TWEAK, ADD])
    answer = await client.post(
        f"/runs/{run_id}/approvals",
        json={"node_id": "b", "decision": "approve", "adaptation": {"ops": ops}},
    )
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == "adaptation_decision_invalid"
    assert (await client.get(f"/runs/{run_id}")).json()["spec_revision"] == 1


async def test_a_change_to_a_node_that_already_ran_is_refused(
    client: AsyncClient, sessions: Sessions
) -> None:
    run_id, _ = await waiting_run(sessions, [AGAIN])
    answer = await client.post(
        f"/runs/{run_id}/approvals", json={"node_id": "b", "decision": "approve"}
    )
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == "adaptation_decision_invalid"
    assert "already ran" in answer.json()["detail"]["message"]


async def test_a_proposal_takes_only_accept_or_reject(
    client: AsyncClient, sessions: Sessions
) -> None:
    run_id, _ = await waiting_run(sessions, [TWEAK])
    changes = await client.post(
        f"/runs/{run_id}/approvals",
        json={
            "node_id": "b",
            "decision": "changes",
            "comments": [{"item": "b", "text": "no"}],
        },
    )
    assert changes.status_code in (409, 422)
    rejected = await client.post(
        f"/runs/{run_id}/approvals", json={"node_id": "b", "decision": "reject"}
    )
    assert rejected.status_code == 202
    assert (await client.get(f"/runs/{run_id}")).json()["spec_revision"] == 1


async def test_a_run_waiting_at_no_proposal_takes_no_adaptation(
    client: AsyncClient, sessions: Sessions
) -> None:
    run_id, _ = await waiting_run(sessions, [TWEAK])
    other = await client.post(
        f"/runs/{run_id}/approvals",
        json={"node_id": "b", "decision": "reject", "adaptation": {"ops": [0]}},
    )
    assert other.status_code == 422
    assert other.json()["detail"]["code"] == "adaptation_decision_invalid"
