"""The revisions of a run's spec (9.8).

A run starts on revision 1, the spec it was created with (`runs.spec`). Each adaptation at a
checkpoint adds a revision: a new row of `run_spec_revisions`, append only, with the ops that made
it and who applied them (`auto`, `autonomous` or `person`). `runs.spec_revision` and `runs.
current_spec` follow the latest one in the same transaction, and a worker that has lost the run's
lease writes nothing. A revision is never written back to the stored workflow.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_store.models import ArchitectDraftRow, Run, RunSpecRevision


class RevisionConflictError(Exception):
    """The run is no longer on the revision the change was made against (`base_revision`), or its
    worker lost the lease: nothing was written."""


class RunRevisionNotFoundError(LookupError):
    """No such run (in the workspace) or revision."""


@dataclass(frozen=True)
class StoredRevision:
    revision: int
    base_revision: int | None
    spec: dict[str, JsonValue]
    ops: list[JsonValue]
    adaptation_id: UUID | None
    source: str | None
    created_at: datetime


def stored_revision(row: RunSpecRevision) -> StoredRevision:
    return StoredRevision(
        revision=row.revision,
        base_revision=row.base_revision,
        spec=row.spec,
        ops=row.ops,
        adaptation_id=row.adaptation_id,
        source=row.source,
        created_at=row.created_at,
    )


async def add_revision_in(
    session: AsyncSession,
    run_id: UUID,
    spec: dict[str, JsonValue],
    ops: list[JsonValue],
    *,
    base_revision: int,
    adaptation_id: UUID | None,
    source: str,
    worker_id: str | None = None,
) -> StoredRevision:
    """In `session`, lock the run and add the revision that follows `base_revision`, with `spec`
    as its spec and `ops` as what made it. Raises `RevisionConflictError` when the run is on
    another revision, or when `worker_id` is given and does not hold the run."""
    run = await session.scalar(select(Run).where(Run.id == run_id).with_for_update())
    if run is None:
        raise RunRevisionNotFoundError(f"run {run_id} not found")
    if run.spec_revision != base_revision:
        raise RevisionConflictError(f"run {run_id} is on revision {run.spec_revision}")
    if worker_id is not None and run.worker_id != worker_id:
        raise RevisionConflictError(f"{worker_id} does not hold run {run_id}")
    row = RunSpecRevision(
        run_id=run_id,
        revision=base_revision + 1,
        base_revision=base_revision,
        spec=spec,
        ops=ops,
        adaptation_id=adaptation_id,
        source=source,
    )
    session.add(row)
    run.spec_revision = base_revision + 1
    run.current_spec = spec
    run.adaptations = run.adaptations + 1
    await session.flush()
    await session.refresh(row)
    return stored_revision(row)


async def add_revision(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    spec: dict[str, JsonValue],
    ops: list[JsonValue],
    *,
    base_revision: int,
    adaptation_id: UUID | None,
    source: str,
    worker_id: str | None = None,
) -> StoredRevision:
    """`add_revision_in` in a transaction of its own."""
    async with sessions.begin() as session:
        return await add_revision_in(
            session,
            run_id,
            spec,
            ops,
            base_revision=base_revision,
            adaptation_id=adaptation_id,
            source=source,
            worker_id=worker_id,
        )


async def current_spec(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID
) -> tuple[int, dict[str, JsonValue]]:
    """The revision the run is on and its spec (as stored: its subflows are not expanded)."""
    async with sessions() as session:
        run = await session.get(Run, run_id)
        if run is None:
            raise RunRevisionNotFoundError(f"run {run_id} not found")
        return run.spec_revision, run.current_spec or run.spec


async def list_revisions(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, run_id: UUID
) -> list[StoredRevision]:
    """Every revision of the run, oldest first: revision 1 is the spec it was created with.
    Raises `RunRevisionNotFoundError` for a run of another workspace."""
    async with sessions() as session:
        run = await session.scalar(
            select(Run).where(Run.id == run_id, Run.workspace_id == workspace_id)
        )
        if run is None:
            raise RunRevisionNotFoundError(f"run {run_id} not found")
        rows = await session.scalars(
            select(RunSpecRevision)
            .where(RunSpecRevision.run_id == run_id)
            .order_by(RunSpecRevision.revision)
        )
        first = StoredRevision(1, None, run.spec, [], None, None, run.created_at)
        return [first, *(stored_revision(r) for r in rows)]


async def is_autonomous(sessions: async_sessionmaker[AsyncSession], run_id: UUID) -> bool:
    """Whether the run was started by an Autonomous Architect draft (9.7): a structural change it
    proposes at a checkpoint applies on its own while the run has budget (9.8)."""
    async with sessions() as session:
        mode = await session.scalar(
            select(ArchitectDraftRow.mode)
            .join(Run, Run.architect_draft_id == ArchitectDraftRow.id)
            .where(Run.id == run_id)
        )
    return mode == "autonomous"
