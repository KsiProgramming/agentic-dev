"""Reading what a run produced into the outcome its case is judged on (17.1): its events, its
artifacts and its saved branches. A part that cannot be read says why."""

import asyncio
import os
import re
import subprocess
import tempfile
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.evidence import EvidencePack
from agentic_engine.golden import (
    ChangedPath,
    GoldenCase,
    GoldenOutcome,
    GoldenUsage,
    OutcomeFinding,
    Page,
    Part,
    TestsStatus,
    read_page,
    read_trajectory,
    short_reason,
)
from agentic_runtime.findings import FindingsReport
from agentic_store import (
    SavedChanges,
    get_run_artifact,
    get_run_summary,
    list_run_events,
    saved_changes,
)

Sessions = async_sessionmaker[AsyncSession]
RepoFiles = Callable[[str, str], Awaitable[list[str]]]
"""The files of a repo (`url`) at a commit."""

FINDINGS: Final = "findings.json"
# A provider that could not serve the run: it says nothing about the template.
_PROVIDER_ERROR: Final = re.compile(
    r"copilot_(needs_attention|no_subscription|rate_limited)"
    r"|Copilot (error|could not start|aborted)|Claude API"
)


def git_in(folder: str, *args: str) -> bytes:
    done = subprocess.run(
        ["git", "-C", folder, *args],
        capture_output=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        timeout=120,
    )
    if done.returncode != 0:
        why = done.stderr.decode("utf-8", "replace")
        raise OSError(f"git {args[0]} failed: {short_reason(why)}")
    return done.stdout


def fetch_commit(folder: str, url: str, sha: str) -> None:
    """The one commit `sha` of `url` as `FETCH_HEAD` of a new repo in `folder`."""
    git_in(folder, "init", "-q")
    git_in(folder, "fetch", "-q", "--depth", "1", url, sha)


def _ls_files(url: str, sha: str) -> list[str]:
    with tempfile.TemporaryDirectory() as folder:
        fetch_commit(folder, url, sha)
        listed = git_in(folder, "ls-tree", "-r", "-z", "--name-only", "FETCH_HEAD")
    return [name for name in listed.decode("utf-8", "replace").split("\0") if name]


async def repo_files(url: str, sha: str) -> list[str]:
    """Anonymously: golden repos are public."""
    return await asyncio.to_thread(_ls_files, url, sha)


async def collect(
    sessions: Sessions, run_id: UUID, case: GoldenCase, list_files: RepoFiles = repo_files
) -> GoldenOutcome:
    summary = await get_run_summary(sessions, run_id)
    assert summary is not None
    events = await list_run_events(sessions, run_id)
    unread: dict[Part, str] = {}

    status = summary.status
    stopped_at: str | None = None
    reason: str | None = None
    error: str | None = None
    if status == "waiting" and summary.waiting_gate:
        stopped_at = str(summary.waiting_gate.get("node_id"))
        if breaker := summary.waiting_gate.get("breaker"):
            reason = f"breaker {breaker}: {summary.waiting_gate.get('reason', '')}"
    elif status == "failed":
        reason = summary.failure_reason
        stopped_at = next((e.node_id for e in reversed(events) if e.type == "node_failed"), None)
        started = any(e.type == "node_started" for e in events)
        if not started or _PROVIDER_ERROR.search(reason or ""):
            error = reason or "the run failed before its first step"
    elif status == "cancelled":
        error = f"the run was cancelled: {summary.cancel_reason or 'by someone else'}"
    if status not in ("completed", "waiting", "failed", "cancelled"):
        error = f"the run did not stop: it is still {status}"

    for event in events:
        # A provider that failed one step of a run that went on (a settled parallel).
        failure = str(event.payload.get("error", "")) if event.type == "node_failed" else ""
        if error is None and _PROVIDER_ERROR.search(failure):
            error = failure

    rows = [r for r in await saved_changes(sessions, run_id) if r.kind != "wip"]
    changes = None
    if any(e.type == "branch_save_failed" for e in events):
        unread["changes"] = "a branch of the run could not be saved"
    elif any(r.changes is None for r in rows):
        unread["changes"] = "a saved branch has no list of its changes"
    else:
        changes = _changes(rows)

    pages = None
    if case.expect.docs:
        pages = await _pages(case, rows, changes, list_files, unread)

    findings, checks_ran, checks_failed = await _findings(sessions, run_id, unread)
    tests = await _tests(sessions, run_id, case, unread) if case.expect.tests_pass else None

    usage = summary.usage
    active_ms, _ = summary.times.at(datetime.now(UTC))  # no open stretch once stopped
    return GoldenOutcome(
        status=status if status in ("completed", "waiting", "failed", "cancelled") else None,
        stopped_at=stopped_at,
        reason=short_reason(reason) if reason else None,
        error=short_reason(error) if error else None,
        changes=changes,
        findings=findings,
        checks_ran=checks_ran,
        checks_failed=checks_failed,
        pages=pages,
        tests=tests,
        unread=unread,
        usage=GoldenUsage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_usd=float(usage.estimated_usd) if usage.cost_complete else None,
        ),
        seconds=(active_ms or 0) / 1000,
        trajectory=read_trajectory(events, case.expect.ends),
        models=run_models(events),
    )


def run_models(events: Sequence[RunEvent]) -> list[str]:
    """The models that served the run's calls: the judge is chosen from another vendor."""
    return sorted(
        {str(e.payload["model"]) for e in events if e.type == "usage" and e.payload.get("model")}
    )


def _changes(rows: Sequence[SavedChanges]) -> list[ChangedPath]:
    found: dict[str, ChangedPath] = {}
    for row in rows:
        for change in row.changes or []:
            found[change.path] = ChangedPath(
                path=change.path, status=change.status, old_path=change.old_path
            )
    return [found[path] for path in sorted(found)]


async def _pages(
    case: GoldenCase,
    rows: Sequence[SavedChanges],
    changes: list[ChangedPath] | None,
    list_files: RepoFiles,
    unread: dict[Part, str],
) -> list[Page] | None:
    """The Markdown files the run added or changed, with their links and cited paths checked."""
    if changes is None:
        unread["pages"] = unread.get("changes", "the changes could not be read")
        return None
    texts: dict[str, str | None] = {}
    for row in rows:
        for change in row.changes or []:
            if change.path.endswith(".md") and change.status != "deleted":
                texts[change.path] = change.after
    if missing := sorted(path for path, text in texts.items() if text is None):
        unread["pages"] = f"the content of {missing[0]} was not kept"
        return None
    try:
        files = await list_files(case.repo, case.sha)
    except (OSError, subprocess.SubprocessError) as e:
        unread["pages"] = short_reason(f"the repo at {case.sha[:7]} could not be listed: {e}")
        return None
    generated = [c.path for c in changes if c.status != "deleted"]
    return [
        read_page(path, text, files, generated)
        for path, text in sorted(texts.items())
        if text is not None
    ]


async def _findings(
    sessions: Sessions, run_id: UUID, unread: dict[Part, str]
) -> tuple[list[OutcomeFinding] | None, list[str], list[str]]:
    found = await get_run_artifact(sessions, run_id, FINDINGS)
    if found is None:
        unread["findings"] = f"the run has no {FINDINGS}"
        return None, [], []
    try:
        report = FindingsReport.model_validate_json(found[0].content)
    except ValueError:
        unread["findings"] = f"{FINDINGS} is not a findings report"
        return None, [], []
    findings = [
        OutcomeFinding(
            path=f.path,
            line=f.line,
            category=f.category,
            severity=f.severity,
            rule=f.rule,
            tool=f.tool,
            package=f.package,
        )
        for f in report.findings
    ]
    failed = [
        short_reason(f"{c.tool or c.kind}: {c.reason or 'failed'}")
        for c in report.checks
        if c.status == "failed"
    ]
    if report.truncated:
        failed.append("the findings report is truncated")
    ran = sorted({c.tool for c in report.checks if c.status == "ran" and c.tool})
    return findings, ran, failed


async def _tests(
    sessions: Sessions, run_id: UUID, case: GoldenCase, unread: dict[Part, str]
) -> TestsStatus | None:
    name = f"{case.expect.ends[:40]}.evidence.json"
    found = await get_run_artifact(sessions, run_id, name)
    if found is None:
        unread["tests"] = f"the run has no {name}"
        return None
    try:
        pack = EvidencePack.model_validate_json(found[0].content)
    except ValueError:
        unread["tests"] = f"{name} is not an evidence pack"
        return None
    for check in pack.checks:
        if check.kind == "tests":
            return check.status
    return "absent"
