"""A person's rating of an ended run (9.9): up or down, with an optional plain-text note.

One rating per run, changed by setting it again and removed by `clear_rating`. Any ended run can
be rated, but only the runs of a stored workflow version count toward promoting it
(`agentic_store.workspace_templates`). Every function takes the workspace and finds the run
within it, so another workspace's run is `RunNotFoundError`. They work in the caller's
transaction, which is also the one that refreshes the workspace's templates.

The audit entries hold the value, never the note: it is the person's text (principle 5).
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agentic_store.approvals import RunNotFoundError
from agentic_store.audit import audit
from agentic_store.cancel import ENDED_STATUSES
from agentic_store.models import EVALUATION_TRIGGER, Run, RunRating
from agentic_store.workspace_templates import refresh

RatingValue = Literal["up", "down"]

MAX_NOTE: Final = 500
"""The longest note, in characters."""


class RunNotRatableError(Exception):
    """The run has not ended: only an ended run can be rated."""


class NoteTooLongError(ValueError):
    """The note is longer than `MAX_NOTE` characters."""


@dataclass(frozen=True)
class Rating:
    value: RatingValue
    note: str | None
    rated_at: datetime


async def _ended_run(session: AsyncSession, workspace_id: UUID, run_id: UUID) -> Run:
    run = await session.scalar(
        select(Run).where(Run.id == run_id, Run.workspace_id == workspace_id)
    )
    if run is None:
        raise RunNotFoundError(f"run {run_id} not found")
    if run.trigger == EVALUATION_TRIGGER:
        raise RunNotRatableError(f"run {run_id} is an evaluation's, and is not rated")
    if run.status not in ENDED_STATUSES:
        raise RunNotRatableError(f"run {run_id} is {run.status}, it has not ended")
    return run


async def _refresh(session: AsyncSession, workspace_id: UUID, run: Run) -> None:
    if run.workflow_id is not None:
        await refresh(session, workspace_id, run.workflow_id)


def _rating(row: RunRating) -> Rating:
    return Rating(value="up" if row.value == "up" else "down", note=row.note, rated_at=row.rated_at)


async def set_rating(
    session: AsyncSession,
    workspace_id: UUID,
    run_id: UUID,
    value: RatingValue,
    note: str | None = None,
) -> Rating:
    """Rate the ended run, or change its rating, and refresh its workflow's template in the same
    transaction (a rating may promote or withdraw it). A blank note is no note. Raises
    `RunNotFoundError`, `RunNotRatableError` and `NoteTooLongError`."""
    note = (note or "").strip() or None
    if note is not None and len(note) > MAX_NOTE:
        raise NoteTooLongError(f"a note is at most {MAX_NOTE} characters")
    run = await _ended_run(session, workspace_id, run_id)
    row = (
        await session.execute(
            insert(RunRating)
            .values(run_id=run_id, workspace_id=workspace_id, value=value, note=note)
            .on_conflict_do_update(
                index_elements=["run_id"],
                set_={"value": value, "note": note, "updated_at": func.now()},
            )
            .returning(RunRating)
        )
    ).scalar_one()
    audit(session, workspace_id, "run.rated", run_id=run_id, details={"value": value})
    await _refresh(session, workspace_id, run)
    return _rating(row)


async def clear_rating(session: AsyncSession, workspace_id: UUID, run_id: UUID) -> bool:
    """Remove the run's rating and refresh its workflow's template, in the same transaction.
    `False` when it had none (nothing is audited then). Raises `RunNotFoundError` and
    `RunNotRatableError`."""
    run = await _ended_run(session, workspace_id, run_id)
    row = await session.get(RunRating, run_id)
    if row is None or row.workspace_id != workspace_id:
        return False
    await session.delete(row)
    audit(session, workspace_id, "run.rating_cleared", run_id=run_id, details={"value": row.value})
    await session.flush()
    await _refresh(session, workspace_id, run)
    return True


async def rating_of(session: AsyncSession, workspace_id: UUID, run_id: UUID) -> Rating | None:
    """The run's rating, if it has one and the run is in the workspace."""
    row = await session.scalar(
        select(RunRating).where(RunRating.run_id == run_id, RunRating.workspace_id == workspace_id)
    )
    return _rating(row) if row else None
