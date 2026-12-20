"""Edit share (14.3): counts on the run and the approval, and `GET /edit-share`."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_engine.events import RunEvent
from agentic_store import PostgresEventSink, Run
from agentic_store.models import AuditEvent

from .test_run_sandboxes import new_run

pytestmark = pytest.mark.integration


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


async def waiting_run(sessions: async_sessionmaker[AsyncSession], **values: Any) -> UUID:
    run_id = await new_run(sessions, status="waiting", **values)
    change: dict[str, Any] = {
        "node_id": "writer",
        "path": "a.txt",
        "status": "added",
        "editable": True,
        "before": None,
        "after": "one\ntwo\nthree\n",
    }
    await PostgresEventSink(sessions).emit(
        RunEvent(
            run_id=run_id,
            seq=1,
            type="gate_waiting",
            node_id="gate",
            payload={"title": "Review", "artifact": "", "changes": [change]},
            created_at=datetime.now(UTC),
        )
    )
    return run_id


async def test_an_approval_with_an_edit_is_counted_on_the_run_and_the_answer(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    run_id = await waiting_run(sessions)
    before = (await client.get(f"/runs/{run_id}")).json()
    assert before["edit_counts"] is None

    response = await client.post(
        f"/runs/{run_id}/approvals",
        json={
            "node_id": "gate",
            "decision": "approve",
            "edits": [{"node_id": "writer", "path": "a.txt", "content": "one\nTWO\nthree\nfour\n"}],
        },
    )

    assert response.status_code == 202, response.text
    gate = response.json()["edit_counts"]
    assert (gate["agent"], gate["kept"], gate["edited"], gate["added"]) == (3, 2, 1, 1)
    assert gate["share"] == pytest.approx(2 / 4)
    assert gate["by_file"][0]["path"] == "a.txt"
    for shown in (await client.get(f"/runs/{run_id}"), await client.get("/runs")):
        body = shown.json()
        counts = (
            body["edit_counts"]
            if "edit_counts" in body
            else next(r for r in body["items"] if r["id"] == str(run_id))["edit_counts"]
        )
        assert counts["gates"] == 1 and counts["by_file"] == []
        assert counts["share"] == pytest.approx(2 / 4)
    async with sessions() as session:
        audit = (await session.scalars(select(AuditEvent).where(AuditEvent.run_id == run_id))).all()
    details = json.dumps([a.details for a in audit])
    assert '"edited": 1' in details
    assert "TWO" not in details and "four" not in details


async def test_the_history_groups_by_week_and_version(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    created = await client.post("/workflows", json={"template": {"id": "generate-docs"}})
    assert created.status_code == 201, created.text
    workflow_id = created.json()["workflow_id"]
    run_id = await new_run(sessions, status="completed")
    async with sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id == run_id)
            .values(
                workflow_id=workflow_id,
                workflow_version=1,
                finished_at=datetime.now(UTC),
                edit_counts={
                    "gates": 1,
                    "gates_unedited": 0,
                    "files": 1,
                    "files_skipped": 0,
                    "diff_fallback": False,
                    "agent": 4,
                    "kept": 3,
                    "edited": 1,
                    "added": 0,
                },
            )
        )

    response = await client.get(
        "/edit-share", params={"workflow_id": workflow_id, "time_zone": "Europe/Paris"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["window"]["all_time"]["runs"] == 1
    assert body["window"]["last_30_days"]["share"] == pytest.approx(0.25)
    assert len(body["by_week"]) == 12 and body["by_week"][-1]["runs"] == 1
    assert body["by_week"][0]["share"] is None
    assert [(v["version"], v["runs"]) for v in body["by_version"]] == [(1, 1)]
    template = await client.get("/edit-share", params={"template_id": "generate-docs"})
    assert template.status_code == 200 and template.json()["by_version"] == []


async def test_the_history_takes_exactly_one_target(client: AsyncClient) -> None:
    neither = await client.get("/edit-share")
    both = await client.get("/edit-share", params={"workflow_id": "a", "template_id": "b"})
    zone = await client.get("/edit-share", params={"template_id": "b", "time_zone": "Mars/Base"})
    unknown = await client.get("/edit-share", params={"workflow_id": f"nope-{uuid4().hex[:6]}"})

    assert (neither.status_code, both.status_code, zone.status_code) == (422, 422, 422)
    assert unknown.status_code == 404
