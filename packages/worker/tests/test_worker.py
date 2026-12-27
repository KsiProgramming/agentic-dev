import asyncio
import base64
import io
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Collection,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast
from uuid import UUID, uuid4

import docker
import pytest
from docker.errors import DockerException
from docker.models.containers import Container
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import JsonValue, SecretStr
from redis.asyncio import Redis
from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.gate import FileEdit, GateComment, GateDecision
from agentic_engine.graph import Checkpointer, checkpoint_serde
from agentic_engine.logging import JsonFormatter
from agentic_engine.policy import PolicyOverrides
from agentic_engine.spec import (
    ARTIFACT_TOOLS,
    BUILD_TOOLS,
    CREATE_TOOLS,
    JIRA_READ_TOOLS,
    JIRA_WRITE_TOOLS,
    PUBLISH_TOOLS,
    READ_TOOLS,
    SCAN_TOOLS,
    WRITE_TOOLS,
    WorkflowSpec,
    parse_spec,
)
from agentic_engine.templates import (
    DocsParams,
    JiraIssueAnswerParams,
    NewRepo,
    SddFileParams,
    SddParams,
    build_docs_spec,
    build_jira_issue_answer_spec,
    build_sdd_file_spec,
    build_sdd_spec,
    wrap_with_create_repo,
)
from agentic_engine.templates.docs import PAGE_SEPARATOR
from agentic_jira import FAKE_CODE, FAKE_SITES, FakeAtlassian, JiraPlatform, check_and_answer
from agentic_runtime import (
    AgentRequest,
    AgentRun,
    AgentRuntime,
    ClaudeRuntime,
    Completed,
    Failed,
    Message,
    ModelPrice,
    ToolExecutor,
    ToolOutput,
    Usage,
)
from agentic_runtime.fake import ECHO_USAGE, CallTool, Delay, FakeRuntime, Script, Step
from agentic_runtime.testing import MOCK_API_KEY, MockClaude, ScriptedToolExecutor, text_reply
from agentic_sandbox import BranchBundle, FakeSandboxManager, RepoSource, Sandbox, SandboxManager
from agentic_sandbox.docker_backend import RUN_LABEL, DockerSandboxManager
from agentic_sandbox.testing import ensure_sandbox_image, make_repo
from agentic_secrets import LocalKeyProvider, generate_key_file, install_redaction
from agentic_store import (
    ANSWERS_EXPIRED_REASON,
    DEFAULT_WORKSPACE_ID,
    InvalidBreakerDecisionError,
    JiraProjectRef,
    JiraSiteRef,
    Run,
    Workspace,
    active_seconds,
    create_run,
    dequeue_run,
    enqueue_run,
    expire_gates,
    get_run,
    get_run_artifact,
    get_run_summary,
    list_audit_events,
    list_run_artifacts,
    list_run_events,
    list_saved_branches,
    pending_gate,
    put_connection,
    put_github_connection,
    put_jira_connection,
    record_approval,
    replace_policy_overrides,
    replace_price_overrides,
    request_cancel,
    saved_changes,
    set_jira_site_enabled,
    set_jira_site_projects,
    waiting_runs,
)
from agentic_tools.artifacts import ARTIFACT_TOOL_NAMES
from agentic_tools.build import BUILD_TOOL_NAMES
from agentic_tools.github import CREATE_TOOL_NAMES, PUBLISH_TOOL_NAMES, GithubPublisher
from agentic_tools.jira import JIRA_READ_TOOL_NAMES, JIRA_WRITE_TOOL_NAMES
from agentic_tools.repo import COMMIT_AUTHOR, READ_TOOL_NAMES, WRITE_TOOL_NAMES, open_repo_tools
from agentic_tools.scan import SCAN_TOOL_NAMES
from agentic_tools.testing import FakeGithub, bare_remote
from agentic_worker.main import UNLOADABLE_SPEC_REASON, RuntimeFactory, WorkerSettings, run

SPECS = Path(__file__).resolve().parents[2] / "engine" / "tests" / "fixtures" / "specs" / "valid"
PROJECT = Path(__file__).resolve().parents[3]


def load_spec(name: str) -> WorkflowSpec:
    return parse_spec(json.loads((SPECS / name).read_text(encoding="utf-8")))


def two_step_spec() -> WorkflowSpec:
    return load_spec("two-step-sequence.json")


@asynccontextmanager
async def worker(
    postgres_url: str,
    redis_url: str,
    *,
    runtime: AgentRuntime | None = None,
    make_runtime: RuntimeFactory | None = None,
    sandboxes: SandboxManager | None = None,
    checkpointer: Checkpointer | None = None,
    ready_file: Path | None = None,
    claude: MockClaude | None = None,
    master_key_file: Path | None = None,
    github: GithubPublisher | None = None,
    github_remote: Callable[[str], str] | None = None,
    jira: JiraPlatform | None = None,
    **more_settings: Any,
) -> AsyncGenerator[asyncio.Event]:
    """A worker running in this event loop; yields its stop event and stops it on exit.

    With `claude`, runs use the Claude runtime with workspaces' stored keys (`master_key_file`),
    each on its own client from the mock. Its checkpoints are kept in memory (psycopg cannot run
    on the Windows test loop); pass one `checkpointer` to workers that must share them."""
    stop, ready = asyncio.Event(), asyncio.Event()
    checkpointer = checkpointer or InMemorySaver(serde=checkpoint_serde())
    # Long, so the queue sweep never picks up runs other tests left queued in the shared
    # database; the 12.1 tests move their own runs' `queued_at` past it instead.
    more_settings.setdefault("queue_stale_s", STALE_S)
    settings = WorkerSettings(
        database_url=postgres_url,
        redis_url=redis_url,
        ready_file=ready_file,
        queue_poll_s=0.1,
        runtime="claude" if claude else "fake",
        master_key_file=master_key_file,
        **more_settings,
    )
    task = asyncio.create_task(
        run(
            settings,
            stop,
            ready,
            runtime=runtime,
            make_runtime=make_runtime,
            make_client=(lambda k: claude.make_client(k.get_secret_value())) if claude else None,
            sandboxes=sandboxes,
            checkpointer=checkpointer,
            github=github,
            github_remote=github_remote,
            jira=jira,
        )
    )
    try:
        async with asyncio.timeout(10):
            await ready.wait()
        yield stop
    finally:
        stop.set()
        async with asyncio.timeout(5):
            await task


async def wait_for_status(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, status: str
) -> None:
    # Generous: cloning this project into a container can take over 10 s on a loaded machine,
    # and a run cut off by a timeout is left for the next test's worker to reclaim.
    async with asyncio.timeout(30):
        while True:
            run = await get_run(sessions, run_id)
            if run is not None and run.status == status:
                return
            await asyncio.sleep(0.05)


async def wait_until_empty(directory: Path) -> None:
    """Return once `directory` is empty. A completed run's sandbox is removed after
    `run_completed` is written, so its status can read `completed` a moment before."""
    async with asyncio.timeout(10):
        while True:
            if not await asyncio.to_thread(lambda: any(directory.iterdir())):
                return
            await asyncio.sleep(0.05)


async def wait_for_event(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, type: str, node_id: str
) -> None:
    async with asyncio.timeout(10):
        while True:
            events = await list_run_events(sessions, run_id)
            if any(e.type == type and e.node_id == node_id for e in events):
                return
            await asyncio.sleep(0.05)


async def submit(
    sessions: async_sessionmaker[AsyncSession],
    redis_url: str,
    spec: WorkflowSpec,
    repo: RepoSource | None = None,
) -> UUID:
    run_id = await create_run(sessions, spec, "go", repo)
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_run(redis, run_id)
    finally:
        await redis.aclose()
    return run_id


pytestmark = pytest.mark.integration

STALE_S = 3600


async def lose_queued_id(
    sessions: async_sessionmaker[AsyncSession], redis_url: str, run_id: UUID
) -> None:
    """Take the run's id from the queue and drop it, as a worker killed between popping it and
    claiming it would, and date the run's queueing past `STALE_S`."""
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        async with asyncio.timeout(5):
            while (popped := await dequeue_run(redis, 0.1)) != run_id:
                assert popped is None, f"another run {popped} was queued"
    finally:
        await redis.aclose()
    await set_run(sessions, run_id, queued_at=func.now() - timedelta(seconds=2 * STALE_S))


async def set_run(sessions: async_sessionmaker[AsyncSession], run_id: UUID, **values: Any) -> None:
    async with sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == run_id).values(**values))


async def wait_for_summary_status(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, status: str
) -> None:
    """As `wait_for_status`, for a run whose spec `get_run` cannot load."""
    async with asyncio.timeout(30):
        while True:
            summary = await get_run_summary(sessions, run_id)
            if summary is not None and summary.status == status:
                return
            await asyncio.sleep(0.05)


async def spoil_spec(sessions: async_sessionmaker[AsyncSession], run_id: UUID) -> None:
    """Give the run's stored spec a field this worker does not know, as an older worker sees a
    field a newer API wrote (2026-11-02: `budget_usd`)."""
    async with sessions.begin() as session:
        run = await session.get(Run, run_id)
        assert run is not None
        run.spec = {**run.spec, "unknown_field": 1}


async def test_worker_starts_and_stops(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """(`sessions` migrates the database: a worker reads `runs` as it starts.)"""
    ready_file = tmp_path / "worker-ready"
    caplog.set_level(logging.INFO, logger="agentic_worker")

    async with worker(postgres_url, redis_url, ready_file=ready_file):
        assert "worker ready" in caplog.messages
        assert ready_file.exists()

    assert caplog.messages[-1] == "worker stopping"
    assert not ready_file.exists()


async def test_worker_runs_a_queued_run(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url):
        run_id = await submit(sessions, redis_url, two_step_spec())
        await wait_for_status(sessions, run_id, "completed")

    events = await list_run_events(sessions, run_id)
    assert events[0].type == "run_started"
    assert events[0].payload["input"] == "go"
    assert events[-1].type == "run_completed"


async def test_worker_carries_on_after_a_failed_or_unknown_run(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    runtime = FakeRuntime({"writer": [Failed(error="boom")]})
    async with worker(postgres_url, redis_url, runtime=runtime):
        await enqueue_run(redis, uuid4())
        failed = await submit(sessions, redis_url, two_step_spec())
        await wait_for_status(sessions, failed, "failed")
        completed = await submit(sessions, redis_url, load_spec("single-agent.json"))
        await wait_for_status(sessions, completed, "completed")
    await redis.aclose()

    assert (await list_run_events(sessions, failed))[-1].type == "run_failed"


async def test_a_stopped_worker_releases_its_run_and_the_next_resumes_it(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Stopping a worker is a drain (phase 1.3): its run is not ended, and the next worker
    resumes it after its last completed node."""
    checkpointer = InMemorySaver(serde=checkpoint_serde())
    first = FakeRuntime({"reviewer": [Delay(30), ECHO_USAGE]})
    async with worker(postgres_url, redis_url, runtime=first, checkpointer=checkpointer):
        run_id = await submit(sessions, redis_url, two_step_spec())
        await wait_for_event(sessions, run_id, "node_started", "reviewer")

    run_after = await get_run(sessions, run_id)
    assert run_after is not None
    assert run_after.status == "running"
    assert (await list_run_events(sessions, run_id))[-1].type == "node_started"

    second = FakeRuntime()
    async with worker(postgres_url, redis_url, runtime=second, checkpointer=checkpointer):
        await wait_for_status(sessions, run_id, "completed")

    assert [r.node_id for r in second.requests] == ["reviewer"]
    events = await list_run_events(sessions, run_id)
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    resumed = next(e for e in events if e.type == "run_resumed")
    assert resumed.payload == {"attempt": 2, "completed_nodes": ["writer"]}
    completed = [e.node_id for e in events if e.type == "node_completed"]
    assert completed == ["writer", "reviewer"]
    assert not [e for e in events if e.type in ("run_cancelled", "node_cancelled")]


async def test_done_when_a_run_popped_by_a_killed_worker_still_starts(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """12.1: the id is gone from Redis and the run has no lease; the sweep a worker makes when
    it starts announces it again."""
    run_id = await submit(sessions, redis_url, two_step_spec())
    await lose_queued_id(sessions, redis_url, run_id)

    async with worker(postgres_url, redis_url):
        await wait_for_status(sessions, run_id, "completed")

    run = await get_run(sessions, run_id)
    assert run is not None
    assert run.attempt == 1


async def test_a_running_worker_sweeps_lost_runs_on_its_timer(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url, queue_sweep_s=0.2):
        await asyncio.sleep(0.3)  # past the sweep at start
        run_id = await create_run(sessions, two_step_spec(), "go")  # its id is in no queue
        await set_run(sessions, run_id, queued_at=func.now() - timedelta(seconds=2 * STALE_S))
        await wait_for_status(sessions, run_id, "completed")


async def test_a_run_lost_after_its_gate_decision_resumes(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """A decision queues the run again, with a new `queued_at`; its id is lost before a worker
    claims it, and the sweep brings it back to resume after the gate."""
    async with worker(postgres_url, redis_url, queue_sweep_s=0.2):
        run_id = await submit(sessions, redis_url, gated_spec())
        await wait_for_status(sessions, run_id, "waiting")
        await record_approval(sessions, run_id, "approve", GateDecision(decision="approve"))
        await set_run(sessions, run_id, queued_at=func.now() - timedelta(seconds=2 * STALE_S))
        await wait_for_status(sessions, run_id, "completed")

    completed = [
        e.node_id for e in await list_run_events(sessions, run_id) if e.type == "node_completed"
    ]
    assert completed == ["writer", "approve", "after"]


async def test_done_when_an_unloadable_spec_fails_its_run_and_the_worker_goes_on(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    bad = await create_run(sessions, two_step_spec(), "go")
    await spoil_spec(sessions, bad)
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_run(redis, bad)
    finally:
        await redis.aclose()
    good = await submit(sessions, redis_url, two_step_spec())

    async with worker(postgres_url, redis_url):
        await wait_for_summary_status(sessions, bad, "failed")
        await wait_for_status(sessions, good, "completed")

    summary = await get_run_summary(sessions, bad)
    assert summary is not None
    assert summary.failure_reason is not None
    assert summary.failure_reason == (
        f"{UNLOADABLE_SPEC_REASON}: unknown_field: Extra inputs are not permitted"
    )
    events = await list_run_events(sessions, bad)
    assert [e.type for e in events] == ["run_started", "run_failed"]
    assert events[0].payload["workflow_id"] == two_step_spec().id
    assert events[0].payload["input"] == "go"


async def test_a_resumed_run_with_an_unloadable_spec_fails_after_its_last_event(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """The reclaim path: a worker stopped mid-run, and the next one cannot load the spec. Every
    worker that reclaimed it used to stop; now the run fails and the worker goes on."""
    first = FakeRuntime({"reviewer": [Delay(30), ECHO_USAGE]})
    async with worker(postgres_url, redis_url, runtime=first):
        run_id = await submit(sessions, redis_url, two_step_spec())
        await wait_for_event(sessions, run_id, "node_started", "reviewer")
    before = await list_run_events(sessions, run_id)
    await spoil_spec(sessions, run_id)

    async with worker(postgres_url, redis_url):
        await wait_for_summary_status(sessions, run_id, "failed")
        good = await submit(sessions, redis_url, two_step_spec())
        await wait_for_status(sessions, good, "completed")

    events = await list_run_events(sessions, run_id)
    assert [e.seq for e in events[: len(before)]] == [e.seq for e in before]
    assert [e.type for e in events[len(before) :]] == ["run_failed"]
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert str(events[-1].payload["error"]).startswith(UNLOADABLE_SPEC_REASON)


async def test_a_one_node_run_on_claude_stores_text_and_usage(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    mock = MockClaude([text_reply("Five ", "lines.", input_tokens=30, output_tokens=7)])
    async with worker(postgres_url, redis_url, runtime=ClaudeRuntime(mock.client)):
        run_id = await submit(sessions, redis_url, load_spec("single-agent.json"))
        await wait_for_status(sessions, run_id, "completed")

    events = await list_run_events(sessions, run_id)
    agent = [(e.type, e.payload) for e in events if e.node_id == "summarizer"]
    assert [t for t, _ in agent] == [
        "node_started",
        "text_delta",
        "text_delta",
        "usage",
        "message",
        "completed",
        "node_completed",
    ]
    assert agent[3][1]["input_tokens"] == 30
    assert agent[4][1]["text"] == "Five lines."
    assert events[-1].type == "run_completed"
    assert "Read the README" in mock.requests[0]["system"]
    assert all(MOCK_API_KEY not in str(e.payload) for e in events)


def test_json_formatter_emits_one_json_object() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "hello %s", ("world",), None)

    entry = json.loads(JsonFormatter().format(record))

    assert entry["msg"] == "hello world"
    assert entry["level"] == "info"


def fake_with_tools(tools: ToolExecutor | None) -> AgentRuntime:
    return FakeRuntime(tools=tools)


async def test_a_run_with_a_repo_lists_its_files_in_a_sandbox(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    repos, boxes = tmp_path / "repos", tmp_path / "sandboxes"
    make_repo(repos / "hello")
    boxes.mkdir()
    sandboxes = FakeSandboxManager(local_root=repos, base_dir=boxes)
    repo = RepoSource(url=str(repos / "hello"))

    async with worker(postgres_url, redis_url, make_runtime=fake_with_tools, sandboxes=sandboxes):
        run_id = await submit(sessions, redis_url, load_spec("list-repo-files.json"), repo)
        await wait_for_status(sessions, run_id, "completed")
        # Before the worker stops: stopping it would cancel the removal under way.
        await wait_until_empty(boxes)  # the sandbox is gone

    events = await list_run_events(sessions, run_id)
    call = next(e for e in events if e.type == "tool_call")
    result = next(e for e in events if e.type == "tool_result")
    assert (call.node_id, call.payload["name"]) == ("explorer", "repo.list_files")
    assert result.payload["is_error"] is False
    assert {"README.md", "src/", "src/app.py"} <= set(str(result.payload["output"]).splitlines())


class RecordingSandboxes:
    """Wraps a `SandboxManager`, noting in `order` when each sandbox is closed and setting
    `closed`. `inspect` runs in the sandbox just before it is closed, once the run has ended.
    Wait for `closed` before stopping the worker, or the teardown is cut short."""

    def __init__(
        self,
        inner: SandboxManager,
        order: list[str] | None = None,
        inspect: Callable[[Sandbox], Awaitable[None]] | None = None,
    ) -> None:
        self._inner, self._order, self._inspect = inner, order if order is not None else [], inspect
        self.closed = asyncio.Event()

    def keep(self, run_id: UUID) -> None:
        self._inner.keep(run_id)

    async def discard(self, run_id: UUID) -> None:
        await self._inner.discard(run_id)

    async def exists(self, run_id: UUID) -> bool:
        return await self._inner.exists(run_id)

    @asynccontextmanager
    async def open(
        self,
        run_id: UUID,
        repo: RepoSource,
        *,
        reuse: bool = False,
        git_env: Mapping[str, str] | None = None,
        at: str | None = None,
        restore: Sequence[BranchBundle] = (),
    ) -> AsyncGenerator[Sandbox]:
        try:
            async with self._inner.open(
                run_id, repo, reuse=reuse, git_env=git_env, at=at, restore=restore
            ) as box:
                try:
                    yield box
                finally:
                    if self._inspect is not None:
                        await self._inspect(box)
        finally:
            self._order.append("sandbox closed")
            self.closed.set()


# Prints the writer branches, then each commit on them that the checkout's HEAD lacks, with its
# author, subject and files.
_BRANCH_LOG = """
git() { command git -c safe.directory="$(pwd -P)" "$@"; }
git branch --list 'agent/*' --format='%(refname:short)'
echo ---
git log --branches='agent/*' --not HEAD --format='%an <%ae>|%s' --name-only
"""


class BranchLog:
    """`inspect` for `RecordingSandboxes`: what the run left on `agent/*` branches."""

    def __init__(self) -> None:
        self.branches: list[str] = []
        self.commits: list[str] = []

    async def __call__(self, box: Sandbox) -> None:
        result = await box.exec(["sh", "-c", _BRANCH_LOG])
        branches, _, commits = result.stdout.partition("---\n")
        self.branches = branches.split()
        self.commits = [line for line in commits.splitlines() if line]


@pytest.mark.parametrize("fails", [False, True])
async def test_the_repo_tools_close_before_the_sandbox(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fails: bool,
) -> None:
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    order: list[str] = []
    sandboxes = RecordingSandboxes(FakeSandboxManager(local_root=repos), order)

    @asynccontextmanager
    async def recording_tools(sandbox: Sandbox, **options: Any) -> AsyncGenerator[ToolExecutor]:
        try:
            async with open_repo_tools(sandbox, **options) as tools:
                yield tools
        finally:
            order.append("tools closed")

    monkeypatch.setattr("agentic_worker.main.open_repo_tools", recording_tools)
    scripts = {"explorer": [Failed(error="boom")]} if fails else {}

    def make_runtime(tools: ToolExecutor | None) -> AgentRuntime:
        return FakeRuntime(scripts, tools=tools)

    async with worker(postgres_url, redis_url, make_runtime=make_runtime, sandboxes=sandboxes):
        repo = RepoSource(url=str(repos / "hello"))
        run_id = await submit(sessions, redis_url, load_spec("list-repo-files.json"), repo)
        await wait_for_status(sessions, run_id, "failed" if fails else "completed")

    assert order == ["tools closed", "sandbox closed"]


async def test_a_repo_that_cannot_be_cloned_fails_the_run_cleanly(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    repos = tmp_path / "repos"
    repos.mkdir()
    sandboxes = FakeSandboxManager(local_root=repos)
    repo = RepoSource(url=str(repos / "missing"))

    async with worker(postgres_url, redis_url, make_runtime=fake_with_tools, sandboxes=sandboxes):
        failed = await submit(sessions, redis_url, load_spec("list-repo-files.json"), repo)
        await wait_for_status(sessions, failed, "failed")
        after = await submit(sessions, redis_url, load_spec("single-agent.json"))
        await wait_for_status(sessions, after, "completed")

    events = await list_run_events(sessions, failed)
    assert [e.type for e in events] == ["run_started", "run_failed"]
    error = str(events[-1].payload["error"])
    assert error.startswith("could not clone the repo")
    assert str(tmp_path) not in error
    assert tmp_path.as_posix() not in error


async def test_done_when_an_agent_lists_files_in_a_cloned_repo_inside_a_container(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """Done when (1.1): an agent lists files in a cloned repo inside the container."""
    try:
        client = docker.from_env()
        client.ping()
    except DockerException:
        pytest.skip("no Docker daemon")
    ensure_sandbox_image(client)
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    sandboxes = DockerSandboxManager(client, local_root=repos)
    repo = RepoSource(url=str(repos / "hello"))

    async with worker(postgres_url, redis_url, make_runtime=fake_with_tools, sandboxes=sandboxes):
        run_id = await submit(sessions, redis_url, load_spec("list-repo-files.json"), repo)
        await wait_for_status(sessions, run_id, "completed")

    events = await list_run_events(sessions, run_id)
    result = next(e for e in events if e.type == "tool_result")
    assert "src/pkg/__init__.py" in str(result.payload["output"]).splitlines()
    # The run ends before its sandbox is removed; give the removal a moment.
    async with asyncio.timeout(10):
        while True:
            if not containers_of(client, run_id):
                break
            await asyncio.sleep(0.1)


async def test_done_when_an_agent_answers_a_question_about_the_repo(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Done when (1.2): an agent answers a question about the repo using the tools. The fake
    agent lists, reads and searches this project's own repo, cloned into a container, through the
    `repo` MCP server; the results hold the answer (the workspace members and their packages)."""
    try:
        client = docker.from_env()
        client.ping()
    except DockerException:
        pytest.skip("no Docker daemon")
    ensure_sandbox_image(client)
    sandboxes = DockerSandboxManager(client, local_root=PROJECT)
    repo = RepoSource(url=str(PROJECT / ".git"))

    async with worker(postgres_url, redis_url, make_runtime=fake_with_tools, sandboxes=sandboxes):
        run_id = await submit(sessions, redis_url, load_spec("ask-repo.json"), repo)
        await wait_for_status(sessions, run_id, "completed")

    events = await list_run_events(sessions, run_id)
    calls = [e.payload for e in events if e.type == "tool_call"]
    results = [e.payload for e in events if e.type == "tool_result"]
    assert [c["name"] for c in calls] == ["repo.list_files", "repo.read_file", "repo.search"]
    assert [r["is_error"] for r in results] == [False, False, False]
    listing, root_pyproject, hits = (str(r["output"]) for r in results)
    assert "packages/tools/" in listing.splitlines()
    assert 'members = ["packages/*"]' in root_pyproject
    assert "packages/tools/pyproject.toml:1: [project]" in hits.splitlines()
    assert events[-1].type == "run_completed"
    async with asyncio.timeout(10):
        while True:
            if not containers_of(client, run_id):
                break
            await asyncio.sleep(0.1)


def containers_of(client: docker.DockerClient, run_id: UUID) -> list[Container]:
    """The run's sandbox containers. Sparse: a full listing inspects each container, which fails
    if one is removed in between, as these tests' polls race the sandbox's removal."""
    return client.containers.list(all=True, sparse=True, filters={"label": f"{RUN_LABEL}={run_id}"})


def assert_wrote_and_committed_notes(events: list[RunEvent], run_id: UUID) -> None:
    """The `write-file.json` run on the unscripted fake agent: it read the README, wrote and
    committed NOTES.md on its branch, and the tool node then listed the shared checkout."""
    calls = [(e.node_id, e.payload["name"]) for e in events if e.type == "tool_call"]
    outputs = [
        (str(e.payload["output"]), e.payload["is_error"]) for e in events if e.type == "tool_result"
    ]
    assert calls == [
        ("writer", "repo.read_file"),
        ("writer", "repo.write_file"),
        ("writer", "repo.commit"),
        ("list", "repo.list_files"),
    ]
    assert [is_error for _, is_error in outputs[1:]] == [False, False, False]
    assert outputs[1][0].startswith("wrote NOTES.md (")
    assert re.fullmatch(rf"[0-9a-f]{{7,}} on agent/{run_id}/writer: NOTES\.md", outputs[2][0])
    assert "NOTES.md" not in outputs[3][0].splitlines()  # the shared checkout is untouched
    assert events[-1].type == "run_completed"


async def test_a_writer_commits_a_file_to_its_branch(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    branch_log = BranchLog()
    sandboxes = RecordingSandboxes(FakeSandboxManager(local_root=repos), inspect=branch_log)

    async with worker(postgres_url, redis_url, make_runtime=fake_with_tools, sandboxes=sandboxes):
        repo = RepoSource(url=str(repos / "hello"))
        run_id = await submit(sessions, redis_url, load_spec("write-file.json"), repo)
        await wait_for_status(sessions, run_id, "completed")
        await asyncio.wait_for(sandboxes.closed.wait(), 10)

    assert_wrote_and_committed_notes(await list_run_events(sessions, run_id), run_id)
    name, email = COMMIT_AUTHOR
    assert branch_log.branches == [f"agent/{run_id}/writer"]
    assert branch_log.commits == [f"{name} <{email}>|Add NOTES.md", "NOTES.md"]


async def test_a_writers_commit_carries_the_runs_trailers_and_is_saved_with_them(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """14.1: through the whole worker, the commit the agent made ends with the run's trailers, and
    the version saved when the step ended keeps them for the console."""
    from agentic_store import saved_changes

    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    sandboxes = RecordingSandboxes(FakeSandboxManager(local_root=repos), inspect=BranchLog())

    async with worker(postgres_url, redis_url, make_runtime=fake_with_tools, sandboxes=sandboxes):
        repo = RepoSource(url=str(repos / "hello"))
        run_id = await submit(sessions, redis_url, load_spec("write-file.json"), repo)
        await wait_for_status(sessions, run_id, "completed")

    [saved] = await saved_changes(sessions, run_id)
    assert saved.commit_log is not None
    trailers = {t.key: t.value for t in saved.commit_log[0].trailers}
    assert trailers == {
        "Agentic-Run": str(run_id),
        "Agentic-Workflow": "inline",
        "Agentic-Node": "writer",
    }
    assert saved.commit_log[0].subject == "Add NOTES.md"


async def test_done_when_an_agent_commits_a_file_to_its_branch(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Done when (1.6): an agent commits a file to `agent/<run>/<node>`. The fake agent writes
    NOTES.md in its worktree of this project's repo, inside a container, and commits it with
    `repo.commit`; before the sandbox goes, git there shows one commit by the platform on the
    branch, touching only that file."""
    try:
        client = docker.from_env()
        client.ping()
    except DockerException:
        pytest.skip("no Docker daemon")
    ensure_sandbox_image(client)
    branch_log = BranchLog()
    sandboxes = RecordingSandboxes(
        DockerSandboxManager(client, local_root=PROJECT), inspect=branch_log
    )
    repo = RepoSource(url=str(PROJECT / ".git"))

    async with worker(postgres_url, redis_url, make_runtime=fake_with_tools, sandboxes=sandboxes):
        run_id = await submit(sessions, redis_url, load_spec("write-file.json"), repo)
        await wait_for_status(sessions, run_id, "completed")
        await asyncio.wait_for(sandboxes.closed.wait(), 30)

    assert_wrote_and_committed_notes(await list_run_events(sessions, run_id), run_id)
    name, email = COMMIT_AUTHOR
    assert branch_log.branches == [f"agent/{run_id}/writer"]
    assert branch_log.commits == [f"{name} <{email}>|Add NOTES.md", "NOTES.md"]
    async with asyncio.timeout(10):
        while True:
            if not containers_of(client, run_id):
                break
            await asyncio.sleep(0.1)


@pytest.fixture
def master_key(tmp_path: Path) -> Path:
    path = tmp_path / "master.key"
    generate_key_file(path)
    return path


async def new_workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"ws-{workspace_id.hex[:6]}"))
    return workspace_id


async def submit_to(
    sessions: async_sessionmaker[AsyncSession], redis_url: str, workspace_id: UUID
) -> UUID:
    run_id = await create_run(
        sessions, load_spec("single-agent.json"), "go", workspace_id=workspace_id
    )
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_run(redis, run_id)
    finally:
        await redis.aclose()
    return run_id


async def test_each_run_uses_its_workspace_s_stored_claude_key(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, master_key: Path
) -> None:
    keys = LocalKeyProvider.from_file(master_key)
    first, second = await new_workspace(sessions), await new_workspace(sessions)
    await put_connection(sessions, keys, first, "claude", SecretStr("sk-ant-first-workspace"))
    await put_connection(sessions, keys, second, "claude", SecretStr("sk-ant-second-workspace"))
    mock = MockClaude([text_reply("one"), text_reply("two")])

    async with worker(postgres_url, redis_url, claude=mock, master_key_file=master_key):
        run_a = await submit_to(sessions, redis_url, first)
        await wait_for_status(sessions, run_a, "completed")
        run_b = await submit_to(sessions, redis_url, second)
        await wait_for_status(sessions, run_b, "completed")

    assert mock.api_keys == ["sk-ant-first-workspace", "sk-ant-second-workspace"]
    # One client per run (after the mock's own), each closed when its run ended.
    assert len(mock.clients) == 3
    assert all(c.is_closed() for c in mock.clients[1:])


async def test_usage_is_priced_with_the_workspace_s_prices(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, master_key: Path
) -> None:
    keys = LocalKeyProvider.from_file(master_key)
    workspace = await new_workspace(sessions)
    await put_connection(sessions, keys, workspace, "claude", SecretStr("sk-ant-priced-workspace"))
    price = ModelPrice.model_validate(dict.fromkeys(ModelPrice.model_fields, "1000"))
    await replace_price_overrides(sessions, workspace, {"claude-test": price})
    mock = MockClaude([text_reply("one", input_tokens=30, output_tokens=7)])

    async with worker(postgres_url, redis_url, claude=mock, master_key_file=master_key):
        run_id = await submit_to(sessions, redis_url, workspace)
        await wait_for_status(sessions, run_id, "completed")

    [usage] = [e.payload for e in await list_run_events(sessions, run_id) if e.type == "usage"]
    assert (usage["model"], usage["estimated_usd"]) == ("claude-test", 0.037)
    summary = await get_run_summary(sessions, run_id)
    assert summary is not None
    assert (summary.usage.estimated_usd, summary.usage.cost_complete) == (Decimal("0.037"), True)


async def test_a_workspace_without_a_claude_key_fails_its_run(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, master_key: Path
) -> None:
    workspace_id = await new_workspace(sessions)
    mock = MockClaude([])

    async with worker(postgres_url, redis_url, claude=mock, master_key_file=master_key):
        run_id = await submit_to(sessions, redis_url, workspace_id)
        await wait_for_status(sessions, run_id, "failed")

    events = await list_run_events(sessions, run_id)
    assert [e.type for e in events] == ["run_started", "run_failed"]
    assert events[-1].payload["error"] == "workspace has no Claude connection"
    assert mock.requests == []
    run = await get_run(sessions, run_id)
    assert run is not None and run.attempt == 1


async def test_a_key_stored_under_another_master_key_fails_the_run_cleanly(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    master_key: Path,
    tmp_path: Path,
) -> None:
    workspace_id = await new_workspace(sessions)
    other = tmp_path / "other.key"
    generate_key_file(other)
    await put_connection(
        sessions,
        LocalKeyProvider.from_file(other),
        workspace_id,
        "claude",
        SecretStr("sk-ant-unreadable-here"),
    )

    async with worker(postgres_url, redis_url, claude=MockClaude([]), master_key_file=master_key):
        run_id = await submit_to(sessions, redis_url, workspace_id)
        await wait_for_status(sessions, run_id, "failed")

    [*_, failed] = await list_run_events(sessions, run_id)
    assert "cannot be decrypted" in str(failed.payload["error"])


async def test_a_writer_s_commit_survives_the_gate(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """A run paused at a gate frees the worker but keeps its sandbox; after approval it carries
    on in that sandbox, so the branch the writer committed before the gate is still there."""
    repos, boxes = tmp_path / "repos", tmp_path / "sandboxes"
    make_repo(repos / "hello")
    boxes.mkdir()
    branch_log = BranchLog()
    sandboxes = RecordingSandboxes(
        FakeSandboxManager(local_root=repos, base_dir=boxes), inspect=branch_log
    )

    async with worker(postgres_url, redis_url, make_runtime=fake_with_tools, sandboxes=sandboxes):
        repo = RepoSource(url=str(repos / "hello"))
        run_id = await submit(sessions, redis_url, load_spec("gate-approval.json"), repo)
        await wait_for_status(sessions, run_id, "waiting")
        await asyncio.wait_for(sandboxes.closed.wait(), 10)
        assert [p.name for p in boxes.iterdir()] == [f"agentic-sandbox-{run_id}"]  # kept
        assert branch_log.branches == [f"agent/{run_id}/writer"]

        await record_approval(sessions, run_id, "gate", GateDecision(decision="approve"))
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")
        async with asyncio.timeout(10):
            while list(boxes.iterdir()):  # noqa: ASYNC110 (the sandbox is removed after the run)
                await asyncio.sleep(0.05)

    events = await list_run_events(sessions, run_id)
    assert [e.type for e in events if e.node_id == "gate"] == [
        "node_started",
        "gate_waiting",
        "gate_decided",
        "node_completed",
    ]
    resumed = next(e for e in events if e.type == "run_resumed")
    assert resumed.payload == {"attempt": 1, "completed_nodes": ["writer"]}
    name, email = COMMIT_AUTHOR
    assert branch_log.branches == [f"agent/{run_id}/writer"]
    assert branch_log.commits == [f"{name} <{email}>|Add NOTES.md", "NOTES.md"]


async def test_an_approval_s_edits_are_committed_on_the_writer_s_branch(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """Done when (3.6), backend: the gate shows the writer's files, and an approval's edits are
    committed on its branch before the run goes on."""
    repos, boxes = tmp_path / "repos", tmp_path / "sandboxes"
    make_repo(repos / "hello")
    boxes.mkdir()
    branch_log = BranchLog()
    sandboxes = RecordingSandboxes(
        FakeSandboxManager(local_root=repos, base_dir=boxes), inspect=branch_log
    )

    async with worker(postgres_url, redis_url, make_runtime=fake_with_tools, sandboxes=sandboxes):
        repo = RepoSource(url=str(repos / "hello"))
        run_id = await submit(sessions, redis_url, load_spec("gate-approval.json"), repo)
        await wait_for_status(sessions, run_id, "waiting")
        await asyncio.wait_for(sandboxes.closed.wait(), 10)
        sandboxes.closed.clear()
        waiting = [e for e in await list_run_events(sessions, run_id) if e.type == "gate_waiting"]
        changes: Any = waiting[-1].payload["changes"]
        # Why each line is there (14.2) has its own tests: here, only that it names the writer.
        whys = [change.pop("why") for change in changes]
        assert [[r["last"]["step"] for r in why["ranges"]] for why in whys] == [["writer"]]
        assert changes == [
            {
                "node_id": "writer",
                "path": "NOTES.md",
                "old_path": None,
                "status": "added",
                "editable": True,
                "reason": None,
                "before": None,
                "after": "# Notes\n\nWritten by an agent.\n",
            }
        ]

        edit = FileEdit(node_id="writer", path="NOTES.md", content="# Notes\n\nReviewed.\n")
        decision = GateDecision(decision="approve", edits=[edit])
        await record_approval(sessions, run_id, "gate", decision)
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")
        await asyncio.wait_for(sandboxes.closed.wait(), 10)

    events = await list_run_events(sessions, run_id)
    decided = next(e for e in events if e.type == "gate_decided")
    assert decided.payload["edits"] == [edit.model_dump(mode="json")]
    commits = decided.payload["commits"]
    assert isinstance(commits, dict) and set(commits) == {"writer"}
    name, email = COMMIT_AUTHOR
    assert branch_log.commits == [
        f"{name} <{email}>|Edit at gate gate",
        "NOTES.md",
        f"{name} <{email}>|Add NOTES.md",
        "NOTES.md",
    ]


async def test_cancelling_a_run_at_a_gate_keeps_the_sandbox_it_kept_for_its_time_to_live(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """Until 12.3 the sandbox was removed at once; now it stays kept, for the sweep."""
    repos, boxes = tmp_path / "repos", tmp_path / "sandboxes"
    make_repo(repos / "hello")
    boxes.mkdir()
    sandboxes = RecordingSandboxes(FakeSandboxManager(local_root=repos, base_dir=boxes))

    async with worker(postgres_url, redis_url, make_runtime=fake_with_tools, sandboxes=sandboxes):
        repo = RepoSource(url=str(repos / "hello"))
        run_id = await submit(sessions, redis_url, load_spec("gate-approval.json"), repo)
        await wait_for_status(sessions, run_id, "waiting")
        await asyncio.wait_for(sandboxes.closed.wait(), 10)
        assert [p.name for p in boxes.iterdir()] == [f"agentic-sandbox-{run_id}"]  # kept

        assert await request_cancel(sessions, run_id) == "waiting"
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "cancelled")

    assert sandbox_dirs(boxes) == [f"agentic-sandbox-{run_id}"]
    events = await list_run_events(sessions, run_id)
    assert events[-1].type == "run_cancelled"
    assert events[-1].payload == {
        "reason": "cancelled by user",
        "sandbox_kept_until": kept_until(events[-1]),
    }
    assert "gate_decided" not in {e.type for e in events}


async def test_done_when_a_gate_past_its_time_to_live_cancels_its_run_cleanly(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """Done when (11.3): the run ends `cancelled` through the cancel path, the reason is kept,
    and nobody approved or rejected anything. Since 12.3 the sandbox it kept at its gate stays
    kept for its time to live, instead of being removed at once."""
    repos, boxes = tmp_path / "repos", tmp_path / "sandboxes"
    make_repo(repos / "hello")
    boxes.mkdir()
    sandboxes = RecordingSandboxes(FakeSandboxManager(local_root=repos, base_dir=boxes))
    data = json.loads((SPECS / "gate-approval.json").read_text(encoding="utf-8"))
    data["root"]["steps"][1]["ttl_s"] = 1
    spec = parse_spec(data)

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=fake_with_tools,
        sandboxes=sandboxes,
        gate_sweep_s=0.2,
    ):
        run_id = await submit(sessions, redis_url, spec, RepoSource(url=str(repos / "hello")))
        await wait_for_status(sessions, run_id, "waiting")
        await wait_for_status(sessions, run_id, "cancelled")

    assert sandbox_dirs(boxes) == [f"agentic-sandbox-{run_id}"]
    events = await list_run_events(sessions, run_id)
    assert events[-1].type == "run_cancelled"
    assert events[-1].payload == {
        "reason": "Approval expired",
        "expired": True,
        "sandbox_kept_until": kept_until(events[-1]),
    }
    assert "gate_decided" not in {e.type for e in events}
    summary = await get_run_summary(sessions, run_id)
    assert summary is not None
    assert (summary.cancel_reason, summary.waiting_gate) == ("Approval expired", None)
    assert summary.sandbox is not None and summary.sandbox.state == "kept"
    entries, _ = await list_audit_events(sessions, DEFAULT_WORKSPACE_ID, run_id=run_id)
    assert [e.action for e in entries][:2] == ["run.ended", "gate.expired"]


async def test_a_workspace_s_approval_time_to_live_applies_to_its_gates(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url, gate_sweep_s=0.2):
        run_id = await submit_limited(sessions, redis_url, gated_spec(), approval_ttl_s=1)
        await wait_for_status(sessions, run_id, "cancelled")

    events = await list_run_events(sessions, run_id)
    waiting = next(e for e in events if e.type == "gate_waiting")
    assert waiting.payload["ttl_s"] == 1
    assert events[-1].payload == {"reason": "Approval expired", "expired": True}


GITHUB_URL = "https://github.com/acme/hello"
GITHUB_TOKEN = "ghs_workertoken0005"


class MirroredSandboxes:
    """Sandboxes whose GitHub repos are cloned from a local mirror (no network), recording the
    `git_env` each clone was given."""

    def __init__(self, inner: SandboxManager, mirrors: Mapping[str, str]) -> None:
        self._inner, self._mirrors = inner, mirrors
        self.git_envs: list[dict[str, str] | None] = []
        self.closed = asyncio.Event()

    def keep(self, run_id: UUID) -> None:
        self._inner.keep(run_id)

    async def discard(self, run_id: UUID) -> None:
        await self._inner.discard(run_id)

    async def exists(self, run_id: UUID) -> bool:
        return await self._inner.exists(run_id)

    @asynccontextmanager
    async def open(
        self,
        run_id: UUID,
        repo: RepoSource,
        *,
        reuse: bool = False,
        git_env: Mapping[str, str] | None = None,
        at: str | None = None,
        restore: Sequence[BranchBundle] = (),
    ) -> AsyncGenerator[Sandbox]:
        self.git_envs.append(dict(git_env) if git_env is not None else None)
        local = RepoSource(url=self._mirrors.get(repo.url, repo.url), ref=repo.ref)
        try:
            async with self._inner.open(run_id, local, reuse=reuse, at=at, restore=restore) as box:
                yield box
        finally:
            self.closed.set()


async def submit_publishing_run(
    sessions: async_sessionmaker[AsyncSession], redis_url: str, workspace_id: UUID
) -> UUID:
    run_id = await create_run(
        sessions,
        load_spec("open-pr.json"),
        "go",
        RepoSource(url=GITHUB_URL),
        workspace_id=workspace_id,
    )
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_run(redis, run_id)
    finally:
        await redis.aclose()
    return run_id


def remote_branches(bare: Path) -> list[str]:
    out = subprocess.run(
        ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/agent"],
        cwd=bare,
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.split()


@pytest.fixture
def debug_logs() -> Iterator[io.StringIO]:
    """Everything logged anywhere, at DEBUG, with the worker's redaction installed."""
    out = io.StringIO()
    root = logging.getLogger()
    handler = logging.StreamHandler(out)
    handler.setFormatter(JsonFormatter())
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    install_redaction(root)
    yield out
    root.removeHandler(handler)
    root.setLevel(level)


async def test_done_when_a_run_opens_a_pr_after_approval(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    debug_logs: io.StringIO,
) -> None:
    """Phase 1.8: the writer commits, the run waits at the gate with nothing pushed; after
    approval the branch is pushed (to a bare repo standing in for GitHub) and a pull request is
    opened (on a fake GitHub), recorded as `pr_opened`."""
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    remote = bare_remote(repos / "hello", tmp_path / "remote.git")
    github = FakeGithub(GITHUB_TOKEN)
    sandboxes = MirroredSandboxes(
        FakeSandboxManager(local_root=repos), {GITHUB_URL: str(repos / "hello")}
    )
    workspace_id = await new_workspace(sessions)
    await put_github_connection(sessions, workspace_id, 42, "acme")

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=fake_with_tools,
        sandboxes=sandboxes,
        github=github,
        github_remote=lambda _full_name: remote,
    ):
        run_id = await submit_publishing_run(sessions, redis_url, workspace_id)
        await wait_for_status(sessions, run_id, "waiting")
        assert github.opened == []
        assert remote_branches(tmp_path / "remote.git") == []

        await record_approval(sessions, run_id, "gate", GateDecision(decision="approve"))
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")

    branch = f"agent/{run_id}/writer"
    events = await list_run_events(sessions, run_id)
    (opened,) = [e for e in events if e.type == "pr_opened"]
    assert opened.node_id == "publish"
    assert opened.payload["url"] == "https://github.com/acme/hello/pull/1"
    assert opened.payload["head"] == branch
    assert opened.payload["base"] == "main"
    assert remote_branches(tmp_path / "remote.git") == [branch]
    assert github.opened[0]["title"] == "Add NOTES.md"
    # Both attempts cloned (or reopened) with the token as a header, never in an event.
    assert all(env is not None and "GIT_CONFIG_VALUE_0" in env for env in sandboxes.git_envs)
    assert not any(GITHUB_TOKEN in json.dumps(e.payload) for e in events)
    # Nor in the logs, plain or as the header git sends.
    header = base64.b64encode(f"x-access-token:{GITHUB_TOKEN}".encode()).decode()
    assert debug_logs.getvalue(), "nothing was logged, so the log check proves nothing"
    assert GITHUB_TOKEN not in debug_logs.getvalue()
    assert header not in debug_logs.getvalue()


async def test_a_publishing_run_without_a_github_connection_fails_cleanly(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    github = FakeGithub(GITHUB_TOKEN)
    sandboxes = MirroredSandboxes(
        FakeSandboxManager(local_root=repos), {GITHUB_URL: str(repos / "hello")}
    )
    workspace_id = await new_workspace(sessions)

    async with worker(
        postgres_url, redis_url, make_runtime=fake_with_tools, sandboxes=sandboxes, github=github
    ):
        run_id = await submit_publishing_run(sessions, redis_url, workspace_id)
        await wait_for_status(sessions, run_id, "failed")

    [*_, failed] = await list_run_events(sessions, run_id)
    assert failed.payload == {"error": "workspace has no GitHub connection"}
    assert sandboxes.git_envs == []  # failed before cloning
    assert github.tokens_issued == 0


DOCS_REPO = {
    "README.md": "# Acme\n",
    "pyproject.toml": "[tool.uv.workspace]\n",
    "packages/api/pyproject.toml": "[project]\nname = 'api'\n",
    "packages/engine/pyproject.toml": "[project]\nname = 'engine'\n",
    "web/package.json": "{}\n",
}
DOCS_MODULES = ["packages/api", "packages/engine", "web"]


def docs_page(input: str) -> Script:
    """A module agent's reply: a page for the module its input names."""
    path = json.loads(input)["path"]
    return [Message(text=f"<!-- module: {path} -->\n# {path}\n\nWhat {path} does."), ECHO_USAGE]


def docs_writer() -> Script:
    pages = {f"docs/{m.replace('/', '-')}.md": f"# {m}\n" for m in DOCS_MODULES}
    writes = [
        CallTool("repo.write_file", {"path": path, "content": content})
        for path, content in {"docs/README.md": "# Docs\n", **pages}.items()
    ]
    return [
        *writes,
        CallTool("repo.commit", {"message": "docs: generate module documentation"}),
        Message(text="committed the docs"),
        ECHO_USAGE,
        Completed(),
    ]


def remote_files(bare: Path, branch: str) -> list[str]:
    out = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", branch],
        cwd=bare,
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.split()


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_done_when_a_docs_run_opens_a_pr(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    decision: Literal["approve", "reject"],
) -> None:
    """Phase 1.11 (AC-1) on fakes: the "Generate docs" template lists the modules of a repo on
    GitHub, documents each in a map, and its writer commits the pages; the run waits at the
    gate with nothing pushed. Approval opens a pull request with the docs; rejection pushes
    nothing."""
    repos = tmp_path / "repos"
    make_repo(repos / "acme", DOCS_REPO)
    remote = bare_remote(repos / "acme", tmp_path / "remote.git")
    github = FakeGithub(GITHUB_TOKEN)
    sandboxes = MirroredSandboxes(
        FakeSandboxManager(local_root=repos), {GITHUB_URL: str(repos / "acme")}
    )
    workspace_id = await new_workspace(sessions)
    await put_github_connection(sessions, workspace_id, 42, "acme")
    runtimes: list[FakeRuntime] = []

    def make_runtime(tools: ToolExecutor | None) -> AgentRuntime:
        runtimes.append(FakeRuntime({"writer": docs_writer()}, default=docs_page, tools=tools))
        return runtimes[-1]

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=make_runtime,
        sandboxes=sandboxes,
        github=github,
        github_remote=lambda _full_name: remote,
    ):
        run_id = await create_run(
            sessions,
            build_docs_spec(DocsParams()),
            "",
            RepoSource(url=GITHUB_URL),
            workspace_id=workspace_id,
        )
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
            await wait_for_status(sessions, run_id, "waiting")
            assert github.opened == []
            assert remote_branches(tmp_path / "remote.git") == []

            await record_approval(
                sessions,
                run_id,
                "approve",
                GateDecision(decision=decision),
            )
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        ended = "completed" if decision == "approve" else "cancelled"
        await wait_for_status(sessions, run_id, ended)

    events = await list_run_events(sessions, run_id)
    (listed,) = [e for e in events if e.type == "tool_result" and e.node_id == "list_modules"]
    assert listed.payload["is_error"] is False
    items = [e.payload["index"] for e in events if e.type == "map_item_completed"]
    assert len(items) == 3 and all(i in items for i in (0, 1, 2))
    (writer_request,) = [r for rt in runtimes for r in rt.requests if r.node_id == "writer"]
    pages = writer_request.input.split(PAGE_SEPARATOR)
    assert [p.splitlines()[0] for p in pages] == [f"<!-- module: {m} -->" for m in DOCS_MODULES]

    branch = f"agent/{run_id}/writer"
    if decision == "reject":
        assert github.opened == []
        assert remote_branches(tmp_path / "remote.git") == []
        return
    (opened,) = [e for e in events if e.type == "pr_opened"]
    assert opened.payload["head"] == branch
    assert github.opened[0]["title"] == "docs: generate module documentation"
    assert set(remote_files(tmp_path / "remote.git", branch)) >= {
        "docs/README.md",
        "docs/packages-api.md",
        "docs/packages-engine.md",
        "docs/web.md",
    }


def test_the_engine_and_the_tool_servers_agree_on_tool_names() -> None:
    assert READ_TOOLS == READ_TOOL_NAMES
    assert WRITE_TOOLS == WRITE_TOOL_NAMES
    assert PUBLISH_TOOLS == PUBLISH_TOOL_NAMES
    assert CREATE_TOOLS == CREATE_TOOL_NAMES
    assert ARTIFACT_TOOLS == ARTIFACT_TOOL_NAMES
    assert SCAN_TOOLS == SCAN_TOOL_NAMES
    assert BUILD_TOOLS == BUILD_TOOL_NAMES


async def test_the_fake_github_app_clones_and_publishes_local_fixture_repos(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """With `AGENTIC_GITHUB=fake` (dev and e2e tests), a docs run on a fake repo clones its bare
    repo under the sandbox root, runs on the default fake runtime, and after approval pushes the
    writer's branch there and opens a numbered pull request, with no call to GitHub."""
    fixtures = tmp_path / "fixtures"
    make_repo(tmp_path / "src", DOCS_REPO)
    bare = fixtures / "e2e-org" / "docs-demo.git"
    bare_remote(tmp_path / "src", bare)
    workspace_id = await new_workspace(sessions)
    await put_github_connection(sessions, workspace_id, 1, "e2e-org", "Organization")

    async with worker(
        postgres_url,
        redis_url,
        sandboxes=FakeSandboxManager(local_root=fixtures),
        agentic_github="fake",
        sandbox_local_root=fixtures,
    ):
        run_id = await create_run(
            sessions,
            build_docs_spec(DocsParams()),
            "",
            RepoSource(url="https://github.com/e2e-org/docs-demo"),
            workspace_id=workspace_id,
        )
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
            await wait_for_status(sessions, run_id, "waiting")
            await record_approval(sessions, run_id, "approve", GateDecision(decision="approve"))
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")

    events = await list_run_events(sessions, run_id)
    (opened,) = [e for e in events if e.type == "pr_opened"]
    assert opened.payload["url"] == "https://github.com/e2e-org/docs-demo/pull/1"
    assert remote_branches(bare) == [f"agent/{run_id}/writer"]


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_done_when_a_docs_run_works_on_a_new_repo(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    decision: Literal["approve", "reject"],
) -> None:
    """Phase 1.12 on fakes: a docs run on a repo it creates waits at `approve_repo` with no
    sandbox and nothing created. Approval creates the repo with its scaffold commit; the worker
    then clones it in a new attempt, the docs flow runs on it, and after the second gate a pull
    request is opened on it. Rejection creates nothing."""
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    full_name = "e2e-org/docs-new"
    bare = fixtures / "e2e-org" / "docs-new.git"
    workspace_id = await new_workspace(sessions)
    await put_github_connection(sessions, workspace_id, 1, "e2e-org", "Organization")
    spec = wrap_with_create_repo(
        build_docs_spec(DocsParams()), NewRepo(name="docs-new", gitignore="Python"), "e2e-org"
    )
    sandboxes = FakeSandboxManager(local_root=fixtures)
    runtimes: list[FakeRuntime] = []

    def make_runtime(tools: ToolExecutor | None) -> AgentRuntime:
        runtimes.append(FakeRuntime({"writer": docs_writer()}, default=docs_page, tools=tools))
        return runtimes[-1]

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=make_runtime,
        sandboxes=sandboxes,
        agentic_github="fake",
        sandbox_local_root=fixtures,
    ):
        run_id = await create_run(
            sessions,
            spec,
            "",
            RepoSource(url=f"https://github.com/{full_name}"),
            workspace_id=workspace_id,
        )
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
            await wait_for_event(sessions, run_id, "gate_waiting", "approve_repo")
            assert not bare.exists()
            assert not (fixtures / str(run_id)).exists()  # no sandbox yet

            await record_approval(sessions, run_id, "approve_repo", GateDecision(decision=decision))
            await enqueue_run(redis, run_id)
            if decision == "reject":
                await wait_for_status(sessions, run_id, "cancelled")
            else:
                await wait_for_event(sessions, run_id, "gate_waiting", "approve")
                assert remote_branches(bare) == []
                await record_approval(sessions, run_id, "approve", GateDecision(decision="approve"))
                await enqueue_run(redis, run_id)
                await wait_for_status(sessions, run_id, "completed")
        finally:
            await redis.aclose()

    events = await list_run_events(sessions, run_id)
    created = [e for e in events if e.type == "repo_created"]
    audit, _ = await list_audit_events(sessions, workspace_id, actions=["repo.created"])
    if decision == "reject":
        assert created == []
        assert not bare.exists()
        assert audit == []
        return
    (repo_event,) = created
    assert repo_event.payload["full_name"] == full_name
    assert repo_event.payload["created"] is True
    (row,) = audit
    assert row.details == {"full_name": full_name, "private": True}
    # The scaffold commit, then the docs on the writer's branch, pushed after the second gate.
    branch = f"agent/{run_id}/writer"
    assert remote_branches(bare) == [branch]
    assert {".gitignore", "README.md"} <= set(remote_files(bare, "main"))
    assert "docs/README.md" in remote_files(bare, branch)
    (opened,) = [e for e in events if e.type == "pr_opened"]
    assert opened.payload["url"] == f"https://github.com/{full_name}/pull/1"
    # The scaffold has no module manifest, so the repo's root is its one module.
    items = [
        cast(dict[str, Any], e.payload["item"]) for e in events if e.type == "map_item_started"
    ]
    assert [item["path"] for item in items] == ["."]
    # The attempt that created the repo had no sandbox; the next one cloned it.
    resumed = [e for e in events if e.type == "run_resumed"]
    assert len(resumed) >= 3


def test_the_fake_github_app_is_refused_in_production(tmp_path: Path) -> None:
    from agentic_worker.main import ConfigError, build_github

    settings = WorkerSettings.model_validate(
        {"github": "fake", "sandbox_local_root": tmp_path, "env": "production"}
    )

    with pytest.raises(ConfigError, match="AGENTIC_ENV=production"):
        build_github(settings)


async def submit_limited(
    sessions: async_sessionmaker[AsyncSession],
    redis_url: str,
    spec: WorkflowSpec,
    **limits: int | Decimal,
) -> UUID:
    """Run `spec` in a new workspace with its own run limits."""
    workspace_id = await new_workspace(sessions)
    await replace_policy_overrides(sessions, workspace_id, PolicyOverrides.model_validate(limits))
    run_id = await create_run(sessions, spec, "go", workspace_id=workspace_id)
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_run(redis, run_id)
    finally:
        await redis.aclose()
    return run_id


async def test_a_run_past_its_wall_time_stops_cleanly_with_the_reason(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Done when (3.2): exceeding a limit stops the run cleanly with a reason."""
    runtime = FakeRuntime({"reviewer": [Delay(30), ECHO_USAGE]})

    async with worker(postgres_url, redis_url, runtime=runtime):
        run_id = await submit_limited(sessions, redis_url, two_step_spec(), wall_time_s=1)
        await wait_for_status(sessions, run_id, "failed")

    events = await list_run_events(sessions, run_id)
    assert [(e.type, e.node_id) for e in events][-3:] == [
        ("node_cancelled", "reviewer"),
        ("policy_limit_exceeded", None),
        ("run_failed", None),
    ]
    over = events[-2].payload
    assert (over["limit"], over["value"]) == ("wall_time_s", 1)
    assert isinstance(over["observed"], int) and over["observed"] >= 1
    assert events[-1].payload == {"error": "policy limit: wall time of 1s exceeded"}
    summary = await get_run_summary(sessions, run_id)
    assert summary is not None
    assert summary.failure_reason == "policy limit: wall time of 1s exceeded"


def gated_spec() -> WorkflowSpec:
    """`writer`, a gate, then `after`; no tools, so no sandbox."""
    return parse_spec(
        {
            "spec_version": "0",
            "id": "gated",
            "name": "Gated",
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [
                    {"type": "agent", "id": "writer", "role": "W", "instructions": "Go."},
                    {"type": "gate", "id": "approve", "title": "Go on?"},
                    {"type": "agent", "id": "after", "role": "A", "instructions": "Go."},
                ],
            },
        }
    )


async def test_time_waiting_at_a_gate_does_not_count_toward_wall_time(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url):
        run_id = await submit_limited(sessions, redis_url, gated_spec(), wall_time_s=2)
        await wait_for_status(sessions, run_id, "waiting")
        await asyncio.sleep(2.5)  # longer than the run's wall time
        await record_approval(sessions, run_id, "approve", GateDecision(decision="approve"))
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")

    assert await active_seconds(sessions, run_id) < 2


async def test_wall_time_carries_over_a_worker_restart(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """The time a run spent on an earlier attempt counts, up to that attempt's last event: the
    next worker stops it sooner."""
    checkpointer = InMemorySaver(serde=checkpoint_serde())
    first = FakeRuntime({"writer": [Delay(2), ECHO_USAGE], "reviewer": [Delay(30), ECHO_USAGE]})
    async with worker(postgres_url, redis_url, runtime=first, checkpointer=checkpointer):
        run_id = await submit_limited(sessions, redis_url, two_step_spec(), wall_time_s=3)
        await wait_for_event(sessions, run_id, "node_started", "reviewer")
    spent = await active_seconds(sessions, run_id)

    again = FakeRuntime({"reviewer": [Delay(30), ECHO_USAGE]})
    loop = asyncio.get_running_loop()
    async with worker(postgres_url, redis_url, runtime=again, checkpointer=checkpointer):
        resumed_at = loop.time()
        await wait_for_status(sessions, run_id, "failed")
        took = loop.time() - resumed_at

    assert spent >= 1.9
    assert took < 2.5  # what was left (about 1 s) and the worker's start, not 3 s
    events = await list_run_events(sessions, run_id)
    assert [e.type for e in events][-2:] == ["policy_limit_exceeded", "run_failed"]
    assert events[-2].payload["observed"] == 3


def costing(usd: float, then: float = 0.0) -> Script:
    """An agent turn whose usage costs `usd`, ending `then` seconds later."""
    return [
        Usage(model="m", input_tokens=1, output_tokens=1, estimated_usd=usd),
        Delay(then),
        Message(text="done"),
    ]


async def test_a_run_over_its_budget_stops_cleanly_with_the_reason(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Done when (3.3): AC-7 for a budgeted run."""
    runtime = FakeRuntime({"writer": costing(0.6), "reviewer": costing(0.6)})

    async with worker(postgres_url, redis_url, runtime=runtime):
        run_id = await submit_limited(sessions, redis_url, two_step_spec(), budget_usd=Decimal("1"))
        await wait_for_status(sessions, run_id, "failed")

    events = await list_run_events(sessions, run_id)
    assert [(e.type, e.node_id) for e in events][-3:] == [
        ("node_cancelled", "reviewer"),
        ("policy_limit_exceeded", "reviewer"),
        ("run_failed", None),
    ]
    assert events[-2].payload == {"limit": "budget_usd", "value": "1", "observed": "1.2"}
    summary = await get_run_summary(sessions, run_id)
    assert summary is not None
    assert summary.failure_reason == "policy limit: budget of $1.00 reached ($1.20 spent)"
    assert summary.usage.estimated_usd == Decimal("1.2")
    assert summary.usage.budget_usd == Decimal("1")


async def test_an_unbudgeted_run_continues_and_still_reports_its_cost(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """Done when (3.3): without a budget there is no cap."""
    runtime = FakeRuntime({"writer": costing(60), "reviewer": costing(60)})

    async with worker(postgres_url, redis_url, runtime=runtime):
        run_id = await submit_limited(sessions, redis_url, two_step_spec())
        await wait_for_status(sessions, run_id, "completed")

    summary = await get_run_summary(sessions, run_id)
    assert summary is not None
    assert summary.usage.estimated_usd == Decimal("120")
    assert summary.usage.budget_usd is None


async def test_spend_carries_over_a_worker_restart(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """The next worker counts what the cut-off attempt spent: alone, the reviewer's $0.50 is
    under the budget."""
    checkpointer = InMemorySaver(serde=checkpoint_serde())
    first = FakeRuntime({"writer": costing(0.6), "reviewer": [Delay(30), ECHO_USAGE]})
    async with worker(postgres_url, redis_url, runtime=first, checkpointer=checkpointer):
        run_id = await submit_limited(sessions, redis_url, two_step_spec(), budget_usd=Decimal("1"))
        await wait_for_event(sessions, run_id, "node_started", "reviewer")

    again = FakeRuntime({"reviewer": costing(0.5)})
    async with worker(postgres_url, redis_url, runtime=again, checkpointer=checkpointer):
        await wait_for_status(sessions, run_id, "failed")

    events = await list_run_events(sessions, run_id)
    assert [e.type for e in events][-2:] == ["policy_limit_exceeded", "run_failed"]
    assert events[-2].payload["observed"] == "1.1"


async def test_spend_before_a_gate_counts_and_the_budget_stays_frozen(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    runtime = FakeRuntime({"writer": costing(0.6), "after": costing(0.6)})

    async with worker(postgres_url, redis_url, runtime=runtime):
        run_id = await submit_limited(sessions, redis_url, gated_spec(), budget_usd=Decimal("1"))
        await wait_for_status(sessions, run_id, "waiting")
        stored = await get_run(sessions, run_id)
        assert stored is not None
        # Raising the workspace's default does not change a run that already exists.
        await replace_policy_overrides(
            sessions, stored.workspace_id, PolicyOverrides(budget_usd=Decimal("100"))
        )
        await record_approval(sessions, run_id, "approve", GateDecision(decision="approve"))
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "failed")

    events = await list_run_events(sessions, run_id)
    assert [(e.type, e.node_id) for e in events][-3:] == [
        ("node_cancelled", "after"),
        ("policy_limit_exceeded", "after"),
        ("run_failed", None),
    ]
    assert events[-2].payload["observed"] == "1.2"


def findings_runtime(tools: ToolExecutor | None) -> AgentRuntime:
    """The fake runtime with `scan` answering JSON findings; the others echo, after calling their
    tools."""
    return FakeRuntime(
        {"scan": [Message(text='{"findings": [{"id": "F1"}]}'), ECHO_USAGE]}, tools=tools
    )


class ArtifactFiles:
    """`inspect` for `RecordingSandboxes`: the files in the sandbox's artifacts directory."""

    def __init__(self) -> None:
        self.files: dict[str, str] = {}

    async def __call__(self, box: Sandbox) -> None:
        folder = Path(box.artifacts_dir)
        self.files = await asyncio.to_thread(
            lambda: {p.name: p.read_text(encoding="utf-8") for p in folder.iterdir()}
        )


async def test_a_run_without_a_repo_exchanges_artifacts_and_its_agents_read_them(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    spec = parse_spec(
        {
            "spec_version": "0",
            "id": "findings",
            "name": "Findings",
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [
                    {
                        "type": "agent",
                        "id": "scan",
                        "role": "R",
                        "instructions": "Go.",
                        "writes": "findings.json",
                    },
                    {
                        "type": "agent",
                        "id": "report",
                        "role": "R",
                        "instructions": "Go.",
                        "tools": ["artifacts.read"],
                        "reads": ["findings.json"],
                    },
                ],
            },
        }
    )

    async with worker(postgres_url, redis_url, make_runtime=findings_runtime):
        run_id = await submit(sessions, redis_url, spec)
        await wait_for_status(sessions, run_id, "completed")

    events = await list_run_events(sessions, run_id)
    [written] = [e for e in events if e.type == "artifact_written"]
    assert (written.node_id, written.payload["name"], written.payload["version"]) == (
        "scan",
        "findings.json",
        1,
    )
    [result] = [e for e in events if e.type == "tool_result" and e.node_id == "report"]
    assert result.payload["is_error"] is False
    read = json.loads(str(result.payload["output"]))
    assert json.loads(read["content"]) == {"findings": [{"id": "F1"}]}
    [listed] = await list_run_artifacts(sessions, run_id)
    assert (listed.name, listed.node_id, listed.size) == (
        "findings.json",
        "scan",
        written.payload["size"],
    )


async def test_artifacts_are_mirrored_into_the_sandbox_and_again_into_a_fresh_one(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """A run's artifacts are read-only files in its sandbox. When the sandbox it kept at a gate
    is lost, the attempt that continues it copies them into the new one."""
    repos, boxes = tmp_path / "repos", tmp_path / "sandboxes"
    make_repo(repos / "hello")
    boxes.mkdir()
    files = ArtifactFiles()
    sandboxes = RecordingSandboxes(
        FakeSandboxManager(local_root=repos, base_dir=boxes), inspect=files
    )
    repo = RepoSource(url=str(repos / "hello"))

    async with worker(postgres_url, redis_url, make_runtime=findings_runtime, sandboxes=sandboxes):
        run_id = await submit(sessions, redis_url, load_spec("artifacts-findings.json"), repo)
        await wait_for_status(sessions, run_id, "waiting")
        await asyncio.wait_for(sandboxes.closed.wait(), 10)
        assert set(files.files) == {"findings.json"}
        gate = await pending_gate(sessions, run_id)
        assert [a.name for a in gate.run_artifacts] == ["findings.json"]

        await sandboxes.discard(run_id)  # the kept sandbox is lost
        sandboxes.closed.clear()
        await record_approval(sessions, run_id, "approve", GateDecision(decision="approve"))
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")
        await asyncio.wait_for(sandboxes.closed.wait(), 10)

    assert set(files.files) == {"findings.json", "report.md"}
    assert json.loads(files.files["findings.json"]) == {"findings": [{"id": "F1"}]}
    events = await list_run_events(sessions, run_id)
    calls = [e.payload["name"] for e in events if e.type == "tool_call" and e.node_id == "report"]
    assert calls == ["artifacts.list", "artifacts.read"]


async def test_a_run_with_a_sandbox_offers_the_scan_tools(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """A `scan.lint` tool node reaches the run's `scan` server and writes its report. The repo
    has nothing to lint, so no scanner is needed on the host."""
    repos, boxes = tmp_path / "repos", tmp_path / "sandboxes"
    make_repo(repos / "notes", {"README.md": "# Notes\n"})
    boxes.mkdir()
    spec = parse_spec(
        {
            "spec_version": "0",
            "id": "lint-only",
            "name": "Lint only",
            "root": {
                "type": "tool",
                "id": "lint",
                "tool": "scan.lint",
                "args": {"linters": "auto"},
                "writes": "lint.json",
            },
        }
    )
    sandboxes = FakeSandboxManager(local_root=repos, base_dir=boxes)

    async with worker(postgres_url, redis_url, sandboxes=sandboxes):
        run_id = await submit(sessions, redis_url, spec, RepoSource(url=str(repos / "notes")))
        await wait_for_status(sessions, run_id, "completed")

    [listed] = await list_run_artifacts(sessions, run_id)
    assert listed.name == "lint.json"
    events = await list_run_events(sessions, run_id)
    [written] = [e for e in events if e.type == "artifact_written"]
    assert written.node_id == "lint"
    stored = await get_run_artifact(sessions, run_id, "lint.json")
    assert stored is not None
    report = json.loads(stored[0].content)
    assert (report["scanner"], report["checks"], report["findings"]) == ("lint", [], [])


# Phase 12.2: writers' commits saved outside the sandbox.


def docker_or_skip() -> docker.DockerClient:
    try:
        client = docker.from_env()
        client.ping()
    except DockerException:
        pytest.skip("no Docker daemon")
    ensure_sandbox_image(client)
    return client


def commit_then(next_step: dict[str, Any]) -> WorkflowSpec:
    """`writer` commits NOTES.md on its branch, then `next_step` runs."""
    return parse_spec(
        {
            "spec_version": "0",
            "id": "commit-then",
            "name": "Commit, then go on",
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [
                    {
                        "type": "agent",
                        "id": "writer",
                        "role": "W",
                        "instructions": "Write NOTES.md and commit it.",
                        "tools": ["repo.write_file", "repo.commit"],
                    },
                    next_step,
                ],
            },
        }
    )


def notes_writer() -> Script:
    return [
        CallTool("repo.write_file", {"path": "NOTES.md", "content": "notes\n"}),
        CallTool("repo.commit", {"message": "Add NOTES.md"}),
        Message(text="committed"),
        ECHO_USAGE,
        Completed(),
    ]


def scripted(scripts: dict[str, Script]) -> RuntimeFactory:
    return lambda tools: FakeRuntime(dict(scripts), tools=tools)


def commit_later(origin: Path) -> None:
    """A new commit on the repo's default branch, as a teammate's push would make."""
    (origin / "LATER.md").write_text("later\n", encoding="utf-8")
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    identity = ["-c", "user.name=t", "-c", "user.email=t@e.invalid"]
    subprocess.run(["git", "add", "LATER.md"], cwd=origin, check=True, env=env)
    subprocess.run(["git", *identity, "commit", "-qm", "later"], cwd=origin, check=True, env=env)


def remove_sandbox(client: docker.DockerClient, run_id: UUID) -> None:
    """Remove the run's sandbox container and volume, as a host that lost them would."""
    for container in containers_of(client, run_id):
        container.remove(force=True)
    for volume in client.volumes.list(filters={"label": f"{RUN_LABEL}={run_id}"}):
        volume.remove(force=True)


async def test_done_when_a_killed_worker_s_run_resumes_with_its_writer_s_commit(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """Done when (12.2), first half: the worker is stopped after the writer committed and its
    step was checkpointed; the next one resumes on a fresh sandbox, which holds the commit."""
    client = docker_or_skip()
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    repo = RepoSource(url=str(repos / "hello"))
    spec = commit_then({"type": "agent", "id": "reviewer", "role": "R", "instructions": "Go."})
    checkpointer = InMemorySaver(serde=checkpoint_serde())
    first = scripted({"writer": notes_writer(), "reviewer": [Delay(30), ECHO_USAGE]})
    async with worker(
        postgres_url,
        redis_url,
        make_runtime=first,
        sandboxes=DockerSandboxManager(client, local_root=repos),
        checkpointer=checkpointer,
    ):
        run_id = await submit(sessions, redis_url, spec, repo)
        await wait_for_event(sessions, run_id, "node_started", "reviewer")

    # Saved outside the sandbox before the worker went: the bundle is in Postgres.
    branch = f"agent/{run_id}/writer"
    [stored] = await list_saved_branches(sessions, run_id)
    assert (stored.branch, stored.node_key, stored.kind, stored.commits) == (
        branch,
        "writer",
        "writer",
        1,
    )
    run_before = await get_run(sessions, run_id)
    assert run_before is not None and run_before.base_sha == stored.base_sha

    branch_log = BranchLog()
    sandboxes = RecordingSandboxes(
        DockerSandboxManager(client, local_root=repos), inspect=branch_log
    )
    async with worker(
        postgres_url,
        redis_url,
        make_runtime=scripted({}),
        sandboxes=sandboxes,
        checkpointer=checkpointer,
    ):
        await wait_for_status(sessions, run_id, "completed")
        await asyncio.wait_for(sandboxes.closed.wait(), 30)

    name, email = COMMIT_AUTHOR
    assert branch_log.branches == [branch]
    assert branch_log.commits == [f"{name} <{email}>|Add NOTES.md", "NOTES.md"]
    events = await list_run_events(sessions, run_id)
    [saved] = [e.payload for e in events if e.type == "branch_saved"]
    assert (saved["key"], saved["branch"], saved["head"]) == ("writer", branch, stored.head_sha)
    [restored] = [e for e in events if e.type == "branches_restored"]
    assert restored.payload == {"branches": [{"branch": branch, "head": stored.head_sha}]}
    assert [e.type for e in events].index("branches_restored") < [e.type for e in events].index(
        "run_resumed"
    )


async def test_done_when_a_waiting_run_whose_sandbox_was_removed_keeps_its_writer_s_commit(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """Done when (12.2), second half: the sandbox a run kept at its gate is removed, volume and
    all; once approved, the run goes on in a fresh sandbox that holds the writer's commit."""
    client = docker_or_skip()
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    repo = RepoSource(url=str(repos / "hello"))
    spec = commit_then({"type": "gate", "id": "approve", "title": "Go on?"})
    branch_log = BranchLog()
    sandboxes = RecordingSandboxes(
        DockerSandboxManager(client, local_root=repos), inspect=branch_log
    )
    async with worker(
        postgres_url,
        redis_url,
        make_runtime=scripted({"writer": notes_writer()}),
        sandboxes=sandboxes,
    ):
        run_id = await submit(sessions, redis_url, spec, repo)
        await wait_for_status(sessions, run_id, "waiting")
        await asyncio.to_thread(remove_sandbox, client, run_id)
        sandboxes.closed.clear()
        await record_approval(sessions, run_id, "approve", GateDecision(decision="approve"))
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")
        await asyncio.wait_for(sandboxes.closed.wait(), 30)

    name, email = COMMIT_AUTHOR
    assert branch_log.branches == [f"agent/{run_id}/writer"]
    assert branch_log.commits == [f"{name} <{email}>|Add NOTES.md", "NOTES.md"]


async def test_a_resumed_run_works_on_its_base_commit_after_the_branch_moved_on(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """12.2: the default branch gains a commit while the run is between workers; the resumed
    sandbox is cloned at the run's base commit, so its saved branch applies and its agents read
    the code the run started on."""
    repos = tmp_path / "repos"
    origin = repos / "hello"
    make_repo(origin)
    repo = RepoSource(url=str(origin))
    spec = commit_then({"type": "agent", "id": "reviewer", "role": "R", "instructions": "Go."})
    checkpointer = InMemorySaver(serde=checkpoint_serde())
    first = scripted({"writer": notes_writer(), "reviewer": [Delay(30), ECHO_USAGE]})
    async with worker(
        postgres_url,
        redis_url,
        make_runtime=first,
        sandboxes=FakeSandboxManager(local_root=repos),
        checkpointer=checkpointer,
    ):
        run_id = await submit(sessions, redis_url, spec, repo)
        await wait_for_event(sessions, run_id, "node_started", "reviewer")
    run_before = await get_run(sessions, run_id)
    assert run_before is not None and run_before.base_sha is not None
    await asyncio.to_thread(commit_later, origin)

    heads: list[str] = []

    async def head(box: Sandbox) -> None:
        heads.append((await box.exec(["git", "rev-parse", "HEAD"])).stdout.strip())

    branch_log = BranchLog()

    async def inspect(box: Sandbox) -> None:
        await head(box)
        await branch_log(box)

    sandboxes = RecordingSandboxes(FakeSandboxManager(local_root=repos), inspect=inspect)
    async with worker(
        postgres_url,
        redis_url,
        make_runtime=scripted({}),
        sandboxes=sandboxes,
        checkpointer=checkpointer,
    ):
        await wait_for_status(sessions, run_id, "completed")
        await asyncio.wait_for(sandboxes.closed.wait(), 30)

    assert heads == [run_before.base_sha]
    assert branch_log.branches == [f"agent/{run_id}/writer"]
    assert "NOTES.md" in branch_log.commits


# Phase 12.3: a failed, cancelled or expired run keeps its code.

SANDBOX_TTL_S = 24 * 60 * 60  # the platform's default `sandbox_ttl_s`


def sandbox_dirs(boxes: Path) -> list[str]:
    return sorted(p.name for p in boxes.iterdir())


@pytest.fixture
def boxes() -> Iterator[Path]:
    """Where the fake sandboxes go: a short path, as git on Windows cannot name a bundle's range
    from a sandbox nested deep in `tmp_path` ("Filename too long")."""
    path = Path(tempfile.mkdtemp(prefix="ag-"))
    yield path
    shutil.rmtree(path, onexc=_writable_then_retry)


def _writable_then_retry(func: Callable[[str], object], path: str, _: BaseException) -> None:
    """git marks its objects read-only, which Windows refuses to delete."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def kept_until(end: RunEvent) -> str:
    """The `sandbox_kept_until` an end event carries, checked to be its time plus the default
    time to live."""
    value = end.payload["sandbox_kept_until"]
    assert isinstance(value, str)
    assert datetime.fromisoformat(value) == end.created_at + timedelta(seconds=SANDBOX_TTL_S)
    return value


async def test_a_failed_run_keeps_its_sandbox_for_its_time_to_live(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    boxes: Path,
) -> None:
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    sandboxes = RecordingSandboxes(FakeSandboxManager(local_root=repos, base_dir=boxes))
    spec = commit_then({"type": "agent", "id": "reviewer", "role": "R", "instructions": "Go."})
    runtime = scripted({"writer": notes_writer(), "reviewer": [Failed(error="boom")]})
    async with worker(postgres_url, redis_url, make_runtime=runtime, sandboxes=sandboxes):
        run_id = await submit(sessions, redis_url, spec, RepoSource(url=str(repos / "hello")))
        await wait_for_status(sessions, run_id, "failed")
        await asyncio.wait_for(sandboxes.closed.wait(), 10)

    assert sandbox_dirs(boxes) == [f"agentic-sandbox-{run_id}"]
    summary = await get_run_summary(sessions, run_id)
    assert summary is not None and summary.finished_at is not None
    until = summary.sandbox.kept_until
    assert summary.sandbox.state == "kept" and until is not None
    assert until == summary.finished_at + timedelta(seconds=SANDBOX_TTL_S)
    events = await list_run_events(sessions, run_id)
    assert events[-1].type == "run_failed"
    assert kept_until(events[-1]) == until.isoformat()


async def test_a_cancelled_run_saves_its_writer_s_uncommitted_work(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    boxes: Path,
) -> None:
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    sandboxes = RecordingSandboxes(
        FakeSandboxManager(local_root=repos, base_dir=boxes), inspect=BranchLog()
    )
    spec = commit_then({"type": "agent", "id": "reviewer", "role": "R", "instructions": "Go."})
    editing: Script = [
        CallTool("repo.write_file", {"path": "DRAFT.md", "content": "draft\n"}),
        Delay(30),
        ECHO_USAGE,
        Completed(),
    ]
    runtime = scripted({"writer": editing})
    async with worker(postgres_url, redis_url, make_runtime=runtime, sandboxes=sandboxes):
        run_id = await submit(sessions, redis_url, spec, RepoSource(url=str(repos / "hello")))
        await wait_for_event(sessions, run_id, "tool_result", "writer")
        await request_cancel(sessions, run_id)
        await wait_for_status(sessions, run_id, "cancelled")
        await asyncio.wait_for(sandboxes.closed.wait(), 10)

    assert sandbox_dirs(boxes) == [f"agentic-sandbox-{run_id}"]
    [wip] = [b for b in await saved_changes(sessions, run_id) if b.kind == "wip"]
    assert (wip.branch, wip.node_key, wip.commits) == (f"wip/{run_id}/writer", "writer", 1)
    assert wip.changes is not None
    assert [(c.path, c.after) for c in wip.changes] == [("DRAFT.md", "draft\n")]
    # The writer's worktree and branch are as the run left them: nothing was committed there.
    assert not any(
        b.branch == f"agent/{run_id}/writer" for b in await saved_changes(sessions, run_id)
    )


async def test_a_kept_sandbox_is_removed_once_its_time_to_live_is_over(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    boxes: Path,
) -> None:
    """12.3: a workspace keeps failed runs' sandboxes for 1 s; the next sweep removes it, says so
    in the audit log, and the run reads `removed`."""
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    sandboxes = RecordingSandboxes(FakeSandboxManager(local_root=repos, base_dir=boxes))
    workspace_id = await new_workspace(sessions)
    await replace_policy_overrides(sessions, workspace_id, PolicyOverrides(sandbox_ttl_s=1))
    spec = commit_then({"type": "agent", "id": "reviewer", "role": "R", "instructions": "Go."})
    repo = RepoSource(url=str(repos / "hello"))
    runtime = scripted({"writer": notes_writer(), "reviewer": [Failed(error="boom")]})
    async with worker(
        postgres_url, redis_url, make_runtime=runtime, sandboxes=sandboxes, sandbox_sweep_s=0.2
    ):
        run_id = await create_run(sessions, spec, "go", repo, workspace_id=workspace_id)
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "failed")
        await asyncio.wait_for(sandboxes.closed.wait(), 10)
        await wait_until_empty(boxes)

    summary = await get_run_summary(sessions, run_id)
    assert summary is not None and summary.sandbox.state == "removed"
    assert summary.sandbox.removed_at is not None
    entries, _ = await list_audit_events(sessions, workspace_id, run_id=run_id)
    assert entries[0].action == "sandbox.removed"
    # The writer's commit outlives the sandbox.
    [saved] = await saved_changes(sessions, run_id)
    assert saved.changes is not None and [c.path for c in saved.changes] == ["NOTES.md"]


async def wait_for_sandbox(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, state: str
) -> None:
    async with asyncio.timeout(30):
        while True:
            summary = await get_run_summary(sessions, run_id)
            if summary is not None and summary.sandbox.state == state:
                return
            await asyncio.sleep(0.1)


def volumes_of(client: docker.DockerClient, run_id: UUID) -> list[str]:
    return [v.name for v in client.volumes.list(filters={"label": f"{RUN_LABEL}={run_id}"})]


async def test_done_when_a_failed_run_s_container_is_kept_then_swept_with_its_changes_saved(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """Done when (12.3), on Docker: a failed run's container and volume are kept, the run says
    until when, and once its time is over the sweep removes them; what its writer changed is
    still saved."""
    client = docker_or_skip()
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    spec = commit_then({"type": "agent", "id": "reviewer", "role": "R", "instructions": "Go."})
    runtime = scripted({"writer": notes_writer(), "reviewer": [Failed(error="boom")]})
    sandboxes = RecordingSandboxes(DockerSandboxManager(client, local_root=repos))
    async with worker(
        postgres_url, redis_url, make_runtime=runtime, sandboxes=sandboxes, sandbox_sweep_s=0.2
    ):
        run_id = await submit(sessions, redis_url, spec, RepoSource(url=str(repos / "hello")))
        await wait_for_status(sessions, run_id, "failed")
        await asyncio.wait_for(sandboxes.closed.wait(), 30)

        assert len(await asyncio.to_thread(containers_of, client, run_id)) == 1
        assert await asyncio.to_thread(volumes_of, client, run_id) == [f"agentic-sandbox-{run_id}"]
        summary = await get_run_summary(sessions, run_id)
        assert summary is not None and summary.sandbox.state == "kept"

        await set_run(sessions, run_id, sandbox_kept_until=func.now())
        await wait_for_sandbox(sessions, run_id, "removed")

    assert await asyncio.to_thread(containers_of, client, run_id) == []
    assert await asyncio.to_thread(volumes_of, client, run_id) == []
    [saved] = await saved_changes(sessions, run_id)
    assert saved.changes is not None
    assert [(c.path, c.status, c.after) for c in saved.changes] == [
        ("NOTES.md", "added", "notes\n")
    ]


async def test_a_starting_worker_spares_kept_sandboxes(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """12.3: the orphan sweep of a starting worker keeps the sandboxes of runs still within
    their time to live. Checked on what it is given, not on Docker: a real sweep would remove
    every other sandbox on this host."""
    kept = await create_run(sessions, two_step_spec(), "go")
    await set_run(
        sessions, kept, status="failed", sandbox_kept_until=func.now() + timedelta(hours=1)
    )
    swept = await create_run(sessions, two_step_spec(), "go")
    await set_run(
        sessions,
        swept,
        status="failed",
        sandbox_kept_until=func.now() - timedelta(hours=1),
        sandbox_removed_at=func.now(),
    )
    given: list[Collection[str]] = []

    def build(settings: WorkerSettings, keep: Collection[str] = frozenset()) -> SandboxManager:
        given.append(keep)
        return FakeSandboxManager()

    monkeypatch.setattr("agentic_worker.main.build_sandboxes", build)
    async with worker(postgres_url, redis_url, sandboxes=None):
        pass

    [keep] = given
    assert str(kept) in keep
    assert str(swept) not in keep
    await set_run(sessions, kept, sandbox_removed_at=func.now())  # out of later sweeps


# --- Jira (7.2) ---------------------------------------------------------------------------------

JIRA_COMMENT = "The limit lives in `gateway/limits.py`; per API key."


def test_the_engine_and_the_jira_server_agree_on_tool_names() -> None:
    assert JIRA_READ_TOOLS == JIRA_READ_TOOL_NAMES
    assert JIRA_WRITE_TOOLS == JIRA_WRITE_TOOL_NAMES


async def jira_workspace(
    sessions: async_sessionmaker[AsyncSession], atlassian: FakeAtlassian, master_key: Path
) -> UUID:
    """A workspace connected to the fake Atlassian, with project API picked on its first site."""
    workspace_id = await new_workspace(sessions)
    grant = await atlassian.exchange(FAKE_CODE)
    await put_jira_connection(
        sessions,
        LocalKeyProvider.from_file(master_key),
        workspace_id,
        grant.to_secret(),
        account="Ada Example",
        scopes=grant.scopes,
        sites=[JiraSiteRef(s.cloud_id, s.url, s.name) for s in FAKE_SITES],
    )
    await set_jira_site_enabled(sessions, workspace_id, "fake-cloud-labs", False)
    await set_jira_site_projects(
        sessions, workspace_id, "fake-cloud-acme", [JiraProjectRef("10001", "API", "Public API")]
    )
    return workspace_id


def answering_spec() -> WorkflowSpec:
    """The "Answer a Jira issue" flow without the repo: read, gate, post."""
    spec = build_jira_issue_answer_spec(JiraIssueAnswerParams())
    raw = spec.model_dump(mode="json", by_alias=True, exclude_none=True)
    raw["root"]["steps"][0]["tools"] = ["jira.getIssue", "jira.search"]
    return parse_spec(raw)


async def submit_jira_run(
    sessions: async_sessionmaker[AsyncSession], redis_url: str, workspace_id: UUID, input: str
) -> UUID:
    run_id = await create_run(sessions, answering_spec(), input, workspace_id=workspace_id)
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_run(redis, run_id)
    finally:
        await redis.aclose()
    return run_id


def jira_answerer(tools: ToolExecutor | None) -> AgentRuntime:
    return FakeRuntime(
        {
            "analyst": [
                CallTool("jira.getIssue", {"issue": "API-1"}),
                Message(text=JIRA_COMMENT),
                ECHO_USAGE,
            ]
        },
        tools=tools,
    )


async def test_done_when_an_agent_reads_an_issue_and_a_comment_is_posted(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, master_key: Path
) -> None:
    """Done when (7.2), on the fake Atlassian: the agent reads the issue through the `jira`
    server, the gate shows its comment, and approving posts it on the run's issue."""
    atlassian = FakeAtlassian("")
    workspace_id = await jira_workspace(sessions, atlassian, master_key)

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=jira_answerer,
        master_key_file=master_key,
        jira=atlassian,
        web_base_url="https://agentic.example",
    ):
        run_id = await submit_jira_run(sessions, redis_url, workspace_id, "API-1")
        await wait_for_status(sessions, run_id, "waiting")
        assert atlassian.posted == []

        await record_approval(sessions, run_id, "approve_comment", GateDecision(decision="approve"))
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")

    events = await list_run_events(sessions, run_id)
    read = next(e for e in events if e.type == "tool_result" and e.node_id == "analyst")
    assert "Rate limit the public endpoints" in json.dumps(read.payload)
    waiting = next(e for e in events if e.type == "gate_waiting")
    assert waiting.payload is not None and waiting.payload["artifact"] == JIRA_COMMENT
    [posted] = atlassian.posted
    assert (posted.cloud_id, posted.key) == ("fake-cloud-acme", "API-1")
    assert posted.body == (
        f"{JIRA_COMMENT}\n\n_Posted by agentic-dev run "
        f"[{str(run_id)[:8]}](https://agentic.example/runs/{run_id})_"
    )
    for token in (g.access_token.get_secret_value() for g in atlassian.issued):
        assert token not in json.dumps([e.payload for e in events])


async def test_an_issue_outside_the_picked_projects_is_refused_to_the_agent(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, master_key: Path
) -> None:
    atlassian = FakeAtlassian("")
    workspace_id = await jira_workspace(sessions, atlassian, master_key)

    def reader(tools: ToolExecutor | None) -> AgentRuntime:
        return FakeRuntime(
            {
                "analyst": [
                    CallTool("jira.getIssue", {"issue": "OPS-1"}),
                    Message(text="no"),
                    ECHO_USAGE,
                ]
            },
            tools=tools,
        )

    async with worker(
        postgres_url, redis_url, make_runtime=reader, master_key_file=master_key, jira=atlassian
    ):
        run_id = await submit_jira_run(sessions, redis_url, workspace_id, "OPS-1")
        await wait_for_status(sessions, run_id, "waiting")

    events = await list_run_events(sessions, run_id)
    result = next(e for e in events if e.type == "tool_result" and e.node_id == "analyst")
    assert result.payload is not None and result.payload["is_error"] is True
    assert "project_not_allowed" in json.dumps(result.payload)


async def test_a_jira_run_without_a_connection_fails_before_it_starts(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, master_key: Path
) -> None:
    workspace_id = await new_workspace(sessions)

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=jira_answerer,
        master_key_file=master_key,
        jira=FakeAtlassian(""),
    ):
        run_id = await submit_jira_run(sessions, redis_url, workspace_id, "API-1")
        await wait_for_status(sessions, run_id, "failed")

    [*_, failed] = await list_run_events(sessions, run_id)
    assert failed.payload == {"error": "jira_not_connected: the workspace has no Jira connection"}


def test_the_fake_atlassian_is_refused_in_production() -> None:
    from agentic_worker.main import ConfigError, build_jira

    settings = WorkerSettings.model_validate({"jira": "fake", "env": "production"})

    with pytest.raises(ConfigError, match="AGENTIC_JIRA=fake"):
        build_jira(settings)


# --- Build from a Jira issue (7.5, AC-5) ---------------------------------------------------------

SDD_FOLDER = "specs/API-1-rate-limit-the-public-endpoints"
SDD_SPEC = (
    "# Feature specification: Rate limit the public endpoints\n\nAPI-1\n\n## Requirements\n\n"
    "- FR-001 The system shall answer 429 past 100 requests a minute per client.\n\n"
    "## Open questions\n\n[NEEDS CLARIFICATION: per API key or per IP?]"
)
SDD_QUESTIONS = "The specification has open questions:\n\n1. Per API key or per IP? (FR-001)"
SDD_ANSWERED = (
    "# Feature specification: Rate limit the public endpoints\n\nAPI-1\n\n## Requirements\n\n"
    "- FR-001 The system shall answer 429 past 100 requests a minute per API key."
)
SPEC_WRITER = "Product engineer writing a specification"


class ByRole:
    """A fake runtime that answers each agent by its role: the reviewer and the synthesizer read
    the integration branch, so they call as the orchestrator, as its lead does (6.9)."""

    def __init__(self, scripts: Mapping[str, Script], tools: ToolExecutor | None) -> None:
        self._scripts, self._tools = scripts, tools

    def start(self, request: AgentRequest) -> AgentRun:
        script = self._scripts[request.role]
        if request.role == SPEC_WRITER and request.input.startswith("The team answered"):
            # After the wait (7.9) the spec writer is told the team answered: it rewrites the spec.
            script = [Message(text=SDD_ANSWERED), ECHO_USAGE]
        return FakeRuntime({request.node_id: script}, tools=self._tools).start(request)


def sdd_team(tools: ToolExecutor | None, limit: int = 100, asks: bool = False) -> AgentRuntime:
    """Every agent of the SDD template, scripted by role: one engineer task writes and commits
    `LIMIT = <limit>`. With `asks`, the first specification has an open question: the
    run asks the team and waits (7.9); without, it has none."""
    plan = {
        "tasks": [{"id": "limits", "title": "Rate limit", "instructions": "Do T001."}],
        "reason": "One task.",
    }
    verdict = {"verdict": "ok", "feedback": "FR-001 is met and tested."}
    write: dict[str, JsonValue] = {"path": "gateway/limits.py", "content": f"LIMIT = {limit}\n"}
    return ByRole(
        {
            SPEC_WRITER: [Message(text=SDD_SPEC if asks else SDD_ANSWERED), ECHO_USAGE],
            "Product engineer asking the team": [Message(text=SDD_QUESTIONS), ECHO_USAGE],
            "Software architect": [Message(text="# Implementation plan: Rate limit"), ECHO_USAGE],
            "Tech lead writing tasks": [
                Message(text="# Tasks\n\n- [ ] T001 Add gateway/limits.py (FR-001)"),
                ECHO_USAGE,
            ],
            "Lead engineer": [Message(text=json.dumps(plan)), ECHO_USAGE],
            "Software engineer": [
                CallTool("repo.write_file", write),
                CallTool("repo.commit", {"message": "Rate limit the public endpoints"}),
                Message(text="Did T001: gateway/limits.py."),
                ECHO_USAGE,
                Completed(),
            ],
            "Release writer": [Message(text="API-1: rate limit the public endpoints."), ECHO_USAGE],
            "Senior reviewer": [Message(text=json.dumps(verdict)), ECHO_USAGE],
        },
        tools,
    )


async def wait_for_gate(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, gate_id: str
) -> None:
    """Until the run waits at `gate_id`."""
    for _ in range(600):
        events = await list_run_events(sessions, run_id)
        if any(e.type == "gate_waiting" and e.node_id == gate_id for e in events):
            await wait_for_status(sessions, run_id, "waiting")
            return
        ended = [e for e in events if e.type in {"run_failed", "run_completed", "run_cancelled"}]
        failed = [e.payload for e in events if e.type == "node_failed"]
        assert not ended, f"the run ended before {gate_id}: {failed}"
        await asyncio.sleep(0.1)
    raise AssertionError(f"the run never waited at {gate_id}")


async def test_done_when_an_issue_gets_its_spec_plan_and_pr_links(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    master_key: Path,
) -> None:
    """AC-5 on fakes: a run of "Build from a Jira issue" on API-1 writes the spec, posts its open
    question after its gate, plans, builds on the integration branch, commits the Spec Kit files
    there, and after the last gate opens one pull request, comments on the issue with links to
    the pull request and the files in it, and moves the issue."""
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    remote = bare_remote(repos / "hello", tmp_path / "remote.git")
    github = FakeGithub(GITHUB_TOKEN)
    sandboxes = MirroredSandboxes(
        FakeSandboxManager(local_root=repos), {GITHUB_URL: str(repos / "hello")}
    )
    atlassian = FakeAtlassian("")
    workspace_id = await jira_workspace(sessions, atlassian, master_key)
    await put_github_connection(sessions, workspace_id, 42, "acme")

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=lambda tools: sdd_team(tools, asks=True),
        sandboxes=sandboxes,
        github=github,
        github_remote=lambda _full_name: remote,
        master_key_file=master_key,
        jira=atlassian,
        web_base_url="https://agentic.example",
    ):
        run_id = await create_run(
            sessions,
            build_sdd_spec(SddParams(move_to="In Progress")),
            "API-1",
            RepoSource(url=GITHUB_URL),
            workspace_id=workspace_id,
            jira_issue={
                "cloud_id": "fake-cloud-acme",
                "site": "acme.atlassian.net",
                "key": "API-1",
                "url": "https://acme.atlassian.net/browse/API-1",
            },
        )
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
            for gate in ("approve_spec", "post_questions"):
                await wait_for_gate(sessions, run_id, gate)
                await record_approval(sessions, run_id, gate, GateDecision(decision="approve"))
                await enqueue_run(redis, run_id)
            # Lessons rule 9: the question is posted and the run holds; nothing is built.
            await wait_for_gate(sessions, run_id, "wait_for_answers")
            assert len(atlassian.posted) == 1 and github.opened == []
            started = {e.node_id for e in await list_run_events(sessions, run_id)}
            assert "tasker" not in started and "implement" not in started
            # The platform's own comment is not an answer; someone else's is (Check now's path).
            keys = LocalKeyProvider.from_file(master_key)
            [waiting] = [w for w in await waiting_runs(sessions) if w.run_id == run_id]
            assert not await check_and_answer(sessions, keys, atlassian, redis, waiting)
            atlassian.reply("fake-cloud-acme", "API-1", "Per API key.")
            assert await check_and_answer(sessions, keys, atlassian, redis, waiting)
            for gate in ("approve_spec", "approve_pr"):
                await wait_for_gate(sessions, run_id, gate)
                if gate == "approve_pr":
                    assert github.opened == [] and len(atlassian.posted) == 1
                await record_approval(sessions, run_id, gate, GateDecision(decision="approve"))
                await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")

    branch = f"agent/{run_id}/implement"
    files = remote_files(tmp_path / "remote.git", branch)
    assert "gateway/limits.py" in files
    assert {f"{SDD_FOLDER}/{name}" for name in ("spec.md", "plan.md", "tasks.md")} <= set(files)
    [pull] = github.opened
    assert pull["title"] == "API-1: rate limit the public endpoints."  # the writer's title (13.13)
    pr_url = "https://github.com/acme/hello/pull/1"
    asked, linked = atlassian.posted
    assert asked.key == "API-1" and asked.body.startswith(SDD_QUESTIONS)
    assert linked.body.startswith("A pull request for this issue is open for review.")
    assert f"- Pull request: {pr_url}" in linked.body
    assert linked.body.count(f"{pr_url}/files#diff-") == 3
    assert [(m.key, m.transition_id) for m in atlassian.moved] == [("API-1", "11")]
    events = await list_run_events(sessions, run_id)
    stored = await get_run(sessions, run_id)
    assert stored is not None and stored.jira_brief is not None
    assert stored.jira_brief["key"] == "API-1"
    waiting = next(e for e in events if e.type == "gate_waiting" and e.node_id == "approve_pr")
    changes = cast(list[dict[str, Any]], (waiting.payload or {})["changes"])
    shown = {c["path"] for c in changes}
    assert {"gateway/limits.py", f"{SDD_FOLDER}/spec.md"} <= shown


async def test_a_comment_at_the_spec_gate_sends_the_spec_back_and_the_revision_is_built(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    master_key: Path,
) -> None:
    """Phase 7.8 on fakes: the spec gate takes a request for changes (stored per pass), the run
    comes back to the same gate, and the revised spec is approved and built."""
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    remote = bare_remote(repos / "hello", tmp_path / "remote.git")
    github = FakeGithub(GITHUB_TOKEN)
    sandboxes = MirroredSandboxes(
        FakeSandboxManager(local_root=repos), {GITHUB_URL: str(repos / "hello")}
    )
    atlassian = FakeAtlassian("")
    workspace_id = await jira_workspace(sessions, atlassian, master_key)
    await put_github_connection(sessions, workspace_id, 42, "acme")
    ask = GateComment(item="plan.md", text="List the risks of the rate limit.")

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=sdd_team,
        sandboxes=sandboxes,
        github=github,
        github_remote=lambda _full_name: remote,
        master_key_file=master_key,
        jira=atlassian,
        web_base_url="https://agentic.example",
    ):
        run_id = await create_run(
            sessions,
            build_sdd_spec(SddParams()),
            "API-1",
            RepoSource(url=GITHUB_URL),
            workspace_id=workspace_id,
            jira_issue={
                "cloud_id": "fake-cloud-acme",
                "site": "acme.atlassian.net",
                "key": "API-1",
                "url": "https://acme.atlassian.net/browse/API-1",
            },
        )
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
            decisions = [
                ("approve_spec", GateDecision(decision="changes", comments=[ask])),
                ("approve_spec", GateDecision(decision="approve")),
                ("approve_pr", GateDecision(decision="approve")),
            ]
            for gate, decision in decisions:
                await wait_for_gate(sessions, run_id, gate)
                await record_approval(sessions, run_id, gate, decision)
                await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")

    events = await list_run_events(sessions, run_id)
    waits = [e for e in events if e.type == "gate_waiting" and e.node_id == "approve_spec"]
    assert len(waits) == 2 and waits[0].payload["on_changes"] == 2
    decided = [e for e in events if e.type == "gate_decided" and e.node_id == "approve_spec"]
    assert [e.payload["decision"] for e in decided] == ["changes", "approve"]
    assert decided[0].payload["comments"] == [ask.model_dump()]
    written = [e for e in events if e.type == "artifact_written" and e.node_id == "approve_spec"]
    assert [e.payload["name"] for e in written] == ["changes.md"]
    assert "gateway/limits.py" in remote_files(tmp_path / "remote.git", f"agent/{run_id}/implement")
    [pull] = github.opened
    assert pull["title"] == "API-1: rate limit the public endpoints."  # the writer's title (13.13)


async def sdd_waiting_for_answers(
    sessions: async_sessionmaker[AsyncSession],
    redis_url: str,
    tmp_path: Path,
    master_key: Path,
    postgres_url: str,
) -> tuple[UUID, UUID, FakeAtlassian, FakeGithub]:
    """An SDD run on API-1 asked its question and waits for the answer, its worker stopped (the
    state a restart finds): the run's id, its workspace's, the fake Jira and the fake GitHub."""
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    remote = bare_remote(repos / "hello", tmp_path / "remote.git")
    github = FakeGithub(GITHUB_TOKEN)
    sandboxes = MirroredSandboxes(
        FakeSandboxManager(local_root=repos), {GITHUB_URL: str(repos / "hello")}
    )
    atlassian = FakeAtlassian("")
    workspace_id = await jira_workspace(sessions, atlassian, master_key)
    await put_github_connection(sessions, workspace_id, 42, "acme")
    run_id = await create_run(
        sessions,
        build_sdd_spec(SddParams()),
        "API-1",
        RepoSource(url=GITHUB_URL),
        workspace_id=workspace_id,
        jira_issue={
            "cloud_id": "fake-cloud-acme",
            "site": "acme.atlassian.net",
            "key": "API-1",
            "url": "https://acme.atlassian.net/browse/API-1",
        },
    )
    async with worker(
        postgres_url,
        redis_url,
        make_runtime=lambda tools: sdd_team(tools, asks=True),
        sandboxes=sandboxes,
        github=github,
        github_remote=lambda _full_name: remote,
        master_key_file=master_key,
        jira=atlassian,
        web_base_url="https://agentic.example",
    ):
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
            for gate in ("approve_spec", "post_questions"):
                await wait_for_gate(sessions, run_id, gate)
                await record_approval(sessions, run_id, gate, GateDecision(decision="approve"))
                await enqueue_run(redis, run_id)
            await wait_for_gate(sessions, run_id, "wait_for_answers")
        finally:
            await redis.aclose()
    return run_id, workspace_id, atlassian, github


async def test_a_restart_in_the_middle_of_the_wait_still_waits_and_an_answer_still_resumes(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    master_key: Path,
) -> None:
    """Phase 7.9: the worker that held the run is gone; a new one finds it waiting, builds
    nothing, and goes on at the spec gate once the answer is there."""
    run_id, _, atlassian, github = await sdd_waiting_for_answers(
        sessions, redis_url, tmp_path, master_key, postgres_url
    )
    repos = tmp_path / "repos"
    remote = tmp_path / "remote.git"
    sandboxes = MirroredSandboxes(
        FakeSandboxManager(local_root=repos), {GITHUB_URL: str(repos / "hello")}
    )

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=lambda tools: sdd_team(tools, asks=True),
        sandboxes=sandboxes,
        github=github,
        github_remote=lambda _full_name: str(remote),
        master_key_file=master_key,
        jira=atlassian,
        web_base_url="https://agentic.example",
    ):
        await asyncio.sleep(1)  # a new worker is up; it has nothing to claim
        assert (await get_run(sessions, run_id)).status == "waiting"  # type: ignore[union-attr]
        assert len(atlassian.posted) == 1 and github.opened == []
        [waiting] = [w for w in await waiting_runs(sessions) if w.run_id == run_id]
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            atlassian.reply("fake-cloud-acme", "API-1", "Per API key.")
            keys = LocalKeyProvider.from_file(master_key)
            assert await check_and_answer(sessions, keys, atlassian, redis, waiting)
            await wait_for_gate(sessions, run_id, "approve_spec")  # the rewritten spec's gate
        finally:
            await redis.aclose()

    events = await list_run_events(sessions, run_id)
    assert [e.node_id for e in events if e.type == "gate_waiting"][-3:] == [
        "post_questions",
        "wait_for_answers",
        "approve_spec",
    ]
    assert "tasker" not in {e.node_id for e in events}


async def test_an_unanswered_wait_expires_and_builds_nothing(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    master_key: Path,
) -> None:
    """Phase 7.9: past its time to live the wait ends the run as "Waiting for answers expired";
    it never goes on to build."""
    run_id, _, atlassian, github = await sdd_waiting_for_answers(
        sessions, redis_url, tmp_path, master_key, postgres_url
    )
    async with sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id == run_id)
            .values(gate_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    repos = tmp_path / "repos"
    sandboxes = MirroredSandboxes(
        FakeSandboxManager(local_root=repos), {GITHUB_URL: str(repos / "hello")}
    )

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=lambda tools: sdd_team(tools, asks=True),
        sandboxes=sandboxes,
        github=github,
        github_remote=lambda _full_name: str(tmp_path / "remote.git"),
        master_key_file=master_key,
        jira=atlassian,
    ):
        assert run_id in await expire_gates(sessions)
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "cancelled")

    events = await list_run_events(sessions, run_id)
    cancelled = next(e for e in events if e.type == "run_cancelled")
    assert (cancelled.payload["reason"], cancelled.payload["expired"]) == (
        ANSWERS_EXPIRED_REASON,
        True,
    )
    assert "tasker" not in {e.node_id for e in events} and github.opened == []


# --- Build from a spec file (7.7) ----------------------------------------------------------------

SPEC_FILE_TEXT = (
    "# Rate limit the public endpoints\n\nClients that send too many requests slow everyone "
    "down.\n\n## Acceptance\n\n- A client past 100 requests a minute gets 429.\n"
)
SPEC_FILE_FOLDER = "specs/rate-limit-the-public-endpoints"


class RecordingByRole(ByRole):
    """`ByRole`, keeping each agent's request."""

    def __init__(self, scripts: Mapping[str, Script], tools: ToolExecutor | None) -> None:
        super().__init__(scripts, tools)
        self.requests: dict[str, AgentRequest] = {}

    def start(self, request: AgentRequest) -> AgentRun:
        self.requests[request.node_id] = request
        return super().start(request)


@pytest.mark.parametrize("checks", [False, True])
async def test_done_when_a_spec_file_run_opens_a_pr(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    master_key: Path,
    checks: bool,
) -> None:
    """7.7's "Done when" on fakes: a run of "Build from a spec file" given an uploaded spec, in a
    workspace with no Jira connection, writes `spec-input.md` before its first step, tells every
    agent the file, and after its two gates opens one pull request holding the change and the
    Spec Kit files under `specs/<slug of the file's title>/`. Nothing is sent to Jira."""
    repos = tmp_path / "repos"
    make_repo(repos / "hello")
    remote = bare_remote(repos / "hello", tmp_path / "remote.git")
    github = FakeGithub(GITHUB_TOKEN)
    sandboxes = MirroredSandboxes(
        FakeSandboxManager(local_root=repos), {GITHUB_URL: str(repos / "hello")}
    )
    atlassian = FakeAtlassian("")
    workspace_id = await new_workspace(sessions)  # no Jira connection
    await put_github_connection(sessions, workspace_id, 42, "acme")
    teams: list[RecordingByRole] = []

    def team(tools: ToolExecutor | None) -> AgentRuntime:
        scripts = cast(ByRole, sdd_team(tools))._scripts  # pyright: ignore[reportPrivateUsage]
        recording = RecordingByRole(scripts, tools)
        teams.append(recording)
        return recording

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=team,
        sandboxes=sandboxes,
        github=github,
        github_remote=lambda _full_name: remote,
        master_key_file=master_key,
        jira=atlassian,
    ):
        run_id = await create_run(
            sessions,
            build_sdd_file_spec(SddFileParams(checks=checks)),
            "rate-limits.md",
            RepoSource(url=GITHUB_URL),
            workspace_id=workspace_id,
            spec_file={
                "source": "upload",
                "name": "rate-limits.md",
                "path": None,
                "ref": None,
                "size": len(SPEC_FILE_TEXT.encode()),
                "sha256": "-",
                "text": SPEC_FILE_TEXT,
            },
        )
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
            for gate in ("approve_spec", *(("checks",) if checks else ()), "approve_pr"):
                await wait_for_gate(sessions, run_id, gate)
                await record_approval(sessions, run_id, gate, GateDecision(decision="approve"))
                await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")

    branch = f"agent/{run_id}/implement"
    files = remote_files(tmp_path / "remote.git", branch)
    assert "gateway/limits.py" in files
    folder = {f"{SPEC_FILE_FOLDER}/{name}" for name in ("spec.md", "plan.md", "tasks.md")}
    assert folder <= set(files)
    [pull] = github.opened
    assert pull["title"] == "API-1: rate limit the public endpoints."  # the writer's title (13.13)
    assert atlassian.posted == [] and atlassian.moved == []
    found = await get_run_artifact(sessions, run_id, "spec-input.md")
    assert found is not None
    artifact, _ = found
    assert (artifact.version, artifact.node_id, artifact.content) == (1, "$input", SPEC_FILE_TEXT)
    events = await list_run_events(sessions, run_id)
    # With `checks` (13.4) the gate sits in the review loop with an evidence pack: on a fake
    # sandbox the jobs cannot run, which is an `error` that reaches the person, never a send-back.
    pr_gate = next(e for e in events if e.type == "gate_waiting" and e.node_id == "approve_pr")
    assert ("evidence" in pr_gate.payload) is checks
    assert not [e for e in events if e.payload.get("source") == "checks"]
    first_node = next(i for i, e in enumerate(events) if e.type == "node_started")
    seeded = [i for i, e in enumerate(events) if (e.payload or {}).get("source") == "input"]
    assert len(seeded) == 1 and seeded[0] < first_node
    requests = {k: v for t in teams for k, v in t.requests.items()}
    assert requests["spec_writer"].input == SPEC_FILE_TEXT
    for request in requests.values():
        if request.node_id == "repo_profile":  # the profiler (9.1) is not a step of the flow
            continue
        context = request.context or ""
        assert "`rate-limits.md`, which they uploaded" in context, request.node_id
        assert "<spec-file>" in context and "<request>" not in context, request.node_id


# Circuit breakers (13.7)

BREAKER_READ = "repo.read_file"


def breaker_spec() -> WorkflowSpec:
    """`a`, then `b`, an agent that reads a file; no sandbox is opened for it (a stand-in
    executor answers its tool calls)."""
    return parse_spec(
        {
            "spec_version": "0",
            "id": "breakers",
            "name": "Breakers",
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [
                    {"type": "agent", "id": "a", "role": "A", "instructions": "Go."},
                    {
                        "type": "agent",
                        "id": "b",
                        "role": "B",
                        "instructions": "Read the file.",
                        "tools": [BREAKER_READ],
                    },
                ],
            },
        }
    )


class TripsThenFinishes:
    """An agent runtime whose `b` repeats a failing call the first time it runs and answers the
    next time. It records every request."""

    def __init__(self) -> None:
        missing = ScriptedToolExecutor(
            {BREAKER_READ: ToolOutput(text="no such file", is_error=True)}
        )
        usage = Usage(model="m", input_tokens=1, output_tokens=1, estimated_usd=0.0)
        calls: list[Step] = [CallTool(BREAKER_READ, {"path": "gone.md"}) for _ in range(6)]
        self._trips = FakeRuntime({"b": [*calls, usage]}, tools=missing)
        self._fine = FakeRuntime({"b": [Message(text="it is gone"), usage]}, tools=missing)
        self.requests: list[AgentRequest] = []

    def start(self, request: AgentRequest) -> AgentRun:
        self.requests.append(request)
        asked = [r for r in self.requests if r.node_id == "b"]
        return (self._trips if request.node_id == "b" and len(asked) == 1 else self._fine).start(
            request
        )


async def breaker_pause(sessions: async_sessionmaker[AsyncSession], redis_url: str) -> UUID:
    run_id = await submit(sessions, redis_url, breaker_spec())
    await wait_for_status(sessions, run_id, "waiting")
    return run_id


async def decide(
    sessions: async_sessionmaker[AsyncSession],
    redis_url: str,
    run_id: UUID,
    decision: GateDecision,
) -> None:
    """Record `decision` for the pause at `b` and queue the run, as the API does."""
    await record_approval(sessions, run_id, "b", decision)
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_run(redis, run_id)
    finally:
        await redis.aclose()


async def waiting_at_b(sessions: async_sessionmaker[AsyncSession], run_id: UUID) -> bool:
    run = await get_run(sessions, run_id)
    return run is not None and run.status == "waiting"


async def test_done_when_a_run_repeating_a_failing_call_is_paused_and_goes_on_when_resumed(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    runtime = TripsThenFinishes()
    async with worker(postgres_url, redis_url, runtime=runtime):
        run_id = await breaker_pause(sessions, redis_url)

        summary = await get_run_summary(sessions, run_id)
        assert summary is not None
        assert summary.waiting_gate is not None
        assert summary.waiting_gate["node_id"] == "b"
        assert summary.waiting_gate["breaker"] == "repeat"
        assert summary.breaker_trips == 1
        assert summary.times.waiting_since is not None  # waiting time, not active time
        pending = await pending_gate(sessions, run_id)
        assert pending.breaker is not None and pending.breaker["trigger"] == "errors"
        assert pending.breaker["details"] == {
            "tool": BREAKER_READ,
            "arguments": {"path": "gone.md"},
            "error": "no such file",
        }

        await decide(sessions, redis_url, run_id, GateDecision(decision="approve"))
        await wait_for_status(sessions, run_id, "completed")

    events = await list_run_events(sessions, run_id)
    decided = [e for e in events if e.type == "gate_decided"]
    assert [(e.node_id, e.payload["decision"], e.payload["source"]) for e in decided] == [
        ("b", "approve", "breaker")
    ]
    # `a` was not run again, and `b` was told why it had been paused.
    assert [r.node_id for r in runtime.requests] == ["a", "b", "b"]
    assert "# Paused before" in (runtime.requests[2].context or "")
    assert "# Paused before" not in (runtime.requests[1].context or "")
    assert runtime.requests[2].input == runtime.requests[1].input
    entries, _ = await list_audit_events(sessions, DEFAULT_WORKSPACE_ID, run_id=run_id)
    actions = [e.action for e in entries]
    assert "breaker.tripped" in actions and "breaker.resumed" in actions
    done = await get_run_summary(sessions, run_id)
    assert done is not None and done.waiting_gate is None and done.times.waiting_ms > 0


async def test_cancelling_a_breaker_pause_ends_the_run_and_keeps_its_reason(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    runtime = TripsThenFinishes()
    async with worker(postgres_url, redis_url, runtime=runtime):
        run_id = await breaker_pause(sessions, redis_url)
        await decide(sessions, redis_url, run_id, GateDecision(decision="reject"))
        await wait_for_status(sessions, run_id, "cancelled")

    events = await list_run_events(sessions, run_id)
    assert events[-1].type == "run_cancelled"
    assert events[-1].payload["reason"] == "Cancelled after a circuit breaker"
    assert [r.node_id for r in runtime.requests] == ["a", "b"]
    entries, _ = await list_audit_events(sessions, DEFAULT_WORKSPACE_ID, run_id=run_id)
    assert "breaker.cancelled" in [e.action for e in entries]


async def test_a_breaker_pause_takes_only_resume_and_cancel(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url, runtime=TripsThenFinishes()):
        run_id = await breaker_pause(sessions, redis_url)

        with pytest.raises(InvalidBreakerDecisionError):
            await record_approval(
                sessions,
                run_id,
                "b",
                GateDecision(decision="changes", comments=[GateComment(item="x", text="no")]),
            )
        with pytest.raises(InvalidBreakerDecisionError):
            await record_approval(
                sessions,
                run_id,
                "b",
                GateDecision(
                    decision="approve", edits=[FileEdit(node_id="b", path="a.md", content="x")]
                ),
            )
        # Nothing was recorded: the run still waits and a plain Resume works.
        assert await waiting_at_b(sessions, run_id)
        await decide(sessions, redis_url, run_id, GateDecision(decision="approve"))
        await wait_for_status(sessions, run_id, "completed")


async def test_a_pause_nobody_answers_expires_with_its_own_reason(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    async with worker(postgres_url, redis_url, runtime=TripsThenFinishes(), gate_sweep_s=0.2):
        run_id = await submit_limited(sessions, redis_url, breaker_spec(), approval_ttl_s=1)
        await wait_for_status(sessions, run_id, "cancelled")

    events = await list_run_events(sessions, run_id)
    waiting = next(e for e in events if e.type == "gate_waiting")
    assert (waiting.payload["breaker"], waiting.payload["ttl_s"]) == ("repeat", 1)
    assert events[-1].payload == {"reason": "Breaker pause expired", "expired": True}
    summary = await get_run_summary(sessions, run_id)
    assert summary is not None
    entries, _ = await list_audit_events(sessions, summary.workspace_id, run_id=run_id)
    assert "breaker.expired" in [e.action for e in entries]


async def test_a_worker_restart_leaves_a_paused_run_waiting(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    runtime = TripsThenFinishes()
    async with worker(postgres_url, redis_url, runtime=runtime):
        run_id = await breaker_pause(sessions, redis_url)
    before = len(await list_run_events(sessions, run_id))

    async with worker(postgres_url, redis_url, runtime=runtime):
        await asyncio.sleep(0.5)
        assert await waiting_at_b(sessions, run_id)
        assert len(await list_run_events(sessions, run_id)) == before
        await decide(sessions, redis_url, run_id, GateDecision(decision="approve"))
        await wait_for_status(sessions, run_id, "completed")

    events = await list_run_events(sessions, run_id)
    assert len([e for e in events if e.type == "breaker_tripped"]) == 1


async def test_a_run_s_frozen_cost_baselines_reach_its_cost_breaker(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str
) -> None:
    """13.7: the worker hands the engine the baselines stored on the run, so a step that costs
    far more than its node usually does is paused."""
    runtime = FakeRuntime(
        {"a": [Usage(model="m", input_tokens=1, output_tokens=1, estimated_usd=0.9), ECHO_USAGE]}
    )
    run_id = await create_run(sessions, breaker_spec(), "go")
    await set_run(sessions, run_id, cost_baselines={"a": {"mean_usd": 0.1, "runs": 7}})

    async with worker(postgres_url, redis_url, runtime=runtime):
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "waiting")

    events = await list_run_events(sessions, run_id)
    [trip] = [e for e in events if e.type == "breaker_tripped"]
    assert (trip.node_id, trip.payload["breaker"]) == ("a", "cost")
    assert trip.payload["threshold"] == 0.6


# --- The repo profile (9.1) ------------------------------------------------------------------


async def test_done_when_a_second_run_at_the_same_commit_reuses_the_profile_an_agent_reads(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    """Done when (9.1): the first run builds the profile and summarises it; the second, at the
    same commit, reuses it with no model call; an agent that calls `repo.profile` gets both."""
    repos, boxes = tmp_path / "repos", tmp_path / "sandboxes"
    make_repo(
        repos / "hello", {"pyproject.toml": "[project]\nname = 'hello'\n", "app.py": "x = 1\n"}
    )
    boxes.mkdir()
    spec = parse_spec(
        {
            "spec_version": "0",
            "id": "profile-reader",
            "name": "Profile reader",
            "root": {
                "type": "agent",
                "id": "explorer",
                "role": "Explorer",
                "instructions": "Learn the repository.",
                "tools": ["repo.profile"],
            },
        }
    )
    priced = Usage(
        model="claude-haiku-5-5", input_tokens=500, output_tokens=40, estimated_usd=0.002
    )
    scripts: dict[str, Script] = {
        "repo_profile": [Message(text="A tiny Python repo."), priced, Completed()],
        "explorer": [CallTool("repo.profile"), Message(text="Read it."), ECHO_USAGE, Completed()],
    }
    repo = RepoSource(url=str(repos / "hello"))

    async with worker(
        postgres_url,
        redis_url,
        make_runtime=scripted(scripts),
        sandboxes=FakeSandboxManager(local_root=repos, base_dir=boxes),
    ):
        first = await submit(sessions, redis_url, spec, repo)
        await wait_for_status(sessions, first, "completed")
        second = await submit(sessions, redis_url, spec, repo)
        await wait_for_status(sessions, second, "completed")

    one, two = await list_run_events(sessions, first), await list_run_events(sessions, second)
    # The summary's usage, then the profile, then the graph: all before the first step.
    assert [e.type for e in one][:3] == ["usage", "repo_profile", "run_started"]
    assert [e.seq for e in one] == list(range(1, len(one) + 1))
    [built] = [e.payload for e in one if e.type == "repo_profile"]
    assert (built["status"], built["summary"]) == ("built", "ok")
    [reused] = [e.payload for e in two if e.type == "repo_profile"]
    assert (reused["status"], reused["summary"]) == ("reused", "ok")
    assert reused["built_by_run_id"] == str(first) and reused["sha"] == built["sha"]
    assert not [e for e in two if e.type == "usage" and e.node_id is None]
    summary_usage = [e for e in one if e.type == "usage" and e.node_id is None]
    assert [e.payload["estimated_usd"] for e in summary_usage] == [0.002]
    for events in (one, two):
        [result] = [e for e in events if e.type == "tool_result"]
        assert result.payload["is_error"] is False
        assert "A tiny Python repo." in str(result.payload["output"])
        assert '"sha"' in str(result.payload["output"])
    done = await get_run(sessions, first)
    assert done is not None and done.spent >= Decimal("0.0021")


# Phase 17.1: a run pinned to a commit.


async def test_a_run_pinned_to_a_commit_is_cloned_there_after_the_branch_moved_on(
    sessions: async_sessionmaker[AsyncSession], postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    repos = tmp_path / "repos"
    origin = make_repo(repos / "hello")
    rev_parse = ["git", "-C", str(origin), "rev-parse", "HEAD"]
    pinned = (
        await asyncio.to_thread(
            subprocess.run, rev_parse, check=True, capture_output=True, text=True
        )
    ).stdout.strip()
    commit_later(origin)
    heads: list[str] = []

    async def head(box: Sandbox) -> None:
        heads.append((await box.exec(["git", "rev-parse", "HEAD"])).stdout.strip())

    sandboxes = RecordingSandboxes(FakeSandboxManager(local_root=repos), inspect=head)
    spec = load_spec("single-agent.json")
    async with worker(postgres_url, redis_url, make_runtime=scripted({}), sandboxes=sandboxes):
        run_id = await create_run(
            sessions, spec, "go", RepoSource(url=str(origin)), base_sha=pinned
        )
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await enqueue_run(redis, run_id)
        finally:
            await redis.aclose()
        await wait_for_status(sessions, run_id, "completed")
        await asyncio.wait_for(sandboxes.closed.wait(), 30)

    assert heads == [pinned]
    run = await get_run(sessions, run_id)
    assert run is not None and run.base_sha == pinned
