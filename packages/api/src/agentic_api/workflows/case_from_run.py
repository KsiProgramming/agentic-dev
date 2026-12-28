"""A golden case proposed from a stopped run (17.3). Nothing is stored: a person reads the
proposal, ticks what is really right and saves it as a case.

What the run produced is offered apart from the case, so that nothing is expected by default: a
case copied from an answer only proves that the answer does not change."""

from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from pydantic import JsonValue, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.golden import ExpectedFinding, WorkflowCase, read_trajectory
from agentic_engine.run_record import RECORD_GATE
from agentic_runtime.findings import FindingsReport
from agentic_store import (
    EVALUATION_TRIGGER,
    Run,
    get_run_artifact,
    get_run_summary,
    list_run_events,
    saved_changes,
)

from .evaluation_models import CaseProposalOut

Sessions = async_sessionmaker[AsyncSession]
STOPPED: Final = ("completed", "waiting", "failed", "cancelled")
FINDINGS: Final = "findings.json"


class RunNotUsableError(Exception):
    """The run cannot be made into a case; the message says why."""


def _ends(events: list[RunEvent]) -> str:
    """Where a run of the case would have to stop: the first gate the run paused at, since no
    case run is approved."""
    for event in events:
        payload = event.payload
        if event.type != "gate_waiting" or not event.node_id:
            continue
        # Not the run record's own gate either: an evaluation run keeps no record.
        if (
            event.node_id != RECORD_GATE
            and not payload.get("breaker")
            and not payload.get("wait_for")
        ):
            return event.node_id
    return "completed"


async def _findings(sessions: Sessions, run_id: UUID) -> list[ExpectedFinding]:
    found = await get_run_artifact(sessions, run_id, FINDINGS)
    if found is None:
        return []
    try:
        report = FindingsReport.model_validate_json(found[0].content)
    except ValueError:
        return []
    expected: list[ExpectedFinding] = []
    for f in report.findings:
        try:
            expected.append(
                ExpectedFinding(
                    path=f.path,
                    line=f.line,
                    categories=[f.category],
                    min_severity=f.severity,
                    rule=f.rule,
                    package=f.package,
                )
            )
        except ValidationError:
            continue
    return expected


async def propose_case(
    sessions: Sessions, workspace_id: UUID, workflow_id: str, run_id: UUID
) -> CaseProposalOut | None:
    """The proposal, or `None` when the workflow has no such run. Raises `RunNotUsableError`."""
    async with sessions() as session:
        run = await session.get(Run, run_id)
    if run is None or run.workspace_id != workspace_id or run.workflow_id != workflow_id:
        return None
    if run.trigger == EVALUATION_TRIGGER:
        raise RunNotUsableError("this run is part of an evaluation")
    if run.status not in STOPPED:
        raise RunNotUsableError("the run is still going")
    url = str((run.repo or {}).get("url") or "")
    if not url or not run.base_sha:
        raise RunNotUsableError("the run has no GitHub repository at a known commit")
    summary = await get_run_summary(sessions, run_id)
    assert summary is not None
    events = await list_run_events(sessions, run_id)
    ends = _ends(events)
    active_ms, _ = summary.times.at(datetime.now(UTC))
    seconds = (active_ms or 0) / 1000
    cost = float(summary.usage.estimated_usd) if summary.usage.cost_complete else 0.0
    calls = read_trajectory(events, ends).tool_calls
    usual: dict[str, JsonValue] = {}
    if calls:
        usual["tool_calls"] = calls
    if cost > 0:
        usual["cost_usd"] = round(cost, 4)
    if seconds > 0:
        usual["seconds"] = round(seconds, 1)
    try:
        case = WorkflowCase.model_validate(
            {
                "id": f"run-{run_id.hex[:8]}",
                "input": run.input,
                "repo": url,
                "sha": run.base_sha,
                "expect": {"ends": ends},
                "usual": usual or None,
                "budget_usd": max(1.0, round(cost * 3, 2)),
                "timeout_s": max(600, int(seconds * 3)),
            }
        )
    except ValidationError:
        raise RunNotUsableError("the run has no GitHub repository at a known commit") from None
    files = sorted(
        {
            change.path
            for saved in await saved_changes(sessions, run_id)
            if saved.kind != "wip"
            for change in saved.changes or []
            if change.status != "deleted"
        }
    )
    return CaseProposalOut(
        case=case.model_dump(mode="json"),
        found_files=files,
        found_findings=await _findings(sessions, run_id),
    )
