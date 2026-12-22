"""The MCP explorer's API (15.8): sessions, their limits and their ends, the History's stream,
and audit entries that hold no URI, argument or answer.

The app is served by a real uvicorn: `ASGITransport` buffers a whole response, so it cannot read
a stream that stays open."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.custom_tools.explorer import ExplorerRegistry
from agentic_api.settings import Settings
from agentic_secrets import generate_key_file
from agentic_store import AuditEvent, Workspace
from agentic_tools.custom.testing import explorer_server, mcp_server

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
type Frame = tuple[str, int | None, dict[str, Any]]
type Until = Callable[[list[Frame]], bool]
TOKEN = "tok-0123456789abcdef"
ARGS_TEXT = "ARGUMENTS-NOBODY-MAY-AUDIT"


@pytest.fixture(autouse=True)
def loopback_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USER_TOOLS_ALLOWED_NETWORKS", "127.0.0.0/8")


@pytest.fixture
def app(postgres_url: str, redis_url: str, tmp_path: Path, sessions: Sessions) -> FastAPI:
    master_key = tmp_path / "master.key"
    generate_key_file(master_key)
    return create_app(
        Settings(database_url=postgres_url, redis_url=redis_url, master_key_file=master_key)
    )


@pytest.fixture
async def client(app: FastAPI, stub: tuple[str, list[str]]) -> AsyncIterator[httpx.AsyncClient]:
    # `stub` is asked for here so it stops after the app, which holds a stream to it.
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on")
    )
    task = asyncio.create_task(server.serve())
    async with asyncio.timeout(20):
        while not server.started:  # noqa: ASYNC110
            await asyncio.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
            yield client
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 30)


@pytest.fixture
async def stub() -> AsyncIterator[tuple[str, list[str]]]:
    calls: list[str] = []
    async with mcp_server(explorer_server(calls, echo=TOKEN)) as url:
        yield url, calls


@pytest.fixture
async def workspace(sessions: Sessions) -> UUID:
    return await new_workspace(sessions)


async def new_workspace(sessions: Sessions) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"explorer-{workspace_id.hex[:6]}"))
    return workspace_id


def params(workspace: UUID) -> dict[str, str]:
    return {"workspace_id": str(workspace)}


async def connect(
    client: httpx.AsyncClient,
    workspace: UUID,
    url: str,
    *,
    connection_id: str = "stub",
    kind: str = "mcp",
) -> None:
    response = await client.post(
        "/tool-connections",
        params=params(workspace),
        json={
            "connection_id": connection_id,
            "name": "Stub",
            "kind": kind,
            "base_url": url,
            "auth": "bearer",
            "secret": TOKEN,
        },
    )
    assert response.status_code == 201, response.text


def ended_with(found: list[Frame]) -> bool:
    return found[-1][0] == "closed"


def finished(method: str, times: int = 1) -> Until:
    """`times` requests of `method` answered."""

    def check(found: list[Frame]) -> bool:
        return (
            sum(1 for *_, d in found if d.get("method") == method and d.get("status") == "ok")
            >= times
        )

    return check


def path(connection_id: str = "stub") -> str:
    return f"/tool-connections/{connection_id}/explorer-sessions"


async def open_session(
    client: httpx.AsyncClient, workspace: UUID, connection_id: str = "stub"
) -> dict[str, Any]:
    response = await client.post(path(connection_id), params=params(workspace))
    assert response.status_code == 201, response.text
    return response.json()


async def frames(
    client: httpx.AsyncClient,
    workspace: UUID,
    session_id: str,
    *,
    until: Until,
    last_event_id: int | None = None,
) -> list[Frame]:
    """The stream's frames `(event, id, data)` until `until(found)` is true or it ends."""
    found: list[Frame] = []
    headers = {} if last_event_id is None else {"Last-Event-ID": str(last_event_id)}
    async with (
        asyncio.timeout(20),
        client.stream(
            "GET", f"{path()}/{session_id}/events", params=params(workspace), headers=headers
        ) as response,
    ):
        assert response.status_code == 200
        frame: dict[str, str] = {}
        async for line in response.aiter_lines():
            if line.startswith(":"):
                continue
            if line:
                key, _, value = line.partition(": ")
                frame[key] = value
                continue
            if "data" in frame:
                event_id = frame.get("id")
                found.append(
                    (
                        frame.get("event", "message"),
                        None if event_id is None else int(event_id),
                        json.loads(frame["data"]),
                    )
                )
                if until(found):
                    return found
            frame = {}
    return found


async def gone(response: httpx.Response) -> None:
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "session_gone"


async def test_explore_and_audit_without_content(
    client: httpx.AsyncClient,
    stub: tuple[str, list[str]],
    workspace: UUID,
    sessions: Sessions,
) -> None:
    await connect(client, workspace, stub[0])
    opened = await open_session(client, workspace)
    assert opened["name"] == "explorer-stub" and opened["version"] == "1.2.3"
    assert opened["protocol_version"] == "2026-07-28" and opened["notification_stream"]
    assert opened["capabilities"]["tools"] and opened["capabilities"]["prompts"]
    base = f"{path()}/{opened['session_id']}"

    lists = {
        name: (await client.get(f"{base}/{name}", params=params(workspace))).json()["items"]
        for name in ("tools", "resources", "resource-templates", "prompts")
    }
    assert {t["name"] for t in lists["tools"]} >= {"lookup", "post_note"}
    assert lists["resource-templates"][0]["variables"] == ["topic"]

    read = await client.post(
        f"{base}/read-resource",
        params=params(workspace),
        json={"uri_template": "notes://{topic}", "values": {"topic": ARGS_TEXT}},
    )
    assert read.json()["contents"][0]["text"] == f"note about {ARGS_TEXT}"
    binary = await client.post(
        f"{base}/read-resource", params=params(workspace), json={"uri": "bin://logo"}
    )
    assert binary.json()["contents"][0] == {
        "uri": "bin://logo",
        "mime_type": "image/png",
        "text": None,
        "binary": True,
        "size": 1024,
    }
    prompt = await client.post(
        f"{base}/get-prompt",
        params=params(workspace),
        json={"name": "review", "arguments": {"area": ARGS_TEXT}},
    )
    assert prompt.status_code == 200, prompt.text
    tried = await client.post(
        f"{base}/call-tool",
        params=params(workspace),
        json={"name": "lookup", "arguments": {"path": ARGS_TEXT}},
    )
    assert tried.json()["ok"], tried.text
    ping = await client.post(f"{base}/ping", params=params(workspace))
    assert ping.json()["ok"] and ping.json()["method"] == "server/discover"

    seen = await frames(
        client, workspace, opened["session_id"], until=finished("server/discover", 2)
    )
    called = next(d for _, _, d in seen if d.get("method") == "tools/call")
    detail = await client.get(f"{base}/exchanges/{called['seq']}", params=params(workspace))
    assert detail.json()["request"]["params"]["name"] == "lookup"
    assert detail.json()["response"]["result"]["structuredContent"]["path"] == ARGS_TEXT

    everything = json.dumps([seen, lists, read.json(), prompt.json(), tried.json(), detail.json()])
    assert TOKEN not in everything

    async with sessions() as session:
        rows = (
            await session.scalars(select(AuditEvent).where(AuditEvent.workspace_id == workspace))
        ).all()
    actions = [r.action for r in rows]
    for action in ("session_opened", "listed", "resource_read", "prompt_rendered", "tool_tried"):
        assert f"tool_connection.{action}" in actions
    audited = json.dumps([r.details for r in rows])
    for hidden in (TOKEN, ARGS_TEXT, "notes://", "bin://", "note about", "platform"):
        assert hidden not in audited
    listed = sorted(str(r.details["list"]) for r in rows if r.action == "tool_connection.listed")
    assert listed == ["prompts", "resource_templates", "resources", "tools"]


async def test_only_mcp_and_only_its_own_workspace_and_connection(
    client: httpx.AsyncClient,
    stub: tuple[str, list[str]],
    workspace: UUID,
    sessions: Sessions,
) -> None:
    await connect(client, workspace, stub[0])
    await connect(client, workspace, stub[0], connection_id="other")
    await connect(client, workspace, stub[0], connection_id="web", kind="http")
    refused = await client.post(path("web"), params=params(workspace))
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "not_mcp"

    stranger = await new_workspace(sessions)
    assert (await client.post(path(), params=params(stranger))).status_code == 404

    opened = await open_session(client, workspace)
    sid = opened["session_id"]
    await gone(await client.get(f"{path()}/{sid}/tools", params=params(stranger)))
    await gone(await client.get(f"{path('other')}/{sid}/tools", params=params(workspace)))
    await gone(await client.get(f"{path()}/nope/tools", params=params(workspace)))
    await gone(await client.get(f"{path()}/nope/events", params=params(workspace)))


async def test_nothing_is_sent_for_an_unconfirmed_write_or_bad_arguments(
    client: httpx.AsyncClient, stub: tuple[str, list[str]], workspace: UUID
) -> None:
    url, calls = stub
    await connect(client, workspace, url)
    base = f"{path()}/{(await open_session(client, workspace))['session_id']}"
    unconfirmed = await client.post(
        f"{base}/call-tool",
        params=params(workspace),
        json={"name": "post_note", "arguments": {"title": "t"}},
    )
    assert unconfirmed.status_code == 422
    assert unconfirmed.json()["detail"]["code"] == "write_not_confirmed"
    invalid = await client.post(
        f"{base}/call-tool",
        params=params(workspace),
        json={"name": "post_note", "arguments": {"nope": 1}, "confirm": True},
    )
    assert invalid.json()["code"] == "input_invalid" and not invalid.json()["input_valid"]
    assert calls == []

    confirmed = await client.post(
        f"{base}/call-tool",
        params=params(workspace),
        json={"name": "post_note", "arguments": {"title": "t"}, "confirm": True},
    )
    assert confirmed.json()["ok"] and calls == ["post_note"]


async def test_last_event_id_replays_with_no_gap_and_no_duplicate(
    client: httpx.AsyncClient, stub: tuple[str, list[str]], workspace: UUID
) -> None:
    await connect(client, workspace, stub[0])
    opened = await open_session(client, workspace)
    sid, base = opened["session_id"], f"{path()}/{opened['session_id']}"
    await client.get(f"{base}/tools", params=params(workspace))

    first = await frames(client, workspace, sid, until=finished("tools/list"))
    last = max(i for _, i, _ in first if i is not None)
    await client.get(f"{base}/prompts", params=params(workspace))
    again = await frames(client, workspace, sid, until=finished("prompts/list"), last_event_id=last)

    ids = [i for _, i, _ in first + again if i is not None]
    assert ids == sorted(set(ids)) and all(i > last for _, i, _ in again if i is not None)
    seqs = {d["seq"] for *_, d in first + again if "seq" in d}
    assert seqs == set(range(1, max(seqs) + 1))


async def test_a_session_ends_on_delete_idle_lifetime_and_a_new_secret(
    client: httpx.AsyncClient,
    stub: tuple[str, list[str]],
    workspace: UUID,
    app: FastAPI,
) -> None:
    registry: ExplorerRegistry = app.state.explorer
    await connect(client, workspace, stub[0])

    async def ended(sid: str, reason: str, act: Callable[[], Awaitable[None]]) -> None:
        stream = asyncio.create_task(frames(client, workspace, sid, until=ended_with))
        await asyncio.sleep(0.3)
        await act()
        assert (await stream)[-1][2] == {"reason": reason}
        await gone(await client.get(f"{path()}/{sid}/tools", params=params(workspace)))

    sid = (await open_session(client, workspace))["session_id"]

    async def delete() -> None:
        response = await client.delete(f"{path()}/{sid}", params=params(workspace))
        assert response.status_code == 204

    await ended(sid, "closed", delete)

    sid = (await open_session(client, workspace))["session_id"]

    async def replace() -> None:
        await client.put(
            "/tool-connections/stub/secret",
            params=params(workspace),
            json={"secret": "tok-replaced-9999999999"},
        )

    await ended(sid, "secret_replaced", replace)

    registry.lifetime_s = 0.5
    sid = (await open_session(client, workspace))["session_id"]

    async def wait() -> None:
        await asyncio.sleep(1.5)

    await ended(sid, "expired", wait)

    registry.lifetime_s, registry.idle_s = 60, 0.5
    sid = (await open_session(client, workspace))["session_id"]
    # An open stream keeps it; without one and without a request it goes.
    stream = asyncio.create_task(frames(client, workspace, sid, until=ended_with))
    await asyncio.sleep(2)
    assert not stream.done()
    stream.cancel()
    await asyncio.gather(stream, return_exceptions=True)
    await asyncio.sleep(2.5)
    await gone(await client.get(f"{path()}/{sid}/tools", params=params(workspace)))


async def test_the_limits_refuse_before_anything_is_sent(
    client: httpx.AsyncClient,
    stub: tuple[str, list[str]],
    workspace: UUID,
    sessions: Sessions,
    app: FastAPI,
) -> None:
    registry: ExplorerRegistry = app.state.explorer
    registry.per_workspace, registry.per_process = 2, 3
    other = await new_workspace(sessions)
    for where in (workspace, other):
        await connect(client, where, stub[0])
    await open_session(client, workspace)
    await open_session(client, workspace)
    full = await client.post(path(), params=params(workspace))
    assert full.status_code == 429 and full.json()["detail"]["code"] == "too_many_sessions"
    await open_session(client, other)
    assert (await client.post(path(), params=params(other))).status_code == 429
    assert len(registry) == 3


async def test_shutting_down_leaves_no_session(
    app: FastAPI, stub: tuple[str, list[str]], workspace: UUID
) -> None:
    before = asyncio.all_tasks()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        await connect(client, workspace, stub[0])
        await open_session(client, workspace)
        assert len(app.state.explorer) == 1
    assert len(app.state.explorer) == 0
    await asyncio.sleep(0.2)
    left = {
        t
        for t in asyncio.all_tasks() - before
        if "ExplorerSession" in repr(t) or "McpSession" in repr(t)
    }
    assert not left
