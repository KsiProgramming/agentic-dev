"""The rule files of a run (15.1): the repo's root file and the workspace's rules are read once,
before the first step, stored on the run and told to every agent; a resume and a rerun from a step
reuse them, a rerun from the beginning reads them again (what agents receive, lessons rule 1)."""

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.gate import GateDecision
from agentic_engine.graph import checkpoint_serde
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_runtime import AgentRequest, ToolExecutor
from agentic_runtime.fake import FakeRuntime
from agentic_runtime.rules import RuleFiles
from agentic_sandbox import FakeSandboxManager, RepoSource
from agentic_sandbox.testing import make_repo
from agentic_store import (
    RerunFromStep,
    Workspace,
    create_rerun,
    create_run,
    enqueue_run,
    get_run,
    put_agent_rules,
    record_approval,
)
from agentic_worker.main import run_context

from .test_worker import wait_for_status, worker

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
FILES = {
    "README.md": "# App\n",
    "AGENTS.md": "This repo uses pnpm. Never use npm or yarn.\n",
    "packages/app/AGENTS.md": "Use vitest in the app.\n",
    "src/app.py": "x = 1\n",
}


def spec(**fields: Any) -> WorkflowSpec:
    return parse_spec(
        {
            "spec_version": "0",
            "id": "rules",
            "name": "Write, approve, review",
            **fields,
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [
                    {
                        "type": "agent",
                        "id": "writer",
                        "role": "W",
                        "instructions": "Write the docs.",
                        "tools": ["repo.read_file"],
                    },
                    {"type": "gate", "id": "approve", "title": "Approve the docs"},
                    {"type": "agent", "id": "reviewer", "role": "R", "instructions": "Review."},
                ],
            },
        }
    )


class Agents:
    """Every run's agents echo; their requests are kept, across workers."""

    def __init__(self) -> None:
        self.requests: list[AgentRequest] = []

    def __call__(self, tools: ToolExecutor | None) -> FakeRuntime:
        runtime = FakeRuntime({}, tools=tools)
        runtime.requests = self.requests
        return runtime

    def of(self, node_id: str) -> list[AgentRequest]:
        return [r for r in self.requests if r.node_id == node_id]


async def workspace(sessions: Sessions, rules: str | None) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"ws-{workspace_id.hex[:6]}"))
    if rules is not None:
        await put_agent_rules(sessions, workspace_id, rules)
    return workspace_id


async def queue(redis_url: str, run_id: UUID) -> None:
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_run(redis, run_id)
    finally:
        await redis.aclose()


def sandboxes(tmp_path: Path) -> tuple[FakeSandboxManager, RepoSource]:
    repos, boxes = tmp_path / "repos", tmp_path / "boxes"
    make_repo(repos / "app", FILES)
    boxes.mkdir()
    return FakeSandboxManager(local_root=repos, base_dir=boxes), RepoSource(url=str(repos / "app"))


async def test_every_agent_is_told_the_rules_read_once_and_a_rerun_reads_them_again(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    manager, repo = sandboxes(tmp_path)
    workspace_id = await workspace(sessions, "Write in British English.")
    agents = Agents()
    checkpointer = InMemorySaver(serde=checkpoint_serde())

    def working() -> Any:
        return worker(
            postgres_url,
            redis_url,
            make_runtime=agents,
            sandboxes=manager,
            checkpointer=checkpointer,
        )

    async with working():
        run_id = await create_run(sessions, spec(), "Document it", repo, workspace_id=workspace_id)
        await queue(redis_url, run_id)
        await wait_for_status(sessions, run_id, "waiting")
        # The team changes its rules while the run waits: the run's agents are told what it read.
        await put_agent_rules(sessions, workspace_id, "Write in American English.")
        await record_approval(sessions, run_id, "approve", GateDecision(decision="approve"))
        await queue(redis_url, run_id)
        await wait_for_status(sessions, run_id, "completed")

    [writer] = agents.of("writer")
    [reviewer] = agents.of("reviewer")
    for request in (writer, reviewer):
        assert request.workspace_rules == "Write in British English."
        assert '<repo-rules path="AGENTS.md">\nThis repo uses pnpm.' in request.context
        assert request.context.endswith("</repo-rules>")
        assert "packages/app" not in request.context  # folder files come with tool results
    assert writer.context == reviewer.context
    stored = await get_run(sessions, run_id)
    assert stored is not None and stored.rule_files is not None
    files = RuleFiles.model_validate(stored.rule_files)
    assert files.root is not None and files.root.path == "AGENTS.md"
    assert [f.path for f in files.folders] == ["packages/app/AGENTS.md"]
    assert files.workspace == "Write in British English."
    context = run_context(stored)
    assert context is not None and context.rules == files.root

    from_step = await create_rerun(sessions, run_id, from_step=RerunFromStep(node_id="reviewer"))
    again = await create_rerun(sessions, run_id)
    async with working():
        await queue(redis_url, from_step)
        await wait_for_status(sessions, from_step, "completed")
        await queue(redis_url, again)
        await wait_for_status(sessions, again, "waiting")

    assert [r.workspace_rules for r in agents.of("reviewer")] == ["Write in British English."] * 2
    assert [r.workspace_rules for r in agents.of("writer")] == [
        "Write in British English.",
        "Write in American English.",
    ]


async def test_a_workflow_with_load_false_tells_no_repo_rule_file_but_the_workspace_rules(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    manager, repo = sandboxes(tmp_path)
    workspace_id = await workspace(sessions, "Write in British English.")
    agents = Agents()

    async with worker(postgres_url, redis_url, make_runtime=agents, sandboxes=manager):
        run_id = await create_run(
            sessions,
            spec(repo_rules={"load": False}),
            "Document it",
            repo,
            workspace_id=workspace_id,
        )
        await queue(redis_url, run_id)
        await wait_for_status(sessions, run_id, "waiting")

    [writer] = agents.of("writer")
    assert writer.workspace_rules == "Write in British English."
    assert "repo-rules" not in writer.context and "# Repo conventions" not in writer.context
    stored = await get_run(sessions, run_id)
    assert stored is not None and stored.rule_files is not None
    assert RuleFiles.model_validate(stored.rule_files).root is None
    started = [
        e
        for e in await _events(sessions, run_id)
        if e.type == "node_started" and e.node_id == "writer"
    ]
    assert "rule_files" not in started[0].payload and started[0].payload["workspace_rules"] is True


async def test_a_repo_with_no_rule_file_and_no_workspace_rules_has_no_section(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    repos, boxes = tmp_path / "repos", tmp_path / "boxes"
    make_repo(repos / "plain", {"README.md": "# Plain\n"})
    boxes.mkdir()
    manager = FakeSandboxManager(local_root=repos, base_dir=boxes)
    agents = Agents()

    async with worker(postgres_url, redis_url, make_runtime=agents, sandboxes=manager):
        run_id = await create_run(sessions, spec(), "go", RepoSource(url=str(repos / "plain")))
        await queue(redis_url, run_id)
        await wait_for_status(sessions, run_id, "waiting")

    [writer] = agents.of("writer")
    assert writer.workspace_rules == "" and "# Repo conventions" not in writer.context
    started = [
        e
        for e in await _events(sessions, run_id)
        if e.type == "node_started" and e.node_id == "writer"
    ]
    assert "rule_files" not in started[0].payload and "workspace_rules" not in started[0].payload


async def _events(sessions: Sessions, run_id: UUID) -> list[Any]:
    from agentic_store import list_run_events

    return list(await list_run_events(sessions, run_id))


def test_the_stored_json_round_trips() -> None:
    files = RuleFiles(workspace="w")

    assert RuleFiles.model_validate(json.loads(files.model_dump_json())) == files
