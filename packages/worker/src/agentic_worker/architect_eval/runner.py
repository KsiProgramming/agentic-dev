"""Running the evaluation set (9.10), live and by replay.

`run_live` drafts every case through `propose_ops` on a real provider, one after the other, checks
each case's `expect` and records the arguments of every round. `run_replay` feeds those recorded
batches, in order, to a fresh `DraftSession` through the architect server's own `propose_ops`
tool: today's applier, validator, catalog and templates against fixed model output, with no
runtime and no model. A replay is deterministic, so any drop from the baseline is real; a live run
measures the model, and the report says which kind it is.

Neither stores a draft or touches a real workspace.
"""

import subprocess
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.architect_eval import (
    ArchitectEvalCase,
    ArchitectEvalReport,
    CaseResult,
    RecordedRound,
    RecordedUsage,
    Recording,
    case_result,
    new_report,
    set_metrics,
)
from agentic_runtime import AgentEvent, Provider, ToolCall, ToolResult
from agentic_store import WorkflowNotFoundError
from agentic_tools.architect import DraftSession, PendingOpsError, open_architect_tools
from agentic_worker.architect import (
    ArchitectBase,
    ArchitectDraft,
    ArchitectUsage,
    DraftStatus,
    GoalFile,
    conversation_text,
    outcome_of,
    propose_ops,
)
from agentic_worker.architect_eval.loader import write_json
from agentic_worker.architect_eval.seed import EvalWorkspace
from agentic_worker.main import RunRuntimes

PROPOSE_TOOL: Final = "propose_ops"


def git_commit() -> str | None:
    """The commit of the checkout this runs in, or `None` outside one."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def template_of(based_on: dict[str, JsonValue] | None) -> str | None:
    """The template id a draft's last round started from."""
    template = based_on.get("template_id") if based_on else None
    return template if isinstance(template, str) else None


class RoundRecorder:
    """An `on_event` handler that keeps the arguments of each `propose_ops` call that counted as
    a round: one that was refused with an error (an empty batch, a spent draft, an unknown
    template) is not a round and is not kept."""

    def __init__(self) -> None:
        self._pending: dict[str, dict[str, JsonValue]] = {}
        self.rounds: list[RecordedRound] = []

    def __call__(self, event: AgentEvent) -> None:
        if isinstance(event, ToolCall) and event.name.rsplit(".", 1)[-1].endswith(PROPOSE_TOOL):
            self._pending[event.call_id] = event.arguments
        elif isinstance(event, ToolResult) and event.call_id in self._pending:
            arguments = self._pending.pop(event.call_id)
            if event.is_error:
                return
            ops = arguments.get("ops")
            template = arguments.get("from_template")
            self.rounds.append(
                RecordedRound(
                    ops=[op for op in ops if isinstance(op, dict)] if isinstance(ops, list) else [],
                    from_template=template if isinstance(template, dict) else None,
                )
            )


def _valid_round(draft: ArchitectDraft) -> int | None:
    return draft.rounds[-1].round if draft.status == "valid" and draft.rounds else None


def _result(
    case: ArchitectEvalCase, draft: ArchitectDraft, goal_file: GoalFile | None = None
) -> CaseResult:
    return case_result(
        case,
        status=draft.status,
        rounds=len(draft.rounds),
        valid_round=_valid_round(draft),
        spec=draft.spec,
        template=template_of(draft.based_on),
        input_tokens=draft.usage.input_tokens,
        output_tokens=draft.usage.output_tokens,
        cost_usd=draft.usage.cost_usd,
        seconds=draft.seconds,
        goal_outline=goal_file.sections if goal_file is not None else None,
    )


async def live_case(
    sessions: async_sessionmaker[AsyncSession],
    workspace: EvalWorkspace,
    case: ArchitectEvalCase,
    open_runtime: RunRuntimes,
    *,
    provider: Provider,
    model: str | None = None,
    connection: tuple[UUID, str] | None = None,
    commit: str | None = None,
    on_event: Callable[[AgentEvent], None] | None = None,
) -> tuple[CaseResult, Recording]:
    """Draft `case` on a real provider, and keep its result and recording."""
    recorder = RoundRecorder()

    def handle(event: AgentEvent) -> None:
        recorder(event)
        if on_event is not None:
            on_event(event)

    draft = await propose_ops(
        sessions,
        workspace.id,
        open_runtime,
        repo=case.repo,
        goal=case.goal,
        base=workspace.bases[case.id],
        provider=provider,
        model=model,
        connection=connection,
        conversation=conversation_text([]) if case.kind == "message" else None,
        on_event=handle,
        goal_file=workspace.goal_files.get(case.id),
    )
    recording = Recording(
        case=case.id,
        provider=provider,
        model=draft.usage.models[0] if draft.usage.models else model,
        recorded_at=datetime.now(UTC),
        commit=commit,
        status=draft.status,
        rounds=recorder.rounds,
        usage=RecordedUsage(
            input_tokens=draft.usage.input_tokens,
            output_tokens=draft.usage.output_tokens,
            cost_usd=round(draft.usage.cost_usd, 6),
        ),
        seconds=round(draft.seconds, 2),
    )
    return _result(case, draft, workspace.goal_files.get(case.id)), recording


async def run_live(
    sessions: async_sessionmaker[AsyncSession],
    workspace: EvalWorkspace,
    cases: Sequence[ArchitectEvalCase],
    open_runtime: RunRuntimes,
    *,
    provider: Provider,
    model: str | None = None,
    connection: tuple[UUID, str] | None = None,
    progress: Callable[[CaseResult], None] | None = None,
) -> tuple[ArchitectEvalReport, list[Recording]]:
    """Every case, one after the other, and the `live` report of them."""
    commit = git_commit()
    results: list[CaseResult] = []
    recordings: list[Recording] = []
    for case in cases:
        result, recording = await live_case(
            sessions,
            workspace,
            case,
            open_runtime,
            provider=provider,
            model=model,
            connection=connection,
            commit=commit,
        )
        results.append(result)
        recordings.append(recording)
        if progress is not None:
            progress(result)
    models = [r.model for r in recordings if r.model]
    report = new_report(
        "live",
        set_metrics(results),
        cases=results,
        commit=commit,
        provider=provider,
        model=models[0] if models else model,
    )
    return report, recordings


async def replay_case(
    sessions: async_sessionmaker[AsyncSession],
    workspace: EvalWorkspace,
    case: ArchitectEvalCase,
    recording: Recording,
) -> CaseResult:
    """Feed `recording`'s batches to today's code and check the case's `expect` on what comes
    out. A recording with no rounds, or one that ended `failed` (the provider failed or timed out,
    which today's code cannot change), has nothing to replay: it keeps its recorded status. A base
    that can no longer be opened is a `failed` draft."""
    goal_file = workspace.goal_files.get(case.id)
    usage = ArchitectUsage(
        input_tokens=recording.usage.input_tokens,
        output_tokens=recording.usage.output_tokens,
        cost_usd=recording.usage.cost_usd,
    )
    if not recording.rounds or recording.status == "failed":
        draft = ArchitectDraft(
            status=cast(DraftStatus, recording.status), base=ArchitectBase(), usage=usage
        )
        draft.seconds = recording.seconds
        return _result(case, draft, goal_file)
    try:
        session = await DraftSession.open(
            sessions, workspace.id, workspace.bases[case.id], repo=case.repo
        )
    except (WorkflowNotFoundError, PendingOpsError):
        failed = ArchitectDraft(
            status="failed", base=ArchitectBase(), usage=usage, failure="base_not_found"
        )
        return _result(case, failed, goal_file)
    if goal_file is not None:
        session.goal_outline = goal_file.sections  # a recorded file draft is checked for citations
    async with open_architect_tools(sessions, workspace.id, session) as tools:
        for batch in recording.rounds:
            if session.closed is not None:
                break
            arguments: dict[str, JsonValue] = {"ops": [dict(op) for op in batch.ops]}
            if batch.from_template is not None:
                arguments["from_template"] = batch.from_template
            await tools.call(f"architect.{PROPOSE_TOOL}", arguments)
    draft = outcome_of(session, usage, chat=case.kind == "message")
    draft.seconds = recording.seconds
    return _result(case, draft, goal_file)


async def run_replay(
    sessions: async_sessionmaker[AsyncSession],
    workspace: EvalWorkspace,
    cases: Sequence[ArchitectEvalCase],
    recordings: dict[str, Recording],
) -> ArchitectEvalReport:
    """The `replay` report of every case that has a recording."""
    results = [
        await replay_case(sessions, workspace, case, recordings[case.id])
        for case in cases
        if case.id in recordings
    ]
    return new_report("replay", set_metrics(results), cases=results, commit=git_commit())


def regressions(report: ArchitectEvalReport, baseline: ArchitectEvalReport) -> list[str]:
    """What got worse than the baseline: a case that passed there and now fails (or is gone), and
    a first-time-valid count lower than the baseline's over the same cases. Replay is
    deterministic, so there is no tolerance."""
    now = {c.id: c for c in report.cases}
    found: list[str] = []
    for before in baseline.cases:
        if not before.passed:
            continue
        current = now.get(before.id)
        if current is None:
            found.append(f"{before.id}: passed in the baseline and has no recording now")
        elif not current.passed:
            failing = [name for name, held in current.expect.items() if not held]
            found.append(
                f"{before.id}: passed in the baseline and now fails "
                f"({', '.join(failing) or current.status})"
            )
    kept = {c.id for c in baseline.cases}
    was = sum(1 for c in baseline.cases if c.first_time_valid and c.id in now)
    is_now = sum(1 for c in report.cases if c.first_time_valid and c.id in kept)
    if is_now < was:
        found.append(f"first-time-valid fell from {was} to {is_now} of the baseline's cases")
    return found


def write_recordings(folder: Path, recordings: Sequence[Recording]) -> None:
    for recording in recordings:
        write_json(folder / f"{recording.case}.json", recording)
