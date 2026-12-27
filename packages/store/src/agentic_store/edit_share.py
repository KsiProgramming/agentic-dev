"""The share of the agent's lines people edited at gates, over a workflow's ended runs (14.3).

Each run keeps its totals in `runs.edit_counts` (written by `record_approval`), so this reads
the runs table only: grouped by stored workflow version and by ISO week of `finished_at` in the
asker's time zone over the last 12 weeks, plus the last 30 days and all time. Counts only.
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentic_engine.edit_share import EditCounts, sum_counts
from agentic_store.models import EVALUATION_TRIGGER, Run

WEEKS = 12
"""The weeks `by_week` lists, the current one included."""

WINDOW_DAYS = 30


@dataclass(frozen=True)
class ShareBucket:
    """The counted runs of a group and their summed counts."""

    runs: int = 0
    gates: int = 0
    gates_unedited: int = 0
    agent: int = 0
    kept: int = 0
    edited: int = 0
    added: int = 0

    @property
    def share(self) -> float | None:
        denominator = self.agent + self.added
        return None if denominator == 0 else (self.edited + self.added) / denominator


@dataclass(frozen=True)
class WeekShare:
    week_start: date
    bucket: ShareBucket


@dataclass(frozen=True)
class VersionShare:
    version: int
    bucket: ShareBucket


@dataclass(frozen=True)
class EditShareHistory:
    last_30_days: ShareBucket
    all_time: ShareBucket
    by_week: list[WeekShare] = field(default_factory=list[WeekShare])
    by_version: list[VersionShare] = field(default_factory=list[VersionShare])


def _bucket(counts: list[EditCounts]) -> ShareBucket:
    t = sum_counts(counts)
    return ShareBucket(
        runs=len(counts),
        gates=t.gates,
        gates_unedited=t.gates_unedited,
        agent=t.agent,
        kept=t.kept,
        edited=t.edited,
        added=t.added,
    )


def week_start(moment: datetime, tz: ZoneInfo) -> date:
    """The Monday of the ISO week `moment` falls in, in `tz`."""
    d = moment.astimezone(tz).date()
    return d - timedelta(days=d.weekday())


async def edit_share_history(
    session: AsyncSession,
    workspace_id: UUID,
    *,
    workflow_id: str | None = None,
    template_id: str | None = None,
    tz: str = "UTC",
    now: datetime | None = None,
) -> EditShareHistory:
    """The history of a stored workflow (`workflow_id`: by week and by version) or of a
    template's runs (`template_id`: by week). Exactly one of them."""
    if (workflow_id is None) == (template_id is None):
        raise ValueError("give exactly one of workflow_id and template_id")
    zone = ZoneInfo(tz)
    now = now or datetime.now(UTC)
    query = select(Run.finished_at, Run.workflow_version, Run.edit_counts).where(
        Run.workspace_id == workspace_id,
        Run.finished_at.is_not(None),
        Run.edit_counts.is_not(None),
        Run.trigger != EVALUATION_TRIGGER,
    )
    query = query.where(
        Run.workflow_id == workflow_id
        if workflow_id is not None
        else Run.template_id == template_id
    )
    rows: list[tuple[datetime, int | None, EditCounts]] = []
    for finished, version, counts in (await session.execute(query)).all():
        data: dict[str, JsonValue] | None = counts
        if finished is not None and data:
            rows.append((finished, version, EditCounts.model_validate(data)))
    this_week = week_start(now, zone)
    weeks = [this_week - timedelta(weeks=n) for n in range(WEEKS - 1, -1, -1)]
    by_week_counts: dict[date, list[EditCounts]] = {w: [] for w in weeks}
    by_version_counts: dict[int, list[EditCounts]] = {}
    recent: list[EditCounts] = []
    for finished, version, counts in rows:
        w = week_start(finished, zone)
        if w in by_week_counts:
            by_week_counts[w].append(counts)
        if version is not None and workflow_id is not None:
            by_version_counts.setdefault(version, []).append(counts)
        if finished >= now - timedelta(days=WINDOW_DAYS):
            recent.append(counts)
    return EditShareHistory(
        last_30_days=_bucket(recent),
        all_time=_bucket([c for _, _, c in rows]),
        by_week=[WeekShare(w, _bucket(by_week_counts[w])) for w in weeks],
        by_version=[
            VersionShare(v, _bucket(by_version_counts[v]))
            for v in sorted(by_version_counts, reverse=True)
        ],
    )
