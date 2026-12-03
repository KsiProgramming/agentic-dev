"""The record of an ended run (9.9): what its workflow was, what people changed and how it ended.

`PostgresEventSink` calls `write_record` in the transaction of `run_completed`, `run_failed` and
`run_cancelled`, so a run has its record exactly when it has ended. The record refers to the
workflow version and the spec revision, it never copies a spec (versions and revisions are append
only). It is read by the promotion rule (`agentic_store.workspace_templates`) and, in 9.10, by the
metrics.
"""

from collections import Counter
from typing import Final, Literal

from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agentic_engine.events import RUN_COMPLETED, RUN_FAILED
from agentic_store.models import (
    Approval,
    ArchitectDraftRow,
    Run,
    RunLearning,
    RunSpecRevision,
    WorkflowVersion,
)

LearningStatus = Literal["completed", "failed", "cancelled", "expired"]
"""How a run ended. `expired` is a cancel nobody asked for: its gate, breaker pause or wait for
answers ran out (`run_cancelled` with `expired`)."""

GATE_KEYS: Final = ("approved", "approved_with_edits", "rejected", "sent_back")
"""The counts `RunLearning.gates` always holds."""


async def build_record(session: AsyncSession, run: Run, status: LearningStatus) -> RunLearning:
    """The record of `run`, which has just ended `status`, read in `session`'s transaction."""
    draft = await _draft_of(session, run)
    proposed, accepted = _draft_ops(draft)
    return RunLearning(
        run_id=run.id,
        workspace_id=run.workspace_id,
        workflow_id=run.workflow_id,
        workflow_version=run.workflow_version,
        spec_revision=run.spec_revision,
        adaptations=await _adaptations(session, run),
        draft_id=draft.id if draft else None,
        draft_ops_proposed=proposed,
        draft_ops_accepted=accepted,
        person_ops=await _person_ops(session, run, draft),
        gates=await _gates(session, run),
        status=status,
        pr_opened=run.pr_url is not None,
        active_ms=run.active_ms,
        cost_usd=run.estimated_usd,
        finished_at=run.finished_at,
    )


async def write_record(session: AsyncSession, run: Run, status: LearningStatus) -> bool:
    """Add the record of `run` unless it has one (a replayed end event writes nothing twice).
    `True` when a row was written."""
    record = await build_record(session, run, status)
    result = await session.execute(
        insert(RunLearning)
        .values(
            {c.key: getattr(record, c.key) for c in RunLearning.__table__.columns},
        )
        .on_conflict_do_nothing(index_elements=["run_id"])
        .returning(RunLearning.run_id)
    )
    return result.scalar_one_or_none() is not None


async def _draft_of(session: AsyncSession, run: Run) -> ArchitectDraftRow | None:
    """The Architect draft the run's workflow came from: the one that started the run
    (Autonomous), else the latest one accepted into the workflow at or before the version run."""
    if run.architect_draft_id is not None:
        return await session.get(ArchitectDraftRow, run.architect_draft_id)
    if run.workflow_id is None or run.workflow_version is None:
        return None
    return await session.scalar(
        select(ArchitectDraftRow)
        .where(
            ArchitectDraftRow.workspace_id == run.workspace_id,
            ArchitectDraftRow.accepted_workflow_id == run.workflow_id,
            ArchitectDraftRow.accepted_version <= run.workflow_version,
            ArchitectDraftRow.kind != "adaptation",
        )
        .order_by(ArchitectDraftRow.accepted_version.desc(), ArchitectDraftRow.created_at.desc())
        .limit(1)
    )


def _draft_ops(draft: ArchitectDraftRow | None) -> tuple[int, int]:
    """How many ops the draft proposed and how many a person took. A draft accepted whole (or
    launched) took all of them; one decided on the canvas took the changes it marked accepted."""
    if draft is None:
        return 0, 0
    ops = (draft.result or {}).get("ops")
    proposed = len(ops) if isinstance(ops, list) else 0
    if isinstance(draft.decision, dict):
        changes = draft.decision.get("changes")
        taken = (
            sum(1 for c in changes if isinstance(c, dict) and c.get("accepted") is True)
            if isinstance(changes, list)
            else 0
        )
        return proposed, taken
    launched = isinstance(draft.launch, dict) and draft.launch.get("started") is True
    return proposed, proposed if draft.accepted_at is not None or launched else 0


async def _adaptations(session: AsyncSession, run: Run) -> dict[str, JsonValue]:
    """`{applied, by}`: the revisions the run's spec took (9.8) and who made each."""
    sources = await session.scalars(
        select(RunSpecRevision.source).where(RunSpecRevision.run_id == run.id)
    )
    by = Counter(sources)
    return {"applied": run.adaptations, "by": dict(sorted(by.items()))}


async def _person_ops(
    session: AsyncSession, run: Run, draft: ArchitectDraftRow | None
) -> dict[str, JsonValue]:
    """The ops on the versions of the run's workflow after the one the draft made, up to the one
    that ran, counted by kind. All of them when no draft made the workflow."""
    if run.workflow_id is None or run.workflow_version is None:
        return {}
    after = draft.accepted_version if draft and draft.accepted_version is not None else 0
    rows = await session.scalars(
        select(WorkflowVersion.ops).where(
            WorkflowVersion.workspace_id == run.workspace_id,
            WorkflowVersion.workflow_id == run.workflow_id,
            WorkflowVersion.version > after,
            WorkflowVersion.version <= run.workflow_version,
            WorkflowVersion.ops.is_not(None),
        )
    )
    kinds: Counter[str] = Counter()
    for ops in rows:
        for op in ops or []:
            if isinstance(op, dict) and isinstance(kind := op.get("op"), str):
                kinds[kind] += 1
    return dict(sorted(kinds.items()))


async def _gates(session: AsyncSession, run: Run) -> dict[str, JsonValue]:
    """The decisions people made at the run's gates: an approval with edits counts as
    `approved_with_edits`, a request for changes as `sent_back`."""
    counts: dict[str, int] = dict.fromkeys(GATE_KEYS, 0)
    rows = await session.execute(
        select(Approval.decision, Approval.edits).where(Approval.run_id == run.id)
    )
    for decision, edits in rows:
        if decision == "approve":
            counts["approved_with_edits" if edits else "approved"] += 1
        elif decision == "reject":
            counts["rejected"] += 1
        elif decision == "changes":
            counts["sent_back"] += 1
    return {key: n for key, n in counts.items()}


def status_of(end_event: str, payload: dict[str, JsonValue]) -> LearningStatus:
    """The learning status an end event means."""
    if end_event == RUN_COMPLETED:
        return "completed"
    if end_event == RUN_FAILED:
        return "failed"
    return "expired" if payload.get("expired") is True else "cancelled"


__all__ = ["GATE_KEYS", "LearningStatus", "build_record", "status_of", "write_record"]
