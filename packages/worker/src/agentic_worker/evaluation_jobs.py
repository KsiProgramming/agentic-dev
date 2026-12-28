"""Evaluating a workflow version on its golden cases (17.3), one step per claim: start the next
case run, or read a stopped one, judge it, cancel it and store the result. The worker is given back
between steps, so one worker is enough and people's runs go in between.

There is no code path here that approves anything: a run that writes stops at its first write gate,
its outcome is read, and the run is cancelled (mission principle 3). What a case expects stays in
this module's checks: it is in no agent's request, no tool's answer and no log line."""

import asyncio
import contextlib
import logging
import subprocess
import tempfile
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Final
from uuid import UUID

from pydantic import JsonValue, SecretStr
from redis.asyncio import Redis

from agentic_engine.golden import (
    GoldenOutcome,
    GoldenResult,
    Score,
    Step,
    WorkflowCase,
    check_case,
    judge,
    next_step,
    short_reason,
)
from agentic_engine.golden.rubric import Verdict
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_github import auth_env, repo_full_name
from agentic_sandbox import RepoSource, SandboxError, clone_shallow
from agentic_secrets import redact_patterns, registered
from agentic_store import (
    CurrentRun,
    RunEndedError,
    StoredEvaluation,
    add_result,
    case_run_due,
    create_run_in,
    current_json,
    enqueue_evaluation,
    enqueue_run,
    finish_evaluation,
    get_github_installation,
    get_workflow_version,
    held_evaluation,
    list_github_user_connections,
    new_attempts,
    refresh,
    release_evaluation,
    renew_evaluation_lease,
    request_cancel,
    resolve_workflow,
    results_of,
    step_done,
    timeout_of,
)
from agentic_store.models import Run
from agentic_worker.golden_eval.collect import collect, git_in
from agentic_worker.golden_eval.material import TextFile, gather, read_tree
from agentic_worker.golden_eval.rubric_judge import JudgeContext, judge_output

if TYPE_CHECKING:
    from agentic_worker.main import Worker

log = logging.getLogger(__name__)

SELECTION_NOTE: Final = (
    "<repository> holds a selection of the repository's files, not all of it: judge the output on "
    "these, and do not count a file you were not given as missing."
)


class StepError(Exception):
    """A case run that cannot be started; the message is safe to keep."""


async def _installation_token(
    worker: "Worker", evaluation: StoredEvaluation, url: str
) -> SecretStr | None:
    # Imported here: `main` imports this module when it takes its first evaluation.
    from agentic_worker.main import installation_token_for

    full_name = repo_full_name(url)
    if full_name is None:
        return None
    installation = await get_github_installation(worker.sessions, evaluation.workspace_id)
    if installation is None:
        return None
    return await installation_token_for(worker, evaluation.id, installation, full_name)


class _Repo:
    """The case's repo at its commit, cloned once for this step with the workspace's
    installation token when there is one. The token goes to git through its environment."""

    def __init__(self, worker: "Worker", evaluation: StoredEvaluation) -> None:
        self._worker = worker
        self._evaluation = evaluation

    async def _clone(self, url: str, sha: str, folder: str) -> str:
        token = await _installation_token(self._worker, self._evaluation, url)
        source = RepoSource(url=url)
        if self._worker.clone_source is not None:
            source = self._worker.clone_source(source)
        dest = Path(folder) / "repo"
        with registered(token) if token is not None else contextlib.nullcontext():
            try:
                await clone_shallow(
                    source,
                    dest,
                    local_root=self._worker.settings.sandbox_local_root,
                    git_env=auth_env(token) if token is not None else None,
                    at=sha,
                )
            except SandboxError as e:
                raise OSError(str(e)) from None
        return str(dest)

    async def contents(self, url: str, sha: str, reads: Sequence[str]) -> list[TextFile]:
        with tempfile.TemporaryDirectory(prefix="agentic-eval-") as folder:
            dest = await self._clone(url, sha, folder)
            return await asyncio.to_thread(read_tree, dest, "HEAD", reads)

    async def files(self, url: str, sha: str) -> list[str]:
        with tempfile.TemporaryDirectory(prefix="agentic-eval-") as folder:
            dest = await self._clone(url, sha, folder)
            listed = await asyncio.to_thread(
                git_in, dest, "ls-tree", "-r", "-z", "--name-only", "HEAD"
            )
        return [name for name in listed.decode("utf-8", "replace").split("\0") if name]


async def _spec_of(
    worker: "Worker", evaluation: StoredEvaluation, version: int
) -> tuple[WorkflowSpec, dict[str, JsonValue] | None, list[str]]:
    """The version's spec with what it calls expanded, the copies a run keeps of them, and why it
    cannot run."""
    stored = await get_workflow_version(
        worker.sessions, evaluation.workspace_id, evaluation.workflow_id, version
    )
    resolved = await resolve_workflow(
        worker.sessions, evaluation.workspace_id, parse_spec(stored.spec)
    )
    return resolved.spec, resolved.called or None, [i.message for i in resolved.issues]


async def _connection(worker: "Worker", evaluation: StoredEvaluation) -> tuple[UUID, str] | None:
    if evaluation.provider != "copilot":
        return None
    wanted = evaluation.copilot_connection
    people = await list_github_user_connections(worker.sessions, evaluation.workspace_id)
    for person in people:
        if wanted is not None and person.id == wanted[0] and person.needs_attention is None:
            return person.id, person.login
    raise StepError("the Copilot connection the evaluation uses is gone or needs attention")


async def stop_case_run(worker: "Worker", redis: Redis, run_id: UUID) -> None:
    """Cancel a case run unless it has ended. It is not waited for: this worker may be the one
    that ends it."""
    try:
        before = await request_cancel(worker.sessions, run_id)
    except RunEndedError:
        return
    if before in ("waiting", "queued"):
        await enqueue_run(redis, run_id)


async def _state(
    worker: "Worker", evaluation: StoredEvaluation
) -> tuple[list[str], dict[str, list[Score]], bool]:
    async with worker.sessions() as session:
        results = await results_of(session, evaluation.id)
    after = new_attempts(results, evaluation.cases, evaluation.rubric_hash)
    comparing = (
        evaluation.previous_version is not None
        and evaluation.previous_version != evaluation.version
    )
    return [c.id for c in evaluation.cases], after, comparing


async def _next(worker: "Worker", evaluation: StoredEvaluation) -> Step | None:
    ids, after, comparing = await _state(worker, evaluation)
    return next_step(ids, evaluation.before, after, comparing=comparing)


async def _finish(
    worker: "Worker", evaluation: StoredEvaluation, status: str, failure: str | None = None
) -> None:
    async with worker.sessions.begin() as session:
        row = await held_evaluation(session, evaluation.id, worker.settings.worker_id)
        if row is None:
            return
        finish_evaluation(session, row, status, failure)
        await session.flush()
        # The gate may now let a held version be offered (17.3). In a savepoint: it must not
        # keep the evaluation from ending.
        try:
            async with session.begin_nested():
                await refresh(session, evaluation.workspace_id, evaluation.workflow_id)
        except Exception:
            log.exception("evaluation %s: the template was not refreshed", evaluation.id)
    log.info("evaluation %s %s", evaluation.id, status)


async def _queue_again(worker: "Worker", redis: Redis, evaluation: StoredEvaluation) -> None:
    async with worker.sessions.begin() as session:
        row = await held_evaluation(session, evaluation.id, worker.settings.worker_id)
        if row is None:
            return
        step_done(row, status="queued")
    await enqueue_evaluation(redis, evaluation.id)


async def _record(
    worker: "Worker",
    evaluation: StoredEvaluation,
    case: WorkflowCase,
    step: Step | CurrentRun,
    result: GoldenResult,
    run_id: UUID | None,
) -> None:
    """Store one run's result; with a run, mark it stored so that only its cancel is left."""
    async with worker.sessions.begin() as session:
        row = await held_evaluation(session, evaluation.id, worker.settings.worker_id)
        if row is None:
            return
        add_result(
            session,
            evaluation,
            side=step.side,
            case=case,
            attempt=step.attempt,
            result=result,
            run_id=run_id,
        )
        if step.side == "previous":
            score = Score(
                status=result.status,
                score=result.score,
                run_id=str(run_id) if run_id else None,
            )
            row.before = {**row.before, case.id: score.model_dump(mode="json")}
        if isinstance(step, CurrentRun):
            stored = CurrentRun(step.case, step.side, step.attempt, step.run_id, stored=True)
            row.current = current_json(stored)


def _unrun(case: WorkflowCase, subject: str, why: str) -> GoldenResult:
    return judge(case, GoldenOutcome(error=short_reason(why)), subject=subject)


async def _start(worker: "Worker", redis: Redis, evaluation: StoredEvaluation) -> None:
    """Start the next case run, or finish the evaluation."""
    step = await _next(worker, evaluation)
    if step is None:
        await _finish(worker, evaluation, "completed")
        return
    case = next(c for c in evaluation.cases if c.id == step.case)
    version = evaluation.version
    if step.side == "previous":
        assert evaluation.previous_version is not None
        version = evaluation.previous_version
    try:
        spec, called, issues = await _spec_of(worker, evaluation, version)
        problems = check_case(case, spec, has_rubric=evaluation.rubric is not None)
        if step.side == "previous" and (problems or issues):
            # The case cannot be run on what was published: there is nothing to be worse than.
            async with worker.sessions.begin() as session:
                row = await held_evaluation(session, evaluation.id, worker.settings.worker_id)
                if row is None:
                    return
                row.before = {**row.before, case.id: None}
            await _queue_again(worker, redis, evaluation)
            return
        if problems or issues:
            raise StepError("; ".join([*problems, *issues]))
        connection = await _connection(worker, evaluation)
        run_id: UUID | None = None
        async with worker.sessions.begin() as session:
            row = await held_evaluation(session, evaluation.id, worker.settings.worker_id)
            if row is None:
                return
            if row.cancel_requested_at is not None:
                step_done(row, status="queued")  # the next claim cancels
            else:
                run_id = await create_run_in(
                    session,
                    spec,
                    case.input,
                    RepoSource(url=case.repo),
                    workspace_id=evaluation.workspace_id,
                    budget_usd=Decimal(str(case.budget_usd)),
                    trigger="evaluation",
                    workflow_version=(evaluation.workflow_id, version),
                    subflows=called,
                    copilot_connection=connection,
                    provider=evaluation.provider,
                    base_sha=case.sha,
                    evaluation={
                        "evaluation_id": str(evaluation.id),
                        "workflow_id": evaluation.workflow_id,
                        "version": version,
                        "case": case.id,
                    },
                )
                row.current = current_json(CurrentRun(case.id, step.side, step.attempt, run_id))
                step_done(row, status="waiting")
    except Exception as e:  # a case that cannot start does not end the evaluation
        if not isinstance(e, StepError):
            log.exception("evaluation %s: case %s could not be started", evaluation.id, case.id)
        why = redact_patterns(str(e)) if isinstance(e, StepError) else "the run could not start"
        await _record(
            worker, evaluation, case, step, _unrun(case, evaluation.workflow_id, why), None
        )
        await _queue_again(worker, redis, evaluation)
        return
    if run_id is None:
        await enqueue_evaluation(redis, evaluation.id)
    else:
        await enqueue_run(redis, run_id)


async def _verdict(
    worker: "Worker",
    evaluation: StoredEvaluation,
    case: WorkflowCase,
    version: int,
    run_id: UUID,
    outcome: GoldenOutcome,
    repo: _Repo,
) -> Verdict | None:
    """The judge's verdict on the run against the workflow's rubric, if it has one. Never
    raises: a judge that fails does not lose the case's other scores."""
    rubric = evaluation.rubric
    if rubric is None or outcome.error is not None:
        return None
    try:
        stored = await get_workflow_version(
            worker.sessions, evaluation.workspace_id, evaluation.workflow_id, version
        )
        spec = parse_spec(stored.spec)
        asked: dict[str, JsonValue] = {
            "workflow": spec.name,
            "description": spec.description,
            "input": case.input,
        }
        if case.judge_reads:
            asked["repository"] = SELECTION_NOTE

        async def contents(url: str, sha: str) -> list[TextFile]:
            return await repo.contents(url, sha, case.judge_reads)

        material = await gather(worker.sessions, run_id, case, contents, asked)
        context = JudgeContext(
            evaluation.workspace_id,
            worker.open_runtime,
            evaluation.provider,
            await _connection(worker, evaluation),
        )
        return (await judge_output(context, rubric, material, outcome.models)).verdict
    except Exception as e:
        log.exception("evaluation %s: case %s was not judged", evaluation.id, case.id)
        why = short_reason(redact_patterns(f"the judge failed: {type(e).__name__}"))
        return Verdict(rubric=rubric.hash, not_judged=why)


async def _read(worker: "Worker", redis: Redis, evaluation: StoredEvaluation) -> None:
    """Read the current case run if it has stopped or run out of time, judge it, store the
    result and cancel the run."""
    current = evaluation.current
    assert current is not None
    case = next(c for c in evaluation.cases if c.id == current.case)
    async with worker.sessions.begin() as session:
        row = await held_evaluation(session, evaluation.id, worker.settings.worker_id)
        if row is None:
            return
        due = await case_run_due(session, current.run_id, timeout_of(row, case.id))
        if not due:
            step_done(row, status="waiting")
            return
        run = await session.get(Run, current.run_id, populate_existing=True)
        # Not stopped in time: still going, stopped by the sweep, or it worked for too long.
        late = run is not None and (
            current.overran
            or run.status not in ("waiting", "completed", "failed", "cancelled")
            or (run.active_ms or 0) >= case.timeout_s * 1000
        )
    repo = _Repo(worker, evaluation)
    try:
        outcome = await collect(worker.sessions, current.run_id, case, repo.files)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        log.warning("evaluation %s: case %s was not read", evaluation.id, case.id, exc_info=True)
        outcome = GoldenOutcome(
            error=short_reason(f"the run could not be read: {type(e).__name__}")
        )
    if late:
        outcome = outcome.model_copy(update={"error": f"timed out after {case.timeout_s} s"})
    version = evaluation.version
    if current.side == "previous" and evaluation.previous_version is not None:
        version = evaluation.previous_version
    verdict = await _verdict(worker, evaluation, case, version, current.run_id, outcome, repo)
    result = judge(case, outcome, str(current.run_id), verdict, subject=evaluation.workflow_id)
    await _record(worker, evaluation, case, current, result, current.run_id)
    await _close_run(worker, redis, evaluation, current)


async def _close_run(
    worker: "Worker", redis: Redis, evaluation: StoredEvaluation, current: CurrentRun
) -> None:
    await stop_case_run(worker, redis, current.run_id)
    async with worker.sessions.begin() as session:
        row = await held_evaluation(session, evaluation.id, worker.settings.worker_id)
        if row is None:
            return
        row.current = None
        step_done(row, status="queued")
    await enqueue_evaluation(redis, evaluation.id)


async def _step(worker: "Worker", redis: Redis, evaluation: StoredEvaluation) -> None:
    current = evaluation.current
    if evaluation.cancel_requested_at is not None:
        if current is not None:
            await stop_case_run(worker, redis, current.run_id)
        await _finish(worker, evaluation, "cancelled")
    elif current is None:
        await _start(worker, redis, evaluation)
    elif current.stored:
        await _close_run(worker, redis, evaluation, current)
    else:
        await _read(worker, redis, evaluation)


async def _keep_lease(worker: "Worker", evaluation_id: UUID, lost: asyncio.Event) -> None:
    settings = worker.settings
    while True:
        await asyncio.sleep(settings.lease_heartbeat_s)
        try:
            held = await renew_evaluation_lease(
                worker.sessions, evaluation_id, settings.worker_id, settings.lease_ttl_s
            )
        except Exception:
            log.warning("evaluation %s: could not renew its lease", evaluation_id, exc_info=True)
            continue
        if not held:
            lost.set()
            return


async def process_evaluation(worker: "Worker", evaluation: StoredEvaluation, redis: Redis) -> None:
    """Take one step of a claimed evaluation, renewing its lease meanwhile. A stopped worker
    releases the step for another to take; a step that keeps failing ends the evaluation."""
    lost = asyncio.Event()
    step = asyncio.create_task(_step(worker, redis, evaluation))
    heartbeat = asyncio.create_task(_keep_lease(worker, evaluation.id, lost))
    try:
        await asyncio.wait({step, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
        if not step.done():
            # The step's own writes leave a released evaluation alone, so this is not a finish.
            if step.cancel():
                with contextlib.suppress(asyncio.CancelledError):
                    await step
            return
        try:
            step.result()
        except Exception:
            log.exception("evaluation %s: a step failed", evaluation.id)
            if evaluation.attempt >= 3:
                await _finish(worker, evaluation, "failed", "internal_error")
            else:
                await release_evaluation(worker.sessions, evaluation.id, worker.settings.worker_id)
    except asyncio.CancelledError:
        step.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await step
        await release_evaluation(worker.sessions, evaluation.id, worker.settings.worker_id)
        raise
    finally:
        heartbeat.cancel()
