"""A question asked of a run as a worker job (14.4), in the shape of `architect_jobs`.

`process_question` runs a claimed question: it calls `answer_question` and writes what happens as
it happens (each tool call and result, the answer, the usage) so the console can show a live line
while it works, renews the lease, watches for a cancel, and ends the question with the answer, its
links and its cost. The cost is the question's own: nothing here writes a `run_events` row or
touches the run.

A question that fails ends `failed` with a fixed code, never with the provider's words, and the
worker carries on with the next job. A worker that is stopped releases the question instead of
ending it, so the sweep queues it again (once).
"""

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, Final
from uuid import UUID

from pydantic import JsonValue

from agentic_runtime import AgentEvent, ReasoningDelta, TextDelta, agent_event_adapter
from agentic_secrets import redact_patterns_json
from agentic_store import (
    StoredQuestion,
    append_question_event,
    earlier_questions,
    finish_question,
    list_github_user_connections,
    question_cancel_requested,
    release_question,
    renew_question_lease,
)
from agentic_worker.run_question import (
    Anchor,
    QuestionFailure,
    RunAnswer,
    answer_question,
    conversation_text,
)

if TYPE_CHECKING:
    from agentic_worker.main import Worker

log = logging.getLogger(__name__)

ATTEMPT_EVENT: Final = "attempt"
"""The marker a question's events get when a worker starts it again after losing the first one."""
EVENT_OUTPUT_CHARS: Final = 2_000
"""A tool result is kept this long in a question's events: the console shows a live line, and the
turn itself is in the run's record."""

_NOISE = (TextDelta, ReasoningDelta)
"""Streamed fragments: the `Message` after them holds the whole text."""


def _failed(failure: QuestionFailure) -> RunAnswer:
    return RunAnswer(status="failed", failure=failure)


def _anchor(question: StoredQuestion) -> Anchor | None:
    raw = question.anchor
    if raw is None:
        return None
    start, end = raw.get("start_line"), raw.get("end_line")
    if not isinstance(start, int) or not isinstance(end, int):
        return None
    return Anchor(str(raw.get("path") or ""), start, end)


async def _copilot_connection(
    worker: "Worker", question: StoredQuestion
) -> tuple[UUID, str] | None:
    """The person whose Copilot a question uses, `(id, login)`; `None` when it is on Claude or the
    connection is gone or needs attention."""
    if question.provider != "copilot" or question.copilot_connection_id is None:
        return None
    people = await list_github_user_connections(worker.sessions, question.workspace_id)
    for person in people:
        if person.id == question.copilot_connection_id and person.needs_attention is None:
            return person.id, person.login
    return None


def _event_payload(event: AgentEvent) -> dict[str, JsonValue]:
    payload: dict[str, JsonValue] = agent_event_adapter.dump_python(event, mode="json")
    output = payload.get("output")
    if isinstance(output, str) and len(output) > EVENT_OUTPUT_CHARS:
        payload["output"] = output[:EVENT_OUTPUT_CHARS] + "…"
    redacted = redact_patterns_json(payload)
    assert isinstance(redacted, dict)
    return redacted


async def _keep_lease(worker: "Worker", question: StoredQuestion, lost: asyncio.Event) -> None:
    """Renew the question's lease every `lease_heartbeat_s`; returns once it has been lost."""
    settings = worker.settings
    while True:
        await asyncio.sleep(settings.lease_heartbeat_s)
        try:
            held = await renew_question_lease(
                worker.sessions,
                question.workspace_id,
                question.id,
                settings.worker_id,
                settings.lease_ttl_s,
            )
        except Exception:
            log.warning("question %s: could not renew its lease", question.id, exc_info=True)
            continue
        if not held:
            lost.set()
            return


async def _watch_cancel(
    worker: "Worker", question: StoredQuestion, cancelled: asyncio.Event
) -> None:
    """Set `cancelled` once a user has asked to cancel the question, checking every
    `cancel_poll_s`."""
    while True:
        await asyncio.sleep(worker.settings.cancel_poll_s)
        try:
            if await question_cancel_requested(worker.sessions, question.workspace_id, question.id):
                cancelled.set()
                return
        except Exception:
            log.warning(
                "question %s: could not check for a cancel request", question.id, exc_info=True
            )


async def _answer(
    worker: "Worker", question: StoredQuestion, cancelled: asyncio.Event
) -> RunAnswer:
    """Run `answer_question` for the question, writing its events, and return its outcome. Known
    failures come back as a `failed` answer with a fixed code."""
    workspace_id, question_id = question.workspace_id, question.id
    worker_id = worker.settings.worker_id

    async def write(event: AgentEvent) -> None:
        if isinstance(event, _NOISE):
            return
        payload = _event_payload(event)
        try:
            await append_question_event(
                worker.sessions, workspace_id, question_id, worker_id, str(payload["type"]), payload
            )
        except Exception:
            log.warning("question %s: could not write an event", question_id, exc_info=True)

    connection = await _copilot_connection(worker, question)
    if question.provider == "copilot" and connection is None:
        return _failed("provider_failed")
    if question.attempt > 1:
        await append_question_event(
            worker.sessions,
            workspace_id,
            question_id,
            worker_id,
            ATTEMPT_EVENT,
            {"type": ATTEMPT_EVENT, "attempt": question.attempt},
        )
    conversation = conversation_text(await earlier_questions(worker.sessions, question))
    try:
        return await answer_question(
            worker.sessions,
            workspace_id,
            worker.open_runtime,
            run_id=question.run_id,
            question=question.question,
            anchor=_anchor(question),
            conversation=conversation,
            provider="copilot" if question.provider == "copilot" else "claude",
            model=question.model,
            connection=connection,
            as_of_seq=question.as_of_seq,
            on_event=write,
            cancelled=cancelled,
        )
    except LookupError:
        return _failed("run_not_found")


async def _finish(worker: "Worker", question: StoredQuestion, answer: RunAnswer) -> bool:
    usage: dict[str, JsonValue] = answer.usage.model_dump(mode="json")
    usage["tool_calls"] = answer.tool_calls
    usage["seconds"] = round(answer.seconds, 1)
    return await finish_question(
        worker.sessions,
        question.workspace_id,
        question.id,
        worker.settings.worker_id,
        status=answer.status,
        failure=answer.failure,
        answer=answer.text or None,
        citations=[c.model_dump(mode="json") for c in answer.citations],
        turns_read=[c.model_dump(mode="json") for c in answer.turns_read],
        dropped_citations=answer.dropped_citations,
        usage=usage,
    )


async def process_question(worker: "Worker", question: StoredQuestion, stop: asyncio.Event) -> None:
    """Run a claimed question to its end, renewing its lease meanwhile, then end it. An error is
    logged and the worker carries on with the next job. If the lease is lost, the question is left
    to the worker that has it. If `stop` ends the work, the question is released for the sweep."""
    settings = worker.settings
    lost, cancelled = asyncio.Event(), asyncio.Event()
    if await question_cancel_requested(worker.sessions, question.workspace_id, question.id):
        await _finish(worker, question, _failed("cancelled"))
        log.info("question %s cancelled before it ran", question.id)
        return
    attempt = asyncio.create_task(_answer(worker, question, cancelled))
    heartbeat = asyncio.create_task(_keep_lease(worker, question, lost))
    cancel = asyncio.create_task(_watch_cancel(worker, question, cancelled))
    ended = False
    try:
        await asyncio.wait({attempt, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
        if not attempt.done():
            log.warning("question %s: lease lost to another worker; dropped", question.id)
            ended = True
            return
        try:
            outcome = attempt.result()
        except Exception:
            log.exception("question %s crashed", question.id)
            outcome = _failed("internal_error")
        if cancelled.is_set() and outcome.failure != "cancelled":
            outcome = _failed("cancelled")
        ended = await _finish(worker, question, outcome)
        log.info("question %s %s", question.id, outcome.status)
    except asyncio.CancelledError:
        log.info("question %s released for another worker to start again", question.id)
        raise
    finally:
        heartbeat.cancel()
        cancel.cancel()
        if not attempt.done():
            attempt.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await attempt
        if not ended:
            await release_question(worker.sessions, question.id, settings.worker_id)
