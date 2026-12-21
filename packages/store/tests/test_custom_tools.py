"""User tools (15.4): append-only versions and publications, an immutable endpoint, a secret that
is stored encrypted and never audited, workspace scoping, the pins a run keeps."""

import json
import os
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_runtime.custom_tools import (
    CustomToolVersionData,
    PinnedCustomTools,
    custom_tools_column,
    schema_digest,
)
from agentic_secrets import KEY_BYTES, LocalKeyProvider
from agentic_store import (
    AuditEvent,
    ConnectionExistsError,
    ConnectionInvalidError,
    ConnectionNotFoundError,
    NewToolVersion,
    Run,
    ToolExistsError,
    ToolNotFoundError,
    ToolVersionInvalidError,
    ToolVersionNotFoundError,
    WorkspaceNotFoundError,
    add_tool_version,
    audit_tool_tested,
    connection_secret,
    connections_usable,
    create_connection,
    create_rerun,
    create_run,
    create_tool,
    create_workspace,
    get_run,
    get_tool,
    latest_published_tools,
    list_tool_connections,
    list_tool_versions,
    list_tools,
    load_custom_versions,
    publish_tool_version,
    set_connection_secret,
)
from agentic_store.models import ToolConnection
from agentic_store.workflows import AlreadyPublishedError

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
KEYS = LocalKeyProvider(os.urandom(KEY_BYTES))
TOKEN = "tok-super-secret-4242"
DESCRIPTION = "who owns this path, in words nobody may log"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"path": {"type": "string", "description": "schema-text-nobody-may-log"}},
    "required": ["path"],
}


async def new_workspace(sessions: Sessions) -> UUID:
    return (await create_workspace(sessions, f"tools-{uuid4().hex[:8]}")).id


async def new_connection(
    sessions: Sessions,
    workspace_id: UUID,
    connection_id: str = "team-api",
    *,
    kind: str = "http",
    auth: str = "bearer",
    secret: str | None = TOKEN,
) -> None:
    await create_connection(
        sessions,
        KEYS,
        workspace_id,
        connection_id=connection_id,
        name="Team API",
        kind=kind,
        base_url="https://tools.example.com/v1/",
        auth=auth,
        header_name="X-Api-Key" if auth == "header" else None,
        secret=SecretStr(secret) if secret is not None else None,
    )


def version(connection_id: str = "team-api", **changes: Any) -> NewToolVersion:
    fields: dict[str, Any] = {
        "connection_id": connection_id,
        "path": "/owner",
        "description": DESCRIPTION,
        "input_schema": SCHEMA,
        "writes": False,
        "reads_private": True,
        "reads_untrusted": False,
        "sends_out": False,
    }
    fields.update(changes)
    return NewToolVersion.model_validate(fields)


async def new_tool(sessions: Sessions, workspace_id: UUID, tool_id: str = "lookup_owner") -> None:
    await new_connection(sessions, workspace_id)
    await create_tool(sessions, workspace_id, tool_id=tool_id, version=version())


async def test_versions_and_publications_are_append_only(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await new_tool(sessions, workspace_id)
    await publish_tool_version(sessions, workspace_id, "lookup_owner", 1)

    for statement in (
        "UPDATE custom_tool_versions SET description = 'x' WHERE workspace_id = :w",
        "DELETE FROM custom_tool_versions WHERE workspace_id = :w",
        "UPDATE custom_tool_publications SET version = 1 WHERE workspace_id = :w",
        "DELETE FROM custom_tool_publications WHERE workspace_id = :w",
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            async with sessions.begin() as session:
                await session.execute(text(statement), {"w": workspace_id})


async def test_the_secret_is_stored_encrypted_and_replaced_without_a_version(
    sessions: Sessions,
) -> None:
    workspace_id = await new_workspace(sessions)
    await new_tool(sessions, workspace_id)

    listed = await list_tool_connections(sessions, workspace_id)
    assert [c.connection_id for c in listed] == ["team-api"]
    assert listed[0].has_secret and listed[0].key_hint == "4242"
    assert TOKEN not in listed[0].model_dump_json()
    async with sessions() as session:
        row = (await session.scalars(select(ToolConnection))).first()
        assert row is not None and row.secret_ciphertext is not None
        assert TOKEN.encode() not in row.secret_ciphertext
    secret = await connection_secret(sessions, KEYS, workspace_id, "team-api")
    assert secret is not None and secret.get_secret_value() == TOKEN

    out = await set_connection_secret(
        sessions, KEYS, workspace_id, "team-api", SecretStr("another-9999")
    )

    assert out.key_hint == "9999"
    replaced = await connection_secret(sessions, KEYS, workspace_id, "team-api")
    assert replaced is not None and replaced.get_secret_value() == "another-9999"
    assert [
        v.version for v in await list_tool_versions(sessions, workspace_id, "lookup_owner")
    ] == [1]


async def test_the_secret_of_a_connection_cannot_be_read_as_another_workspaces(
    sessions: Sessions,
) -> None:
    first = await new_workspace(sessions)
    second = await new_workspace(sessions)
    await new_connection(sessions, first)
    await new_connection(sessions, second, secret="second-secret-0000")

    one = await connection_secret(sessions, KEYS, first, "team-api")
    two = await connection_secret(sessions, KEYS, second, "team-api")

    assert one is not None and one.get_secret_value() == TOKEN
    assert two is not None and two.get_secret_value() == "second-secret-0000"


async def test_the_endpoint_of_a_connection_never_changes(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await new_connection(sessions, workspace_id)

    for column, value in (
        ("base_url", "https://evil.example.com"),
        ("kind", "mcp"),
        ("auth", "none"),
        ("header_name", "X-Other"),
        ("connection_id", "other"),
    ):
        with pytest.raises(DBAPIError, match="never changes"):
            async with sessions.begin() as session:
                await session.execute(
                    text(f"UPDATE tool_connections SET {column} = :v WHERE workspace_id = :w"),
                    {"v": value, "w": workspace_id},
                )
    # the name and the secret columns are free
    async with sessions.begin() as session:
        await session.execute(
            text("UPDATE tool_connections SET name = 'Renamed' WHERE workspace_id = :w"),
            {"w": workspace_id},
        )
    assert (await list_tool_connections(sessions, workspace_id))[0].name == "Renamed"


async def test_a_connection_is_checked(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)

    async def make(**changes: Any) -> None:
        fields: dict[str, Any] = {
            "connection_id": "ok",
            "name": "Ok",
            "kind": "http",
            "base_url": "https://tools.example.com",
            "auth": "bearer",
            "header_name": None,
            "secret": SecretStr(TOKEN),
        }
        fields.update(changes)
        await create_connection(sessions, KEYS, workspace_id, **fields)

    refused = {
        "base_url_invalid": [
            {"base_url": "ftp://x.example.com"},
            {"base_url": "https://user:pw@x.example.com"},
            {"base_url": "https://x.example.com/?q=1"},
            {"base_url": "https://x.example.com/#f"},
            {"base_url": "https:///nohost"},
            {"base_url": "not a url"},
        ],
        "secret_required": [{"secret": None}, {"secret": SecretStr("")}],
        "secret_not_allowed": [{"auth": "none"}],
        "header_name_invalid": [{"auth": "header"}, {"header_name": "X-Key"}],
        "kind_invalid": [{"kind": "grpc"}],
        "auth_invalid": [{"auth": "basic"}],
        "connection_id_invalid": [{"connection_id": "Bad Id"}],
    }
    for code, cases in refused.items():
        for case in cases:
            with pytest.raises(ConnectionInvalidError) as caught:
                await make(**case)
            assert caught.value.code == code, case
    await make(base_url="http://127.0.0.1:8080/api//")
    assert (await list_tool_connections(sessions, workspace_id))[0].base_url == (
        "http://127.0.0.1:8080/api"
    )
    with pytest.raises(ConnectionExistsError):
        await make()
    with pytest.raises(WorkspaceNotFoundError):
        await create_connection(
            sessions,
            KEYS,
            uuid4(),
            connection_id="a",
            name="A",
            kind="http",
            base_url="https://a.example.com",
            auth="none",
            header_name=None,
            secret=None,
        )


async def test_every_call_is_scoped_to_its_workspace(sessions: Sessions) -> None:
    mine = await new_workspace(sessions)
    theirs = await new_workspace(sessions)
    await new_tool(sessions, mine)

    assert await list_tools(sessions, theirs) == []
    assert await list_tool_connections(sessions, theirs) == []
    with pytest.raises(ToolNotFoundError):
        await get_tool(sessions, theirs, "lookup_owner")
    with pytest.raises(ToolNotFoundError):
        await list_tool_versions(sessions, theirs, "lookup_owner")
    with pytest.raises(ToolNotFoundError):
        await publish_tool_version(sessions, theirs, "lookup_owner", 1)
    with pytest.raises(ToolNotFoundError):
        await add_tool_version(sessions, theirs, "lookup_owner", version())
    with pytest.raises(ConnectionNotFoundError):
        await create_tool(sessions, theirs, tool_id="lookup_owner", version=version())
    with pytest.raises(ConnectionNotFoundError):
        await connection_secret(sessions, KEYS, theirs, "team-api")
    with pytest.raises(ConnectionNotFoundError):
        await set_connection_secret(sessions, KEYS, theirs, "team-api", SecretStr("x1234"))
    assert await load_custom_versions(sessions, theirs, [("lookup_owner", 1)]) == {}
    assert await latest_published_tools(sessions, theirs) == []
    assert await connections_usable(sessions, theirs, ["team-api"]) == ["team-api"]
    assert (await get_tool(sessions, mine, "lookup_owner")).version == 1


async def test_versions_are_numbered_and_a_tool_keeps_its_connection(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await new_tool(sessions, workspace_id)
    await new_connection(sessions, workspace_id, "other")

    second = await add_tool_version(
        sessions, workspace_id, "lookup_owner", version(description="v2")
    )

    assert second.version == 2
    assert second.input_schema_sha256 == schema_digest(SCHEMA)
    assert (await get_tool(sessions, workspace_id, "lookup_owner")).version == 2
    assert (await get_tool(sessions, workspace_id, "lookup_owner", 1)).description == DESCRIPTION
    with pytest.raises(ToolVersionInvalidError) as caught:
        await add_tool_version(sessions, workspace_id, "lookup_owner", version("other"))
    assert caught.value.code == "connection_mismatch"
    with pytest.raises(ToolVersionNotFoundError):
        await get_tool(sessions, workspace_id, "lookup_owner", 9)
    with pytest.raises(ToolExistsError):
        await create_tool(sessions, workspace_id, tool_id="lookup_owner", version=version())


async def test_the_legs_are_required_and_a_writing_tool_sends_out(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await new_connection(sessions, workspace_id)
    base: dict[str, Any] = {
        "connection_id": "team-api",
        "path": "/x",
        "description": "d",
        "input_schema": SCHEMA,
        "writes": False,
        "reads_private": False,
        "reads_untrusted": False,
        "sends_out": False,
    }
    for leg in ("writes", "reads_private", "reads_untrusted", "sends_out"):
        with pytest.raises(ValidationError):
            NewToolVersion.model_validate({k: v for k, v in base.items() if k != leg})

    with pytest.raises(ToolVersionInvalidError) as caught:
        await create_tool(
            sessions,
            workspace_id,
            tool_id="writer",
            version=NewToolVersion.model_validate({**base, "writes": True}),
        )
    assert caught.value.code == "writes_need_sends_out"
    # the database holds the rule too
    with pytest.raises(IntegrityError, match="ck_custom_tool_versions_writes_send"):
        async with sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO custom_tools (workspace_id, tool_id, latest_version) "
                    "VALUES (:w, 'raw', 1)"
                ),
                {"w": workspace_id},
            )
            await session.execute(
                text(
                    "INSERT INTO custom_tool_versions (workspace_id, tool_id, version, "
                    "connection_id, description, input_schema, writes, reads_private, "
                    "reads_untrusted, sends_out, timeout_s, input_schema_sha256) VALUES "
                    "(:w, 'raw', 1, 'team-api', 'd', '{}', true, false, false, false, 10, 'x')"
                ),
                {"w": workspace_id},
            )
    ok = await create_tool(
        sessions,
        workspace_id,
        tool_id="writer",
        version=NewToolVersion.model_validate({**base, "writes": True, "sends_out": True}),
    )
    assert ok.writes and ok.sends_out


async def test_a_version_must_fit_its_connection_and_its_schema(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await new_connection(sessions, workspace_id)
    await new_connection(sessions, workspace_id, "remote", kind="mcp", auth="none", secret=None)

    async def code_of(connection_id: str, **changes: Any) -> str:
        with pytest.raises(ToolVersionInvalidError) as caught:
            await create_tool(
                sessions,
                workspace_id,
                tool_id="t",
                version=version(connection_id, **changes),
            )
        return caught.value.code

    assert await code_of("team-api", path=None) == "path_invalid"
    assert await code_of("team-api", path="owner") == "path_invalid"
    assert await code_of("team-api", path="/a/../b") == "path_invalid"
    assert await code_of("team-api", remote_tool="x") == "path_invalid"
    assert await code_of("remote") == "remote_tool_invalid"  # has a path
    assert await code_of("remote", path=None) == "remote_tool_invalid"
    assert await code_of("team-api", input_schema={"type": "array"}) == "input_schema_invalid"
    assert await code_of("team-api", output_schema={"type": "array"}) == "output_schema_invalid"
    with pytest.raises(ConnectionNotFoundError):
        await create_tool(sessions, workspace_id, tool_id="t", version=version("missing"))
    with pytest.raises(ValidationError):
        version(timeout_s=61)
    with pytest.raises(ValidationError):
        version(description="x" * 1025)
    mcp = await create_tool(
        sessions, workspace_id, tool_id="t", version=version("remote", path=None, remote_tool="r")
    )
    assert mcp.remote_tool == "r" and mcp.endpoint.kind == "mcp"


async def test_publishing_decides_what_may_be_pinned(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await new_tool(sessions, workspace_id)
    await add_tool_version(sessions, workspace_id, "lookup_owner", version(description="v2"))
    refs = [("lookup_owner", 1), ("lookup_owner", 2), ("lookup_owner", 3)]

    never = await load_custom_versions(sessions, workspace_id, refs)
    assert {k: v.published for k, v in never.items()} == {
        ("lookup_owner", 1): True,
        ("lookup_owner", 2): True,
    }
    assert await latest_published_tools(sessions, workspace_id) == []
    assert (await list_tools(sessions, workspace_id))[0].published_version is None

    published = await publish_tool_version(sessions, workspace_id, "lookup_owner", 1)
    assert published.published_at is not None and published.published
    with pytest.raises(AlreadyPublishedError):
        await publish_tool_version(sessions, workspace_id, "lookup_owner", 1)
    with pytest.raises(ToolVersionNotFoundError):
        await publish_tool_version(sessions, workspace_id, "lookup_owner", 7)

    after = await load_custom_versions(sessions, workspace_id, refs)
    assert {k: v.published for k, v in after.items()} == {
        ("lookup_owner", 1): True,
        ("lookup_owner", 2): False,
    }
    latest = await latest_published_tools(sessions, workspace_id)
    assert [(v.tool_id, v.version) for v in latest] == [("lookup_owner", 1)]
    assert latest[0].endpoint.base_url == "https://tools.example.com/v1"
    assert latest[0].endpoint.auth == "bearer"
    summary = (await list_tools(sessions, workspace_id))[0]
    assert (summary.latest_version, summary.published_version) == (2, 1)
    versions = await list_tool_versions(sessions, workspace_id, "lookup_owner")
    assert [(v.version, v.published) for v in versions] == [(2, False), (1, True)]
    # a draft added after the publication is a draft too
    third = await add_tool_version(sessions, workspace_id, "lookup_owner", version())
    assert not third.published
    await publish_tool_version(sessions, workspace_id, "lookup_owner", 3)
    assert [v.version for v in await latest_published_tools(sessions, workspace_id)] == [3]


async def test_connections_usable_names_the_ones_without_a_secret(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await new_connection(sessions, workspace_id, "open", auth="none", secret=None)
    await new_connection(sessions, workspace_id, "keyed")
    # a connection of a workspace whose secret is missing: only a raw row can lack it
    async with sessions.begin() as session:
        await session.execute(
            text(
                "INSERT INTO tool_connections (id, workspace_id, connection_id, name, kind, "
                "base_url, auth) VALUES (:i, :w, 'bare', 'Bare', 'http', 'https://b.example.com', "
                "'bearer')"
            ),
            {"i": uuid4(), "w": workspace_id},
        )

    unusable = await connections_usable(
        sessions, workspace_id, ["open", "keyed", "bare", "missing", "bare"]
    )

    assert unusable == ["bare", "missing"]
    assert await connections_usable(sessions, workspace_id, []) == []
    bare = next(
        c for c in await list_tool_connections(sessions, workspace_id) if c.connection_id == "bare"
    )
    assert not bare.has_secret
    await set_connection_secret(sessions, KEYS, workspace_id, "bare", SecretStr("fixed-0001"))
    assert await connections_usable(sessions, workspace_id, ["bare"]) == []
    with pytest.raises(ConnectionInvalidError):
        await set_connection_secret(sessions, KEYS, workspace_id, "open", SecretStr("x"))


async def test_audit_entries_hold_ids_and_never_secrets_or_text(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await new_tool(sessions, workspace_id)
    await set_connection_secret(sessions, KEYS, workspace_id, "team-api", SecretStr("next-5555"))
    await add_tool_version(sessions, workspace_id, "lookup_owner", version(description="v2"))
    await publish_tool_version(sessions, workspace_id, "lookup_owner", 1)
    await audit_tool_tested(sessions, workspace_id, "lookup_owner", 1, ok=False, code="timeout")

    async with sessions() as session:
        rows = list(
            await session.scalars(select(AuditEvent).where(AuditEvent.workspace_id == workspace_id))
        )
    actions = [row.action for row in rows if row.action.startswith("tool")]
    assert sorted(actions) == [
        "tool.created",
        "tool.published",
        "tool.tested",
        "tool.versioned",
        "tool_connection.created",
        "tool_connection.secret_set",
    ]
    dump = json.dumps([row.details for row in rows])
    for text_ in (TOKEN, "next-5555", DESCRIPTION, "schema-text-nobody-may-log", "/owner"):
        assert text_ not in dump
    created = next(r for r in rows if r.action == "tool_connection.created")
    assert created.details == {
        "connection_id": "team-api",
        "kind": "http",
        "host": "tools.example.com",
        "auth": "bearer",
    }
    secret_set = next(r for r in rows if r.action == "tool_connection.secret_set")
    assert secret_set.details == {"connection_id": "team-api", "key_hint": "5555"}


def plain_spec() -> WorkflowSpec:
    root = {
        "type": "sequence",
        "id": "seq",
        "steps": [{"type": "agent", "id": "a", "role": "Dev", "instructions": "Work."}],
    }
    return parse_spec({"spec_version": "0", "id": "w", "name": "W", "root": root})


async def test_the_pins_of_a_run_round_trip_and_a_rerun_copies_them(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await new_tool(sessions, workspace_id)
    await publish_tool_version(sessions, workspace_id, "lookup_owner", 1)
    found = await load_custom_versions(sessions, workspace_id, [("lookup_owner", 1)])
    column = custom_tools_column(found.values())
    assert column is not None

    pinned = await create_run(
        sessions, plain_spec(), workspace_id=workspace_id, custom_tools=column
    )
    plain = await create_run(sessions, plain_spec(), workspace_id=workspace_id)

    run = await get_run(sessions, pinned)
    assert run is not None and run.custom_tools == column
    snapshot = PinnedCustomTools.from_column(run.custom_tools).get("custom.lookup_owner")
    assert isinstance(snapshot, CustomToolVersionData)
    assert snapshot.version == 1 and snapshot.endpoint.connection_id == "team-api"
    assert (await get_run(sessions, plain)).custom_tools is None  # type: ignore[union-attr]
    async with sessions.begin() as session:
        await session.execute(
            update(Run).where(Run.id.in_([pinned, plain])).values(status="completed")
        )
    # a newer version is published meanwhile: a rerun never resolves again
    await add_tool_version(sessions, workspace_id, "lookup_owner", version(description="v2"))
    await publish_tool_version(sessions, workspace_id, "lookup_owner", 2)

    # a resume reads the run's own column: still version 1, with version 1's text
    resumed = PinnedCustomTools.from_column((await get_run(sessions, pinned)).custom_tools)  # type: ignore[union-attr]
    kept_v1 = resumed.get("custom.lookup_owner")
    assert isinstance(kept_v1, CustomToolVersionData)
    assert kept_v1.version == 1 and kept_v1.description == DESCRIPTION
    latest = await latest_published_tools(sessions, workspace_id)
    assert [v.version for v in latest] == [2]  # while a new run would pin version 2
    again = await create_rerun(sessions, pinned)
    again_plain = await create_rerun(sessions, plain)

    kept = await get_run(sessions, again)
    assert kept is not None and kept.custom_tools == column
    assert (await get_run(sessions, again_plain)).custom_tools is None  # type: ignore[union-attr]


async def test_a_lost_master_key_clears_the_secrets_of_tool_connections(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await new_tool(sessions, workspace_id)
    assert await connections_usable(sessions, workspace_id, ["team-api"]) == []
    replaced = LocalKeyProvider(os.urandom(KEY_BYTES))

    # The master key changed: the workspace's data key cannot be unwrapped, so the next secret
    # written replaces it, and the secrets it protected are dropped.
    await create_connection(
        sessions,
        replaced,
        workspace_id,
        connection_id="second",
        name="Second",
        kind="http",
        base_url="https://tools.example.com/v2/",
        auth="bearer",
        header_name=None,
        secret=SecretStr("fresh-secret"),
    )

    listed = {c.connection_id: c for c in await list_tool_connections(sessions, workspace_id)}
    assert not listed["team-api"].has_secret and listed["team-api"].key_hint is None
    assert listed["second"].has_secret
    assert await connections_usable(sessions, workspace_id, ["team-api", "second"]) == ["team-api"]
    assert await connection_secret(sessions, replaced, workspace_id, "second") == SecretStr(
        "fresh-secret"
    )
