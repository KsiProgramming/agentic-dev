"""Approval expiry: a gate nobody decides cancels its run once its time to live has passed.

A gate's `gate_waiting` event says when it expires (`expires_at`, from the gate's `ttl_s` or the
run policy's `approval_ttl_s`), and the event sink keeps it in `runs.gate_expires_at`. Only
workers write events, so expiry is a cancel request like a user's (`agentic_store.cancel`):
`expire_gates` marks each expired run cancel-requested with `APPROVAL_EXPIRED_REASON` and
queues it again, and the worker that claims it ends it `cancelled` with that reason and removes
its sandbox. Every worker sweeps (`WorkerSettings.gate_sweep_s`); the rows are locked with
`SKIP LOCKED`, so two sweeps never expire a run twice.

One gate is the exception (14.5): the run record's own gate (`run_record.gate`) comes once the
work is done, so letting it expire must not cancel the run. `expire_gates` records a rejection
for it on the platform's behalf (`decided_by` `EXPIRED_DECIDER`, which the engine reads as
`source: expired`) and queues the run, which then ends `completed` with no record pushed.
"""

from typing import Final
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import GATE_WAITING
from agentic_engine.run_record import RECORD_GATE
from agentic_store.audit import audit
from agentic_store.models import Approval, Run, RunEventRow

APPROVAL_EXPIRED_REASON: Final = "Approval expired"
"""The `reason` of the `run_cancelled` event of a run whose gate expired."""
BREAKER_PAUSE_EXPIRED_REASON: Final = "Breaker pause expired"
"""The same for a run a circuit breaker paused (13.7) that nobody resumed or cancelled in time."""
ADAPTATION_EXPIRED_REASON: Final = "Adaptation proposal expired"
"""The same for a run waiting for a decision on the Architect's proposal at a checkpoint (9.8)."""
ANSWERS_EXPIRED_REASON: Final = "Waiting for answers expired"
"""The same for a run whose `wait_for` (7.9) was not answered in time: it never builds."""
EXPIRED_DECIDER: Final = "system:expired"
"""The `decided_by` of the rejection the platform records when the run record's gate expires."""


async def expire_gates(sessions: async_sessionmaker[AsyncSession]) -> list[UUID]:
    """Cancel every run waiting at a gate past its expiry with no decision recorded, and return
    their ids, for the caller to enqueue. Each gets a `gate.expired` audit entry. A run waiting at
    the run record's gate is not cancelled: a rejection is recorded for it (14.5)."""
    node = Run.waiting_gate["node_id"].astext
    # The pass the gate is at: how many times it has paused (7.8), 1 for a gate that runs once.
    waits = (
        select(func.greatest(func.count(), 1))
        .where(
            RunEventRow.run_id == Run.id,
            RunEventRow.type == GATE_WAITING,
            RunEventRow.node_id == node,
        )
        .scalar_subquery()
    )
    decided = select(Approval.run_id).where(
        Approval.run_id == Run.id, Approval.node_id == node, Approval.iteration == waits
    )
    async with sessions.begin() as session:
        runs = (
            await session.scalars(
                select(Run)
                .where(
                    Run.status == "waiting",
                    Run.gate_expires_at <= func.now(),
                    ~decided.exists(),
                )
                .order_by(Run.gate_expires_at)
                .with_for_update(skip_locked=True)
            )
        ).all()
        expired: list[UUID] = []
        for run in runs:
            gate = run.waiting_gate or {}
            audit(
                session,
                run.workspace_id,
                "adaptation.expired"
                if gate.get("adaptation")
                else "breaker.expired"
                if gate.get("breaker")
                else "gate.expired",
                actor_type="system",
                run_id=run.id,
                node_id=str(gate.get("node_id")) if gate.get("node_id") is not None else None,
                details={
                    "title": gate.get("title"),
                    "expires_at": None
                    if run.gate_expires_at is None
                    else run.gate_expires_at.isoformat(),
                },
            )
            expired.append(run.id)
        for run in runs:
            waiting = run.waiting_gate or {}
            if waiting.get("node_id") == RECORD_GATE:
                await _reject_record_gate(session, run)
                continue
            reason = (
                ANSWERS_EXPIRED_REASON
                if waiting.get("wait_for")
                else ADAPTATION_EXPIRED_REASON
                if waiting.get("adaptation")
                else BREAKER_PAUSE_EXPIRED_REASON
                if waiting.get("breaker")
                else APPROVAL_EXPIRED_REASON
            )
            await session.execute(
                update(Run)
                .where(Run.id == run.id)
                .values(
                    status="queued",
                    worker_id=None,
                    lease_expires_at=None,
                    attempt=0,
                    queued_at=func.now(),
                    cancel_requested_at=func.coalesce(Run.cancel_requested_at, func.now()),
                    cancel_reason=func.coalesce(Run.cancel_reason, reason),
                )
            )
    return expired


async def _reject_record_gate(session: AsyncSession, run: Run) -> None:
    """The platform's rejection of the run record's gate (14.5), and the run queued to act on it,
    as a person's rejection would be: the run ends `completed`, its record not pushed."""
    iteration = await session.scalar(
        select(func.greatest(func.count(), 1)).where(
            RunEventRow.run_id == run.id,
            RunEventRow.type == GATE_WAITING,
            RunEventRow.node_id == RECORD_GATE,
        )
    )
    session.add(
        Approval(
            run_id=run.id,
            node_id=RECORD_GATE,
            iteration=iteration or 1,
            decision="reject",
            decided_by=EXPIRED_DECIDER,
        )
    )
    await session.execute(
        update(Run)
        .where(Run.id == run.id)
        .values(
            status="queued",
            worker_id=None,
            lease_expires_at=None,
            attempt=0,
            queued_at=func.now(),
        )
    )
