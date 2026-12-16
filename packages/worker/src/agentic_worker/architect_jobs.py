"""A stored Architect draft as a worker job (9.4), and the Autonomous hand-off (9.7).

`process_draft` runs a claimed draft: it calls `propose_ops` (9.3) and writes what happens as it
happens (each agent event, each round) so the page can show a draft while it runs, renews the
lease, watches for a cancel, and ends the draft with the `ArchitectDraft` it got. Nothing here
saves a workflow: a person accepts a valid draft through the API. The one exception is an
Autonomous draft (9.7): when it ends `valid` and passes the guardrails, `hand_off` makes it a
workflow and a queued run in one transaction. It never approves, skips or shortens a gate.

A draft that fails ends `failed` with a fixed code, never with the provider's words, and the
worker carries on with the next job. A worker that is stopped releases the draft instead of
ending it, so the sweep queues it again.
"""

import asyncio
import contextlib
import logging
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

from pydantic import JsonValue, TypeAdapter, ValidationError
from redis.asyncio import Redis

from agentic_engine.spec import GraphOp, OpError
from agentic_runtime import AgentEvent, ReasoningDelta, TextDelta, agent_event_adapter
from agentic_store import (
    DraftAlreadyAcceptedError,
    DraftNotFoundError,
    DraftNotValidError,
    LaunchRefusedError,
    PolicyViolationError,
    ProviderGapError,
    StoredDraft,
    TemplateGoneError,
    WorkflowExistsError,
    WorkflowNotFoundError,
    append_draft_event,
    draft_cancel_requested,
    earlier_turns,
    enqueue_run,
    finish_draft,
    goal_file_in_effect,
    launch_draft,
    list_github_user_connections,
    record_draft_round,
    record_launch_refused,
    release_draft,
    renew_draft_lease,
)
from agentic_tools.architect import DraftBase, PendingOpsError
from agentic_worker.architect import (
    ArchitectBase,
    ArchitectDraft,
    DraftFailure,
    GoalFile,
    conversation_text,
    propose_ops,
)

if TYPE_CHECKING:
    from agentic_worker.main import Worker

log = logging.getLogger(__name__)

ATTEMPT_EVENT: Final = "attempt"
"""The marker a draft's events get when a worker starts it again after losing the first one."""

_NOISE = (TextDelta, ReasoningDelta)
"""Streamed fragments: the `Message` after them holds the whole text."""


_OPS = TypeAdapter[list[GraphOp]](list[GraphOp])

NEEDS_INPUT: Final = ("jira_issue", "spec_file")
"""The `input.kind`s of a workflow that needs more than the goal: a Jira issue or a file."""


def autonomous_guardrails(
    outcome: ArchitectDraft, budget_usd: Decimal | None, has_goal_file: bool = False
) -> str | None:
    """Why a valid Autonomous draft may not start its run, or `None` when it may. Pure: it reads
    the outcome the draft session produced, never the text of the model. The first that fails, in
    this order: `not_from_template` (not built on a template, "repeated jobs with a proven
    template"), `unpriced` (no estimate, or one that is only a lower bound, which would look safe
    against a budget when it is not), `over_budget` (the estimate's high end is above the
    budget, or there is none) and `needs_input` (the workflow wants a Jira issue or a spec file,
    which a goal is not). A draft with a goal file (9.11) has the file a `spec_file` input wants:
    only a Jira issue still needs a person."""
    if not outcome.based_on:
        return "not_from_template"
    estimate = outcome.estimate
    cost = estimate.get("cost_usd") if estimate else None
    if estimate is None or estimate.get("unpriced_nodes") or not isinstance(cost, dict):
        return "unpriced"
    high = cost.get("high")
    if budget_usd is None or not isinstance(high, int | float) or Decimal(str(high)) > budget_usd:
        return "over_budget"
    spec_input = (outcome.spec or {}).get("input")
    kind = spec_input.get("kind") if isinstance(spec_input, dict) else None
    if kind in NEEDS_INPUT and not (has_goal_file and kind == "spec_file"):
        return "needs_input"
    return None


def _base(draft: StoredDraft) -> DraftBase:
    """The draft's base. Raises `ValidationError` when its stored unsaved edits are no longer
    valid ops."""
    pending = _OPS.validate_python(draft.pending_ops) if draft.pending_ops is not None else None
    return DraftBase(
        name=draft.base_name,
        workflow_id=draft.base_workflow_id,
        base_version=draft.base_version,
        pending_ops=tuple(pending) if pending is not None else None,
    )


def _failed(draft: StoredDraft, failure: DraftFailure) -> ArchitectDraft:
    return ArchitectDraft(
        status="failed",
        base=ArchitectBase(
            name=draft.base_name,
            workflow_id=draft.base_workflow_id,
            base_version=draft.base_version,
        ),
        failure=failure,
    )


async def _finish(worker: "Worker", draft: StoredDraft, outcome: ArchitectDraft) -> bool:
    result: dict[str, JsonValue] = outcome.model_dump(mode="json")
    return await finish_draft(
        worker.sessions,
        draft.workspace_id,
        draft.id,
        worker.settings.worker_id,
        status=outcome.status,
        failure=outcome.failure,
        result=result,
    )


async def hand_off(
    worker: "Worker", draft: StoredDraft, outcome: ArchitectDraft, redis: Redis | None
) -> None:
    """The Autonomous hand-off (9.7), after the draft ended `valid`: check the guardrails and
    either record why the run did not start (the draft stays `valid` and unaccepted, as an
    Assisted one), or make the workflow and its queued run in one transaction and push the id of
    the run on the queue. A push that is lost is covered by the queue sweep (12.1). Nothing here
    can approve a gate: the run waits at its write gates like any other."""
    workspace_id = draft.workspace_id
    reason = autonomous_guardrails(outcome, draft.budget_usd, draft.goal_file is not None)
    if reason is None:
        try:
            launched = await launch_draft(
                worker.sessions,
                workspace_id,
                draft.id,
                ops=_OPS.validate_python(outcome.ops),
                based_on=outcome.based_on,
            )
        except (
            PolicyViolationError,
            ProviderGapError,
            LaunchRefusedError,
            WorkflowExistsError,
            TemplateGoneError,
            OpError,
            ValidationError,
        ) as e:
            log.info("draft %s: the run did not start: %s", draft.id, e)
            reason = "run_refused"
        except (DraftAlreadyAcceptedError, DraftNotFoundError, DraftNotValidError):
            log.info("draft %s is not launchable any more; left as it is", draft.id)
            return
        else:
            log.info("draft %s started run %s", draft.id, launched.run_id)
            if launched.created and redis is not None:
                try:
                    await enqueue_run(redis, launched.run_id)
                except Exception:
                    log.warning("run %s: could not be announced; the sweep will", launched.run_id)
            return
    await record_launch_refused(worker.sessions, workspace_id, draft.id, reason)
    log.info("draft %s did not start a run: %s", draft.id, reason)


async def _keep_lease(worker: "Worker", draft: StoredDraft, lost: asyncio.Event) -> None:
    """Renew the draft's lease every `lease_heartbeat_s`; returns once it has been lost."""
    settings = worker.settings
    while True:
        await asyncio.sleep(settings.lease_heartbeat_s)
        try:
            held = await renew_draft_lease(
                worker.sessions,
                draft.workspace_id,
                draft.id,
                settings.worker_id,
                settings.lease_ttl_s,
            )
        except Exception:
            log.warning("draft %s: could not renew its lease", draft.id, exc_info=True)
            continue
        if not held:
            lost.set()
            return


async def _watch_cancel(worker: "Worker", draft: StoredDraft, cancelled: asyncio.Event) -> None:
    """Set `cancelled` once a user has asked to cancel the draft, checking every `cancel_poll_s`."""
    while True:
        await asyncio.sleep(worker.settings.cancel_poll_s)
        try:
            if await draft_cancel_requested(worker.sessions, draft.workspace_id, draft.id):
                cancelled.set()
                return
        except Exception:
            log.warning("draft %s: could not check for a cancel request", draft.id, exc_info=True)


async def _copilot_connection(worker: "Worker", draft: StoredDraft) -> tuple[UUID, str] | None:
    """The person whose Copilot a draft uses, `(id, login)`; `None` when it is on Claude or the
    connection is gone or needs attention."""
    if draft.provider != "copilot" or draft.copilot_connection_id is None:
        return None
    people = await list_github_user_connections(worker.sessions, draft.workspace_id)
    for person in people:
        if person.id == draft.copilot_connection_id and person.needs_attention is None:
            return person.id, person.login
    return None


async def _draft(worker: "Worker", draft: StoredDraft, cancelled: asyncio.Event) -> ArchitectDraft:
    """Run `propose_ops` for the draft, writing its events and rounds, and return its outcome.
    Known failures come back as a `failed` draft with a fixed code."""
    settings = worker.settings
    workspace_id, draft_id, worker_id = draft.workspace_id, draft.id, settings.worker_id

    async def write(event: AgentEvent) -> None:
        if isinstance(event, _NOISE):
            return
        payload: dict[str, JsonValue] = agent_event_adapter.dump_python(event, mode="json")
        try:
            await append_draft_event(
                worker.sessions, workspace_id, draft_id, worker_id, str(payload["type"]), payload
            )
        except Exception:
            log.warning("draft %s: could not write an event", draft_id, exc_info=True)

    async def round_(record: dict[str, Any]) -> None:
        await record_draft_round(worker.sessions, workspace_id, draft_id, worker_id, record)

    connection = await _copilot_connection(worker, draft)
    if draft.provider == "copilot" and connection is None:
        return _failed(draft, "provider_failed")
    if draft.attempt > 1:
        await append_draft_event(
            worker.sessions,
            workspace_id,
            draft_id,
            worker_id,
            ATTEMPT_EVENT,
            {"type": ATTEMPT_EVENT, "attempt": draft.attempt},
        )
    try:
        base = _base(draft)
        conversation = (
            conversation_text(await earlier_turns(worker.sessions, draft))
            if draft.kind == "message"
            else None
        )
        return await propose_ops(
            worker.sessions,
            workspace_id,
            worker.open_runtime,
            repo=draft.repo,
            goal=draft.goal,
            base=base,
            provider="copilot" if draft.provider == "copilot" else "claude",
            model=draft.model,
            connection=connection,
            conversation=conversation,
            goal_file=GoalFile.from_stored(await goal_file_in_effect(worker.sessions, draft)),
            manual=conversation is not None and draft.mode == "manual",
            on_event=write,
            on_round=round_,
            cancelled=cancelled,
        )
    except (WorkflowNotFoundError, PendingOpsError, ValidationError):
        return _failed(draft, "base_not_found")


async def process_draft(
    worker: "Worker", draft: StoredDraft, stop: asyncio.Event, redis: Redis | None = None
) -> None:
    """Run a claimed draft to its end, renewing its lease meanwhile, then end it. An error is
    logged and the worker carries on with the next job. If the lease is lost, the draft is left to
    the worker that has it. If `stop` ends the work, the draft is released for the sweep. A draft
    that ends `valid` in `autonomous` mode then goes through `hand_off`, which pushes the run it
    starts on `redis`."""
    settings = worker.settings
    lost, cancelled = asyncio.Event(), asyncio.Event()
    if await draft_cancel_requested(worker.sessions, draft.workspace_id, draft.id):
        await _finish(worker, draft, _failed(draft, "cancelled"))
        log.info("draft %s cancelled before it ran", draft.id)
        return
    attempt = asyncio.create_task(_draft(worker, draft, cancelled))
    heartbeat = asyncio.create_task(_keep_lease(worker, draft, lost))
    cancel = asyncio.create_task(_watch_cancel(worker, draft, cancelled))
    ended = False
    try:
        await asyncio.wait({attempt, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
        if not attempt.done():
            log.warning("draft %s: lease lost to another worker; dropped", draft.id)
            ended = True
            return
        try:
            outcome = attempt.result()
        except Exception:
            log.exception("draft %s crashed", draft.id)
            outcome = _failed(draft, "internal_error")
        if cancelled.is_set() and outcome.status != "valid":
            outcome = outcome.model_copy(update={"status": "failed", "failure": "cancelled"})
        ended = await _finish(worker, draft, outcome)
        log.info("draft %s %s", draft.id, outcome.status)
        if (
            ended
            and draft.mode == "autonomous"
            and draft.kind == "goal"
            and outcome.status == "valid"
            and not cancelled.is_set()
        ):
            try:
                await hand_off(worker, draft, outcome, redis)
            except Exception:
                log.exception("draft %s: the hand-off crashed; nothing was started", draft.id)
    except asyncio.CancelledError:
        log.info("draft %s released for another worker to start again", draft.id)
        raise
    finally:
        heartbeat.cancel()
        cancel.cancel()
        if not attempt.done():
            attempt.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await attempt
        if not ended:
            await release_draft(worker.sessions, draft.id, settings.worker_id)
