"""Why beside the diff (14.2): `why` on a version's changes, and the turn behind a hunk."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_engine.events import RunEvent
from agentic_engine.gate import FileChange
from agentic_engine.provenance_lines import attribute
from agentic_sandbox import BranchBundle
from agentic_store import PostgresEventSink, save_branch

from .test_run_sandboxes import BASE, new_run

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


async def emit(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    seq: int,
    kind: str,
    payload: dict[str, Any],
    node: str = "writer",
) -> None:
    await PostgresEventSink(sessions).emit(
        RunEvent(
            run_id=run_id,
            seq=seq,
            type=kind,
            node_id=node,
            payload=payload,
            created_at=datetime.now(UTC),
        )
    )


async def test_a_saved_versions_changes_carry_why_and_an_old_one_still_reads(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    run_id = await new_run(sessions, status="failed")
    from agentic_engine.provenance_lines import WriteCall

    call = WriteCall(step="writer", seq=7, call_id="c1", path="a.txt", content="x\n", note="Add x")
    why = attribute(None, "x\n", [call])
    with_why = FileChange(
        node_id="writer", path="a.txt", status="added", editable=True, after="x\n", why=why
    )
    without = FileChange(node_id="writer", path="b.txt", status="added", editable=True, after="y\n")
    bundle = BranchBundle(
        branch=f"agent/{run_id}/writer", base_sha=BASE, data=b"b", head_sha="1" * 40, commits=1
    )
    await save_branch(sessions, run_id, "writer", "writer", bundle, [with_why, without])

    response = await client.get(f"/runs/{run_id}/changes")

    assert response.status_code == 200, response.text
    first, second = response.json()[0]["changes"]
    [rng] = first["why"]["ranges"]
    assert (rng["start"], rng["end"], rng["touched"], rng["touched_more"]) == (1, 1, [], 0)
    assert rng["last"] == {
        "kind": "call",
        "run_id": None,
        "step": "writer",
        "seq": 7,
        "call_id": "c1",
        "note": "Add x",
        "pass": None,
    }
    assert second["why"] is None


async def test_a_turn_runs_to_its_answer_and_cuts_what_the_diff_shows(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    run_id = await new_run(sessions, status="failed")
    big = "".join(f"l{i}\n" for i in range(40))
    write = {
        "call_id": "c1",
        "name": "repo.write_file",
        "arguments": {"path": "a.txt", "content": big},
    }
    await emit(sessions, run_id, 5000, "node_started", {})
    await emit(sessions, run_id, 5001, "text_delta", {"text": "Writing a.txt"})
    await emit(sessions, run_id, 5002, "tool_call", write)
    await emit(sessions, run_id, 5003, "tool_result", {"call_id": "c1", "output": "ok"})
    await emit(sessions, run_id, 5004, "message", {"text": "Done."})

    response = await client.get(f"/runs/{run_id}/turns/5002")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["run_id"], body["step"], body["seq"]) == (str(run_id), "writer", 5002)
    assert [e["seq"] for e in body["events"]] == [5001, 5002, 5003, 5004]
    args = body["events"][1]["payload"]["arguments"]
    assert args["content"].count("\n") == 20 and args["content_more_lines"] == 20


async def test_a_seq_that_is_not_an_agent_tool_call_is_not_found(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    run_id = await new_run(sessions, status="failed")
    await emit(sessions, run_id, 6000, "text_delta", {"text": "hi"})

    for path in (f"/runs/{run_id}/turns/6000", f"/runs/{run_id}/turns/6001"):
        response = await client.get(path)
        assert (response.status_code, response.json()["detail"]) == (404, "turn_not_found")
    assert (await client.get(f"/runs/{uuid4()}/turns/1")).status_code == 404
