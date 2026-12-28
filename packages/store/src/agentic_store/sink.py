"""Persists a run's event stream to Postgres."""

import logging
from datetime import datetime
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import (
    BigInteger,
    ColumnElement,
    DateTime,
    case,
    cast,
    false,
    func,
    literal,
    null,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import (
    ADAPTATION_DECIDED,
    ADAPTATION_PROPOSED,
    BREAKER_TRIPPED,
    GATE_DECIDED,
    GATE_WAITING,
    NODE_FAILED,
    PR_OPENED,
    PROTECTED_PATH_REFUSED,
    REPO_CREATED,
    RUN_CANCELLED,
    RUN_END_STATUS,
    RUN_FAILED,
    RUN_RECORD_FAILED,
    RUN_RECORD_PUSHED,
    RUN_RECORD_SKIPPED,
    RUN_RESUMED,
    RUN_STARTED,
    WRITE_CHECKED,
    RunEvent,
    RunStatus,
)
from agentic_runtime import Usage
from agentic_store.audit import AuditAction, audit, usd
from agentic_store.learning import status_of, write_record
from agentic_store.models import EVALUATION_TRIGGER, AuditEvent, Run, RunEventRow
from agentic_store.record_setting import RecordStatus, apply_outcome
from agentic_store.workspace_templates import refresh

logger = logging.getLogger(__name__)

USAGE: Final = "usage"

# The run record's events (14.5): the outcome each sets and the audit action it writes.
RUN_RECORD_EVENTS: Final[dict[str, tuple[RecordStatus, AuditAction]]] = {
    RUN_RECORD_PUSHED: ("pushed", "run_record.pushed"),
    RUN_RECORD_SKIPPED: ("skipped", "run_record.skipped"),
    RUN_RECORD_FAILED: ("failed", "run_record.failed"),
}

SANDBOX_KEPT_UNTIL: Final = "sandbox_kept_until"
"""The end event's payload field saying until when the run's sandbox is kept (12.3); the worker
that ends a failed or cancelled run adds it."""

RUN_EVENTS_CHANNEL = "run_events"
"""Postgres `NOTIFY` channel; the payload of each notification is `<run_id>:<seq>`."""

RUN_STATUS: dict[str, RunStatus] = {
    RUN_STARTED: "running",
    RUN_RESUMED: "running",
    GATE_WAITING: "waiting",
}
"""The run status each non-final event sets; the final ones are `RUN_END_STATUS`."""


def summary_values(event: RunEvent) -> dict[str, Any]:
    """The `runs` columns an event sets, beyond `updated_at`:

    | Event | Sets |
    |---|---|
    | `run_started` | `status=running`, `started_at` (the first start only) |
    | `run_resumed` | `status=running`, `waiting_gate=null`, `gate_expires_at=null` |
    | `gate_waiting` | `status=waiting`, `waiting_gate={node_id, title, expires_at}`, |
    |   | `gate_expires_at` (from `expires_at`) |
    | `gate_decided` | `waiting_gate=null`, `gate_expires_at=null` |
    | `pr_opened` | `pr_url` (the last one wins) |
    | `repo_created` | `branch` (its `default_branch`), unless the run asked for a ref |
    | `node_failed` with an `error` | `failure_reason="node <id>: <error>"` |
    | `run_completed`, `run_cancelled` | end status, `finished_at`; clears the gate and reason |
    | `run_cancelled` with a `reason` | `cancel_reason` |
    | `run_failed` | `failed`, `finished_at`, clears `waiting_gate`; `failure_reason` = `error` |
    | an end event with `sandbox_kept_until` | `sandbox_kept_until` (12.3) |
    | `protected_path_refused` | adds one to `protected_attempts` (13.5) |
    | `breaker_tripped` | adds one to `breaker_trips` (13.7) |
    | `gate_waiting` with a `breaker` | `waiting_gate` also holds `breaker` and `reason` |
    | `usage` | adds its tokens and `estimated_usd`; `cost_complete=false` if it has no price |

    and the time columns (see `time_values`).
    """
    values: dict[str, Any] = {}
    if status := RUN_STATUS.get(event.type) or RUN_END_STATUS.get(event.type):
        values["status"] = status
    payload = event.payload
    if event.type == USAGE and isinstance(usage := event.agent_event(), Usage):
        return _usage_values(usage)
    values.update(time_values(event))
    if event.type == RUN_STARTED:
        values["started_at"] = func.coalesce(Run.started_at, event.created_at)
    elif event.type in (RUN_RESUMED, GATE_DECIDED):
        values["waiting_gate"] = null()  # SQL NULL, not JSON null
        values["gate_expires_at"] = None
    elif event.type == GATE_WAITING:
        title = payload.get("title")
        expires_at = _datetime(payload.get("expires_at"))
        values["waiting_gate"] = {
            "node_id": event.node_id,
            "title": title if isinstance(title, str) else None,
            "expires_at": None if expires_at is None else expires_at.isoformat(),
        }
        if isinstance(wait := payload.get("wait_for"), dict):
            # A step that waits for an answer (7.9): what is checked, and what the console shows.
            values["waiting_gate"] = {**values["waiting_gate"], "wait_for": wait}
        if isinstance(breaker := payload.get("breaker"), str):
            # A pause a circuit breaker caused (13.7), not a gate: which breaker and why.
            values["waiting_gate"] = {
                **values["waiting_gate"],
                "breaker": breaker,
                "reason": payload.get("reason"),
            }
        if isinstance(adaptation := payload.get("adaptation"), dict):
            # The Architect's proposal at a checkpoint (9.8) waits for a decision, not a gate's.
            values["waiting_gate"] = {**values["waiting_gate"], "adaptation": adaptation}
        values["gate_expires_at"] = expires_at
    elif event.type == PROTECTED_PATH_REFUSED:
        values["protected_attempts"] = Run.protected_attempts + 1
    elif event.type == BREAKER_TRIPPED:
        values["breaker_trips"] = Run.breaker_trips + 1
    elif event.type == PR_OPENED and isinstance(url := payload.get("url"), str):
        values["pr_url"] = url
    elif event.type == REPO_CREATED and isinstance(branch := payload.get("default_branch"), str):
        values["branch"] = func.coalesce(Run.branch, branch)
    elif (
        event.type == NODE_FAILED
        and event.node_id is not None
        and isinstance(error := payload.get("error"), str)
    ):
        values["failure_reason"] = f"node {event.node_id}: {error}"
    if event.type in RUN_END_STATUS:
        values["finished_at"] = event.created_at
        values["waiting_gate"] = null()  # SQL NULL, not JSON null
        values["gate_expires_at"] = None
        if event.type == RUN_FAILED:
            if isinstance(error := payload.get("error"), str):
                values["failure_reason"] = error
        else:
            values["failure_reason"] = None
        if event.type == RUN_CANCELLED and isinstance(reason := payload.get("reason"), str):
            values["cancel_reason"] = reason
        if (kept_until := _datetime(payload.get(SANDBOX_KEPT_UNTIL))) is not None:
            values["sandbox_kept_until"] = kept_until
    return values


def _datetime(value: object) -> datetime | None:
    """An ISO timestamp from an event payload; `None` if it is missing or not one."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def time_values(event: RunEvent) -> dict[str, Any]:
    """How long the run has spent executing (`active_ms`) and paused at gates (`waiting_ms`),
    added up in stretches; `active_since` or `waiting_since` is the start of the open one.

    | Event | Closes | Opens |
    |---|---|---|
    | started, resumed | waiting; active to its last event (a cut-off attempt) | active |
    | `gate_waiting` | active | waiting (the first gate's, if two wait at once) |
    | end events | whichever is open | none |

    The gap between a cut-off attempt's last event and the next attempt counts as neither.
    A run that ends before it started keeps `active_ms` null."""
    at = literal(event.created_at, DateTime(timezone=True))
    if event.type in (RUN_STARTED, RUN_RESUMED):
        last = (
            select(func.max(RunEventRow.created_at))
            .where(RunEventRow.run_id == event.run_id, RunEventRow.seq < event.seq)
            .scalar_subquery()
        )
        return {
            "active_ms": func.coalesce(Run.active_ms, 0)
            + func.coalesce(_ms(Run.active_since, last), 0),
            "waiting_ms": Run.waiting_ms + func.coalesce(_ms(Run.waiting_since, at), 0),
            "active_since": at,
            "waiting_since": None,
        }
    if event.type == GATE_WAITING:
        return {
            "active_ms": _closed(Run.active_ms, Run.active_since, at),
            "active_since": None,
            "waiting_since": func.coalesce(Run.waiting_since, at),
        }
    if event.type in RUN_END_STATUS:
        return {
            "active_ms": _closed(Run.active_ms, Run.active_since, at),
            "waiting_ms": Run.waiting_ms + func.coalesce(_ms(Run.waiting_since, at), 0),
            "active_since": None,
            "waiting_since": None,
        }
    return {}


def _ms(start: Any, end: Any) -> ColumnElement[int]:
    """Milliseconds from `start` to `end`; null if either is."""
    return cast(func.round(func.extract("epoch", end - start) * 1000), BigInteger)


def _closed(total: Any, since: Any, at: ColumnElement[datetime]) -> ColumnElement[int | None]:
    """`total` with the stretch open since `since` closed at `at`; unchanged with none open."""
    return case((since.is_(None), total), else_=func.coalesce(total, 0) + _ms(since, at))


def _usage_values(usage: Usage) -> dict[str, Any]:
    """Increments in SQL, so concurrent map items never lose each other's usage."""
    values: dict[str, Any] = {
        "input_tokens": Run.input_tokens + usage.input_tokens,
        "output_tokens": Run.output_tokens + usage.output_tokens,
        "cache_read_tokens": Run.cache_read_tokens + usage.cache_read_tokens,
        "cache_write_tokens": Run.cache_write_tokens + usage.cache_write_tokens,
    }
    if usage.estimated_usd is None:
        values["cost_complete"] = false()
    else:
        values["estimated_usd"] = Run.estimated_usd + Decimal(str(usage.estimated_usd))
    return values


class PostgresEventSink:
    """An `EventSink` that writes each event in its own transaction, so a live run is visible
    while it runs, and notifies `RUN_EVENTS_CHANNEL` when that transaction commits.

    The run's row must exist (see `create_run`). In the same transaction each event updates the
    run's summary columns (see `summary_values`): `run_started` and `run_resumed` set it to
    `running`, `gate_waiting` to `waiting`, and the final run event sets its end status and adds
    the run's `run.ended` audit entry. The run's first `repo_created` adds `repo.created`."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def emit(self, event: RunEvent) -> None:
        async with self._sessions.begin() as session:
            session.add(
                RunEventRow(
                    run_id=event.run_id,
                    seq=event.seq,
                    type=event.type,
                    node_id=event.node_id,
                    payload=event.payload,
                    created_at=event.created_at,
                )
            )
            if values := summary_values(event):
                await session.execute(
                    update(Run)
                    .where(Run.id == event.run_id)
                    .values(**values, updated_at=event.created_at)
                )
            if event.type in RUN_END_STATUS:
                await _audit_end(session, event)
                await _write_learning(session, event)
            elif event.type == REPO_CREATED:
                await _audit_repo_created(session, event)
            elif event.type == BREAKER_TRIPPED:
                await _audit_tripped(session, event)
            elif event.type in (ADAPTATION_PROPOSED, ADAPTATION_DECIDED):
                await _audit_adaptation(session, event)
            elif event.type == GATE_DECIDED and event.payload.get("source") in ("checks", "review"):
                await _audit_sent_back(session, event)
            elif event.type in RUN_RECORD_EVENTS:
                await _record_outcome(session, event)
            elif event.type == WRITE_CHECKED and event.payload.get("outcome") != "as_planned":
                await _audit_write_checked(session, event)
            # Delivered on commit, so a listener that wakes up can already read the row.
            await session.execute(
                select(func.pg_notify(RUN_EVENTS_CHANNEL, f"{event.run_id}:{event.seq}"))
            )


async def _audit_end(session: AsyncSession, event: RunEvent) -> None:
    """The `run.ended` audit entry, from the run's summary as the end event left it."""
    run = await session.get(Run, event.run_id)
    if run is None:
        return
    audit(
        session,
        run.workspace_id,
        "run.ended",
        actor_type="system",
        run_id=run.id,
        at=event.created_at,
        details={
            "status": run.status,
            "failure_reason": run.failure_reason,
            "cancel_reason": run.cancel_reason,
            "pr_url": run.pr_url,
            "estimated_usd": usd(run.estimated_usd),
            "cost_complete": run.cost_complete,
        },
    )


async def _write_learning(session: AsyncSession, event: RunEvent) -> None:
    """The run's learning record (9.9), in the transaction of its end event."""
    run = await session.get(Run, event.run_id, populate_existing=True)
    if run is None or run.trigger == EVALUATION_TRIGGER:
        # An evaluation run says nothing about how people's runs go (17.3).
        return
    # In a savepoint: learning must never stop a run from ending. If it fails, the record and the
    # template refresh of this run are lost (logged), and the end event is still written.
    try:
        async with session.begin_nested():
            await write_record(session, run, status_of(event.type, event.payload))
            if run.workflow_id is not None:
                await refresh(session, run.workspace_id, run.workflow_id)
    except Exception:
        logger.exception("run %s: the learning record was not written", event.run_id)


async def _audit_sent_back(session: AsyncSession, event: RunEvent) -> None:
    """The `gate.sent_back_by_checks` audit entry (13.3): the platform's checks, not a person,
    sent the writer's work back, so the entry has the system as its actor and names the
    checks that failed (their headings), never their output."""
    run = await session.get(Run, event.run_id)
    if run is None:
        return
    comments = event.payload.get("comments")
    items = (
        [c.get("item") for c in comments if isinstance(c, dict)]
        if isinstance(comments, list)
        else []
    )
    headings = [i for i in items if isinstance(i, str)]
    if event.payload.get("source") == "checks":
        audit(
            session,
            run.workspace_id,
            "gate.sent_back_by_checks",
            actor_type="system",
            run_id=run.id,
            node_id=event.node_id,
            at=event.created_at,
            details={"checks": [i for i in headings if i != "Review"]},
        )
    if event.payload.get("source") == "review" or event.payload.get("review"):
        # 13.6: the independent review sent it back (also when the checks did in the same pass).
        found = len(
            [
                c
                for c in (comments if isinstance(comments, list) else [])
                if isinstance(c, dict) and c.get("item") == "Review"
            ]
        )
        audit(
            session,
            run.workspace_id,
            "gate.sent_back_by_review",
            actor_type="system",
            run_id=run.id,
            node_id=event.node_id,
            at=event.created_at,
            details={"findings": found},
        )


def _text(value: object, limit: int = 200) -> str | None:
    return value[:limit] if isinstance(value, str) else None


async def _record_outcome(session: AsyncSession, event: RunEvent) -> None:
    """The outcome of the run's record (14.5): `runs.run_record` gets the status and what the event
    says, and `run_record.pushed`, `run_record.skipped` or `run_record.failed` is audited. The
    entries hold the branch, path, commit and url, a reason or a failure code: no content."""
    run = await session.get(Run, event.run_id)
    if run is None:
        return
    status, action = RUN_RECORD_EVENTS[event.type]
    payload = event.payload
    details: dict[str, JsonValue] = {}
    if status == "pushed":
        for name in ("branch", "path", "commit", "url"):
            details[name] = _text(payload.get(name), 500)
    elif status == "skipped":
        details["reason"] = _text(payload.get("reason"))
    else:
        details["code"] = _text(payload.get("code"))
    await apply_outcome(
        session,
        run.id,
        status,
        reason=_text(payload.get("code" if status == "failed" else "reason")),
        url=_text(payload.get("url"), 500) if status == "pushed" else None,
        commit=_text(payload.get("commit"), 64) if status == "pushed" else None,
    )
    audit(
        session,
        run.workspace_id,
        action,
        actor_type="system",
        run_id=run.id,
        node_id=event.node_id,
        at=event.created_at,
        details=details,
    )


async def _audit_write_checked(session: AsyncSession, event: RunEvent) -> None:
    """The `write.not_as_planned` and `write.plan_stale` audit entries (13.8): an outward write
    whose result differs from the plan a person approved, or that was refused because the plan no
    longer held. The system is the actor. The entry names the tool and the fields that differ, with
    their values cut: a plan holds comment and pull request text, which is data and stays in the
    run's events."""
    run = await session.get(Run, event.run_id)
    if run is None:
        return
    plan = event.payload.get("plan")
    tool = plan.get("tool") if isinstance(plan, dict) else None
    shown = event.payload.get("differences")
    fields = [d["field"] for d in (shown if isinstance(shown, list) else []) if isinstance(d, dict)]
    stale = event.payload.get("outcome") == "stale"
    audit(
        session,
        run.workspace_id,
        "write.plan_stale" if stale else "write.not_as_planned",
        actor_type="system",
        run_id=run.id,
        node_id=event.node_id,
        at=event.created_at,
        details={"gate": event.payload.get("gate"), "tool": tool, "fields": fields},
    )


async def _audit_tripped(session: AsyncSession, event: RunEvent) -> None:
    """The `breaker.tripped` audit entry (13.7): the engine, not a person, paused the run. It
    names the breaker and what it saw (the tool), never arguments, errors or contents."""
    run = await session.get(Run, event.run_id)
    if run is None:
        return
    details = event.payload.get("details")
    tool = details.get("tool") if isinstance(details, dict) else None
    audit(
        session,
        run.workspace_id,
        "breaker.tripped",
        actor_type="system",
        run_id=run.id,
        node_id=event.node_id,
        at=event.created_at,
        details={
            "breaker": event.payload.get("breaker"),
            "trigger": event.payload.get("trigger"),
            "threshold": event.payload.get("threshold"),
            "observed": event.payload.get("observed"),
            "tool": tool,
        },
    )


async def _audit_adaptation(session: AsyncSession, event: RunEvent) -> None:
    """The `adaptation.*` audit entries (9.8): `proposed` when the Architect's proposal at a
    checkpoint is valid; `applied` (with its source: `auto`, `autonomous` or `person`) or
    `rejected` when it is decided. They name the class, the accepted op indices and the
    revision, never the ops' text, which is data and stays in the run's events and the draft."""
    run = await session.get(Run, event.run_id)
    if run is None:
        return
    payload = event.payload
    if event.type == ADAPTATION_PROPOSED:
        action = "adaptation.proposed"
        details: dict[str, JsonValue] = {
            "adaptation_id": payload.get("adaptation_id"),
            "class": payload.get("class"),
            "auto": payload.get("auto"),
        }
        actor = "system"
    elif payload.get("outcome") == "applied":
        action = "adaptation.applied"
        details = {
            "adaptation_id": payload.get("adaptation_id"),
            "source": payload.get("source"),
            "accepted": payload.get("accepted"),
            "revision": run.spec_revision,
        }
        actor = "user" if payload.get("source") == "person" else "system"
    elif payload.get("source") == "expired":
        return  # the expiry sweep wrote `adaptation.expired`
    else:
        action = "adaptation.rejected"
        details = {
            "adaptation_id": payload.get("adaptation_id"),
            "source": payload.get("source"),
        }
        actor = "user" if payload.get("source") == "person" else "system"
    if action == "adaptation.applied" and payload.get("source") == "person":
        return  # the approval itself wrote `adaptation.applied`, with the person
    if action == "adaptation.rejected" and payload.get("source") == "person":
        return  # likewise `adaptation.rejected`
    audit(
        session,
        run.workspace_id,
        action,  # pyright: ignore[reportArgumentType]
        actor_type=actor,  # pyright: ignore[reportArgumentType]
        run_id=run.id,
        node_id=event.node_id,
        at=event.created_at,
        details=details,
    )


async def _audit_repo_created(session: AsyncSession, event: RunEvent) -> None:
    """The `repo.created` audit entry, once per run: a retried node that finds the repo its
    run created logs `repo_created` again."""
    run = await session.get(Run, event.run_id)
    if run is None:
        return
    logged = await session.scalar(
        select(AuditEvent.id).where(
            AuditEvent.run_id == run.id, AuditEvent.action == "repo.created"
        )
    )
    if logged is not None:
        return
    payload = event.payload
    audit(
        session,
        run.workspace_id,
        "repo.created",
        actor_type="system",
        run_id=run.id,
        node_id=event.node_id,
        at=event.created_at,
        details={"full_name": payload.get("full_name"), "private": payload.get("private")},
    )


async def repo_created(sessions: async_sessionmaker[AsyncSession], run_id: UUID) -> bool:
    """Whether the run has created its repo (logged `repo_created`), so it can be cloned."""
    async with sessions() as session:
        found = await session.scalar(
            select(RunEventRow.seq)
            .where(RunEventRow.run_id == run_id, RunEventRow.type == REPO_CREATED)
            .limit(1)
        )
    return found is not None


async def max_event_seq(sessions: async_sessionmaker[AsyncSession], run_id: UUID) -> int:
    """The `seq` of the run's last event, 0 if it has none; a resumed attempt carries on after."""
    async with sessions() as session:
        last = await session.scalar(
            select(func.max(RunEventRow.seq)).where(RunEventRow.run_id == run_id)
        )
    return last or 0


async def list_run_events(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, *, after_seq: int = 0
) -> list[RunEvent]:
    """A run's events with `seq > after_seq`, in order."""
    async with sessions() as session:
        rows = await session.scalars(
            select(RunEventRow)
            .where(RunEventRow.run_id == run_id, RunEventRow.seq > after_seq)
            .order_by(RunEventRow.seq)
        )
        return [
            RunEvent.model_validate(
                {
                    "run_id": row.run_id,
                    "seq": row.seq,
                    "type": row.type,
                    "node_id": row.node_id,
                    "payload": row.payload,
                    "created_at": row.created_at,
                }
            )
            for row in rows
        ]
