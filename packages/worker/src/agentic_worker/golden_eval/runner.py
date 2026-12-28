"""Running golden cases on a stack's worker (17.1): start each pinned at its commit, wait until
it ends or pauses, read what it produced, then cancel it. There is no code path here that
approves a gate, so nothing a case writes is ever published (mission principle 3)."""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Final
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.golden import (
    GoldenCase,
    GoldenOutcome,
    GoldenResult,
    Recording,
    judge,
    workflow_hash,
)
from agentic_engine.golden.rubric import Rubric, Verdict
from agentic_engine.templates import get_template
from agentic_sandbox import RepoSource
from agentic_store import (
    RunEndedError,
    create_run,
    enqueue_run,
    get_run_summary,
    request_cancel,
    run_ended,
)
from agentic_worker.golden_eval.collect import RepoFiles, collect, repo_files
from agentic_worker.golden_eval.seed import GoldenWorkspace

Sessions = async_sessionmaker[AsyncSession]
log = logging.getLogger(__name__)

STOPPED: Final = ("waiting", "completed", "failed", "cancelled")
CANCEL_WAIT_S: Final = 120.0


def _workflow_of(case: GoldenCase) -> str:
    template = get_template(case.template)
    assert template is not None  # the case was validated
    return workflow_hash(template.build_spec(case.parameters))


async def create_case_run(sessions: Sessions, workspace: GoldenWorkspace, case: GoldenCase) -> UUID:
    template = get_template(case.template)
    assert template is not None  # the case was validated
    return await create_run(
        sessions,
        template.build_spec(case.parameters),
        case.input,
        RepoSource(url=case.repo),
        workspace_id=workspace.id,
        template_id=case.template,
        template_parameters=case.parameters,
        budget_usd=Decimal(str(case.budget_usd)),
        trigger="api",
        # A connection made for the judge alone is not the run's.
        copilot_connection=(
            workspace.copilot_connection if workspace.provider == "copilot" else None
        ),
        provider=workspace.provider,
        base_sha=case.sha,
    )


async def wait_for_stop(sessions: Sessions, run_id: UUID, timeout_s: float, poll_s: float) -> bool:
    """Whether the run ended or paused within `timeout_s` of starting. Time queued behind other
    runs (a worker takes one at a time) has a limit of its own, as long."""
    clock = asyncio.get_running_loop().time
    deadline = clock() + timeout_s
    queued = True
    while True:
        summary = await get_run_summary(sessions, run_id)
        if summary is not None and summary.status in STOPPED:
            return True
        if queued and summary is not None and summary.status == "running":
            queued, deadline = False, clock() + timeout_s
        if clock() >= deadline:
            return False
        await asyncio.sleep(poll_s)


async def stop_run(
    sessions: Sessions, redis: Redis, run_id: UUID, *, wait_s: float = CANCEL_WAIT_S, poll_s: float
) -> None:
    """Cancel the run unless it has ended, and wait until it has."""
    try:
        before = await request_cancel(sessions, run_id)
    except RunEndedError:
        return
    if before in ("waiting", "queued"):
        await enqueue_run(redis, run_id)
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(wait_s):
            # The run ends on the worker, so it is polled: there is no event to await.
            while not await run_ended(sessions, run_id):  # noqa: ASYNC110
                await asyncio.sleep(poll_s)
            return
    log.warning("run %s was not cancelled in %.0f s; cancel it in the console", run_id, wait_s)


async def run_case(
    sessions: Sessions,
    redis: Redis,
    workspace: GoldenWorkspace,
    case: GoldenCase,
    *,
    poll_s: float = 1.0,
    list_files: RepoFiles = repo_files,
    started: Callable[[UUID], None] = lambda _: None,
) -> tuple[GoldenOutcome, UUID]:
    """Run `case` and return what it produced. The outcome is read before the run is cancelled;
    however this ends (a timeout, an error, an interrupt), the run is not left going."""
    run_id = await create_case_run(sessions, workspace, case)
    try:
        started(run_id)
        await enqueue_run(redis, run_id)
        stopped = await wait_for_stop(sessions, run_id, case.timeout_s, poll_s)
        outcome = await collect(sessions, run_id, case, list_files)
        if not stopped:
            outcome = outcome.model_copy(update={"error": f"timed out after {case.timeout_s} s"})
    finally:
        # Shielded, so a second interrupt cannot leave the run behind.
        await asyncio.shield(stop_run(sessions, redis, run_id, poll_s=poll_s))
    return outcome, run_id


def recording_of(
    case: GoldenCase,
    outcome: GoldenOutcome,
    *,
    commit: str | None,
    provider: str | None,
    model: str | None,
    at: datetime,
    verdict: Verdict | None = None,
) -> Recording:
    return Recording(
        case=case.id,
        repo=case.repo,
        sha=case.sha,
        parameters=case.parameters,
        input=case.input,
        workflow_hash=_workflow_of(case),
        recorded_at=at,
        commit=commit,
        provider=provider,
        model=model,
        outcome=outcome,
        verdict=None if verdict is None else verdict.without_reasons(),
    )


def replay_case(
    case: GoldenCase, recording: Recording, rubric: Rubric | None = None
) -> GoldenResult:
    """Judge the recording; one of another repo, commit, options or input cannot be judged, nor
    one of another workflow (17.3) or whose judge's levels were given under another rubric than
    `rubric`."""
    ran = (recording.repo, recording.sha, recording.parameters, recording.input)
    if ran != (case.repo, case.sha, case.parameters, case.input):
        stale = GoldenOutcome(error="the recording is of another version of the case: record anew")
        return judge(case, stale)
    if recording.workflow_hash != _workflow_of(case):
        stale = GoldenOutcome(
            error="the template's workflow changed since the recording: record anew with "
            f"`uv run python scripts/golden_eval.py full --cases {case.id} --update-baseline`"
        )
        return judge(case, stale)
    verdict = recording.verdict
    # Only levels can go stale: a verdict that says why there are none holds under any rubric.
    if verdict is not None and verdict.levels and (rubric is None or rubric.hash != verdict.rubric):
        stale = GoldenOutcome(
            error="the recording's verdict was given under another rubric: record anew"
        )
        return judge(case, stale)
    return judge(case, recording.outcome, verdict=verdict)
