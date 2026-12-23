"""User-authored tools (15.4): a workspace's own HTTP or MCP endpoints and the tools on them.

A *connection* (`tool_connections`) is the endpoint a team hosts, with its credential encrypted
under the workspace's data key as `connections` does (a different AAD, so a ciphertext of one
cannot be replayed as the other). A trigger refuses a change to its id, kind, `base_url`, auth or
header name: versions are published against them. Only the secret is replaced
(`set_connection_secret`). A *tool* has versions (`custom_tool_versions`, append only: a trigger
refuses `UPDATE` and `DELETE`) and publications (`custom_tool_publications`, append only). A tool
keeps one connection for all of its versions. Once a tool has a published version, its other
versions are drafts that cannot be pinned; a tool never published can be pinned at any version.

Every function takes the workspace and reads only its rows: another workspace's is "not found".
Audit entries carry ids, versions, the host, sizes and the key hint, never a secret, an argument,
a schema or a description.
"""

import json
import re
from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime
from typing import Final, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr
from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.ports import schema_problem
from agentic_engine.spec import WorkflowSpec, custom_refs
from agentic_engine.tool_manifests import CustomCatalogue, CustomEntry, custom_manifest
from agentic_runtime.custom_tools import (
    CONNECTION_ID_PATTERN,
    DESCRIPTION_CAP,
    NAME_CAP,
    REMOTE_TOOL_PATTERN,
    TIMEOUT_DEFAULT_S,
    TIMEOUT_MAX_S,
    CustomToolVersionData,
    ToolEndpoint,
    custom_tools_column,
    schema_digest,
    valid_path,
    writes_need_sends_out,
)
from agentic_secrets import (
    KeyProvider,
    SecretDecryptError,
    WrappedKey,
    decrypt,
    encrypt,
    hint,
)
from agentic_store.audit import audit
from agentic_store.connections import WorkspaceNotFoundError, dek_context, workspace_dek
from agentic_store.definition_drafts import FromDraft, mark_definition_saved
from agentic_store.models import (
    CustomTool,
    CustomToolPublication,
    CustomToolVersion,
    ToolConnection,
    Workspace,
)
from agentic_store.workflows import AlreadyPublishedError

URL_CAP: Final = 2_048
HEADER_NAME_PATTERN: Final = r"^[A-Za-z0-9-]{1,64}$"


class ConnectionExistsError(Exception):
    """The workspace already has a tool connection with this id."""


class ConnectionNotFoundError(LookupError):
    """The workspace has no tool connection with this id."""


class ConnectionInvalidError(Exception):
    """A connection that cannot be stored. `code` is fixed: `connection_id_invalid`,
    `name_invalid`, `kind_invalid`, `auth_invalid`, `base_url_invalid`, `header_name_invalid`,
    `secret_required` or `secret_not_allowed`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ToolExistsError(Exception):
    """The workspace already has a tool with this id."""


class ToolNotFoundError(LookupError):
    """The workspace has no tool with this id."""


class ToolVersionNotFoundError(LookupError):
    """The tool has no such version in the workspace."""


class ToolVersionInvalidError(Exception):
    """A version that cannot be stored. `code` is fixed: `path_invalid`, `remote_tool_invalid`,
    `input_schema_invalid`, `output_schema_invalid`, `writes_need_sends_out`,
    `connection_mismatch` or `timeout_invalid`; `why` is a sentence for the author."""

    def __init__(self, code: str, why: str = "") -> None:
        super().__init__(f"{code}: {why}" if why else code)
        self.code = code
        self.why = why


class NewToolVersion(BaseModel):
    """What an author gives for a version. The three legs of the lethal trifecta and `writes` are
    required: the platform never assumes a tool is harmless."""

    model_config = ConfigDict(extra="forbid")

    connection_id: str = Field(pattern=CONNECTION_ID_PATTERN)
    path: str | None = Field(default=None, description="HTTP: the path under `base_url`.")
    remote_tool: str | None = Field(
        default=None, pattern=REMOTE_TOOL_PATTERN, description="MCP: the tool on the server."
    )
    description: str = Field(min_length=1, max_length=DESCRIPTION_CAP)
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue] | None = None
    annotations: dict[str, JsonValue] | None = None
    writes: bool
    reads_private: bool
    reads_untrusted: bool
    sends_out: bool
    timeout_s: int = Field(default=TIMEOUT_DEFAULT_S, ge=1, le=TIMEOUT_MAX_S)


class ToolConnectionOut(BaseModel):
    """A connection as the API shows it: never the secret."""

    model_config = ConfigDict(frozen=True)

    connection_id: str
    name: str
    kind: str
    base_url: str
    auth: str
    header_name: str | None
    key_hint: str | None
    has_secret: bool
    created_at: datetime
    updated_at: datetime


class CustomToolVersionOut(BaseModel):
    """One version of a tool, with the endpoint it was published against and when it was
    published, if it was. `published` is whether it may be pinned."""

    model_config = ConfigDict(frozen=True)

    tool_id: str
    version: int
    endpoint: ToolEndpoint
    path: str | None
    remote_tool: str | None
    description: str
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue] | None
    annotations: dict[str, JsonValue] | None
    writes: bool
    reads_private: bool
    reads_untrusted: bool
    sends_out: bool
    timeout_s: int
    input_schema_sha256: str
    created_at: datetime
    published_at: datetime | None
    published: bool


class CustomToolSummary(BaseModel):
    """A tool in a workspace's list: its latest version's description, legs and connection."""

    model_config = ConfigDict(frozen=True)

    tool_id: str
    connection_id: str
    description: str
    latest_version: int
    published_version: int | None
    writes: bool
    reads_private: bool
    reads_untrusted: bool
    sends_out: bool
    updated_at: datetime


# Connections ------------------------------------------------------------------------------------


async def create_connection(
    sessions: async_sessionmaker[AsyncSession],
    keys: KeyProvider,
    workspace_id: UUID,
    *,
    connection_id: str,
    name: str,
    kind: str,
    base_url: str,
    auth: str,
    header_name: str | None,
    secret: SecretStr | None,
) -> ToolConnectionOut:
    """Store a connection. Raises `WorkspaceNotFoundError`, `ConnectionExistsError` and
    `ConnectionInvalidError` (the URL must be `http(s)://host[:port][/path]` with no userinfo,
    query or fragment; the secret is required unless `auth` is `none`, and not allowed then)."""
    url = _checked(connection_id, name, kind, base_url, auth, header_name, secret)
    now = datetime.now(UTC)
    async with sessions.begin() as session:
        workspace = await session.get(Workspace, workspace_id, with_for_update=True)
        if workspace is None:
            raise WorkspaceNotFoundError(workspace_id)
        if await _connection(session, workspace_id, connection_id) is not None:
            raise ConnectionExistsError(connection_id)
        row = ToolConnection(
            id=uuid4(),
            workspace_id=workspace_id,
            connection_id=connection_id,
            name=name,
            kind=kind,
            base_url=url,
            auth=auth,
            header_name=header_name,
            created_at=now,
            updated_at=now,
        )
        if secret is not None:
            dek = await workspace_dek(session, keys, workspace, now)
            row.secret_nonce, row.secret_ciphertext = encrypt(dek, secret, _aad(row))
            row.key_hint = hint(secret)
        session.add(row)
        audit(
            session,
            workspace_id,
            "tool_connection.created",
            details={
                "connection_id": connection_id,
                "kind": kind,
                "host": urlsplit(url).hostname,
                "auth": auth,
            },
        )
        try:
            await session.flush()
        except IntegrityError:  # a concurrent create of the same id won
            raise ConnectionExistsError(connection_id) from None
        return _connection_out(row)


async def set_connection_secret(
    sessions: async_sessionmaker[AsyncSession],
    keys: KeyProvider,
    workspace_id: UUID,
    connection_id: str,
    secret: SecretStr,
) -> ToolConnectionOut:
    """Replace the connection's secret. No tool version is made: versions never hold it. Raises
    `ConnectionNotFoundError`, and `ConnectionInvalidError("secret_not_allowed")` for a
    connection with no auth."""
    now = datetime.now(UTC)
    async with sessions.begin() as session:
        workspace = await session.get(Workspace, workspace_id, with_for_update=True)
        row = await _connection(session, workspace_id, connection_id)
        if workspace is None or row is None:
            raise ConnectionNotFoundError(connection_id)
        if row.auth == "none":
            raise ConnectionInvalidError("secret_not_allowed")
        if not secret.get_secret_value():
            raise ConnectionInvalidError("secret_required")
        dek = await workspace_dek(session, keys, workspace, now)
        row.secret_nonce, row.secret_ciphertext = encrypt(dek, secret, _aad(row))
        row.key_hint = hint(secret)
        row.updated_at = now
        audit(
            session,
            workspace_id,
            "tool_connection.secret_set",
            details={"connection_id": connection_id, "key_hint": row.key_hint},
        )
        await session.flush()
        return _connection_out(row)


async def list_tool_connections(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID
) -> list[ToolConnectionOut]:
    """The workspace's tool connections by id, without their secrets."""
    async with sessions() as session:
        rows = await session.scalars(
            select(ToolConnection)
            .where(ToolConnection.workspace_id == workspace_id)
            .order_by(ToolConnection.connection_id)
        )
        return [_connection_out(row) for row in rows]


async def get_tool_connection(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, connection_id: str
) -> ToolConnectionOut:
    """One connection. Raises `ConnectionNotFoundError`."""
    async with sessions() as session:
        row = await _connection(session, workspace_id, connection_id)
        if row is None:
            raise ConnectionNotFoundError(connection_id)
        return _connection_out(row)


async def connection_secret(
    sessions: async_sessionmaker[AsyncSession],
    keys: KeyProvider,
    workspace_id: UUID,
    connection_id: str,
) -> SecretStr | None:
    """The decrypted secret of the connection, `None` when it has none. For the worker and the
    API's test route only. Raises `ConnectionNotFoundError`, and `SecretDecryptError` when it was
    stored under another master key or was tampered with."""
    async with sessions() as session:
        row = await _connection(session, workspace_id, connection_id)
        if row is None:
            raise ConnectionNotFoundError(connection_id)
        workspace = await session.get(Workspace, workspace_id)
    if row.secret_nonce is None or row.secret_ciphertext is None:
        return None
    if workspace is None or workspace.wrapped_dek is None or workspace.key_id is None:
        raise SecretDecryptError("the workspace has no data key")
    dek = keys.unwrap(WrappedKey(workspace.key_id, workspace.wrapped_dek), dek_context(workspace))
    return decrypt(dek, row.secret_nonce, row.secret_ciphertext, _aad(row))


async def connections_usable(
    sessions: async_sessionmaker[AsyncSession] | AsyncSession,
    workspace_id: UUID,
    connection_ids: Iterable[str],
) -> list[str]:
    """The ids among `connection_ids` that cannot be called: the workspace has no such connection,
    or it needs a secret (its auth is not `none`) and has none. Sorted. Empty: all are usable."""
    wanted = sorted(set(connection_ids))
    if not wanted:
        return []
    if isinstance(sessions, AsyncSession):
        return await _unusable(sessions, workspace_id, wanted)
    async with sessions() as session:
        return await _unusable(session, workspace_id, wanted)


async def _unusable(session: AsyncSession, workspace_id: UUID, wanted: list[str]) -> list[str]:
    rows = await session.execute(
        select(
            ToolConnection.connection_id, ToolConnection.auth, ToolConnection.secret_nonce
        ).where(
            ToolConnection.workspace_id == workspace_id,
            ToolConnection.connection_id.in_(wanted),
        )
    )
    usable = {cid for cid, auth, nonce in rows if auth == "none" or nonce is not None}
    return [cid for cid in wanted if cid not in usable]


class ToolConnectionNotUsableError(Exception):
    """A pinned tool's connection needs a secret it does not have (or is gone): the run is not
    created (`409 tool_connection_not_usable`). `connections` names them."""

    def __init__(self, connections: list[str]) -> None:
        super().__init__("; ".join(connections))
        self.connections = connections


def catalogue_of(
    versions: Mapping[tuple[str, int], CustomToolVersionData],
) -> CustomCatalogue:
    """`versions` as the engine's checks read them."""
    return {
        key: CustomEntry(
            manifest=custom_manifest(
                v.name, v.description, v.reads_private, v.reads_untrusted, v.sends_out
            ),
            writes=v.writes,
            input_schema=v.input_schema,
            attachable=v.published,
        )
        for key, v in versions.items()
    }


async def load_custom_catalogue(
    session: AsyncSession,
    workspace_id: UUID,
    raw: object,
    called_documents: Mapping[str, JsonValue] | None = None,
) -> CustomCatalogue:
    """The catalogue for the decoded workflow document `raw` and the documents it calls: the tool
    versions any of them pins."""
    refs = set(custom_refs(raw))
    for document in (called_documents or {}).values():
        refs.update(custom_refs(document))
    return catalogue_of(await load_custom_versions(session, workspace_id, refs))


async def pin_custom_tools(
    session: AsyncSession, workspace_id: UUID, spec: WorkflowSpec
) -> dict[str, JsonValue] | None:
    """What `runs.custom_tools` holds for `spec` (the expanded one, with the pins of the workflows
    it calls merged): each pinned version with its endpoint, read once. Raises
    `ToolConnectionNotUsableError` when a connection needs a secret it does not have, and
    `LookupError` for a pin the workspace does not have (validation catches it first)."""
    refs = [(ref.id, ref.version) for ref in spec.custom_tools or []]
    if not refs:
        return None
    found = await load_custom_versions(session, workspace_id, refs)
    missing = [ref for ref in refs if ref not in found]
    if missing:
        raise LookupError(f"tool {missing[0][0]!r} version {missing[0][1]} is not stored")
    blocked = await connections_usable(
        session, workspace_id, {v.endpoint.connection_id for v in found.values()}
    )
    if blocked:
        raise ToolConnectionNotUsableError(blocked)
    return custom_tools_column(found[ref] for ref in refs)


# Tools ------------------------------------------------------------------------------------------


async def create_tool(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    *,
    tool_id: str,
    version: NewToolVersion,
    source: FromDraft | None = None,
) -> CustomToolVersionOut:
    """Store `version` as version 1 of `tool_id`, marking the drafted item it came from
    (`source`, 15.5) saved in the same transaction. Raises `WorkspaceNotFoundError`,
    `ToolExistsError`, `ConnectionNotFoundError`, `ToolVersionInvalidError` and
    `DefinitionDraftNotFoundError`."""
    async with sessions.begin() as session:
        if await session.get(Workspace, workspace_id) is None:
            raise WorkspaceNotFoundError(workspace_id)
        if await session.get(CustomTool, (workspace_id, tool_id)) is not None:
            raise ToolExistsError(tool_id)
        connection = await _connection(session, workspace_id, version.connection_id)
        if connection is None:
            raise ConnectionNotFoundError(version.connection_id)
        _check_version(version, connection)
        session.add(CustomTool(workspace_id=workspace_id, tool_id=tool_id, latest_version=1))
        row = _new_version(workspace_id, tool_id, 1, version)
        session.add(row)
        details = _details(row, connection)
        if source is not None:
            details["draft_id"] = str(source.draft_id)
            became: dict[str, JsonValue] = {"kind": "tool", "id": tool_id, "version": 1}
            await mark_definition_saved(session, workspace_id, source, "tool", became)
        audit(session, workspace_id, "tool.created", details=details)
        try:
            await session.flush()
        except IntegrityError:  # a concurrent create of the same id won
            raise ToolExistsError(tool_id) from None
        await session.refresh(row)
        return _out(row, connection, None, published=True)


async def add_version(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    tool_id: str,
    version: NewToolVersion,
) -> CustomToolVersionOut:
    """Store `version` as the next version of `tool_id`, which keeps its connection. Raises
    `ToolNotFoundError` and `ToolVersionInvalidError` (`connection_mismatch` for another
    connection)."""
    async with sessions.begin() as session:
        tool = await session.get(CustomTool, (workspace_id, tool_id), with_for_update=True)
        if tool is None:
            raise ToolNotFoundError(tool_id)
        current = await session.get(CustomToolVersion, (workspace_id, tool_id, tool.latest_version))
        if current is None or current.connection_id != version.connection_id:
            raise ToolVersionInvalidError(
                "connection_mismatch", "a tool keeps the connection it was created on"
            )
        connection = await _connection(session, workspace_id, version.connection_id)
        if connection is None:
            raise ConnectionNotFoundError(version.connection_id)
        _check_version(version, connection)
        number = tool.latest_version + 1
        row = _new_version(workspace_id, tool_id, number, version)
        session.add(row)
        tool.latest_version = number
        audit(session, workspace_id, "tool.versioned", details=_details(row, connection))
        await session.flush()
        await session.refresh(row)
        publications = await _publications(session, workspace_id, tool_id)
        return _out(row, connection, None, published=_may_pin(number, publications))


async def publish_version(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, tool_id: str, version: int
) -> CustomToolVersionOut:
    """Publish version `version` of `tool_id`. Raises `ToolNotFoundError`,
    `ToolVersionNotFoundError` and `AlreadyPublishedError`."""
    async with sessions.begin() as session:
        tool = await session.get(CustomTool, (workspace_id, tool_id), with_for_update=True)
        if tool is None:
            raise ToolNotFoundError(tool_id)
        row = await session.get(CustomToolVersion, (workspace_id, tool_id, version))
        if row is None:
            raise ToolVersionNotFoundError(f"{tool_id}@{version}")
        if await session.get(CustomToolPublication, (workspace_id, tool_id, version)):
            raise AlreadyPublishedError(version)
        connection = await _connection(session, workspace_id, row.connection_id)
        if connection is None:  # not reachable: the foreign key holds it
            raise ConnectionNotFoundError(row.connection_id)
        session.add(
            CustomToolPublication(workspace_id=workspace_id, tool_id=tool_id, version=version)
        )
        audit(session, workspace_id, "tool.published", details=_details(row, connection))
        await session.flush()
        publications = await _publications(session, workspace_id, tool_id)
        return _out(row, connection, publications.get(version), published=True)


type ExplorerAction = Literal[
    "tool_connection.session_opened",
    "tool_connection.listed",
    "tool_connection.resource_read",
    "tool_connection.prompt_rendered",
    "tool_connection.tool_tried",
]


async def audit_explorer(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    connection_id: str,
    action: ExplorerAction,
    *,
    host: str,
    code: str | None = None,
    details: dict[str, str | int | bool] | None = None,
) -> None:
    """Record one thing the MCP explorer did (15.8): the id, host and outcome code, with counts
    and sizes and a prompt's or tool's name. Never a URI, arguments or an answer."""
    async with sessions.begin() as session:
        audit(
            session,
            workspace_id,
            action,
            details={
                "connection_id": connection_id,
                "host": host,
                "ok": code is None,
                "code": code,
                **(details or {}),
            },
        )


async def audit_connection_listed(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    connection_id: str,
    *,
    host: str,
    count: int,
) -> None:
    """Record a listing of an MCP connection's tools (`tool_connection.listed`): the id, host and
    how many tools, never their names, schemas or descriptions."""
    async with sessions.begin() as session:
        audit(
            session,
            workspace_id,
            "tool_connection.listed",
            details={
                "connection_id": connection_id,
                "host": host,
                "count": count,
                "list": "tools",
            },
        )


async def audit_tool_tested(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    tool_id: str,
    version: int,
    *,
    ok: bool,
    code: str | None = None,
    wrote: bool = False,
) -> None:
    """Record a test call of a version (`tool.tested`): the ids and the outcome, never the
    arguments or the answer. `code` is a fixed error code of `agentic_runtime.custom_tools`."""
    async with sessions.begin() as session:
        audit(
            session,
            workspace_id,
            "tool.tested",
            details={
                "tool_id": tool_id,
                "version": version,
                "ok": ok,
                "code": code,
                "wrote": wrote,
            },
        )


async def list_tools(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID
) -> list[CustomToolSummary]:
    """The workspace's tools by id: each one's latest version's description, connection and legs,
    and its highest published version, if any."""
    async with sessions() as session:
        rows = (
            await session.execute(
                select(CustomTool, CustomToolVersion)
                .join(
                    CustomToolVersion,
                    (CustomToolVersion.workspace_id == CustomTool.workspace_id)
                    & (CustomToolVersion.tool_id == CustomTool.tool_id)
                    & (CustomToolVersion.version == CustomTool.latest_version),
                )
                .where(CustomTool.workspace_id == workspace_id)
                .order_by(CustomTool.tool_id)
            )
        ).all()
        published = await session.execute(
            select(CustomToolPublication.tool_id, func.max(CustomToolPublication.version))
            .where(CustomToolPublication.workspace_id == workspace_id)
            .group_by(CustomToolPublication.tool_id)
        )
        highest = {tool_id: version for tool_id, version in published}
    return [
        CustomToolSummary(
            tool_id=tool.tool_id,
            connection_id=latest.connection_id,
            description=latest.description,
            latest_version=tool.latest_version,
            published_version=highest.get(tool.tool_id),
            writes=latest.writes,
            reads_private=latest.reads_private,
            reads_untrusted=latest.reads_untrusted,
            sends_out=latest.sends_out,
            updated_at=latest.created_at,
        )
        for tool, latest in rows
    ]


async def get_tool(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    tool_id: str,
    version: int | None = None,
) -> CustomToolVersionOut:
    """Version `version` of the tool, the latest by default. Raises `ToolNotFoundError` and
    `ToolVersionNotFoundError`."""
    async with sessions() as session:
        tool = await session.get(CustomTool, (workspace_id, tool_id))
        if tool is None:
            raise ToolNotFoundError(tool_id)
        wanted = tool.latest_version if version is None else version
        row = await session.get(CustomToolVersion, (workspace_id, tool_id, wanted))
        if row is None:
            raise ToolVersionNotFoundError(f"{tool_id}@{wanted}")
        connection = await _connection(session, workspace_id, row.connection_id)
        publications = await _publications(session, workspace_id, tool_id)
    assert connection is not None  # the foreign key holds it
    return _out(
        row,
        connection,
        publications.get(row.version),
        published=_may_pin(row.version, publications),
    )


async def list_versions(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, tool_id: str
) -> list[CustomToolVersionOut]:
    """Every version of the tool, newest first. Raises `ToolNotFoundError`."""
    async with sessions() as session:
        if await session.get(CustomTool, (workspace_id, tool_id)) is None:
            raise ToolNotFoundError(tool_id)
        rows = list(
            await session.scalars(
                select(CustomToolVersion)
                .where(
                    CustomToolVersion.workspace_id == workspace_id,
                    CustomToolVersion.tool_id == tool_id,
                )
                .order_by(CustomToolVersion.version.desc())
            )
        )
        connections = await _connections(session, workspace_id, {r.connection_id for r in rows})
        publications = await _publications(session, workspace_id, tool_id)
    return [
        _out(
            row,
            connections[row.connection_id],
            publications.get(row.version),
            published=_may_pin(row.version, publications),
        )
        for row in rows
    ]


async def load_custom_versions(
    sessions: async_sessionmaker[AsyncSession] | AsyncSession,
    workspace_id: UUID,
    refs: Iterable[tuple[str, int]],
) -> dict[tuple[str, int], CustomToolVersionData]:
    """The stored versions among `refs` (`(tool id, version)`) with the endpoint they were
    published against and whether they may be pinned (`published`). The engine's validation
    catalogue and a run's pins. A version the workspace does not have is left out."""
    wanted = sorted(set(refs))
    if not wanted:
        return {}
    if isinstance(sessions, AsyncSession):
        return await _versions_data(sessions, workspace_id, wanted)
    async with sessions() as session:
        return await _versions_data(session, workspace_id, wanted)


async def latest_published(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID
) -> list[CustomToolVersionData]:
    """Each tool of the workspace at its latest published version, by id; a tool never published
    is left out. What the Architect and the node manifests may offer."""
    async with sessions() as session:
        highest = (
            select(
                CustomToolPublication.tool_id.label("tool_id"),
                func.max(CustomToolPublication.version).label("version"),
            )
            .where(CustomToolPublication.workspace_id == workspace_id)
            .group_by(CustomToolPublication.tool_id)
            .subquery()
        )
        rows = list(
            await session.scalars(
                select(CustomToolVersion)
                .join(
                    highest,
                    (CustomToolVersion.tool_id == highest.c.tool_id)
                    & (CustomToolVersion.version == highest.c.version),
                )
                .where(CustomToolVersion.workspace_id == workspace_id)
                .order_by(CustomToolVersion.tool_id)
            )
        )
        connections = await _connections(session, workspace_id, {r.connection_id for r in rows})
    return [_data(row, connections[row.connection_id], published=True) for row in rows]


# Internals --------------------------------------------------------------------------------------


async def _versions_data(
    session: AsyncSession, workspace_id: UUID, wanted: Collection[tuple[str, int]]
) -> dict[tuple[str, int], CustomToolVersionData]:
    rows = list(
        await session.scalars(
            select(CustomToolVersion).where(
                CustomToolVersion.workspace_id == workspace_id,
                tuple_(CustomToolVersion.tool_id, CustomToolVersion.version).in_(sorted(wanted)),
            )
        )
    )
    if not rows:
        return {}
    connections = await _connections(session, workspace_id, {r.connection_id for r in rows})
    published = await session.execute(
        select(CustomToolPublication.tool_id, CustomToolPublication.version).where(
            CustomToolPublication.workspace_id == workspace_id,
            CustomToolPublication.tool_id.in_(sorted({r.tool_id for r in rows})),
        )
    )
    published_versions = {(tool_id, version) for tool_id, version in published}
    with_publication = {tool_id for tool_id, _ in published_versions}
    return {
        (row.tool_id, row.version): _data(
            row,
            connections[row.connection_id],
            published=(row.tool_id, row.version) in published_versions
            or row.tool_id not in with_publication,
        )
        for row in rows
    }


async def _connection(
    session: AsyncSession, workspace_id: UUID, connection_id: str
) -> ToolConnection | None:
    return await session.scalar(
        select(ToolConnection).where(
            ToolConnection.workspace_id == workspace_id,
            ToolConnection.connection_id == connection_id,
        )
    )


async def _connections(
    session: AsyncSession, workspace_id: UUID, connection_ids: Collection[str]
) -> dict[str, ToolConnection]:
    rows = await session.scalars(
        select(ToolConnection).where(
            ToolConnection.workspace_id == workspace_id,
            ToolConnection.connection_id.in_(sorted(connection_ids)),
        )
    )
    return {row.connection_id: row for row in rows}


async def _publications(
    session: AsyncSession, workspace_id: UUID, tool_id: str
) -> dict[int, datetime]:
    rows = await session.execute(
        select(CustomToolPublication.version, CustomToolPublication.published_at).where(
            CustomToolPublication.workspace_id == workspace_id,
            CustomToolPublication.tool_id == tool_id,
        )
    )
    return {version: at for version, at in rows}


def _may_pin(version: int, publications: Mapping[int, datetime]) -> bool:
    return not publications or version in publications


def _aad(row: ToolConnection) -> bytes:
    return f"agentic-tool-secret:{row.workspace_id}:{row.id}:{row.connection_id}".encode()


def _checked(
    connection_id: str,
    name: str,
    kind: str,
    base_url: str,
    auth: str,
    header_name: str | None,
    secret: SecretStr | None,
) -> str:
    """Refuse a connection that cannot be stored; the URL as it is stored."""
    if not re.fullmatch(CONNECTION_ID_PATTERN, connection_id):
        raise ConnectionInvalidError("connection_id_invalid")
    if not name.strip() or len(name) > NAME_CAP:
        raise ConnectionInvalidError("name_invalid")
    if kind not in ("http", "mcp"):
        raise ConnectionInvalidError("kind_invalid")
    if auth not in ("none", "bearer", "header"):
        raise ConnectionInvalidError("auth_invalid")
    url = _checked_url(base_url)
    if auth == "header":
        if header_name is None or not re.fullmatch(HEADER_NAME_PATTERN, header_name):
            raise ConnectionInvalidError("header_name_invalid")
    elif header_name is not None:
        raise ConnectionInvalidError("header_name_invalid")
    if auth == "none":
        if secret is not None:
            raise ConnectionInvalidError("secret_not_allowed")
    elif secret is None or not secret.get_secret_value():
        raise ConnectionInvalidError("secret_required")
    return url


def _checked_url(base_url: str) -> str:
    if len(base_url) > URL_CAP or not base_url.isprintable() or " " in base_url:
        raise ConnectionInvalidError("base_url_invalid")
    if "?" in base_url or "#" in base_url:
        raise ConnectionInvalidError("base_url_invalid")
    try:
        parts = urlsplit(base_url)
        port = parts.port
    except ValueError:
        raise ConnectionInvalidError("base_url_invalid") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConnectionInvalidError("base_url_invalid")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ConnectionInvalidError("base_url_invalid")
    if port == 0:
        raise ConnectionInvalidError("base_url_invalid")
    return base_url.rstrip("/")


def _check_version(version: NewToolVersion, connection: ToolConnection) -> None:
    """Refuse a version that does not fit its connection or the rules of a tool."""
    if connection.kind == "http":
        path = version.path
        if path is None or version.remote_tool is not None or not valid_path(path):
            raise ToolVersionInvalidError(
                "path_invalid", "an HTTP tool needs a `path` that starts with `/`"
            )
    elif version.remote_tool is None or version.path is not None:
        raise ToolVersionInvalidError(
            "remote_tool_invalid", "an MCP tool needs a `remote_tool` and no `path`"
        )
    if (why := writes_need_sends_out(version.writes, version.sends_out)) is not None:
        raise ToolVersionInvalidError("writes_need_sends_out", why)
    if (why := schema_problem(version.input_schema)) is not None:
        raise ToolVersionInvalidError("input_schema_invalid", why)
    if version.output_schema is not None and (why := schema_problem(version.output_schema)):
        raise ToolVersionInvalidError("output_schema_invalid", why)


def _new_version(
    workspace_id: UUID, tool_id: str, number: int, version: NewToolVersion
) -> CustomToolVersion:
    return CustomToolVersion(
        workspace_id=workspace_id,
        tool_id=tool_id,
        version=number,
        connection_id=version.connection_id,
        path=version.path,
        remote_tool=version.remote_tool,
        description=version.description,
        input_schema=version.input_schema,
        output_schema=version.output_schema,
        annotations=version.annotations,
        writes=version.writes,
        reads_private=version.reads_private,
        reads_untrusted=version.reads_untrusted,
        sends_out=version.sends_out,
        timeout_s=version.timeout_s,
        input_schema_sha256=schema_digest(version.input_schema),
    )


def _details(row: CustomToolVersion, connection: ToolConnection) -> dict[str, JsonValue]:
    """What an audit entry says of a version: ids, the host and sizes, never a schema or text."""
    return {
        "tool_id": row.tool_id,
        "version": row.version,
        "connection_id": row.connection_id,
        "host": urlsplit(connection.base_url).hostname,
        "writes": row.writes,
        "description_chars": len(row.description),
        "input_schema_bytes": len(json.dumps(row.input_schema)),
    }


def _endpoint(connection: ToolConnection) -> ToolEndpoint:
    return ToolEndpoint.model_validate(
        {
            "connection_id": connection.connection_id,
            "kind": connection.kind,
            "base_url": connection.base_url,
            "auth": connection.auth,
            "header_name": connection.header_name,
        }
    )


def _connection_out(row: ToolConnection) -> ToolConnectionOut:
    return ToolConnectionOut(
        connection_id=row.connection_id,
        name=row.name,
        kind=row.kind,
        base_url=row.base_url,
        auth=row.auth,
        header_name=row.header_name,
        key_hint=row.key_hint,
        has_secret=row.secret_ciphertext is not None,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _out(
    row: CustomToolVersion,
    connection: ToolConnection,
    published_at: datetime | None,
    *,
    published: bool,
) -> CustomToolVersionOut:
    return CustomToolVersionOut(
        tool_id=row.tool_id,
        version=row.version,
        endpoint=_endpoint(connection),
        path=row.path,
        remote_tool=row.remote_tool,
        description=row.description,
        input_schema=row.input_schema,
        output_schema=row.output_schema,
        annotations=row.annotations,
        writes=row.writes,
        reads_private=row.reads_private,
        reads_untrusted=row.reads_untrusted,
        sends_out=row.sends_out,
        timeout_s=row.timeout_s,
        input_schema_sha256=row.input_schema_sha256,
        created_at=row.created_at,
        published_at=published_at,
        published=published,
    )


def _data(
    row: CustomToolVersion, connection: ToolConnection, *, published: bool
) -> CustomToolVersionData:
    return CustomToolVersionData(
        tool_id=row.tool_id,
        version=row.version,
        endpoint=_endpoint(connection),
        path=row.path,
        remote_tool=row.remote_tool,
        description=row.description,
        input_schema=row.input_schema,
        output_schema=row.output_schema,
        annotations=row.annotations,
        writes=row.writes,
        reads_private=row.reads_private,
        reads_untrusted=row.reads_untrusted,
        sends_out=row.sends_out,
        timeout_s=row.timeout_s,
        input_schema_sha256=row.input_schema_sha256,
        published=published,
    )
