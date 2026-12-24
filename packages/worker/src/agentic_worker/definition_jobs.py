"""Drafting a definition from a file as a worker job (15.5), in the shape of `question_jobs`.

`process_definition` runs a claimed draft: it calls `draft_definition` and writes what happens (the
tool call and its answer, the usage) so the page can show a live line, renews the lease, watches
for a cancel, and ends the draft with what the checks kept and its cost. It creates no tool,
skill, template or connection, and the cost is the draft's own.

A draft that fails ends `failed` with a fixed code, never with the provider's words, and the
worker carries on with the next job. A worker that is stopped releases the draft instead of ending
it, so the sweep queues it again (once). The lease and cancel loops are the question job's, copied:
they are bound to the question store's functions.
"""

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, Final, Literal
from uuid import UUID

from pydantic import JsonValue

from agentic_runtime import AgentEvent, ReasoningDelta, TextDelta, agent_event_adapter
from agentic_secrets import redact_patterns_json
from agentic_store import (
    StoredDefinitionDraft,
    WorkflowNotFoundError,
    append_definition_event,
    definition_cancel_requested,
    finish_definition_draft,
    get_workflow_version,
    list_github_user_connections,
    release_definition_draft,
    renew_definition_lease,
)
from agentic_worker.definition_draft import (
    DefinitionFailure,
    DefinitionOutcome,
    DefinitionTask,
    draft_definition,
)

if TYPE_CHECKING:
    from agentic_worker.main import Worker

log = logging.getLogger(__name__)

ATTEMPT_EVENT: Final = "attempt"
"""The marker a draft's events get when a worker starts it again after losing the first one."""
EVENT_OUTPUT_CHARS: Final = 4_000
"""A tool answer is kept this long in a draft's events."""

_NOISE = (TextDelta, ReasoningDelta)


def _failed(failure: DefinitionFailure) -> DefinitionOutcome:
    return DefinitionOutcome(status="failed", failure=failure)


async def _copilot_connection(
    worker: "Worker", draft: StoredDefinitionDraft
) -> tuple[UUID, str] | None:
    if draft.provider != "copilot" or draft.copilot_connection_id is None:
        return None
    people = await list_github_user_connections(worker.sessions, draft.workspace_id)
    for person in people:
        if person.id == draft.copilot_connection_id and person.needs_attention is None:
            return person.id, person.login
    return None


def _event_payload(event: AgentEvent) -> dict[str, JsonValue]:
    payload: dict[str, JsonValue] = agent_event_adapter.dump_python(event, mode="json")
    redacted = redact_patterns_json(payload)
    assert isinstance(redacted, dict)
    output = redacted.get("output")
    if isinstance(output, str) and len(output) > EVENT_OUTPUT_CHARS:
        redacted["output"] = output[:EVENT_OUTPUT_CHARS] + "…"
    return redacted


async def _keep_lease(worker: "Worker", draft: StoredDefinitionDraft, lost: asyncio.Event) -> None:
    """Renew the draft's lease every `lease_heartbeat_s`; returns once it has been lost."""
    settings = worker.settings
    while True:
        await asyncio.sleep(settings.lease_heartbeat_s)
        try:
            held = await renew_definition_lease(
                worker.sessions,
                draft.workspace_id,
                draft.id,
                settings.worker_id,
                settings.lease_ttl_s,
            )
        except Exception:
            log.warning("definition draft %s: could not renew its lease", draft.id, exc_info=True)
            continue
        if not held:
            lost.set()
            return


async def _watch_cancel(
    worker: "Worker", draft: StoredDefinitionDraft, cancelled: asyncio.Event
) -> None:
    while True:
        await asyncio.sleep(worker.settings.cancel_poll_s)
        try:
            if await definition_cancel_requested(worker.sessions, draft.workspace_id, draft.id):
                cancelled.set()
                return
        except Exception:
            log.warning(
                "definition draft %s: could not check for a cancel request", draft.id, exc_info=True
            )


async def _draft(
    worker: "Worker", draft: StoredDefinitionDraft, cancelled: asyncio.Event
) -> DefinitionOutcome:
    """Run `draft_definition` for the stored draft, writing its events. Known failures come back
    as a `failed` outcome with a fixed code."""
    workspace_id, draft_id = draft.workspace_id, draft.id
    worker_id = worker.settings.worker_id

    async def write(event: AgentEvent) -> None:
        if isinstance(event, _NOISE):
            return
        payload = _event_payload(event)
        try:
            await append_definition_event(
                worker.sessions, workspace_id, draft_id, worker_id, str(payload["type"]), payload
            )
        except Exception:
            log.warning("definition draft %s: could not write an event", draft_id, exc_info=True)

    connection = await _copilot_connection(worker, draft)
    if draft.provider == "copilot" and connection is None:
        return _failed("provider_failed")
    if draft.attempt > 1:
        await append_definition_event(
            worker.sessions,
            workspace_id,
            draft_id,
            worker_id,
            ATTEMPT_EVENT,
            {"type": ATTEMPT_EVENT, "attempt": draft.attempt},
        )
    spec = None
    if draft.kind == "template":
        if draft.workflow_id is None or draft.workflow_version is None:
            return _failed("workflow_not_found")
        try:
            stored = await get_workflow_version(
                worker.sessions, workspace_id, draft.workflow_id, draft.workflow_version
            )
        except WorkflowNotFoundError:
            return _failed("workflow_not_found")
        spec = stored.spec
    kind: Literal["tool", "skill", "template"] = (
        "skill" if draft.kind == "skill" else "template" if draft.kind == "template" else "tool"
    )
    task = DefinitionTask(
        kind=kind,
        text=str(draft.file.get("text", "")),
        name=str(draft.file.get("name", "")),
        note=draft.note,
        spec=spec,
    )
    return await draft_definition(
        worker.open_runtime,
        workspace_id,
        task,
        provider="copilot" if draft.provider == "copilot" else "claude",
        model=draft.model,
        connection=connection,
        on_event=write,
        cancelled=cancelled,
    )


async def _finish(
    worker: "Worker", draft: StoredDefinitionDraft, outcome: DefinitionOutcome
) -> bool:
    usage: dict[str, JsonValue] = outcome.usage.model_dump(mode="json")
    usage["tool_calls"] = outcome.tool_calls
    usage["seconds"] = round(outcome.seconds, 1)
    usage["rounds"] = len(outcome.rounds)
    return await finish_definition_draft(
        worker.sessions,
        draft.workspace_id,
        draft.id,
        worker.settings.worker_id,
        status=outcome.status,
        failure=outcome.failure,
        result=outcome.result,
        usage=usage,
    )


async def process_definition(
    worker: "Worker", draft: StoredDefinitionDraft, stop: asyncio.Event
) -> None:
    """Run a claimed draft to its end, renewing its lease meanwhile, then end it. An error is
    logged and the worker carries on with the next job. If the lease is lost, the draft is left to
    the worker that has it. If `stop` ends the work, the draft is released for the sweep."""
    settings = worker.settings
    lost, cancelled = asyncio.Event(), asyncio.Event()
    try:
        called_off = await definition_cancel_requested(
            worker.sessions, draft.workspace_id, draft.id
        )
    except asyncio.CancelledError:
        # Stopped before the attempt started: give the claim back all the same.
        await release_definition_draft(worker.sessions, draft.id, settings.worker_id)
        raise
    if called_off:
        await _finish(worker, draft, _failed("cancelled"))
        log.info("definition draft %s cancelled before it ran", draft.id)
        return
    attempt = asyncio.create_task(_draft(worker, draft, cancelled))
    heartbeat = asyncio.create_task(_keep_lease(worker, draft, lost))
    cancel = asyncio.create_task(_watch_cancel(worker, draft, cancelled))
    ended = False
    try:
        await asyncio.wait({attempt, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
        if not attempt.done():
            log.warning("definition draft %s: lease lost to another worker; dropped", draft.id)
            ended = True
            return
        try:
            outcome = attempt.result()
        except Exception:
            log.exception("definition draft %s crashed", draft.id)
            outcome = _failed("internal_error")
        if cancelled.is_set() and outcome.failure != "cancelled":
            # What it had spent by then is still the draft's cost.
            outcome = outcome.model_copy(
                update={"status": "failed", "failure": "cancelled", "result": None}
            )
        ended = await _finish(worker, draft, outcome)
        log.info("definition draft %s %s", draft.id, outcome.status)
    except asyncio.CancelledError:
        log.info("definition draft %s released for another worker to start again", draft.id)
        raise
    finally:
        heartbeat.cancel()
        cancel.cancel()
        if not attempt.done():
            attempt.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await attempt
        if not ended:
            await release_definition_draft(worker.sessions, draft.id, settings.worker_id)
