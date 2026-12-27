"""17.1: the golden runner on a fake worker. A case's run is read while it waits or once it ends,
then cancelled; nothing is ever approved or published."""

import asyncio
import json
import re
import subprocess
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.golden import GoldenCase, GoldenOutcome, judge
from agentic_github import FAKE_ACCOUNT, FAKE_INSTALLATION_ID
from agentic_runtime import Completed, Message
from agentic_runtime.fake import ECHO_USAGE, CallTool, Delay, Script
from agentic_sandbox.testing import make_repo
from agentic_secrets import LocalKeyProvider, generate_key_file
from agentic_store import (
    Approval,
    create_workspace,
    get_github_installation,
    get_policy_overrides,
    get_run,
    list_audit_events,
    list_connections,
    put_github_connection,
)
from agentic_worker.evaluation import SeedError
from agentic_worker.golden_eval import runner, seed
from agentic_worker.golden_eval.collect import collect
from agentic_worker.golden_eval.runner import run_case
from agentic_worker.golden_eval.seed import (
    GoldenWorkspace,
    pick_source,
    seed_golden_workspace,
)
from agentic_worker.main import RuntimeFactory, WorkerSettings

from .test_worker import scripted, worker

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
FULL_NAME = f"{FAKE_ACCOUNT}/docs-demo"
REPO_URL = f"https://github.com/{FULL_NAME}"
SECRET_MESSAGE = "the password hunter2 is written here"


class Demo:
    """The fixture repo of a test: its root, and the commit cases pin."""

    def __init__(self, root: Path) -> None:
        source = make_repo(root / "source", {"README.md": "# demo\n", "src/app.py": "x = 1\n"})
        self.root = root / "fixtures"
        self.bare = self.root / f"{FULL_NAME}.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(source), str(self.bare)], check=True)
        self.sha = self.git("rev-parse", "HEAD")

    def git(self, *args: str) -> str:
        done = subprocess.run(
            ["git", "-C", str(self.bare), *args], check=True, capture_output=True, text=True
        )
        return done.stdout.strip()

    async def files(self, url: str, sha: str) -> list[str]:
        assert (url, sha) == (REPO_URL, self.sha)
        return self.git("ls-tree", "-r", "--name-only", sha).splitlines()


def golden(demo: Demo, template: str, expect: dict[str, Any], **more: Any) -> GoldenCase:
    return GoldenCase.model_validate(
        {
            "id": "demo",
            "template": template,
            "repo": REPO_URL,
            "sha": demo.sha,
            "sets": ["fast", "full"],
            "expect": expect,
            "budget_usd": 5,
            "timeout_s": 60,
            **more,
        }
    )


async def new_workspace(sessions: Sessions) -> GoldenWorkspace:
    workspace = await create_workspace(sessions, "golden-test")
    await put_github_connection(sessions, workspace.id, FAKE_INSTALLATION_ID, FAKE_ACCOUNT)
    return GoldenWorkspace(workspace.id, "claude")


@asynccontextmanager
async def stack(
    demo: Demo, postgres_url: str, redis_url: str, make_runtime: RuntimeFactory | None = None
) -> AsyncGenerator[Redis]:
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        async with worker(
            postgres_url,
            redis_url,
            make_runtime=make_runtime,
            agentic_github="fake",
            sandbox_local_root=demo.root,
        ):
            yield redis
    finally:
        await redis.aclose()


async def assert_nothing_approved(sessions: Sessions, workspace: UUID, run_id: UUID) -> None:
    async with sessions() as session:
        approvals = await session.scalars(select(Approval).where(Approval.run_id == run_id))
        assert list(approvals) == []
    events, _ = await list_audit_events(sessions, workspace, limit=100)
    actions = {e.action for e in events}
    assert not actions & {"gate.approved", "gate.rejected"}


DOCS = {
    "ends": "approve",
    "only_changes": ["docs/**"],
    "files": ["docs/README.md"],
    "docs": True,
}


def writing_docs() -> RuntimeFactory:
    page = (
        "<!-- module: . -->\n# demo\n\n"
        "See `src/app.py`, `src/gone.py` and [readme](../README.md).\n"
    )
    index = "# demo\n\n[the module](repository.md)\n"
    return scripted(
        {
            "document_module": [Message(text=page), ECHO_USAGE, Completed()],
            "writer": [
                CallTool("repo.write_file", {"path": "docs/repository.md", "content": page}),
                CallTool("repo.write_file", {"path": "docs/README.md", "content": index}),
                CallTool("repo.commit", {"message": "docs"}),
                Message(text="committed"),
                ECHO_USAGE,
                Completed(),
            ],
        }
    )


async def test_a_docs_case_is_read_at_its_gate_and_then_cancelled(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo = Demo(tmp_path)
    case = golden(demo, "generate-docs", DOCS)
    workspace = await new_workspace(sessions)
    async with stack(demo, postgres_url, redis_url, writing_docs()) as redis:
        outcome, run_id = await run_case(
            sessions, redis, workspace, case, poll_s=0.05, list_files=demo.files
        )

    # Read while the run waited, then cancelled.
    assert (outcome.status, outcome.stopped_at, outcome.error) == ("waiting", "approve", None)
    run = await get_run(sessions, run_id)
    assert run is not None and run.status == "cancelled"
    assert run.base_sha == demo.sha
    assert outcome.changes is not None
    assert "docs/README.md" in [c.path for c in outcome.changes]
    assert outcome.pages is not None
    assert [p.path for p in outcome.pages] == ["docs/README.md", "docs/repository.md"]
    result = judge(case, outcome)
    assert result.status == "failed"
    assert [i.what for i in result.items if not i.held] == ["docs/repository.md: cites src/gone.py"]
    assert result.score == pytest.approx(4 / 5)
    # Nothing was published: the bare repo has its one branch.
    assert demo.git("for-each-ref", "--format=%(refname)", "refs/heads") == "refs/heads/main"
    await assert_nothing_approved(sessions, workspace.id, run_id)


def findings_review() -> Script:
    report = {
        "schema_version": "1",
        "scanner": "agent",
        "checks": [{"path": ".", "kind": "repo", "tool": "agent", "status": "ran", "findings": 1}],
        "findings": [
            {
                "tool": "agent",
                "rule": "hard-coded-secret",
                "severity": "high",
                "category": "security",
                "path": "src/app.py",
                "line": 1,
                "message": SECRET_MESSAGE,
                "confidence": 0.9,
            }
        ],
        "counts": {"high": 1},
        "truncated": False,
    }
    return [Message(text=json.dumps(report)), ECHO_USAGE, Completed()]


def audit(demo: Demo, **more: Any) -> GoldenCase:
    return golden(
        demo,
        "audit-codebase",
        {
            "ends": "completed",
            "findings": [{"path": "src/app.py", "line": 1, "categories": ["security"]}],
            "no_findings": [{"path": "**", "category": "security", "min_severity": "critical"}],
        },
        parameters={"checks": ["security"]},
        **more,
    )


SLOW: Script = [Delay(30), ECHO_USAGE, Completed()]


def reviewing(review: Script) -> RuntimeFactory:
    report: Script = [Message(text="# Report"), ECHO_USAGE, Completed()]
    return scripted({"security": review, "standard_report": report, "fix_first_report": report})


async def test_a_completed_audit_is_scored_from_its_findings(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo = Demo(tmp_path)
    case = audit(demo)
    workspace = await new_workspace(sessions)
    async with stack(demo, postgres_url, redis_url, reviewing(findings_review())) as redis:
        outcome, run_id = await run_case(sessions, redis, workspace, case, poll_s=0.05)

    assert outcome.status == "completed", outcome.reason
    assert outcome.changes == []
    result = judge(case, outcome)
    assert (result.status, result.score) == ("passed", 1.0), result.items
    assert outcome.findings is not None
    assert [(f.path, f.rule) for f in outcome.findings] == [("src/app.py", "hard-coded-secret")]
    # A recording keeps no message and no file's content.
    assert SECRET_MESSAGE not in outcome.model_dump_json()
    assert "x = 1" not in outcome.model_dump_json()
    run = await get_run(sessions, run_id)
    assert run is not None and run.status == "completed"


async def test_a_breaker_pause_fails_the_case_and_cancels_the_run(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo = Demo(tmp_path)
    case = audit(demo)
    workspace = await new_workspace(sessions)
    looping: Script = [CallTool("repo.read_file", {"path": "README.md"}) for _ in range(30)]
    looping += [ECHO_USAGE, Completed()]
    async with stack(demo, postgres_url, redis_url, reviewing(looping)) as redis:
        outcome, run_id = await run_case(sessions, redis, workspace, case, poll_s=0.05)

    assert outcome.status == "waiting"
    assert outcome.reason is not None and outcome.reason.startswith("breaker repeat")
    result = judge(case, outcome)
    assert result.status == "failed"
    assert not result.items[0].held
    run = await get_run(sessions, run_id)
    assert run is not None and run.status == "cancelled"
    await assert_nothing_approved(sessions, workspace.id, run_id)


async def test_a_run_that_takes_too_long_is_an_error_and_is_cancelled(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo = Demo(tmp_path)
    case = audit(demo, timeout_s=1)
    workspace = await new_workspace(sessions)
    async with stack(demo, postgres_url, redis_url, reviewing(SLOW)) as redis:
        outcome, run_id = await run_case(sessions, redis, workspace, case, poll_s=0.05)

    result = judge(case, outcome)
    assert (result.status, result.score) == ("error", None)
    assert result.error is not None and "timed out" in result.error
    run = await get_run(sessions, run_id)
    assert run is not None and run.status == "cancelled"


async def running(sessions: Sessions, started: list[UUID]) -> None:
    """Wait until the run is running."""
    async with asyncio.timeout(20):
        while True:
            run = await get_run(sessions, started[0]) if started else None
            if run is not None and run.status == "running":
                return
            await asyncio.sleep(0.05)


async def test_an_interrupt_cancels_the_current_run(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo = Demo(tmp_path)
    case = audit(demo)
    workspace = await new_workspace(sessions)
    started: list[UUID] = []
    async with stack(demo, postgres_url, redis_url, reviewing(SLOW)) as redis:
        task = asyncio.create_task(
            run_case(sessions, redis, workspace, case, poll_s=0.05, started=started.append)
        )
        await running(sessions, started)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run = await get_run(sessions, started[0])
    assert run is not None and run.status == "cancelled"


async def test_a_run_that_never_started_is_an_error(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo = Demo(tmp_path)
    case = golden(demo, "generate-docs", DOCS)
    workspace = await create_workspace(sessions, "golden-unconnected")  # no GitHub connection
    async with stack(demo, postgres_url, redis_url) as redis:
        outcome, _ = await run_case(
            sessions, redis, GoldenWorkspace(workspace.id, "claude"), case, poll_s=0.05
        )

    assert outcome.error is not None and "GitHub connection" in outcome.error
    assert judge(case, outcome).status == "error"


async def test_unreadable_parts_say_why(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """A completed audit has no evidence pack, and a repo that cannot be listed leaves the
    pages unread: neither reads as "nothing wrong"."""
    demo = Demo(tmp_path)
    case = golden(demo, "generate-docs", DOCS)
    workspace = await new_workspace(sessions)

    async def unreachable(url: str, sha: str) -> list[str]:
        raise OSError("git fetch failed")

    async with stack(demo, postgres_url, redis_url, writing_docs()) as redis:
        outcome, run_id = await run_case(
            sessions, redis, workspace, case, poll_s=0.05, list_files=unreachable
        )
    assert outcome.pages is None
    assert "git fetch failed" in outcome.unread["pages"]
    assert outcome.findings is None and "findings" in outcome.unread
    assert [i.held for i in judge(case, outcome).items if i.check == "docs"] == [False]

    again: GoldenOutcome = await collect(sessions, run_id, audit(demo), demo.files)
    assert again.error is not None and "cancelled" in again.error


async def test_the_golden_workspace_has_its_credentials_and_a_short_sandbox_life(
    sessions: Sessions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-golden")
    key_file = tmp_path / "master.key"
    generate_key_file(key_file)
    keys = LocalKeyProvider.from_file(key_file)
    settings = WorkerSettings(agentic_github="fake", sandbox_local_root=tmp_path)  # pyright: ignore[reportCallIssue]
    source = await create_workspace(sessions, "golden-source")

    workspace = await seed_golden_workspace(
        sessions, keys, settings, provider="claude", source_workspace=source.id
    )

    assert workspace.id != source.id
    assert await get_github_installation(sessions, workspace.id) == FAKE_INSTALLATION_ID
    providers = {c.provider for c in await list_connections(sessions, workspace.id)}
    assert providers == {"claude", "github"}
    assert (await get_policy_overrides(sessions, workspace.id)).sandbox_ttl_s == 60


async def test_a_claude_run_judged_on_copilot_gets_both_and_keeps_its_runs_on_claude(
    sessions: Sessions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("AGENTIC_GITHUB", "fake")
    connection = (uuid4(), "someone")

    async def connect_copilot(*_: Any, **__: Any) -> tuple[UUID, str]:
        return connection

    monkeypatch.setattr(seed, "connect_copilot", connect_copilot)
    key_file = tmp_path / "master.key"
    generate_key_file(key_file)
    source = await create_workspace(sessions, "golden-source")
    await put_github_connection(sessions, source.id, FAKE_INSTALLATION_ID, FAKE_ACCOUNT)

    workspace = await seed_golden_workspace(
        sessions,
        LocalKeyProvider.from_file(key_file),
        WorkerSettings(),
        provider="claude",
        judge_provider="copilot",
        source_workspace=source.id,
        token_in_env=True,
    )

    assert workspace.provider == "claude" and workspace.copilot_connection == connection
    providers = {c.provider for c in await list_connections(sessions, workspace.id)}
    assert "claude" in providers
    made: dict[str, Any] = {}

    async def create_run(*_: Any, **given: Any) -> UUID:
        made.update(given)
        return uuid4()

    monkeypatch.setattr(runner, "create_run", create_run)
    one = golden(Demo(tmp_path), "audit-codebase", {"ends": "completed"})
    await runner.create_case_run(sessions, workspace, one)
    assert made["copilot_connection"] is None and made["provider"] == "claude"


async def test_without_a_copilot_connection_or_github_it_says_what_to_do(
    sessions: Sessions, tmp_path: Path
) -> None:
    source = await create_workspace(sessions, "golden-empty")
    with pytest.raises(SeedError, match="no usable Copilot connection"):
        await pick_source(sessions, source.id)
    settings = WorkerSettings()
    key_file = tmp_path / "master.key"
    generate_key_file(key_file)
    with pytest.raises(SeedError, match=re.escape("no GitHub connection")):
        await seed_golden_workspace(
            sessions,
            LocalKeyProvider.from_file(key_file),
            settings,
            provider="copilot",
            source_workspace=source.id,
            needs_github=["needs-it"],
        )
