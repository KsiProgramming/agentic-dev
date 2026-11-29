"""The repo profile cache (9.1): a repository at one commit, as facts and a short summary.

The key is `(workspace_id, repo, sha, profiler_version)`: per workspace, so a private repo's
profile never leaves the workspace that can read it, and per profiler version, so changed
detection builds the profile again instead of serving a stale shape. The facts are inserted with
`on conflict do nothing`: of two runs racing on one key one writes and the other reads the
winner's row. The summary is added after, so a failed summary leaves the facts and the next run
at the same commit tries it again.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_store.models import RepoProfileRow


@dataclass(frozen=True)
class ProfileKey:
    workspace_id: UUID
    repo: str
    sha: str
    profiler_version: int


@dataclass(frozen=True)
class StoredProfile:
    key: ProfileKey
    facts: dict[str, JsonValue]
    summary: str | None
    summary_provider: str | None
    summary_model: str | None
    summary_error: str | None
    built_by_run_id: UUID | None
    created_at: datetime


def _stored(row: RepoProfileRow) -> StoredProfile:
    return StoredProfile(
        key=ProfileKey(row.workspace_id, row.repo, row.sha, row.profiler_version),
        facts=row.facts,
        summary=row.summary,
        summary_provider=row.summary_provider,
        summary_model=row.summary_model,
        summary_error=row.summary_error,
        built_by_run_id=row.built_by_run_id,
        created_at=row.created_at,
    )


def _matches(key: ProfileKey):
    return (
        RepoProfileRow.workspace_id == key.workspace_id,
        RepoProfileRow.repo == key.repo,
        RepoProfileRow.sha == key.sha,
        RepoProfileRow.profiler_version == key.profiler_version,
    )


async def get_profile(
    sessions: async_sessionmaker[AsyncSession], key: ProfileKey
) -> StoredProfile | None:
    """The profile stored under `key`, or None."""
    async with sessions() as session:
        row = await session.scalar(select(RepoProfileRow).where(*_matches(key)))
        return _stored(row) if row else None


async def latest_profile(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, repo: str
) -> StoredProfile | None:
    """The newest profile of `repo` in the workspace (any commit), or None."""
    async with sessions() as session:
        row = await session.scalar(
            select(RepoProfileRow)
            .where(RepoProfileRow.workspace_id == workspace_id, RepoProfileRow.repo == repo)
            .order_by(RepoProfileRow.created_at.desc(), RepoProfileRow.id.desc())
            .limit(1)
        )
        return _stored(row) if row else None


async def profile_at(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, repo: str, sha: str
) -> StoredProfile | None:
    """The profile of `repo` at `sha` in the workspace, from the newest profiler version that
    made one, or None."""
    async with sessions() as session:
        row = await session.scalar(
            select(RepoProfileRow)
            .where(
                RepoProfileRow.workspace_id == workspace_id,
                RepoProfileRow.repo == repo,
                RepoProfileRow.sha == sha,
            )
            .order_by(RepoProfileRow.profiler_version.desc())
            .limit(1)
        )
        return _stored(row) if row else None


async def insert_facts(
    sessions: async_sessionmaker[AsyncSession],
    key: ProfileKey,
    facts: dict[str, JsonValue],
    run_id: UUID | None,
) -> tuple[StoredProfile, bool]:
    """Store `facts` under `key`. Returns the stored row and whether this call wrote it: when
    another run got there first, its row comes back and this call wrote nothing."""
    async with sessions.begin() as session:
        written = await session.scalar(
            insert(RepoProfileRow)
            .values(
                workspace_id=key.workspace_id,
                repo=key.repo,
                sha=key.sha,
                profiler_version=key.profiler_version,
                facts=facts,
                built_by_run_id=run_id,
            )
            .on_conflict_do_nothing(constraint="uq_repo_profiles_workspace_repo_sha_version")
            .returning(RepoProfileRow.id)
        )
        row = await session.scalar(select(RepoProfileRow).where(*_matches(key)))
        assert row is not None
        return _stored(row), written is not None


async def set_summary(
    sessions: async_sessionmaker[AsyncSession],
    key: ProfileKey,
    summary: str,
    provider: str,
    model: str,
) -> bool:
    """Add the summary to the row under `key` (clearing an earlier error). False when there is no
    such row."""
    async with sessions.begin() as session:
        result = await session.execute(
            update(RepoProfileRow)
            .where(*_matches(key))
            .values(
                summary=summary,
                summary_provider=provider,
                summary_model=model,
                summary_error=None,
            )
        )
        return result.rowcount > 0  # type: ignore[attr-defined]


async def set_summary_error(
    sessions: async_sessionmaker[AsyncSession], key: ProfileKey, code: str
) -> bool:
    """Record why the summary could not be made (a fixed `code`). False when there is no such
    row."""
    async with sessions.begin() as session:
        result = await session.execute(
            update(RepoProfileRow).where(*_matches(key)).values(summary_error=code)
        )
        return result.rowcount > 0  # type: ignore[attr-defined]
