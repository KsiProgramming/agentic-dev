"""Team prompts (15.9): a workspace's reviewed, frozen copies of MCP servers' prompts.

Each save is a version (`prompt_versions`, append only); publishing one is recorded in
`prompt_publications` (append only), and only a published version may be used by a node. Nothing
deletes or unpublishes. Every function takes the workspace and reads only its prompts. What the
engine reads is in `agentic_store.prompt_pins`. Audit entries carry ids, versions, counts, sizes
and codes, never text, argument values or a server's words.
"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from agentic_runtime.prompts import PromptArgument, PromptSource
from agentic_store.audit import audit
from agentic_store.connections import WorkspaceNotFoundError
from agentic_store.models import (
    Prompt,
    PromptPublication,
    PromptVersion,
    ToolConnection,
    Workspace,
)
from agentic_store.workflows import AlreadyPublishedError


class PromptExistsError(Exception):
    """The workspace already has a prompt with this id."""


class PromptNotFoundError(LookupError):
    """The workspace has no prompt with this id."""


class PromptVersionNotFoundError(LookupError):
    """The prompt has no such version."""


class PromptSourceError(Exception):
    """The source names no MCP connection of the workspace. `code` is `unknown_tool_connection`
    or `connection_not_mcp`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class NewPromptVersion(BaseModel):
    """What a version holds; the caller checked its caps and its text."""

    model_config = ConfigDict(frozen=True)

    description: str
    text: str
    arguments: tuple[PromptArgument, ...]
    source: PromptSource


class PromptVersionOut(BaseModel):
    """One version of a team prompt, and when it was published, if it was."""

    model_config = ConfigDict(frozen=True)

    prompt_id: str
    version: int
    description: str
    text: str
    arguments: list[PromptArgument]
    source: PromptSource
    created_at: datetime
    published: bool
    published_at: datetime | None = None


class PromptSummary(BaseModel):
    """A prompt in a workspace's list: its latest version's description and source."""

    model_config = ConfigDict(frozen=True)

    prompt_id: str
    description: str
    latest_version: int
    published_version: int | None
    updated_at: datetime
    source: PromptSource


async def create_prompt(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    prompt_id: str,
    content: NewPromptVersion,
) -> PromptVersionOut:
    """Store `content` as version 1 of the prompt `prompt_id`. Raises `WorkspaceNotFoundError`,
    `PromptExistsError` and `PromptSourceError`."""
    async with sessions.begin() as session:
        if await session.get(Workspace, workspace_id) is None:
            raise WorkspaceNotFoundError(workspace_id)
        if await session.get(Prompt, (workspace_id, prompt_id)) is not None:
            raise PromptExistsError(prompt_id)
        await _check_source(session, workspace_id, content.source)
        session.add(Prompt(workspace_id=workspace_id, prompt_id=prompt_id, latest_version=1))
        try:
            await session.flush()
        except IntegrityError:  # a concurrent create of the same id won
            raise PromptExistsError(prompt_id) from None
        row = _new_version(workspace_id, prompt_id, 1, content)
        session.add(row)
        audit(session, workspace_id, "prompt.created", details=_details(row))
        await session.flush()
        await session.refresh(row)
        return _out(row, None)


async def add_prompt_version(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    prompt_id: str,
    content: NewPromptVersion,
) -> PromptVersionOut:
    """Store `content` as the next version of `prompt_id`, a draft. Raises `PromptNotFoundError`
    and `PromptSourceError`."""
    async with sessions.begin() as session:
        prompt = await session.get(Prompt, (workspace_id, prompt_id), with_for_update=True)
        if prompt is None:
            raise PromptNotFoundError(prompt_id)
        await _check_source(session, workspace_id, content.source)
        version = prompt.latest_version + 1
        row = _new_version(workspace_id, prompt_id, version, content)
        session.add(row)
        prompt.latest_version = version
        audit(session, workspace_id, "prompt.versioned", details=_details(row))
        await session.flush()
        await session.refresh(row)
        return _out(row, None)


async def publish_prompt_version(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, prompt_id: str, version: int
) -> PromptVersionOut:
    """Publish version `version` of `prompt_id`. Raises `PromptNotFoundError`,
    `PromptVersionNotFoundError` and `AlreadyPublishedError`."""
    async with sessions.begin() as session:
        prompt = await session.get(Prompt, (workspace_id, prompt_id), with_for_update=True)
        if prompt is None:
            raise PromptNotFoundError(prompt_id)
        row = await session.get(PromptVersion, (workspace_id, prompt_id, version))
        if row is None:
            raise PromptVersionNotFoundError(f"{prompt_id}@{version}")
        if await session.get(PromptPublication, (workspace_id, prompt_id, version)) is not None:
            raise AlreadyPublishedError(version)
        session.add(
            PromptPublication(workspace_id=workspace_id, prompt_id=prompt_id, version=version)
        )
        audit(session, workspace_id, "prompt.published", details=_details(row))
        await session.flush()
        published = await _publications(session, workspace_id, prompt_id)
        return _out(row, published.get(version))


async def list_prompts(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    prompt_id: str | None = None,
) -> list[PromptSummary]:
    """The workspace's prompts by id, or only `prompt_id`'s summary."""
    highest = (
        select(
            PromptPublication.prompt_id.label("prompt_id"),
            func.max(PromptPublication.version).label("version"),
        )
        .where(PromptPublication.workspace_id == workspace_id)
        .group_by(PromptPublication.prompt_id)
        .subquery()
    )
    latest = aliased(PromptVersion)
    query = (
        select(
            Prompt.prompt_id,
            Prompt.latest_version,
            latest.description,
            latest.source,
            latest.created_at,
            highest.c.version.label("published_version"),
        )
        .join(
            latest,
            (latest.workspace_id == Prompt.workspace_id)
            & (latest.prompt_id == Prompt.prompt_id)
            & (latest.version == Prompt.latest_version),
        )
        .outerjoin(highest, highest.c.prompt_id == Prompt.prompt_id)
        .where(Prompt.workspace_id == workspace_id)
        .order_by(Prompt.prompt_id)
    )
    if prompt_id is not None:
        query = query.where(Prompt.prompt_id == prompt_id)
    async with sessions() as session:
        rows = await session.execute(query)
        return [
            PromptSummary(
                prompt_id=row.prompt_id,
                description=row.description,
                latest_version=row.latest_version,
                published_version=row.published_version,
                updated_at=row.created_at,
                source=PromptSource.model_validate(row.source),
            )
            for row in rows
        ]


async def list_prompt_versions(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, prompt_id: str
) -> list[PromptVersionOut]:
    """Every version of the prompt, newest first. Raises `PromptNotFoundError`."""
    async with sessions() as session:
        if await session.get(Prompt, (workspace_id, prompt_id)) is None:
            raise PromptNotFoundError(prompt_id)
        rows: Sequence[PromptVersion] = (
            await session.scalars(
                select(PromptVersion)
                .where(
                    PromptVersion.workspace_id == workspace_id,
                    PromptVersion.prompt_id == prompt_id,
                )
                .order_by(PromptVersion.version.desc())
            )
        ).all()
        published = await _publications(session, workspace_id, prompt_id)
    return [_out(row, published.get(row.version)) for row in rows]


async def audit_prompt_capture(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    connection_id: str,
    *,
    code: str | None = None,
    details: dict[str, int] | None = None,
) -> None:
    """`prompt.captured`: the connection, counts and sizes, and the code of a failed or refused
    capture."""
    said: dict[str, JsonValue] = {"connection_id": connection_id, **(details or {})}
    if code is not None:
        said["code"] = code
    async with sessions.begin() as session:
        audit(session, workspace_id, "prompt.captured", details=said)


async def _check_source(session: AsyncSession, workspace_id: UUID, source: PromptSource) -> None:
    kind = await session.scalar(
        select(ToolConnection.kind).where(
            ToolConnection.workspace_id == workspace_id,
            ToolConnection.connection_id == source.connection,
        )
    )
    if kind is None:
        raise PromptSourceError("unknown_tool_connection")
    if kind != "mcp":
        raise PromptSourceError("connection_not_mcp")


async def _publications(
    session: AsyncSession, workspace_id: UUID, prompt_id: str
) -> dict[int, datetime]:
    rows = await session.execute(
        select(PromptPublication.version, PromptPublication.published_at).where(
            PromptPublication.workspace_id == workspace_id,
            PromptPublication.prompt_id == prompt_id,
        )
    )
    return {version: at for version, at in rows}


def _new_version(
    workspace_id: UUID, prompt_id: str, version: int, content: NewPromptVersion
) -> PromptVersion:
    return PromptVersion(
        workspace_id=workspace_id,
        prompt_id=prompt_id,
        version=version,
        description=content.description,
        text=content.text,
        arguments=[a.model_dump(mode="json") for a in content.arguments],
        source=content.source.model_dump(mode="json"),
    )


def _details(row: PromptVersion) -> dict[str, JsonValue]:
    return {
        "prompt_id": row.prompt_id,
        "version": row.version,
        "text_chars": len(row.text),
        "argument_count": len(row.arguments),
        "connection_id": str(row.source["connection"]),
    }


def _out(row: PromptVersion, published_at: datetime | None) -> PromptVersionOut:
    return PromptVersionOut(
        prompt_id=row.prompt_id,
        version=row.version,
        description=row.description,
        text=row.text,
        arguments=[PromptArgument.model_validate(a) for a in row.arguments],
        source=PromptSource.model_validate(row.source),
        created_at=row.created_at,
        published=published_at is not None,
        published_at=published_at,
    )
