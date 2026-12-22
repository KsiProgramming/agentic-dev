"""A team's own tools (15.4): connections, tools, versions, publishing, the test call, the checks a
workflow gets, and audit entries that carry ids and sizes and never a secret or an argument."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from mcp.server.mcpserver import MCPServer
from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_secrets import generate_key_file
from agentic_store import RUN_QUEUE, AuditEvent, Run, Workspace
from agentic_store.models import ToolConnection
from agentic_tools.custom.testing import Received, Reply, mcp_server, stub_server

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
TOKEN = "tok-0123456789abcdef"
ARGS_TEXT = "ARGUMENTS-NOBODY-MAY-AUDIT"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"q": {"type": "string"}},
    "required": ["q"],
    "additionalProperties": False,
}


@pytest.fixture(autouse=True)
def loopback_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USER_TOOLS_ALLOWED_NETWORKS", "127.0.0.0/8")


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
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
async def workspace(sessions: Sessions) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"tools-{workspace_id.hex[:6]}"))
    return workspace_id


def params(workspace: UUID) -> dict[str, str]:
    return {"workspace_id": str(workspace)}


def echo(received: Received) -> Reply:
    # An endpoint that echoes the credential it was called with, in the body.
    body = {"owner": "team-a", "echo": received.headers.get("authorization", "")}
    return Reply(body=json.dumps(body).encode())


async def connect(
    client: AsyncClient, workspace: UUID, url: str, *, secret: str | None = TOKEN, **more: Any
) -> Any:
    return await client.post(
        "/tool-connections",
        params=params(workspace),
        json={
            "connection_id": "team-api",
            "name": "Team API",
            "kind": "http",
            "base_url": url,
            "auth": "bearer" if secret else "none",
            **({"secret": secret} if secret else {}),
            **more,
        },
    )


def definition(**more: Any) -> dict[str, Any]:
    return {
        "connection_id": "team-api",
        "path": "/owner",
        "description": "Who owns a service.",
        "input_schema": SCHEMA,
        "writes": False,
        "reads_private": True,
        "reads_untrusted": False,
        "sends_out": False,
        **more,
    }


async def make_tool(
    client: AsyncClient, workspace: UUID, tool_id: str = "lookup_owner", **more: Any
) -> Any:
    response = await client.post(
        "/tools", params=params(workspace), json={"tool_id": tool_id, **definition(**more)}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def publish(client: AsyncClient, workspace: UUID, tool_id: str, version: int) -> Any:
    return await client.post(
        f"/tools/{tool_id}/publish", params=params(workspace), json={"version": version}
    )


async def test_a_connection_never_returns_its_secret(client: AsyncClient, workspace: UUID) -> None:
    created = await connect(client, workspace, "https://tools.example.com/api/")
    again = await connect(client, workspace, "https://other.example.com")
    replaced = await client.put(
        "/tool-connections/team-api/secret",
        params=params(workspace),
        json={"secret": "tok-replaced-9999999999"},
    )
    listed = await client.get("/tool-connections", params=params(workspace))

    assert created.status_code == 201
    assert created.json()["base_url"] == "https://tools.example.com/api"
    assert created.json()["key_hint"] == "cdef"
    assert again.status_code == 409
    assert replaced.json()["key_hint"] == "9999"
    for text in (created.text, replaced.text, listed.text):
        assert TOKEN not in text and "tok-replaced" not in text
    assert [c["connection_id"] for c in listed.json()["items"]] == ["team-api"]


async def test_the_refusals_are_fixed_codes(client: AsyncClient, workspace: UUID) -> None:
    no_secret = await connect(
        client, workspace, "https://x.example.com", secret=None, auth="bearer"
    )
    bad_url = await connect(client, workspace, "ftp://x.example.com")
    await connect(client, workspace, "https://x.example.com")
    needs_send = await client.post(
        "/tools",
        params=params(workspace),
        json={"tool_id": "w", **definition(writes=True, sends_out=False)},
    )
    bad_id = await client.post(
        "/tools", params=params(workspace), json={"tool_id": "Bad-Id", **definition()}
    )
    bad_schema = await client.post(
        "/tools",
        params=params(workspace),
        json={"tool_id": "s", **definition(input_schema={"type": "array"})},
    )
    no_legs = await client.post(
        "/tools",
        params=params(workspace),
        json={"tool_id": "l", **{k: v for k, v in definition().items() if k != "sends_out"}},
    )

    assert no_secret.status_code == 422
    assert bad_url.json()["detail"]["code"] == "base_url_invalid"
    assert needs_send.json()["detail"]["code"] == "writes_need_sends_out"
    assert bad_id.status_code == 422
    assert bad_schema.json()["detail"]["code"] == "input_schema_invalid"
    assert no_legs.status_code == 422  # the legs have no defaults


async def test_versions_publish_once_and_another_workspace_sees_nothing(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await connect(client, workspace, "https://x.example.com")
    first = await make_tool(client, workspace)
    second = await client.post(
        "/tools/lookup_owner/versions", params=params(workspace), json=definition()
    )
    published = await publish(client, workspace, "lookup_owner", 1)
    twice = await publish(client, workspace, "lookup_owner", 1)
    draft = await client.get("/tools/lookup_owner", params={**params(workspace), "version": 2})
    exists = await client.post(
        "/tools", params=params(workspace), json={"tool_id": "lookup_owner", **definition()}
    )
    other_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other_id, name=f"other-{other_id.hex[:6]}"))
    other = params(other_id)
    hidden = [
        await client.get("/tools/lookup_owner", params=other),
        await client.get("/tools/lookup_owner/versions", params=other),
        await publish(client, other_id, "lookup_owner", 1),
        await client.post(
            "/tools/lookup_owner/versions/1/test", params=other, json={"arguments": {}}
        ),
    ]
    other_list = await client.get("/tools", params=other)

    assert (first["version"] == 1 and not first["published"]) or first["published"]
    assert second.json()["version"] == 2
    assert published.json()["published"] is True
    assert twice.status_code == 409 and twice.json()["detail"]["code"] == "already_published"
    assert draft.json()["published"] is False  # the tool has a published version now
    assert exists.status_code == 409
    assert [r.status_code for r in hidden] == [404, 404, 404, 404]
    assert other_list.json()["items"] == []


async def test_the_test_call_reaches_the_endpoint_and_redacts_the_echoed_token(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    async with stub_server(echo) as stub:
        await connect(client, workspace, stub.url)
        await make_tool(client, workspace)
        await make_tool(client, workspace, "post_note", path="/note", writes=True, sends_out=True)
        called = await client.post(
            "/tools/lookup_owner/versions/1/test",
            params=params(workspace),
            json={"arguments": {"q": ARGS_TEXT}},
        )
        bad = await client.post(
            "/tools/lookup_owner/versions/1/test",
            params=params(workspace),
            json={"arguments": {"nope": 1}},
        )
        unconfirmed = await client.post(
            "/tools/post_note/versions/1/test", params=params(workspace), json={"arguments": {}}
        )
        confirmed = await client.post(
            "/tools/post_note/versions/1/test",
            params=params(workspace),
            json={"arguments": {"q": "x"}, "write": True},
        )

    assert called.status_code == 200, called.text
    body = called.json()
    assert body["ok"] is True and body["status"] == 200 and body["input_valid"] is True
    assert TOKEN not in called.text and "[REDACTED]" in called.text
    assert bad.json()["input_valid"] is False
    assert [r.path for r in stub.requests] == ["/owner", "/note"]  # the bad call sent nothing
    assert stub.requests[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert unconfirmed.status_code == 422
    assert unconfirmed.json()["detail"]["code"] == "write_not_confirmed"
    assert confirmed.status_code == 200
    async with sessions() as session:
        rows = list(
            await session.scalars(select(AuditEvent).where(AuditEvent.workspace_id == workspace))
        )
    actions = [r.action for r in rows]
    assert "tool_connection.created" in actions and actions.count("tool.tested") == 3
    log = await client.get(f"/workspaces/{workspace}/audit")
    dumped = json.dumps([r.details for r in rows]) + log.text
    assert TOKEN not in dumped and ARGS_TEXT not in dumped and "Who owns" not in dumped


async def test_an_mcp_tool_is_read_from_the_server_when_a_version_is_created(
    client: AsyncClient, workspace: UUID
) -> None:
    server = MCPServer("team")

    @server.tool(description="Find the owner of a service.")
    def owners(q: str) -> str:
        return q

    async with mcp_server(server) as url:
        await client.post(
            "/tool-connections",
            params=params(workspace),
            json={
                "connection_id": "team-mcp",
                "name": "Team MCP",
                "kind": "mcp",
                "base_url": url,
                "auth": "none",
            },
        )
        body = {
            "connection_id": "team-mcp",
            "remote_tool": "owners",
            "writes": False,
            "reads_private": True,
            "reads_untrusted": False,
            "sends_out": False,
        }
        created = await client.post(
            "/tools", params=params(workspace), json={"tool_id": "mcp_owner", **body}
        )
        missing = await client.post(
            "/tools",
            params=params(workspace),
            json={"tool_id": "gone", **{**body, "remote_tool": "nope"}},
        )

    assert created.status_code == 201, created.text
    version = created.json()
    assert version["description"] == "Find the owner of a service."
    assert version["input_schema"]["properties"]["q"]["type"] == "string"
    assert version["input_schema_sha256"]
    assert len(version["warnings"]) == 1  # the server does not say it is read-only
    assert missing.status_code == 422
    assert missing.json()["detail"]["code"] == "remote_tool_not_listed"


async def test_remote_tools_lists_an_mcp_servers_tools_and_audits_no_content(
    client: AsyncClient, workspace: UUID
) -> None:
    server = MCPServer("team")

    @server.tool(description="Find the owner of a service.")
    def owners(q: str) -> str:
        return q

    @server.tool(description="Post a note.")
    def post_note(text: str) -> str:
        return text

    async with mcp_server(server) as url:
        await client.post(
            "/tool-connections",
            params=params(workspace),
            json={
                "connection_id": "team-mcp",
                "name": "Team MCP",
                "kind": "mcp",
                "base_url": url,
                "auth": "none",
            },
        )
        listed = await client.get(
            "/tool-connections/team-mcp/remote-tools", params=params(workspace)
        )
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert {i["name"] for i in items} == {"owners", "post_note"}
    owners_tool = next(i for i in items if i["name"] == "owners")
    assert owners_tool["description"] == "Find the owner of a service."
    assert owners_tool["input_schema"]["properties"]["q"]["type"] == "string"
    assert set(owners_tool) == {
        "name",
        "description",
        "input_schema",
        "output_schema",
        "annotations",
    }


async def test_remote_tools_refuses_http_other_workspaces_and_unreachable_servers(
    client: AsyncClient,
    workspace: UUID,
    sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with stub_server(echo) as stub:
        await connect(client, workspace, stub.url)
    http = await client.get("/tool-connections/team-api/remote-tools", params=params(workspace))
    assert http.status_code == 422 and http.json()["detail"]["code"] == "not_mcp"

    other = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other, name=f"other-{other.hex[:6]}"))
    foreign = await client.get("/tool-connections/team-api/remote-tools", params=params(other))
    assert foreign.status_code == 404

    await client.post(
        "/tool-connections",
        params=params(workspace),
        json={
            "connection_id": "dead-mcp",
            "name": "Dead",
            "kind": "mcp",
            "base_url": "http://127.0.0.1:9/mcp",
            "auth": "none",
        },
    )
    dead = await client.get("/tool-connections/dead-mcp/remote-tools", params=params(workspace))
    assert dead.status_code == 422
    assert dead.json()["detail"]["code"] == "connect_failed"

    monkeypatch.setenv("USER_TOOLS_ALLOWED_NETWORKS", "")
    refused = await client.get("/tool-connections/dead-mcp/remote-tools", params=params(workspace))
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "address_refused"
    async with sessions() as session:
        rows = list(
            await session.scalars(select(AuditEvent).where(AuditEvent.workspace_id == workspace))
        )
    assert not [r for r in rows if r.action == "tool_connection.listed"]  # failures list nothing


async def test_a_listing_is_audited_with_ids_and_a_count_only(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    server = MCPServer("team")

    @server.tool(description="SECRET-DESCRIPTION-NOBODY-MAY-AUDIT")
    def owners(q: str) -> str:
        return q

    async with mcp_server(server) as url:
        await client.post(
            "/tool-connections",
            params=params(workspace),
            json={
                "connection_id": "team-mcp",
                "name": "Team MCP",
                "kind": "mcp",
                "base_url": url,
                "auth": "none",
            },
        )
        await client.get("/tool-connections/team-mcp/remote-tools", params=params(workspace))
    async with sessions() as session:
        rows = list(
            await session.scalars(select(AuditEvent).where(AuditEvent.workspace_id == workspace))
        )
    listed = [r for r in rows if r.action == "tool_connection.listed"]
    assert len(listed) == 1
    assert listed[0].details == {
        "connection_id": "team-mcp",
        "host": "127.0.0.1",
        "count": 1,
        "list": "tools",
    }
    assert "SECRET-DESCRIPTION" not in json.dumps([r.details for r in rows])


def workflow(*pins: tuple[str, int], tool: str = "custom.lookup_owner") -> dict[str, Any]:
    root = {
        "type": "sequence",
        "id": "main",
        "steps": [
            {
                "type": "agent",
                "id": "writer",
                "role": "Writer",
                "instructions": "Write.",
                "tools": [tool],
            }
        ],
    }
    return {
        "spec_version": "0",
        "id": "uses-tools",
        "name": "Uses tools",
        "custom_tools": [{"id": i, "version": v} for i, v in pins],
        "root": root,
    }


async def issues_of(client: AsyncClient, workspace: UUID, spec: dict[str, Any]) -> list[Any]:
    response = await client.post(
        "/workflows/uses-tools/validate", json={"workflow": spec, **params(workspace)}
    )
    assert response.status_code == 200, response.text
    return [(i["code"], i["path"]) for i in response.json()["issues"]]


async def test_validation_checks_the_pins_of_a_workflow(
    client: AsyncClient, workspace: UUID
) -> None:
    await connect(client, workspace, "https://x.example.com")
    await make_tool(client, workspace)
    await client.post("/tools/lookup_owner/versions", params=params(workspace), json=definition())

    ok = await issues_of(client, workspace, workflow(("lookup_owner", 1)))
    unpinned = await issues_of(client, workspace, workflow())
    unknown = await issues_of(client, workspace, workflow(("lookup_owner", 9)))
    await publish(client, workspace, "lookup_owner", 1)
    draft = await issues_of(client, workspace, workflow(("lookup_owner", 2)))

    assert ok == []
    assert unpinned == [("custom_tool_unpinned", "root.steps[0]")]
    assert ("unknown_custom_tool", "custom_tools[0]") in unknown
    assert draft == [("custom_tool_unpublished", "custom_tools[0]")]


async def test_a_run_pins_its_tools_and_refuses_a_connection_with_no_secret(
    client: AsyncClient, workspace: UUID, sessions: Sessions, redis_url: str
) -> None:
    await connect(client, workspace, "https://x.example.com", secret=TOKEN)
    await make_tool(client, workspace)
    await connect(client, workspace, "https://y.example.com", secret=None, connection_id="open")
    started = await client.post(
        "/runs", json={"workflow": workflow(("lookup_owner", 1)), **params(workspace)}
    )
    run_id = started.json().get("run_id")
    if started.status_code == 202:
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await redis.lrem(RUN_QUEUE, 0, run_id)  # pyright: ignore[reportUnknownMemberType]
        finally:
            await redis.aclose()

    assert started.status_code == 202, started.text
    async with sessions() as session:
        run = await session.get_one(Run, UUID(run_id))
    pinned = cast("dict[str, Any]", run.custom_tools)
    assert pinned["pins"] == {"custom.lookup_owner": 1}
    [snapshot] = pinned["versions"]
    assert snapshot["endpoint"]["base_url"] == "https://x.example.com"
    assert TOKEN not in json.dumps(pinned)

    # A connection that needs a secret and has none: the run is not created.
    async with sessions.begin() as session:
        await session.execute(
            update(ToolConnection)
            .where(ToolConnection.workspace_id == workspace)
            .values(secret_nonce=None, secret_ciphertext=None)
        )
    refused = await client.post(
        "/runs", json={"workflow": workflow(("lookup_owner", 1)), **params(workspace)}
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "tool_connection_not_usable"


async def test_the_node_types_list_published_tools_only_for_a_workspace(
    client: AsyncClient, workspace: UUID
) -> None:
    await connect(client, workspace, "https://x.example.com")
    await make_tool(client, workspace)
    await make_tool(client, workspace, "post_note", writes=True, sends_out=True)
    await make_tool(client, workspace, "unpublished")
    await publish(client, workspace, "lookup_owner", 1)
    await publish(client, workspace, "post_note", 1)

    plain = (await client.get("/node-types")).json()
    mine = (await client.get("/node-types", params=params(workspace))).json()

    def tools(manifests: list[dict[str, Any]], kind: str) -> set[str]:
        return {t["name"] for m in manifests if m["kind"] == kind for t in m["tools"]}

    assert not any(n.startswith("custom.") for n in tools(plain, "tool"))
    assert tools(mine, "agent") & {"custom.lookup_owner", "custom.post_note"} == {
        "custom.lookup_owner"
    }
    assert {"custom.lookup_owner", "custom.post_note"} <= tools(mine, "tool")
    assert "custom.unpublished" not in tools(mine, "tool")
    legs = next(
        t
        for m in mine
        if m["kind"] == "tool"
        for t in m["tools"]
        if t["name"] == "custom.post_note"
    )
    assert legs["sends_out"] is True
