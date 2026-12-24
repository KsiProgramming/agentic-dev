"""Skills (15.3): a workspace's published, versioned know-how, which an agent node attaches.

Each import of a `SKILL.md` is a version (`skill_versions`, append only: a trigger refuses
`UPDATE` and `DELETE`). Publishing a version is recorded in `skill_publications` (append only, as
composites, 6.6): once a skill has a published version, its other versions are drafts that cannot
be attached; a skill never published can be attached at any version. Nothing deletes or
unpublishes. Every function takes the workspace and reads only its skills.

The engine's checks are synchronous, so the versions a spec attaches are read first
(`load_skill_catalogue`), as `load_subflows` reads the workflows it calls. The worker reads the
pinned versions in full (`load_versions`); the Architect reads each skill at its latest published
version (`latest_published`). Audit entries carry ids, versions, counts and sizes, never text.
"""

from collections.abc import Collection, Iterable, Mapping
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue
from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from agentic_engine.spec import SkillCatalogue, SkillEntry, skill_refs
from agentic_runtime.skills import ParsedSkill, SkillFile, SkillVersionData
from agentic_store.audit import audit
from agentic_store.connections import WorkspaceNotFoundError
from agentic_store.definition_drafts import FromDraft, mark_definition_saved
from agentic_store.models import Skill, SkillPublication, SkillVersion, Workspace
from agentic_store.workflows import AlreadyPublishedError


class SkillExistsError(Exception):
    """The workspace already has a skill with this id."""


class SkillNotFoundError(LookupError):
    """The workspace has no skill with this id."""


class SkillVersionNotFoundError(LookupError):
    """The skill has no such version (or file) in the workspace."""


class SkillNameMismatchError(Exception):
    """A new version's `name` is not the skill's id."""


class SkillFileInfo(BaseModel):
    """A file of a skill version, without its content."""

    model_config = ConfigDict(frozen=True)

    path: str
    size: int
    sha256: str


class SkillVersionOut(BaseModel):
    """One version of a skill, as the API shows it: the body, the files (without content), the
    platform tools it needs, and when it was published, if it was."""

    model_config = ConfigDict(frozen=True)

    skill_id: str
    version: int
    name: str
    description: str
    body: str
    files: list[SkillFileInfo]
    tools: list[str]
    created_at: datetime
    published_at: datetime | None = None


class PublishedSkill(BaseModel):
    """A skill's highest published version, as a list shows it."""

    model_config = ConfigDict(frozen=True)

    version: int
    description: str
    tools: list[str]


class SkillSummary(BaseModel):
    """A skill in a workspace's list: its latest version's name, description and file count, and
    what its highest published version says."""

    model_config = ConfigDict(frozen=True)

    skill_id: str
    name: str
    description: str
    latest_version: int
    files: int
    published_version: int | None
    published: PublishedSkill | None
    updated_at: datetime


def pins_column(pins: Mapping[str, list[dict[str, JsonValue]]]) -> dict[str, JsonValue] | None:
    """`skill_pins` as `runs.skills` holds them; None when no node attaches a skill."""
    return {node_id: list(refs) for node_id, refs in pins.items()} or None


async def _mark(
    session: AsyncSession,
    workspace_id: UUID,
    source: FromDraft,
    skill_id: str,
    version: int,
    details: dict[str, JsonValue],
) -> None:
    """Mark the drafted skill (15.5) saved and name the draft in the audit details."""
    details["draft_id"] = str(source.draft_id)
    became: dict[str, JsonValue] = {"kind": "skill", "id": skill_id, "version": version}
    await mark_definition_saved(session, workspace_id, source, "skill", became)


async def create_skill(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    parsed: ParsedSkill,
    tools: Iterable[str] = (),
    source: FromDraft | None = None,
) -> SkillVersionOut:
    """Store `parsed` as version 1 of the skill its `name` names, which needs `tools` (platform
    tool names; the caller checked them). Raises `WorkspaceNotFoundError` and
    `SkillExistsError`."""
    skill_id = parsed.name
    async with sessions.begin() as session:
        if await session.get(Workspace, workspace_id) is None:
            raise WorkspaceNotFoundError(workspace_id)
        if await session.get(Skill, (workspace_id, skill_id)) is not None:
            raise SkillExistsError(skill_id)
        session.add(Skill(workspace_id=workspace_id, skill_id=skill_id, latest_version=1))
        row = _new_version(workspace_id, skill_id, 1, parsed, tools)
        session.add(row)
        details = _details(row)
        if source is not None:
            await _mark(session, workspace_id, source, skill_id, 1, details)
        audit(session, workspace_id, "skill.created", details=details)
        try:
            await session.flush()
        except IntegrityError:  # a concurrent import of the same name won
            raise SkillExistsError(skill_id) from None
        await session.refresh(row)
        return _out(row, None)


async def add_version(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    skill_id: str,
    parsed: ParsedSkill,
    tools: Iterable[str] = (),
    source: FromDraft | None = None,
) -> SkillVersionOut:
    """Store `parsed` as the next version of `skill_id`. Raises `SkillNotFoundError` and
    `SkillNameMismatchError` when `parsed.name` is not `skill_id`."""
    async with sessions.begin() as session:
        skill = await session.get(Skill, (workspace_id, skill_id), with_for_update=True)
        if skill is None:
            raise SkillNotFoundError(skill_id)
        if parsed.name != skill_id:
            raise SkillNameMismatchError(skill_id)
        version = skill.latest_version + 1
        row = _new_version(workspace_id, skill_id, version, parsed, tools)
        session.add(row)
        skill.latest_version = version
        details = _details(row)
        if source is not None:
            await _mark(session, workspace_id, source, skill_id, version, details)
        audit(session, workspace_id, "skill.versioned", details=details)
        await session.flush()
        await session.refresh(row)
        return _out(row, None)


async def publish_version(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, skill_id: str, version: int
) -> SkillVersionOut:
    """Publish version `version` of `skill_id`. Raises `SkillNotFoundError`,
    `SkillVersionNotFoundError` and `AlreadyPublishedError`."""
    async with sessions.begin() as session:
        skill = await session.get(Skill, (workspace_id, skill_id), with_for_update=True)
        if skill is None:
            raise SkillNotFoundError(skill_id)
        row = await session.get(SkillVersion, (workspace_id, skill_id, version))
        if row is None:
            raise SkillVersionNotFoundError(f"{skill_id}@{version}")
        key = (workspace_id, skill_id, version)
        if await session.get(SkillPublication, key) is not None:
            raise AlreadyPublishedError(version)
        session.add(SkillPublication(workspace_id=workspace_id, skill_id=skill_id, version=version))
        audit(session, workspace_id, "skill.published", details=_details(row))
        await session.flush()
        published = await _publications(session, workspace_id, skill_id)
        return _out(row, published.get(version))


async def list_skills(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID
) -> list[SkillSummary]:
    """The workspace's skills by id: each one's latest version's name, description and file
    count, and its highest published version with that version's description and tools, if any.
    One query, and no file's text is read."""
    highest = (
        select(
            SkillPublication.skill_id.label("skill_id"),
            func.max(SkillPublication.version).label("version"),
        )
        .where(SkillPublication.workspace_id == workspace_id)
        .group_by(SkillPublication.skill_id)
        .subquery()
    )
    latest = aliased(SkillVersion)
    released = aliased(SkillVersion)
    async with sessions() as session:
        rows = await session.execute(
            select(
                Skill.skill_id,
                Skill.latest_version,
                latest.name,
                latest.description,
                func.jsonb_array_length(latest.files).label("files"),
                latest.created_at,
                released.version.label("published_version"),
                released.description.label("published_description"),
                released.tools.label("published_tools"),
            )
            .join(
                latest,
                (latest.workspace_id == Skill.workspace_id)
                & (latest.skill_id == Skill.skill_id)
                & (latest.version == Skill.latest_version),
            )
            .outerjoin(highest, highest.c.skill_id == Skill.skill_id)
            .outerjoin(
                released,
                (released.workspace_id == Skill.workspace_id)
                & (released.skill_id == Skill.skill_id)
                & (released.version == highest.c.version),
            )
            .where(Skill.workspace_id == workspace_id)
            .order_by(Skill.skill_id)
        )
        return [
            SkillSummary(
                skill_id=row.skill_id,
                name=row.name,
                description=row.description,
                latest_version=row.latest_version,
                files=row.files,
                published_version=row.published_version,
                published=None
                if row.published_version is None
                else PublishedSkill(
                    version=row.published_version,
                    description=row.published_description,
                    tools=list(row.published_tools),
                ),
                updated_at=row.created_at,
            )
            for row in rows
        ]


async def skill_exists(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, skill_id: str
) -> bool:
    """Whether the workspace has a skill with this id."""
    async with sessions() as session:
        return await session.get(Skill, (workspace_id, skill_id)) is not None


async def get_skill(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    skill_id: str,
    version: int | None = None,
) -> SkillVersionOut:
    """Version `version` of the skill, the latest by default. Raises `SkillNotFoundError` for an
    unknown skill and `SkillVersionNotFoundError` for an unknown version."""
    async with sessions() as session:
        row = await _version(session, workspace_id, skill_id, version)
        published = await _publications(session, workspace_id, skill_id)
    return _out(row, published.get(row.version))


async def list_versions(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, skill_id: str
) -> list[SkillVersionOut]:
    """Every version of the skill, newest first. Raises `SkillNotFoundError`."""
    async with sessions() as session:
        if await session.get(Skill, (workspace_id, skill_id)) is None:
            raise SkillNotFoundError(skill_id)
        rows = list(
            await session.scalars(
                select(SkillVersion)
                .where(SkillVersion.workspace_id == workspace_id, SkillVersion.skill_id == skill_id)
                .order_by(SkillVersion.version.desc())
            )
        )
        published = await _publications(session, workspace_id, skill_id)
    return [_out(row, published.get(row.version)) for row in rows]


async def read_file(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    skill_id: str,
    path: str,
    version: int | None = None,
) -> SkillFile:
    """The file at `path` of the skill's version (the latest by default). Raises
    `SkillNotFoundError`, and `SkillVersionNotFoundError` for an unknown version or file."""
    async with sessions() as session:
        row = await _version(session, workspace_id, skill_id, version)
    for file in row.files:
        if file["path"] == path:
            return SkillFile.model_validate(file)
    raise SkillVersionNotFoundError(f"{skill_id}@{row.version}:{path}")


async def load_catalogue(
    sessions: async_sessionmaker[AsyncSession] | AsyncSession,
    workspace_id: UUID,
    refs: Iterable[tuple[str, int]],
) -> SkillCatalogue:
    """The stored versions among `refs` (`(skill id, version)`), as the engine's checks need
    them: the platform tools each needs, and whether it may be attached (it is published, or its
    skill was never published). A version the workspace does not have is left out."""
    wanted = sorted(set(refs))
    if not wanted:
        return {}
    if isinstance(sessions, AsyncSession):
        return await _catalogue(sessions, workspace_id, wanted)
    async with sessions() as session:
        return await _catalogue(session, workspace_id, wanted)


async def load_skill_catalogue(
    session: AsyncSession,
    workspace_id: UUID,
    raw: object,
    called_documents: Mapping[str, JsonValue] | None = None,
) -> SkillCatalogue:
    """The catalogue for the decoded workflow document `raw` and the documents it calls
    (`load_subflows`' answer): the skills any of them attaches."""
    refs = set(skill_refs(raw))
    for document in (called_documents or {}).values():
        refs.update(skill_refs(document))
    return await load_catalogue(session, workspace_id, refs)


async def load_versions(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    refs: Iterable[tuple[str, int]],
) -> list[SkillVersionData]:
    """The full data of each `(skill id, version)` in `refs`, files and tools included, in the
    order of `refs` without repeats. Raises `SkillVersionNotFoundError` naming the first one the
    workspace does not have."""
    ordered = list(dict.fromkeys(refs))
    if not ordered:
        return []
    async with sessions() as session:
        rows = await session.scalars(
            select(SkillVersion).where(
                SkillVersion.workspace_id == workspace_id,
                tuple_(SkillVersion.skill_id, SkillVersion.version).in_(ordered),
            )
        )
        found = {(row.skill_id, row.version): row for row in rows}
    out: list[SkillVersionData] = []
    for ref in ordered:
        row = found.get(ref)
        if row is None:
            raise SkillVersionNotFoundError(f"skill {ref[0]!r} version {ref[1]} is not stored")
        out.append(_data(row))
    return out


async def latest_published(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID
) -> list[SkillVersionData]:
    """Each skill of the workspace at its latest published version, by id; a skill with none
    published is left out. What the Architect may attach."""
    async with sessions() as session:
        highest = (
            select(
                SkillPublication.skill_id.label("skill_id"),
                func.max(SkillPublication.version).label("version"),
            )
            .where(SkillPublication.workspace_id == workspace_id)
            .group_by(SkillPublication.skill_id)
            .subquery()
        )
        rows = await session.scalars(
            select(SkillVersion)
            .join(
                highest,
                (SkillVersion.skill_id == highest.c.skill_id)
                & (SkillVersion.version == highest.c.version),
            )
            .where(SkillVersion.workspace_id == workspace_id)
            .order_by(SkillVersion.skill_id)
        )
        return [_data(row) for row in rows]


async def _catalogue(
    session: AsyncSession, workspace_id: UUID, wanted: Collection[tuple[str, int]]
) -> dict[tuple[str, int], SkillEntry]:
    rows = await session.execute(
        select(SkillVersion.skill_id, SkillVersion.version, SkillVersion.tools).where(
            SkillVersion.workspace_id == workspace_id,
            tuple_(SkillVersion.skill_id, SkillVersion.version).in_(sorted(wanted)),
        )
    )
    found = {(skill_id, version): tuple(tools) for skill_id, version, tools in rows}
    published = await session.execute(
        select(SkillPublication.skill_id, SkillPublication.version).where(
            SkillPublication.workspace_id == workspace_id,
            SkillPublication.skill_id.in_(sorted({skill_id for skill_id, _ in found})),
        )
    )
    published_versions = {(skill_id, version) for skill_id, version in published}
    with_publication = {skill_id for skill_id, _ in published_versions}
    return {
        key: SkillEntry(
            tools=tools,
            attachable=key in published_versions or key[0] not in with_publication,
        )
        for key, tools in found.items()
    }


async def _version(
    session: AsyncSession, workspace_id: UUID, skill_id: str, version: int | None
) -> SkillVersion:
    skill = await session.get(Skill, (workspace_id, skill_id))
    if skill is None:
        raise SkillNotFoundError(skill_id)
    wanted = skill.latest_version if version is None else version
    row = await session.get(SkillVersion, (workspace_id, skill_id, wanted))
    if row is None:
        raise SkillVersionNotFoundError(f"{skill_id}@{wanted}")
    return row


async def _publications(
    session: AsyncSession, workspace_id: UUID, skill_id: str
) -> dict[int, datetime]:
    rows = await session.execute(
        select(SkillPublication.version, SkillPublication.published_at).where(
            SkillPublication.workspace_id == workspace_id, SkillPublication.skill_id == skill_id
        )
    )
    return {version: at for version, at in rows}


def _new_version(
    workspace_id: UUID, skill_id: str, version: int, parsed: ParsedSkill, tools: Iterable[str]
) -> SkillVersion:
    return SkillVersion(
        workspace_id=workspace_id,
        skill_id=skill_id,
        version=version,
        name=parsed.name,
        description=parsed.description,
        body=parsed.body,
        files=[f.model_dump(mode="json") for f in parsed.files],
        tools=list(dict.fromkeys(tools)),
    )


def _details(row: SkillVersion) -> dict[str, JsonValue]:
    """What an audit entry says of a version: ids and sizes, never the body or a file's text."""
    return {
        "skill_id": row.skill_id,
        "version": row.version,
        "file_count": len(row.files),
        "body_chars": len(row.body),
        "file_bytes": sum(_info(f).size for f in row.files),
        "tools": list(row.tools),
    }


def _out(row: SkillVersion, published_at: datetime | None) -> SkillVersionOut:
    return SkillVersionOut(
        skill_id=row.skill_id,
        version=row.version,
        name=row.name,
        description=row.description,
        body=row.body,
        files=[_info(f) for f in row.files],
        tools=list(row.tools),
        created_at=row.created_at,
        published_at=published_at,
    )


def _info(file: dict[str, JsonValue]) -> SkillFileInfo:
    stored = SkillFile.model_validate(file)
    return SkillFileInfo(path=stored.path, size=stored.size, sha256=stored.sha256)


def _data(row: SkillVersion) -> SkillVersionData:
    return SkillVersionData(
        skill_id=row.skill_id,
        version=row.version,
        name=row.name,
        description=row.description,
        body=row.body,
        files=tuple(SkillFile.model_validate(f) for f in row.files),
        tools=tuple(row.tools),
    )
