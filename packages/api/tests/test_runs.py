"""`POST /runs` and `GET /runs/{id}/events` against a real server, worker, Postgres and Redis.

The app is served by uvicorn on a local port and the stream is read as raw `text/event-stream`
over HTTP, the way `curl -N` reads it.
"""

import asyncio
import contextlib
import itertools
import json
import os
import socket
import time
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.runs import routes
from agentic_api.settings import Settings
from agentic_engine.events import RunEventLog
from agentic_engine.graph import checkpoint_serde
from agentic_engine.policy import PolicyOverrides, effective_policy
from agentic_engine.spec import AgentNode, SequenceNode, WorkflowSpec, parse_spec
from agentic_runtime import (
    AgentRequest,
    AgentRun,
    AgentRuntime,
    Failed,
    Message,
    ToolOutput,
    Usage,
)
from agentic_runtime.fake import CallTool, FakeRuntime, Step
from agentic_runtime.testing import ScriptedToolExecutor
from agentic_secrets import KEY_BYTES, LocalKeyProvider
from agentic_store import (
    DEFAULT_WORKSPACE_ID,
    RUN_QUEUE,
    JiraSiteRef,
    PostgresEventSink,
    Run,
    Workspace,
    create_run,
    delete_connection,
    enqueue_run,
    get_run,
    get_run_summary,
    mark_jira_needs_attention,
    put_github_connection,
    put_jira_connection,
    replace_policy_overrides,
)
from agentic_worker.main import WorkerSettings
from agentic_worker.main import run as run_worker

pytestmark = pytest.mark.integration

SPECS = Path(__file__).resolve().parents[2] / "engine" / "tests" / "fixtures" / "specs"


def spec_json(name: str) -> dict[str, Any]:
    return json.loads((SPECS / name).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Frame:
    id: int
    event: str
    data: dict[str, Any]


async def read_sse(lines: AsyncIterator[str]) -> AsyncIterator[dict[str, str]]:
    """Parse an SSE body into the fields of each frame, skipping comments (keep-alive pings)."""
    fields: dict[str, str] = {}
    async for line in lines:
        if line == "":
            if fields:
                yield fields
            fields = {}
        elif not line.startswith(":"):
            name, _, value = line.partition(":")
            fields[name] = value.removeprefix(" ")


async def read_frames(lines: AsyncIterator[str]) -> AsyncIterator[Frame]:
    """Parse a run's event stream into frames."""
    async for fields in read_sse(lines):
        yield Frame(int(fields["id"]), fields["event"], json.loads(fields["data"]))


@asynccontextmanager
async def api(postgres_url: str, redis_url: str) -> AsyncGenerator[httpx.AsyncClient]:
    """The API served by uvicorn on a free local port, and a client for it."""
    app = create_app(Settings(database_url=postgres_url, redis_url=redis_url))
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        async with asyncio.timeout(10):
            while not server.started:  # noqa: ASYNC110 (uvicorn offers no event to await)
                await asyncio.sleep(0.01)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
            yield client
    finally:
        server.should_exit = True
        await task


@asynccontextmanager
async def worker(
    postgres_url: str,
    redis_url: str,
    *,
    step_delay_s: float = 0,
    runtime: AgentRuntime | None = None,
) -> AsyncGenerator[None]:
    """A worker running in this event loop until the context exits."""
    stop, ready = asyncio.Event(), asyncio.Event()
    settings = WorkerSettings(
        database_url=postgres_url,
        redis_url=redis_url,
        queue_poll_s=0.1,
        fake_step_delay_s=step_delay_s,
        # Never the runtime a developer's `.env` selects (it may be Claude with a real key).
        runtime="fake",
    )
    # Checkpoints in memory: psycopg cannot run on the Windows test loop.
    checkpointer = InMemorySaver(serde=checkpoint_serde())
    task = asyncio.create_task(
        run_worker(settings, stop, ready, runtime=runtime, checkpointer=checkpointer)
    )
    try:
        async with asyncio.timeout(10):
            await ready.wait()
        yield
    finally:
        stop.set()
        async with asyncio.timeout(5):
            await task


async def post_run(client: httpx.AsyncClient, spec: str = "valid/two-step-sequence.json") -> UUID:
    response = await client.post("/runs", json={"workflow": spec_json(spec), "input": "go"})
    assert response.status_code == 202, response.text
    return UUID(response.json()["run_id"])


async def stream(
    client: httpx.AsyncClient, run_id: UUID, **kwargs: Any
) -> AsyncGenerator[tuple[float, Frame]]:
    """Each frame of a run's event stream with the time it arrived."""
    async with client.stream("GET", f"/runs/{run_id}/events", **kwargs) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        async for frame in read_frames(response.aiter_lines()):
            yield time.monotonic(), frame


@pytest.fixture(autouse=True)
def quick_recheck(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stream rechecks the log every `RECHECK_S` if a wake-up is missed (15 s in production,
    longer than these tests wait): under load a missed wake would fail a live-stream test."""
    monkeypatch.setattr(routes, "RECHECK_S", 1.0)


async def collect(client: httpx.AsyncClient, run_id: UUID, **kwargs: Any) -> list[Frame]:
    async with asyncio.timeout(15):
        return [frame async for _, frame in stream(client, run_id, **kwargs)]


async def queued_ids(redis_url: str) -> list[str]:
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        items: list[Any] = await redis.lrange(RUN_QUEUE, 0, -1)  # pyright: ignore[reportUnknownMemberType]
        return [bytes(item).decode() for item in items]
    finally:
        await redis.aclose()


async def drop_queued_runs(sessions: async_sessionmaker[AsyncSession], redis_url: str) -> None:
    """End the runs that earlier tests posted with no worker to take them. A worker queues every
    unclaimed run again when it starts, so a timed test would wait behind all of them."""
    async with sessions.begin() as session:
        await session.execute(update(Run).where(Run.status == "queued").values(status="cancelled"))
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await redis.delete(RUN_QUEUE)
    finally:
        await redis.aclose()


async def count_runs(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as session:
        return await session.scalar(select(func.count()).select_from(Run)) or 0


async def test_post_run_queues_it(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        response = await client.post(
            "/runs", json={"workflow": spec_json("valid/two-step-sequence.json"), "input": "go"}
        )

    assert response.status_code == 202
    body = response.json()
    run_id = UUID(body["run_id"])
    assert body["status"] == "queued"
    assert body["events_url"] == f"{client.base_url}/runs/{run_id}/events"
    run = await get_run(sessions, run_id)
    assert run is not None
    assert (run.status, run.input, run.spec.id) == ("queued", "go", "draft-and-review")
    assert str(run_id) in await queued_ids(redis_url)
    assert (await stored_row(sessions, str(run_id))).trigger == "api"


async def test_a_run_started_by_a_person_says_so(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workflow = spec_json("valid/two-step-sequence.json")
    async with api(postgres_url, redis_url) as client:
        response = await client.post("/runs", json={"workflow": workflow, "trigger": "manual"})
        refused = await client.post("/runs", json={"workflow": workflow, "trigger": "rerun"})
    run_id = response.json()["run_id"]
    await unqueue(redis_url, run_id)

    assert (await stored_row(sessions, run_id)).trigger == "manual"
    # Only `POST /runs/{id}/rerun` makes a rerun.
    assert refused.status_code == 422


async def test_a_workflow_that_requires_an_input_is_refused_without_one(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workflow = {
        **spec_json("valid/two-step-sequence.json"),
        "input": {"required": True, "label": "What should the team change?"},
    }
    runs_before = await count_runs(sessions)
    async with api(postgres_url, redis_url) as client:
        empty = await client.post("/runs", json={"workflow": workflow, "input": "  "})
        given = await client.post("/runs", json={"workflow": workflow, "input": "Add a test."})
    await unqueue(redis_url, given.json()["run_id"])

    assert empty.status_code == 422
    assert empty.json()["detail"] == "This workflow needs an input: What should the team change?"
    assert given.status_code == 202
    assert await count_runs(sessions) == runs_before + 1


async def test_post_run_rejects_an_invalid_spec(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    runs_before, queue_before = await count_runs(sessions), await queued_ids(redis_url)
    async with api(postgres_url, redis_url) as client:
        response = await client.post(
            "/runs", json={"workflow": spec_json("invalid/unknown-node-type.json")}
        )

    assert response.status_code == 422
    assert await count_runs(sessions) == runs_before
    assert await queued_ids(redis_url) == queue_before


async def test_stream_delivers_a_live_run_in_order(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Done when (0.6): `curl` streams events of a live run."""
    await drop_queued_runs(sessions, redis_url)
    async with (
        worker(postgres_url, redis_url, step_delay_s=0.05),
        api(postgres_url, redis_url) as client,
    ):
        run_id = await post_run(client)
        received: list[tuple[float, Frame]] = []
        status_at_first_frame = None
        async with asyncio.timeout(15):
            async for arrived, frame in stream(client, run_id):
                if not received:
                    run = await get_run(sessions, run_id)
                    status_at_first_frame = run.status if run else None
                received.append((arrived, frame))

    frames = [frame for _, frame in received]
    assert [f.id for f in frames] == list(range(1, len(frames) + 1))
    assert frames[0].event == "run_started"
    assert frames[-1].event == "run_completed"
    assert "text_delta" in {f.event for f in frames}
    assert all(f.data["run_id"] == str(run_id) and f.data["seq"] == f.id for f in frames)
    # Events reached the client while the run was still going, not all at the end.
    assert status_at_first_frame == "running"
    assert received[-1][0] - received[0][0] > 0.3
    run = await get_run(sessions, run_id)
    assert run is not None
    assert run.status == "completed"


async def test_stream_of_a_finished_run_replays_and_closes(
    postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        async with worker(postgres_url, redis_url):
            run_id = await post_run(client)
            live = await collect(client, run_id)

        replayed = await collect(client, run_id)

    assert replayed == live
    assert replayed[-1].event == "run_completed"


async def test_stream_resumes_after_last_event_id(postgres_url: str, redis_url: str) -> None:
    async with api(postgres_url, redis_url) as client:
        async with worker(postgres_url, redis_url):
            run_id = await post_run(client)
            everything = await collect(client, run_id)

        by_header = await collect(client, run_id, headers={"Last-Event-ID": "3"})
        by_query = await collect(client, run_id, params={"after": 3})
        # A reconnecting EventSource keeps the URL's `after` and adds the header; the header wins.
        reconnect = await collect(
            client, run_id, params={"after": 1}, headers={"Last-Event-ID": "5"}
        )

    assert by_header == by_query == everything[3:]
    assert reconnect == everything[5:]


async def test_stream_of_an_unknown_run_is_404(postgres_url: str, redis_url: str) -> None:
    async with api(postgres_url, redis_url) as client:
        response = await client.get(f"/runs/{uuid4()}/events")

    assert response.status_code == 404


async def test_a_failed_run_streams_run_failed_and_the_worker_carries_on(
    postgres_url: str, redis_url: str
) -> None:
    runtime = FakeRuntime({"writer": [Failed(error="boom")]})
    async with (
        worker(postgres_url, redis_url, runtime=runtime),
        api(postgres_url, redis_url) as client,
    ):
        failed = await collect(client, await post_run(client))
        next_run = await collect(client, await post_run(client, "valid/single-agent.json"))

    assert failed[-1].event == "run_failed"
    assert failed[-1].data["payload"] == {"stopped_at": "writer"}
    assert next_run[-1].event == "run_completed"


async def test_post_run_stores_the_repo(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    repo = {"url": "https://github.com/octo/hello.git", "ref": "main"}
    async with api(postgres_url, redis_url) as client:
        response = await client.post(
            "/runs", json={"workflow": spec_json("valid/list-repo-files.json"), "repo": repo}
        )

    assert response.status_code == 202, response.text
    run = await get_run(sessions, UUID(response.json()["run_id"]))
    assert run is not None
    assert run.repo is not None
    assert run.repo.model_dump() == repo


async def test_repo_tools_need_a_repo(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    runs_before = await count_runs(sessions)
    async with api(postgres_url, redis_url) as client:
        response = await client.post(
            "/runs", json={"workflow": spec_json("valid/list-repo-files.json")}
        )

    assert response.status_code == 422
    assert "node 'explorer' uses repo.list_files, which need a `repo`" in response.text
    assert await count_runs(sessions) == runs_before


async def test_a_tool_node_on_repo_tools_needs_a_repo(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    runs_before = await count_runs(sessions)
    async with api(postgres_url, redis_url) as client:
        response = await client.post("/runs", json={"workflow": spec_json("valid/tool-node.json")})

    assert response.status_code == 422
    assert "node 'list' uses repo.list_files, which need a `repo`" in response.text
    assert await count_runs(sessions) == runs_before


async def test_scan_tools_need_a_repo(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    runs_before = await count_runs(sessions)
    async with api(postgres_url, redis_url) as client:
        response = await client.post(
            "/runs", json={"workflow": spec_json("valid/scan-specialists.json")}
        )

    assert response.status_code == 422
    assert "node 'lint' uses scan.lint, which need a `repo`" in response.text
    assert await count_runs(sessions) == runs_before


async def test_build_tools_need_a_repo(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    runs_before = await count_runs(sessions)
    async with api(postgres_url, redis_url) as client:
        response = await client.post(
            "/runs", json={"workflow": spec_json("valid/build-restore.json")}
        )

    assert response.status_code == 422
    assert "node 'build' uses build.restore, which need a `repo`" in response.text
    assert await count_runs(sessions) == runs_before


@pytest.mark.parametrize(
    "repo",
    [
        {"url": "git@github.com:octo/hello.git"},
        {"url": "https://user:token@github.com/octo/hello.git"},
        {"url": "https://github.com/octo/hello.git", "ref": "--upload-pack=x"},
        {"url": "https://github.com/octo/hello.git", "depth": 5},
    ],
)
async def test_unsafe_repos_are_rejected(
    postgres_url: str, redis_url: str, repo: dict[str, Any]
) -> None:
    async with api(postgres_url, redis_url) as client:
        response = await client.post(
            "/runs", json={"workflow": spec_json("valid/list-repo-files.json"), "repo": repo}
        )

    assert response.status_code == 422


def gated_spec() -> dict[str, Any]:
    """The gate fixture without its `repo.*` tools, so it runs with no sandbox."""
    spec = spec_json("valid/gate-approval.json")
    spec["root"]["steps"][0]["tools"] = []
    spec["root"]["steps"][2] = {"type": "agent", "id": "list", "role": "L", "instructions": "Go."}
    return spec


async def until_waiting(client: httpx.AsyncClient, run_id: UUID) -> list[Frame]:
    """The run's frames up to its `gate_waiting`; the stream itself stays open."""
    frames: list[Frame] = []
    async with asyncio.timeout(15), contextlib.aclosing(stream(client, run_id)) as frames_in:
        async for _, frame in frames_in:
            frames.append(frame)
            if frame.event == "gate_waiting":
                return frames
    raise AssertionError(f"the run ended without pausing: {[f.event for f in frames]}")


async def post_gated_run(client: httpx.AsyncClient) -> UUID:
    response = await client.post("/runs", json={"workflow": gated_spec(), "input": "go"})
    assert response.status_code == 202, response.text
    return UUID(response.json()["run_id"])


async def test_done_when_a_run_pauses_at_a_gate_and_resumes_on_approval(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Done when (1.7): a run pauses at a gate and resumes on approval."""
    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        run_id = await post_gated_run(client)
        paused = await until_waiting(client, run_id)
        run = await get_run(sessions, run_id)
        assert run is not None and run.status == "waiting"

        response = await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "gate", "decision": "approve"}
        )
        assert response.status_code == 202, response.text
        assert response.json() == {
            "run_id": str(run_id),
            "node_id": "gate",
            "decision": "approve",
            "status": "queued",
            "edited_files": 0,
            "edit_counts": None,
        }
        rest = await collect(client, run_id, headers={"Last-Event-ID": str(paused[-1].id)})

    assert paused[-1].data["node_id"] == "gate"
    assert paused[-1].data["payload"]["title"] == "Approve the notes"
    events = [(f.event, f.data["node_id"]) for f in rest if f.event.startswith(("gate_", "run_"))]
    assert events == [("run_resumed", None), ("gate_decided", "gate"), ("run_completed", None)]
    assert [f.id for f in paused + rest] == list(range(1, len(paused) + len(rest) + 1))
    run = await get_run(sessions, run_id)
    assert run is not None and run.status == "completed"


async def test_a_rejected_gate_cancels_the_run(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        run_id = await post_gated_run(client)
        paused = await until_waiting(client, run_id)
        response = await client.post(
            f"/runs/{run_id}/approvals",
            json={"node_id": "gate", "decision": "reject", "comment": "not now"},
        )
        assert response.status_code == 202, response.text
        rest = await collect(client, run_id, headers={"Last-Event-ID": str(paused[-1].id)})

    assert rest[-1].event == "run_cancelled"
    assert rest[-1].data["payload"] == {"stopped_at": "gate"}
    assert "list" not in {f.data["node_id"] for f in rest}
    run = await get_run(sessions, run_id)
    assert run is not None and run.status == "cancelled"


async def test_the_gate_a_run_waits_at_is_read_without_its_events(
    postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        run_id = await post_gated_run(client)
        paused = await until_waiting(client, run_id)
        waiting = await client.get(f"/runs/{run_id}/gate")
        unknown = await client.get(f"/runs/{uuid4()}/gate")
        await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "gate", "decision": "approve"}
        )
        decided = await client.get(f"/runs/{run_id}/gate")
        await collect(client, run_id)

    assert waiting.status_code == 200, waiting.text
    body = waiting.json()
    shown = paused[-1].data["payload"]
    assert body["node_id"] == "gate"
    assert (body["title"], body["prompt"]) == (shown["title"], shown["prompt"])
    assert body["artifact"] == shown["artifact"]
    assert body["changes"] == []
    assert body["changes_error"] is None
    assert body["run_artifacts"] == []
    assert body["expires_at"] is not None
    assert datetime.fromisoformat(body["expires_at"]) == datetime.fromisoformat(shown["expires_at"])
    assert (body["repo"], body["base"], body["branches"]) == (None, None, [])
    assert unknown.status_code == 404
    assert decided.status_code == 409


async def test_edits_that_do_not_fit_the_gate_are_refused(
    postgres_url: str, redis_url: str
) -> None:
    """The gate fixture has no repo, so its pause shows no files: no edit fits it."""
    edit = {"node_id": "writer", "path": "NOTES.md", "content": "# Notes\n"}
    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        run_id = await post_gated_run(client)
        paused = await until_waiting(client, run_id)
        not_shown = await client.post(
            f"/runs/{run_id}/approvals",
            json={"node_id": "gate", "decision": "approve", "edits": [edit]},
        )
        with_reject = await client.post(
            f"/runs/{run_id}/approvals",
            json={"node_id": "gate", "decision": "reject", "edits": [edit]},
        )
        malformed = await client.post(
            f"/runs/{run_id}/approvals",
            json={"node_id": "gate", "decision": "approve", "edits": [{"path": "NOTES.md"}]},
        )
        approved = await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "gate", "decision": "approve"}
        )
        await collect(client, run_id)

    assert paused[-1].data["payload"]["changes"] == []
    assert not_shown.status_code == 422
    assert not_shown.json()["detail"] == {
        "code": "edit_not_allowed",
        "message": "NOTES.md of node 'writer' is not an editable file of this gate",
        "path": "NOTES.md",
    }
    assert with_reject.status_code == 422
    assert with_reject.json()["detail"]["code"] == "edits_with_reject"
    assert malformed.status_code == 422
    assert approved.status_code == 202


SELECTION_REPORT: dict[str, Any] = {
    "scanner": "merged",
    "checks": [{"path": ".", "kind": "repo", "tool": "agent", "status": "ran"}],
    "findings": [
        {
            "fingerprint": key,
            "tool": "agent",
            "rule": f"rule-{key}",
            "severity": severity,
            "category": "security",
            "path": "app.py",
            "line": 3,
            "message": f"Issue {key}.",
        }
        for key, severity in (("a", "high"), ("b", "low"))
    ],
    "counts": {"critical": 0, "high": 1, "medium": 0, "low": 1, "info": 0},
    "truncated": False,
}


def selecting_spec() -> dict[str, Any]:
    """`scan` writes its input (a findings report) as findings.json, the selection gate `pick`
    shows its findings (high ones checked) and ends the run when rejected, and `fix` echoes what
    was chosen (6.7)."""
    return {
        "spec_version": "0",
        "id": "selecting",
        "name": "Selecting",
        "root": {
            "type": "sequence",
            "id": "main",
            "steps": [
                {
                    "type": "agent",
                    "id": "scan",
                    "role": "S",
                    "instructions": "Go.",
                    "writes": "findings.json",
                },
                {
                    "type": "gate",
                    "id": "pick",
                    "title": "Pick findings",
                    "select": {"artifact": "findings.json", "preselect": 'item.severity == "high"'},
                    "on_reject": "end",
                },
                {"type": "agent", "id": "fix", "role": "F", "instructions": "Fix."},
            ],
        },
    }


async def post_selecting_run(client: httpx.AsyncClient) -> UUID:
    response = await client.post(
        "/runs", json={"workflow": selecting_spec(), "input": json.dumps(SELECTION_REPORT)}
    )
    assert response.status_code == 202, response.text
    return UUID(response.json()["run_id"])


async def test_a_selection_gate_is_approved_with_the_items_chosen(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Phase 6.7: the gate's review names the items to choose from, an approval that does not
    fit them is refused with its code, and the run goes on with the items chosen."""

    def approval(**fields: Any) -> dict[str, Any]:
        return {"node_id": "pick", "decision": "approve", **fields}

    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        run_id = await post_selecting_run(client)
        paused = await until_waiting(client, run_id)
        review = await client.get(f"/runs/{run_id}/gate")
        refused = {
            code: await client.post(f"/runs/{run_id}/approvals", json=body)
            for code, body in [
                ("selection_required", approval()),
                ("unknown_selection", approval(selection=["zz"])),
                ("duplicate_selection", approval(selection=["a", "a"])),
                ("selection_too_small", approval(selection=[])),
                ("selection_not_allowed", {**approval(selection=["a"]), "decision": "reject"}),
            ]
        }
        approved = await client.post(f"/runs/{run_id}/approvals", json=approval(selection=["b"]))
        rest = await collect(client, run_id, headers={"Last-Event-ID": str(paused[-1].id)})
        audit = await client.get(
            f"/workspaces/{DEFAULT_WORKSPACE_ID}/audit",
            params={"action": "gate.approved", "run_id": str(run_id)},
        )

    assert review.status_code == 200, review.text
    select = review.json()["select"]
    assert (select["artifact"], select["keys"], select["preselected"]) == (
        "findings.json",
        ["a", "b"],
        ["a"],
    )
    assert review.json()["on_reject"] == "end"
    for code, response in refused.items():
        assert response.status_code == 422, (code, response.text)
        assert response.json()["detail"]["code"] == code
    assert approved.status_code == 202, approved.text
    decided = next(f for f in rest if f.event == "gate_decided")
    assert decided.data["payload"]["selection"] == ["b"]
    assert rest[-1].event == "run_completed"
    fix_message = next(f for f in rest if f.event == "message" and f.data["node_id"] == "fix")
    chosen = json.loads(fix_message.data["payload"]["text"])
    assert [f["fingerprint"] for f in chosen["findings"]] == ["b"]
    (row,) = audit.json()["items"]
    assert row["details"]["selected"] == 1


async def test_a_gate_that_does_not_select_refuses_a_selection(
    postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        run_id = await post_gated_run(client)
        await until_waiting(client, run_id)
        review = await client.get(f"/runs/{run_id}/gate")
        refused = await client.post(
            f"/runs/{run_id}/approvals",
            json={"node_id": "gate", "decision": "approve", "selection": ["a"]},
        )
        await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "gate", "decision": "approve"}
        )
        await collect(client, run_id)

    assert (review.json()["select"], review.json()["on_reject"]) == (None, "cancel")
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "selection_not_allowed"


async def test_rejecting_a_gate_that_ends_the_run_completes_it(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        run_id = await post_selecting_run(client)
        paused = await until_waiting(client, run_id)
        response = await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "pick", "decision": "reject"}
        )
        assert response.status_code == 202, response.text
        rest = await collect(client, run_id, headers={"Last-Event-ID": str(paused[-1].id)})

    assert rest[-1].event == "run_completed"
    assert "fix" not in {f.data["node_id"] for f in rest}
    run = await get_run(sessions, run_id)
    assert run is not None and run.status == "completed"


async def test_approvals_that_do_not_fit_are_refused(postgres_url: str, redis_url: str) -> None:
    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        unknown = await client.post(
            f"/runs/{uuid4()}/approvals", json={"node_id": "gate", "decision": "approve"}
        )
        run_id = await post_gated_run(client)
        await until_waiting(client, run_id)
        wrong_gate = await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "writer", "decision": "approve"}
        )
        bad_decision = await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "gate", "decision": "maybe"}
        )
        first = await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "gate", "decision": "approve"}
        )
        again = await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "gate", "decision": "approve"}
        )
        await collect(client, run_id)

    assert unknown.status_code == 404
    assert wrong_gate.status_code == 409
    assert "waiting at gate 'gate', not 'writer'" in wrong_gate.text
    assert bad_decision.status_code == 422
    assert first.status_code == 202
    assert again.status_code == 409


GITHUB_REPO = {"url": "https://github.com/acme/hello"}


def without_gate() -> dict[str, Any]:
    spec = spec_json("valid/open-pr.json")
    spec["root"]["steps"] = [s for s in spec["root"]["steps"] if s["type"] != "gate"]
    return spec


@asynccontextmanager
async def github_connected(sessions: async_sessionmaker[AsyncSession]) -> AsyncGenerator[None]:
    """The default workspace linked to a GitHub App installation, for the duration."""
    await put_github_connection(sessions, DEFAULT_WORKSPACE_ID, 42, "acme")
    try:
        yield
    finally:
        await delete_connection(sessions, DEFAULT_WORKSPACE_ID, "github")


async def test_a_publishing_run_is_queued_when_github_is_connected(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with github_connected(sessions), api(postgres_url, redis_url) as client:
        response = await client.post(
            "/runs", json={"workflow": spec_json("valid/open-pr.json"), "repo": GITHUB_REPO}
        )

    assert response.status_code == 202, response.text
    # Off the queue again: no later test's worker may try to clone from GitHub.
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await redis.lrem(RUN_QUEUE, 0, response.json()["run_id"])  # pyright: ignore[reportUnknownMemberType]
    finally:
        await redis.aclose()


async def test_publishing_without_a_gate_is_refused(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    runs_before = await count_runs(sessions)
    async with github_connected(sessions), api(postgres_url, redis_url) as client:
        response = await client.post(
            "/runs", json={"workflow": without_gate(), "repo": GITHUB_REPO}
        )

    assert response.status_code == 422
    assert "node 'publish': github.openPR must come after a gate that follows 'writer'" in (
        response.text
    )
    assert await count_runs(sessions) == runs_before


@pytest.mark.parametrize(
    ("repo", "message"),
    [
        (None, "which need a `repo`"),
        ({"url": "https://gitlab.com/acme/hello"}, "which need a `repo` on GitHub"),
    ],
)
async def test_publishing_needs_a_repo_on_github(
    postgres_url: str, redis_url: str, repo: dict[str, Any] | None, message: str
) -> None:
    body: dict[str, Any] = {"workflow": spec_json("valid/open-pr.json")}
    if repo is not None:
        body["repo"] = repo
    async with api(postgres_url, redis_url) as client:
        response = await client.post("/runs", json=body)

    assert response.status_code == 422
    assert message in response.text


async def test_publishing_needs_a_github_connection(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    await delete_connection(sessions, DEFAULT_WORKSPACE_ID, "github")
    runs_before = await count_runs(sessions)
    async with api(postgres_url, redis_url) as client:
        response = await client.post(
            "/runs", json={"workflow": spec_json("valid/open-pr.json"), "repo": GITHUB_REPO}
        )

    assert response.status_code == 409
    assert "no GitHub connection" in response.text
    assert await count_runs(sessions) == runs_before


DOCS_RUN: dict[str, Any] = {
    "template": {"id": "generate-docs", "parameters": {"output_dir": "documentation"}},
    "repo": GITHUB_REPO,
}


async def test_a_template_run_stores_the_spec_it_builds(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with github_connected(sessions), api(postgres_url, redis_url) as client:
        response = await client.post("/runs", json=DOCS_RUN)

    assert response.status_code == 202, response.text
    run_id = response.json()["run_id"]
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await redis.lrem(RUN_QUEUE, 0, run_id)  # pyright: ignore[reportUnknownMemberType]
    finally:
        await redis.aclose()
    run = await get_run(sessions, UUID(run_id))
    assert run is not None
    assert run.spec.id == "generate-docs"
    assert "`documentation/README.md`" in run.spec.model_dump_json()
    summary = await get_run_summary(sessions, UUID(run_id))
    assert summary is not None and summary.template_id == "generate-docs"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            {**DOCS_RUN, "workflow": spec_json("valid/open-pr.json")},
            "one of `workflow`, `template`",
        ),
        ({"repo": GITHUB_REPO}, "one of `workflow`, `template` and `stored_workflow`"),
        ({**DOCS_RUN, "template": {"id": "nope"}}, "unknown template 'nope'"),
        (
            {**DOCS_RUN, "template": {"id": "generate-docs", "parameters": {"output_dir": "../x"}}},
            "parameters.output_dir:",
        ),
        (
            {**DOCS_RUN, "template": {"id": "generate-docs", "parameters": {"colour": "red"}}},
            "parameters.colour: Extra inputs are not permitted",
        ),
        ({"template": DOCS_RUN["template"]}, "uses repo.list_modules, which need a `repo`"),
    ],
)
async def test_bad_template_runs_are_refused(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    body: dict[str, Any],
    message: str,
) -> None:
    runs_before = await count_runs(sessions)
    async with api(postgres_url, redis_url) as client:
        response = await client.post("/runs", json=body)

    assert response.status_code == 422
    assert message in response.text
    assert await count_runs(sessions) == runs_before


# `GET /runs/stream`: live run summaries of a workspace.


@asynccontextmanager
async def summaries(
    client: httpx.AsyncClient, workspace_id: UUID | None = None
) -> AsyncGenerator[AsyncIterator[dict[str, Any]]]:
    """The `RunSummary` of each `run_summary` frame of the workspace's summaries stream."""
    params = {"workspace_id": str(workspace_id)} if workspace_id else {}
    async with client.stream("GET", "/runs/stream", params=params) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")

        async def frames() -> AsyncIterator[dict[str, Any]]:
            async for fields in read_sse(response.aiter_lines()):
                assert fields["event"] == "run_summary"
                yield json.loads(fields["data"])

        yield frames()


async def summaries_until(
    frames: AsyncIterator[dict[str, Any]], run_id: UUID, status: str
) -> list[dict[str, Any]]:
    """Every summary streamed up to the one where `run_id` has `status`."""
    seen: list[dict[str, Any]] = []
    async with asyncio.timeout(15):
        async for summary in frames:
            seen.append(summary)
            if summary["id"] == str(run_id) and summary["status"] == status:
                return seen
    raise AssertionError(f"the stream ended before {run_id} was {status}")


def statuses_of(seen: list[dict[str, Any]], run_id: UUID) -> list[str]:
    return [s["status"] for s in seen if s["id"] == str(run_id)]


@pytest.fixture
async def workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name="summaries stream"))
    return workspace_id


async def add_run(sessions: async_sessionmaker[AsyncSession], workspace_id: UUID) -> RunEventLog:
    """A queued run of `workspace_id` and the log to write its events through the sink."""
    spec = parse_spec(spec_json("valid/two-step-sequence.json"))
    run_id = await create_run(sessions, spec, "go", None, workspace_id)
    return RunEventLog(run_id, PostgresEventSink(sessions))


async def test_the_summaries_stream_follows_a_gated_run(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """A run's status changes reach the runs list live: waiting at the gate, then completed
    after approval. Changes made within one read (queued, running) may arrive as the latest
    one only."""
    async with (
        worker(postgres_url, redis_url),
        api(postgres_url, redis_url) as client,
        summaries(client) as frames,
    ):
        run_id = await post_gated_run(client)
        seen = await summaries_until(frames, run_id, "waiting")
        assert seen[-1]["waiting_gate"]["title"] == "Approve the notes"

        response = await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "gate", "decision": "approve"}
        )
        assert response.status_code == 202, response.text
        seen += await summaries_until(frames, run_id, "completed")

    statuses = statuses_of(seen, run_id)
    assert statuses.index("waiting") < statuses.index("completed")
    mine = [s for s in seen if s["id"] == str(run_id)]
    assert all(a != b for a, b in itertools.pairwise(mine)), "a summary was sent twice"
    assert mine[-1]["waiting_gate"] is None
    assert mine[-1]["duration_ms"] is not None


async def test_the_summaries_stream_skips_unchanged_runs_and_other_workspaces(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, workspace: UUID
) -> None:
    other = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other, name="other"))

    async with api(postgres_url, redis_url) as client, summaries(client, workspace) as frames:
        log = await add_run(sessions, workspace)
        elsewhere = await add_run(sessions, other)
        await log.emit("run_started")
        await elsewhere.emit("run_started")
        # Text deltas do not change the summary, so they send nothing.
        for text in ("a", "b", "c"):
            await log.emit("text_delta", node_id="draft", payload={"text": text})
            await asyncio.sleep(0.3)
        await elsewhere.emit("run_completed")
        await log.emit("run_completed")
        seen = await summaries_until(frames, log.run_id, "completed")

    assert {s["id"] for s in seen} == {str(log.run_id)}
    statuses = statuses_of(seen, log.run_id)
    assert statuses.count("running") == 1
    assert statuses[-1] == "completed"


async def test_the_summaries_stream_rechecks_without_a_notification(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    workspace: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A lost notification (or one missed while the listener reconnected) delays a change by
    at most `RECHECK_S`; it is never dropped."""
    monkeypatch.setattr(routes, "RECHECK_S", 0.3)
    async with api(postgres_url, redis_url) as client, summaries(client, workspace) as frames:
        log = await add_run(sessions, workspace)
        await summaries_until(frames, log.run_id, "queued")
        # Changed behind the sink's back: no NOTIFY is sent.
        async with sessions.begin() as session:
            await session.execute(
                update(Run)
                .where(Run.id == log.run_id)
                .values(status="cancelled", updated_at=func.now())
            )
        seen = await summaries_until(frames, log.run_id, "cancelled")

    assert statuses_of(seen, log.run_id) == ["cancelled"]


async def test_the_summaries_stream_of_an_unknown_workspace_is_404(
    postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        response = await client.get("/runs/stream", params={"workspace_id": str(uuid4())})

    assert response.status_code == 404


async def post_slow_run(client: httpx.AsyncClient) -> UUID:
    response = await client.post(
        "/runs",
        json={"workflow": spec_json("valid/single-agent.json"), "input": "one two three four five"},
    )
    assert response.status_code == 202, response.text
    return UUID(response.json()["run_id"])


async def until_event(client: httpx.AsyncClient, run_id: UUID, event: str) -> list[Frame]:
    """The run's frames up to its first `event`; the stream itself stays open."""
    frames: list[Frame] = []
    async with asyncio.timeout(15), contextlib.aclosing(stream(client, run_id)) as frames_in:
        async for _, frame in frames_in:
            frames.append(frame)
            if frame.event == event:
                return frames
    raise AssertionError(f"no {event}: {[f.event for f in frames]}")


async def test_a_running_run_is_cancelled_within_seconds(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with (
        worker(postgres_url, redis_url, step_delay_s=0.5),
        api(postgres_url, redis_url) as client,
    ):
        run_id = await post_slow_run(client)
        started = await until_event(client, run_id, "text_delta")
        response = await client.post(f"/runs/{run_id}/cancel")
        again = await client.post(f"/runs/{run_id}/cancel")
        rest = await collect(client, run_id, headers={"Last-Event-ID": str(started[-1].id)})

    assert response.status_code == 202, response.text
    assert response.json() == {"run_id": str(run_id), "status": "cancelling"}
    assert again.status_code == 202
    assert [f.event for f in rest][-2:] == ["node_cancelled", "run_cancelled"]
    assert rest[-1].data["payload"] == {"reason": "cancelled by user"}
    assert "message" not in {f.event for f in rest}
    run = await get_run(sessions, run_id)
    assert run is not None and run.status == "cancelled"


async def test_a_run_waiting_at_a_gate_is_cancelled_and_its_gate_closed(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        run_id = await post_gated_run(client)
        paused = await until_waiting(client, run_id)
        response = await client.post(f"/runs/{run_id}/cancel")
        approve = await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "gate", "decision": "approve"}
        )
        rest = await collect(client, run_id, headers={"Last-Event-ID": str(paused[-1].id)})

    assert response.status_code == 202, response.text
    assert approve.status_code == 409
    assert [(f.event, f.data["payload"]) for f in rest] == [
        ("run_cancelled", {"reason": "cancelled by user"})
    ]
    run = await get_run(sessions, run_id)
    assert run is not None and run.status == "cancelled"


async def test_a_queued_run_is_cancelled_by_the_worker_that_claims_it(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        run_id = await post_slow_run(client)
        response = await client.post(f"/runs/{run_id}/cancel")
        async with worker(postgres_url, redis_url):
            frames = await collect(client, run_id)

    assert response.status_code == 202, response.text
    assert [f.event for f in frames] == ["run_started", "run_cancelled"]
    assert frames[-1].data["payload"] == {"reason": "cancelled by user"}
    run = await get_run(sessions, run_id)
    assert run is not None and run.status == "cancelled"


async def test_cancelling_an_unknown_or_ended_run_is_refused(
    postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        unknown = await client.post(f"/runs/{uuid4()}/cancel")
        run_id = await post_slow_run(client)
        await collect(client, run_id)
        ended = await client.post(f"/runs/{run_id}/cancel")

    assert unknown.status_code == 404
    assert ended.status_code == 409
    assert "has already ended (completed)" in ended.text


# `POST /runs/{id}/rerun`: a new run linked to the one it repeats.


async def unqueue(redis_url: str, *run_ids: str) -> None:
    """Take runs off the queue: these tests have no worker, and the next test's worker must not
    pick them up."""
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        for run_id in run_ids:
            await redis.lrem(RUN_QUEUE, 0, run_id)  # pyright: ignore[reportUnknownMemberType]
    finally:
        await redis.aclose()


async def ended_run(
    sessions: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
    redis_url: str,
    body: dict[str, Any],
    status: str,
) -> str:
    """A run started with `body`, then set to `status` as a worker would have left it."""
    response = await client.post("/runs", json=body)
    assert response.status_code == 202, response.text
    run_id = response.json()["run_id"]
    await unqueue(redis_url, run_id)
    async with sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id == UUID(run_id))
            .values(status=status, failure_reason="boom" if status == "failed" else None)
        )
    return run_id


async def stored_row(sessions: async_sessionmaker[AsyncSession], run_id: str) -> Run:
    async with sessions() as session:
        row = await session.get(Run, UUID(run_id))
    assert row is not None
    return row


@pytest.mark.parametrize("status", ["failed", "cancelled", "completed"])
async def test_an_ended_run_is_rerun_as_a_new_linked_run(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, status: str
) -> None:
    async with github_connected(sessions), api(postgres_url, redis_url) as client:
        original_id = await ended_run(sessions, client, redis_url, DOCS_RUN, status)
        before = await stored_row(sessions, original_id)
        response = await client.post(f"/runs/{original_id}/rerun")
        assert response.status_code == 202, response.text
        new_id = response.json()["run_id"]
        # Other tests leave runs of their own in this database: list the docs runs only.
        listed = (await client.get("/runs", params={"template": "generate-docs"})).json()["items"]
        detail = (await client.get(f"/runs/{new_id}")).json()
    await unqueue(redis_url, new_id)

    original, rerun = await stored_row(sessions, original_id), await stored_row(sessions, new_id)
    assert new_id != original_id
    assert response.json()["events_url"].endswith(f"/runs/{new_id}/events")
    copied = ("spec", "input", "repo", "repo_url", "workspace_id", "template_id")
    assert {k: getattr(rerun, k) for k in copied} == {k: getattr(original, k) for k in copied}
    assert rerun.template_parameters == {"output_dir": "documentation"}
    assert (rerun.status, rerun.rerun_of, rerun.failure_reason) == ("queued", before.id, None)
    assert (rerun.trigger, detail["trigger"]) == ("rerun", "rerun")
    # The original is not changed.
    assert (original.status, original.updated_at, original.rerun_of) == (
        status,
        before.updated_at,
        None,
    )
    assert listed[0]["id"] == new_id and listed[0]["rerun_of"] == original_id
    assert detail["rerun_of"] == original_id
    # The rerun's detail draws the same workflow as the original's.
    assert WorkflowSpec.model_validate(detail["spec"]) == WorkflowSpec.model_validate(original.spec)


async def test_a_rerun_of_a_rerun_links_to_its_parent(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        first = await ended_run(
            sessions,
            client,
            redis_url,
            {"workflow": spec_json("valid/two-step-sequence.json")},
            "failed",
        )
        second = (await client.post(f"/runs/{first}/rerun")).json()["run_id"]
        await unqueue(redis_url, second)
        async with sessions.begin() as session:
            await session.execute(update(Run).where(Run.id == UUID(second)).values(status="failed"))
        third = (await client.post(f"/runs/{second}/rerun")).json()["run_id"]
    await unqueue(redis_url, third)

    assert (await stored_row(sessions, third)).rerun_of == UUID(second)
    assert (await stored_row(sessions, second)).rerun_of == UUID(first)


@pytest.mark.parametrize("status", ["queued", "running", "waiting"])
async def test_a_run_that_has_not_ended_is_not_rerun(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, status: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        run_id = await ended_run(
            sessions,
            client,
            redis_url,
            {"workflow": spec_json("valid/two-step-sequence.json")},
            status,
        )
        runs_before = await count_runs(sessions)
        response = await client.post(f"/runs/{run_id}/rerun")

    assert response.status_code == 409
    assert f"has not ended ({status})" in response.text
    assert await count_runs(sessions) == runs_before


async def test_rerunning_an_unknown_run_is_404(postgres_url: str, redis_url: str) -> None:
    async with api(postgres_url, redis_url) as client:
        response = await client.post(f"/runs/{uuid4()}/rerun")

    assert response.status_code == 404


async def test_a_publishing_run_is_not_rerun_once_github_is_disconnected(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        async with github_connected(sessions):
            run_id = await ended_run(sessions, client, redis_url, DOCS_RUN, "failed")
        runs_before = await count_runs(sessions)
        response = await client.post(f"/runs/{run_id}/rerun")

    assert response.status_code == 409
    assert "no GitHub connection" in response.text
    assert await count_runs(sessions) == runs_before


async def test_a_workflow_run_has_no_template_parameters(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        run_id = await ended_run(
            sessions,
            client,
            redis_url,
            {"workflow": spec_json("valid/two-step-sequence.json")},
            "completed",
        )

    row = await stored_row(sessions, run_id)
    assert (row.template_id, row.template_parameters) == (None, None)


async def stored_workflow_workspace(
    sessions: async_sessionmaker[AsyncSession], client: httpx.AsyncClient
) -> UUID:
    """A new workspace holding `draft-and-review` at version 2, whose writer is renamed."""
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name="stored"))
    params = {"workspace_id": str(workspace_id)}
    created = await client.post(
        "/workflows", params=params, json={"spec": spec_json("valid/two-step-sequence.json")}
    )
    assert created.status_code == 201, created.text
    rename = {"op": "setParam", "node_id": "writer", "path": "role", "value": "Editor"}
    patched = await client.patch(
        "/workflows/draft-and-review", params=params, json={"base_version": 1, "ops": [rename]}
    )
    assert patched.status_code == 201, patched.text
    return workspace_id


def writer_role(row: Run) -> str:
    root = parse_spec(row.spec).root
    assert isinstance(root, SequenceNode) and isinstance(root.steps[0], AgentNode)
    return root.steps[0].role


async def test_a_stored_workflow_version_is_run_and_recorded(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        workspace_id = await stored_workflow_workspace(sessions, client)
        older = await ended_run(
            sessions,
            client,
            redis_url,
            {
                "stored_workflow": {"id": "draft-and-review", "version": 1},
                "workspace_id": str(workspace_id),
                "trigger": "manual",
            },
            "completed",
        )
        latest = await client.post(
            "/runs",
            json={
                "stored_workflow": {"id": "draft-and-review"},
                "workspace_id": str(workspace_id),
            },
        )
        latest_id = latest.json()["run_id"]
        await unqueue(redis_url, latest_id)
        rerun = await client.post(f"/runs/{older}/rerun")
        await unqueue(redis_url, rerun.json()["run_id"])
        detail = (await client.get(f"/runs/{older}")).json()
        listed = (await client.get("/runs", params={"workspace_id": str(workspace_id)})).json()

    old_row = await stored_row(sessions, older)
    assert (old_row.workflow_id, old_row.workflow_version) == ("draft-and-review", 1)
    assert writer_role(old_row) == "Technical writer"
    assert (old_row.trigger, old_row.template_id) == ("manual", None)
    latest_row = await stored_row(sessions, latest_id)
    assert latest_row.workflow_version == 2
    assert writer_role(latest_row) == "Editor"
    rerun_row = await stored_row(sessions, rerun.json()["run_id"])
    assert (rerun_row.workflow_id, rerun_row.workflow_version) == ("draft-and-review", 1)
    assert detail["workflow"] == {
        "id": "draft-and-review",
        "name": "Draft and review",
        "version": 1,
    }
    assert [item["workflow"]["version"] for item in listed["items"]] == [1, 2, 1]


async def test_a_stored_workflow_run_is_refused_when_unknown_or_ambiguous(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        workspace_id = await stored_workflow_workspace(sessions, client)
        before = await count_runs(sessions)
        ws = {"workspace_id": str(workspace_id)}
        responses = [
            await client.post("/runs", json={"stored_workflow": {"id": "nope"}, **ws}),
            await client.post(
                "/runs", json={"stored_workflow": {"id": "draft-and-review", "version": 9}, **ws}
            ),
            await client.post(
                "/runs",
                json={
                    "stored_workflow": {"id": "draft-and-review"},
                    "workflow": spec_json("valid/two-step-sequence.json"),
                    **ws,
                },
            ),
            await client.post("/runs", json={"stored_workflow": {"id": "draft-and-review"}}),
        ]

    assert [r.status_code for r in responses] == [404, 404, 422, 404]
    assert responses[1].json()["detail"] == "workflow draft-and-review has no version 9"
    assert await count_runs(sessions) == before


async def test_a_stored_version_with_issues_is_not_run(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        workspace_id = await stored_workflow_workspace(sessions, client)
        params = {"workspace_id": str(workspace_id)}
        unknown_tool = {"op": "setParam", "node_id": "writer", "path": "tools", "value": ["nope"]}
        patched = await client.patch(
            "/workflows/draft-and-review",
            params=params,
            json={"base_version": 2, "ops": [unknown_tool]},
        )
        assert patched.status_code == 201, patched.text
        assert patched.json()["valid"] is False
        before = await count_runs(sessions)
        response = await client.post(
            "/runs", json={"stored_workflow": {"id": "draft-and-review"}, **params}
        )

    assert response.status_code == 422, response.text
    assert "version 3 of workflow draft-and-review cannot run" in response.json()["detail"]
    assert await count_runs(sessions) == before


async def policy_workspace(
    sessions: async_sessionmaker[AsyncSession], **limits: int | Decimal
) -> UUID:
    """A new workspace with its own run limits."""
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name="limits"))
    await replace_policy_overrides(sessions, workspace_id, PolicyOverrides.model_validate(limits))
    return workspace_id


async def test_a_workflow_above_the_workspace_limits_is_refused(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await policy_workspace(sessions, loop_iterations=2)
    body = {"workflow": spec_json("valid/review-loop.json"), "workspace_id": str(workspace_id)}

    async with api(postgres_url, redis_url) as client:
        response = await client.post("/runs", json=body)
        listed = (await client.get("/runs", params={"workspace_id": str(workspace_id)})).json()

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "policy_limits"
    assert detail["errors"] == [
        "loop 'revise' at root.steps[0]: max_iterations 3 is above the workspace limit of 2"
    ]
    assert detail["message"].startswith("The workflow is above the workspace's run limits: ")
    assert listed["items"] == []
    [issue] = detail["issues"]
    assert issue["code"] == "policy_limit"
    assert (issue["path"], issue["node_id"], issue["limit"], issue["value"]) == (
        "root.steps[0]",
        "revise",
        "loop_iterations",
        2,
    )
    assert issue["message"] == detail["errors"][0]


async def test_a_workflow_naming_an_unknown_tool_is_refused(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await policy_workspace(sessions)
    workflow = spec_json("valid/single-agent.json")
    workflow["root"]["tools"] = ["web.fetch"]
    body = {"workflow": workflow, "workspace_id": str(workspace_id)}

    async with api(postgres_url, redis_url) as client:
        response = await client.post("/runs", json=body)
        listed = (await client.get("/runs", params={"workspace_id": str(workspace_id)})).json()

    assert response.status_code == 422, response.text
    assert "unknown tool 'web.fetch'" in response.text
    assert listed["items"] == []


async def test_a_workflow_with_a_broken_port_schema_is_refused(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await policy_workspace(sessions)
    body = {
        "workflow": spec_json("invalid/port-remote-ref.json"),
        "workspace_id": str(workspace_id),
    }

    async with api(postgres_url, redis_url) as client:
        response = await client.post("/runs", json=body)
        listed = (await client.get("/runs", params={"workspace_id": str(workspace_id)})).json()

    assert response.status_code == 422, response.text
    assert "`$ref` 'https://example.com/findings.json' is not local" in response.text
    assert listed["items"] == []


async def test_a_run_keeps_the_limits_it_was_created_with(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await policy_workspace(sessions, agents_spawned=10, wall_time_s=600)
    body = {"workflow": spec_json("valid/review-loop.json"), "workspace_id": str(workspace_id)}

    async with api(postgres_url, redis_url) as client:
        run_id = await ended_run(sessions, client, redis_url, body, "failed")
        await replace_policy_overrides(sessions, workspace_id, PolicyOverrides(wall_time_s=60))
        stored = await get_run(sessions, UUID(run_id))
        response = await client.post(f"/runs/{run_id}/rerun")
    await unqueue(redis_url, response.json()["run_id"])

    assert stored is not None
    assert stored.policy == effective_policy(PolicyOverrides(agents_spawned=10, wall_time_s=600))
    # A rerun gets the workspace's limits as they are now.
    rerun = await get_run(sessions, UUID(response.json()["run_id"]))
    assert rerun is not None and rerun.policy == effective_policy(PolicyOverrides(wall_time_s=60))


async def test_a_rerun_above_the_current_limits_is_refused(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await policy_workspace(sessions)
    body = {"workflow": spec_json("valid/review-loop.json"), "workspace_id": str(workspace_id)}

    async with api(postgres_url, redis_url) as client:
        run_id = await ended_run(sessions, client, redis_url, body, "completed")
        await replace_policy_overrides(sessions, workspace_id, PolicyOverrides(loop_iterations=1))
        response = await client.post(f"/runs/{run_id}/rerun")

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "policy_limits"


def with_model(workflow: dict[str, Any], model: str) -> dict[str, Any]:
    """`workflow` (a single agent) running on `model`."""
    return {**workflow, "root": {**workflow["root"], "model": model}}


async def test_a_run_budget_replaces_the_workspace_default(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await policy_workspace(sessions, budget_usd=Decimal("2"))
    body = {"workflow": spec_json("valid/single-agent.json"), "workspace_id": str(workspace_id)}

    async with api(postgres_url, redis_url) as client:
        default = (await client.post("/runs", json=body)).json()["run_id"]
        own = (await client.post("/runs", json={**body, "budget_usd": 0.5})).json()["run_id"]
        listed = (await client.get(f"/runs/{own}")).json()
    for run_id in (default, own):
        await unqueue(redis_url, run_id)

    default_run, own_run = (
        await get_run(sessions, UUID(default)),
        await get_run(sessions, UUID(own)),
    )
    assert default_run is not None and default_run.policy.budget_usd == Decimal("2")
    assert own_run is not None and own_run.policy.budget_usd == Decimal("0.5")
    assert listed["usage"]["budget_usd"] == 0.5


async def test_a_workflow_budget_sits_between_the_run_and_the_workspace(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await policy_workspace(sessions, budget_usd=Decimal("2"))
    workflow = {**spec_json("valid/single-agent.json"), "budget_usd": 4}
    body = {"workflow": workflow, "workspace_id": str(workspace_id)}

    async with api(postgres_url, redis_url) as client:
        workflows = await ended_run(sessions, client, redis_url, body, "completed")
        own = (await client.post("/runs", json={**body, "budget_usd": 0.5})).json()["run_id"]
        rerun = (await client.post(f"/runs/{workflows}/rerun")).json()["run_id"]
    for run_id in (own, rerun):
        await unqueue(redis_url, run_id)

    budgets = [
        run.policy.budget_usd
        for run_id in (workflows, own, rerun)
        if (run := await get_run(sessions, UUID(run_id))) is not None
    ]
    assert budgets == [Decimal("4"), Decimal("0.5"), Decimal("4")]


async def test_a_workflow_budget_on_an_unpriced_model_is_refused(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await policy_workspace(sessions)
    workflow = with_model(spec_json("valid/single-agent.json"), "no-such-model")
    body = {"workflow": {**workflow, "budget_usd": 1}, "workspace_id": str(workspace_id)}

    async with api(postgres_url, redis_url) as client:
        refused = await client.post("/runs", json=body)

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "policy_limits"


async def test_a_run_without_a_budget_has_none(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await policy_workspace(sessions)
    body = {"workflow": spec_json("valid/single-agent.json"), "workspace_id": str(workspace_id)}

    async with api(postgres_url, redis_url) as client:
        run_id = (await client.post("/runs", json=body)).json()["run_id"]
        got = (await client.get(f"/runs/{run_id}")).json()
    await unqueue(redis_url, run_id)

    assert got["usage"]["budget_usd"] is None


@pytest.mark.parametrize("budget", [0, -1, 0.001])
async def test_a_budget_out_of_range_is_refused(
    postgres_url: str, redis_url: str, budget: float
) -> None:
    body = {"workflow": spec_json("valid/single-agent.json"), "budget_usd": budget}

    async with api(postgres_url, redis_url) as client:
        response = await client.post("/runs", json=body)

    assert response.status_code == 422


async def test_a_budget_on_an_unpriced_model_is_refused(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await policy_workspace(sessions)
    workflow = with_model(spec_json("valid/single-agent.json"), "no-such-model")
    body = {"workflow": workflow, "workspace_id": str(workspace_id)}

    async with api(postgres_url, redis_url) as client:
        refused = await client.post("/runs", json={**body, "budget_usd": 1})
        unbudgeted = await client.post("/runs", json=body)
    await unqueue(redis_url, unbudgeted.json()["run_id"])

    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "policy_limits"
    [error] = detail["errors"]
    assert "model 'no-such-model' has no price, so the budget cannot be enforced" in error
    # Without a budget an unpriced model runs; its cost shows as incomplete.
    assert unbudgeted.status_code == 202


async def test_a_rerun_takes_its_own_budget_or_the_current_default(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    workspace_id = await policy_workspace(sessions)
    body = {
        "workflow": spec_json("valid/single-agent.json"),
        "workspace_id": str(workspace_id),
        "budget_usd": 3,
    }

    async with api(postgres_url, redis_url) as client:
        run_id = await ended_run(sessions, client, redis_url, body, "completed")
        await replace_policy_overrides(
            sessions, workspace_id, PolicyOverrides(budget_usd=Decimal("1"))
        )
        default = (await client.post(f"/runs/{run_id}/rerun")).json()["run_id"]
        own = (await client.post(f"/runs/{run_id}/rerun", json={"budget_usd": 7})).json()["run_id"]
    for new_id in (default, own):
        await unqueue(redis_url, new_id)

    default_run, own_run = (
        await get_run(sessions, UUID(default)),
        await get_run(sessions, UUID(own)),
    )
    assert default_run is not None and default_run.policy.budget_usd == Decimal("1")
    assert own_run is not None and own_run.policy.budget_usd == Decimal("7")
    assert default_run.spent == 0


def calling(workflow_id: str, *steps: dict[str, Any]) -> dict[str, Any]:
    root = {"type": "sequence", "id": "main", "steps": list(steps)}
    return {"spec_version": "0", "id": workflow_id, "name": "Caller", "root": root}


def a(node_id: str, role: str = "R") -> dict[str, Any]:
    return {"type": "agent", "id": node_id, "role": role, "instructions": "Go."}


def call(node_id: str, workflow_id: str, version: int) -> dict[str, Any]:
    return {"type": "subflow", "id": node_id, "workflow": {"id": workflow_id, "version": version}}


async def child_workspace(
    sessions: async_sessionmaker[AsyncSession], client: httpx.AsyncClient
) -> UUID:
    """A new workspace holding `child` (agents `x` then `y`) at version 2, whose `x` is renamed."""
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name="subflows"))
    params = {"workspace_id": str(workspace_id)}
    child = {**calling("child", a("x", "First"), a("y")), "name": "Child"}
    created = await client.post("/workflows", params=params, json={"spec": child})
    assert created.status_code == 201, created.text
    rename = {"op": "setParam", "node_id": "x", "path": "role", "value": "Renamed"}
    patched = await client.patch(
        "/workflows/child", params=params, json={"base_version": 1, "ops": [rename]}
    )
    assert patched.status_code == 201, patched.text
    return workspace_id


async def test_a_run_calls_a_stored_workflow_at_the_version_it_names(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Done when (6.5): one workflow calls another by id + version. The run keeps a copy of the
    version it called, runs it inside itself, and a rerun calls the same version."""
    async with api(postgres_url, redis_url) as client:
        workspace_id = await child_workspace(sessions, client)
        body = {
            "workflow": calling("caller", a("before"), call("run_child", "child", 1), a("after")),
            "workspace_id": str(workspace_id),
            "input": "go",
        }
        async with worker(postgres_url, redis_url):
            response = await client.post("/runs", json=body)
            assert response.status_code == 202, response.text
            run_id = UUID(response.json()["run_id"])
            frames = await collect(client, run_id)
        detail = (await client.get(f"/runs/{run_id}")).json()
        rerun = await client.post(f"/runs/{run_id}/rerun")
        assert rerun.status_code == 202, rerun.text
        await unqueue(redis_url, rerun.json()["run_id"])

    assert frames[-1].event == "run_completed"
    started = [f.data.get("node_id") for f in frames if f.event == "node_started"]
    assert started == ["before", "run_child", "x", "y", "after"]
    [entry] = [f for f in frames if f.event == "node_started" and f.data["node_id"] == "run_child"]
    assert entry.data["payload"]["workflow"] == {"id": "child", "version": 1, "name": "Child"}
    row = await stored_row(sessions, str(run_id))
    copies: Any = row.subflows
    written: Any = row.spec
    assert set(copies) == {"child@1"}
    assert copies["child@1"]["root"]["steps"][0]["role"] == "First"
    # The spec kept is the one written: the call, not the workflow it calls.
    assert written["root"]["steps"][1] == {
        **call("run_child", "child", 1),
        "input": None,
        "rationale": None,
    }
    assert detail["calls"]["run_child"]["workflow"] == {
        "id": "child",
        "version": 1,
        "name": "Child",
    }
    assert [s["id"] for s in detail["calls"]["run_child"]["root"]["steps"]] == ["x", "y"]
    # The caller's root is `main` too: the called one runs renamed.
    assert detail["calls"]["run_child"]["renamed"] == {"run_child-main": "main"}
    copy = await stored_row(sessions, rerun.json()["run_id"])
    assert copy.subflows == row.subflows


async def test_a_call_that_cannot_run_refuses_the_run(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        workspace_id = await child_workspace(sessions, client)
        ws = {"workspace_id": str(workspace_id)}
        before = await count_runs(sessions)
        missing = await client.post(
            "/runs", json={"workflow": calling("caller", call("c", "child", 9)), **ws}
        )
        clash = await client.post(
            "/runs",
            json={"workflow": calling("caller", call("c", "child", 1), a("y", ""))} | ws,
        )
        validated = await client.post(
            "/workflows/child/validate",
            params=ws,
            json={"workflow": calling("child", a("z"), call("again", "child", 2)), **ws},
        )

    assert missing.status_code == 422
    assert [(i["code"], i["node_id"]) for i in missing.json()["detail"]["issues"]] == [
        ("subflow_unknown", "c")
    ]
    # Not a clash of ids (the called `y` runs renamed), but the caller's own empty role.
    assert clash.status_code == 422
    assert await count_runs(sessions) == before
    assert validated.status_code == 200, validated.text
    assert [(i["code"], i["node_id"]) for i in validated.json()["issues"]] == [
        ("subflow_cycle", "again")
    ]


# --- Jira (7.2) ---------------------------------------------------------------------------------


def jira_workflow() -> dict[str, Any]:
    """A gated static comment: needs a connected Jira, not a repo."""
    return {
        "spec_version": "0",
        "id": "jira-note",
        "name": "Jira note",
        "root": {
            "type": "sequence",
            "id": "main",
            "steps": [
                {"type": "gate", "id": "ok", "title": "Post?"},
                {
                    "type": "tool",
                    "id": "post",
                    "tool": "jira.comment",
                    "args": {"issue": "API-1", "body": "Released in 1.4."},
                },
            ],
        },
    }


async def jira_workspace(
    sessions: async_sessionmaker[AsyncSession], *, needs_attention: str | None = None
) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"jira-{workspace_id.hex[:6]}"))
    keys = LocalKeyProvider(os.urandom(KEY_BYTES))
    await put_jira_connection(
        sessions,
        keys,
        workspace_id,
        SecretStr(
            '{"access_token": "a", "refresh_token": "r", '
            '"expires_at": "2030-01-01T00:00:00+00:00", "scopes": []}'
        ),
        account="Ada Example",
        scopes=(),
        sites=[JiraSiteRef("fake-cloud-acme", "https://acme.atlassian.net", "Acme")],
    )
    if needs_attention is not None:
        await mark_jira_needs_attention(sessions, workspace_id, needs_attention)
    return workspace_id


async def test_a_jira_workflow_needs_a_usable_jira_connection(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    bare = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=bare, name="no jira"))
    marked = await jira_workspace(sessions, needs_attention="invalid_grant")
    connected = await jira_workspace(sessions)
    runs_before = await count_runs(sessions)

    async with api(postgres_url, redis_url) as client:
        refused = [
            await client.post(
                "/runs", json={"workflow": jira_workflow(), "workspace_id": str(workspace)}
            )
            for workspace in (bare, marked)
        ]
        accepted = await client.post(
            "/runs", json={"workflow": jira_workflow(), "workspace_id": str(connected)}
        )

    for response in refused:
        assert response.status_code == 409
        assert "jira_not_connected" in response.text
    assert accepted.status_code == 202
    assert await count_runs(sessions) == runs_before + 1


async def test_the_jira_template_lists_jira_in_what_it_requires(
    postgres_url: str, redis_url: str
) -> None:
    async with api(postgres_url, redis_url) as client:
        response = await client.get("/templates")

    found = {t["id"]: t["requires"] for t in response.json()}
    assert found["jira-issue-answer"] == ["claude", "github", "jira"]


async def test_dismissals_are_refused_where_there_is_no_review_to_dismiss(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Phase 13.6: `dismissed` is for an approval at a gate with a review; a reject, or a gate
    without one, is refused with `dismiss_not_allowed` and the run stays paused."""
    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        run_id = await post_selecting_run(client)
        await until_waiting(client, run_id)
        reject = await client.post(
            f"/runs/{run_id}/approvals",
            json={"node_id": "pick", "decision": "reject", "dismissed": ["a"]},
        )
        approve = await client.post(
            f"/runs/{run_id}/approvals",
            json={"node_id": "pick", "decision": "approve", "selection": ["a"], "dismissed": ["a"]},
        )
        gate = await client.get(f"/runs/{run_id}/gate")

    assert reject.status_code == 422, reject.text
    assert reject.json()["detail"]["code"] == "dismiss_not_allowed"
    assert approve.status_code == 422, approve.text
    assert approve.json()["detail"]["code"] == "dismiss_not_allowed"
    assert gate.status_code == 200 and gate.json()["review"] is None


async def test_a_send_back_is_refused_where_there_is_no_review_to_send_back(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Phase 13.12: `send_back` is for a request for changes at a gate with a review; anywhere
    else, or with another decision, it is `send_back_not_allowed`, and the run stays paused."""
    async with worker(postgres_url, redis_url), api(postgres_url, redis_url) as client:
        run_id = await post_selecting_run(client)
        await until_waiting(client, run_id)
        changes = await client.post(
            f"/runs/{run_id}/approvals",
            json={"node_id": "pick", "decision": "changes", "send_back": ["a"]},
        )
        approve = await client.post(
            f"/runs/{run_id}/approvals",
            json={"node_id": "pick", "decision": "approve", "selection": ["a"], "send_back": ["a"]},
        )

    assert changes.status_code == 422, changes.text
    assert changes.json()["detail"]["code"] == "send_back_not_allowed"
    assert approve.status_code == 422, approve.text


# Circuit breakers (13.7)


class RepeatsThenFinishes:
    """An agent runtime whose `b` repeats a failing call the first time it runs and answers the
    next time."""

    def __init__(self) -> None:
        missing = ScriptedToolExecutor(
            {"repo.read_file": ToolOutput(text="no such file", is_error=True)}
        )
        usage = Usage(model="m", input_tokens=1, output_tokens=1, estimated_usd=0.0)
        calls: list[Step] = [CallTool("repo.read_file", {"path": "gone.md"}) for _ in range(6)]
        self._trips = FakeRuntime({"b": [*calls, usage]}, tools=missing)
        self._fine = FakeRuntime({"b": [Message(text="it is gone"), usage]}, tools=missing)
        self.asked = 0

    def start(self, request: AgentRequest) -> AgentRun:
        if request.node_id != "b":
            return self._fine.start(request)
        self.asked += 1
        return (self._trips if self.asked == 1 else self._fine).start(request)


def breaker_spec() -> WorkflowSpec:
    return parse_spec(
        {
            "spec_version": "0",
            "id": "breakers",
            "name": "Breakers",
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [
                    {"type": "agent", "id": "a", "role": "A", "instructions": "Go."},
                    {
                        "type": "agent",
                        "id": "b",
                        "role": "B",
                        "instructions": "Read the file.",
                        "tools": ["repo.read_file"],
                    },
                ],
            },
        }
    )


async def paused_by_a_breaker(sessions: async_sessionmaker[AsyncSession], redis_url: str) -> UUID:
    run_id = await create_run(sessions, breaker_spec(), "go")
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_run(redis, run_id)
    finally:
        await redis.aclose()
    async with asyncio.timeout(15):
        while True:
            run = await get_run(sessions, run_id)
            if run is not None and run.status == "waiting":
                return run_id
            await asyncio.sleep(0.05)


async def test_a_breaker_pause_is_read_through_the_api_and_resumed_with_approve(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    runtime = RepeatsThenFinishes()
    async with (
        worker(postgres_url, redis_url, runtime=runtime),
        api(postgres_url, redis_url) as client,
    ):
        run_id = await paused_by_a_breaker(sessions, redis_url)

        detail = await client.get(f"/runs/{run_id}")
        listed = await client.get("/runs")
        gate = await client.get(f"/runs/{run_id}/gate")
        refused = await client.post(
            f"/runs/{run_id}/approvals",
            json={
                "node_id": "b",
                "decision": "changes",
                "comments": [{"item": "x", "text": "no"}],
            },
        )
        edited = await client.post(
            f"/runs/{run_id}/approvals",
            json={
                "node_id": "b",
                "decision": "approve",
                "edits": [{"node_id": "b", "path": "a.md", "content": "x"}],
            },
        )
        still = await client.get(f"/runs/{run_id}")
        resumed = await client.post(
            f"/runs/{run_id}/approvals", json={"node_id": "b", "decision": "approve"}
        )
        async with asyncio.timeout(15):
            while True:
                if (await client.get(f"/runs/{run_id}")).json()["status"] == "completed":
                    break
                await asyncio.sleep(0.05)

    body = detail.json()
    assert body["status"] == "waiting"
    assert body["breaker_trips"] == 1
    assert body["waiting_gate"]["node_id"] == "b"
    assert body["waiting_gate"]["breaker"] == "repeat"
    assert body["waiting_gate"]["reason"] == (
        "repo.read_file failed 3 times with the same error in one step"
    )
    assert body["waiting_gate"]["expires_at"] is not None
    row = next(r for r in listed.json()["items"] if r["id"] == str(run_id))
    assert row["waiting_gate"]["breaker"] == "repeat"
    assert gate.status_code == 200, gate.text
    shown = gate.json()
    assert shown["node_id"] == "b"
    assert shown["breaker"]["breaker"] == "repeat"
    assert shown["breaker"]["trigger"] == "errors"
    assert (shown["breaker"]["threshold"], shown["breaker"]["observed"]) == (3, 3)
    assert shown["breaker"]["details"] == {
        "tool": "repo.read_file",
        "arguments": {"path": "gone.md"},
        "error": "no such file",
    }
    for response in (refused, edited):
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "breaker_decision_invalid"
    assert still.json()["status"] == "waiting"
    assert resumed.status_code == 202, resumed.text
    assert resumed.json()["decision"] == "approve"
    assert runtime.asked == 2
