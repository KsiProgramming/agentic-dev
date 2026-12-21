"""The skills of a run (15.3): pinned versions are read once, an agent with skills is told them and
can load them, a resume and a rerun tell the same version, and the sandbox gets a read-only copy
(what agents receive, lessons rule 1)."""

import logging
from collections.abc import Mapping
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
from agentic_runtime import AgentRequest, Message, ToolExecutor
from agentic_runtime.fake import ECHO_USAGE, CallTool, FakeRuntime
from agentic_runtime.skills import PinnedSkills, SkillRef, parse_skill_md
from agentic_sandbox import FakeSandboxManager, RepoSource, SandboxError
from agentic_sandbox.testing import make_repo
from agentic_store import (
    PolicyViolationError,
    RerunFromStep,
    Workspace,
    create_rerun,
    create_run,
    enqueue_run,
    get_run,
    list_run_events,
    record_approval,
)
from agentic_store.skills import add_version, create_skill, publish_version
from agentic_worker.skills import copy_skills, load_pins, skill_md

from .test_worker import wait_for_status, worker

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
V1 = "Write an ADR with Context, Decision and Consequences."
V2 = V1 + " End with a Risks list."


def md(body: str) -> str:
    return (
        "---\nname: adr\ndescription: How we write ADRs. Use it for decision records.\n---\n\n"
        + body
    )


def spec(version: int = 1) -> WorkflowSpec:
    skilled = {"skills": [{"id": "adr", "version": version}]}
    return parse_spec(
        {
            "spec_version": "0",
            "id": "skilled",
            "name": "Skilled",
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [
                    {
                        "type": "agent",
                        "id": "writer",
                        "role": "W",
                        "instructions": "Write the ADR.",
                        **skilled,
                    },
                    {"type": "gate", "id": "approve", "title": "Approve"},
                    {
                        "type": "agent",
                        "id": "reviewer",
                        "role": "R",
                        "instructions": "Review.",
                        **skilled,
                    },
                    {"type": "agent", "id": "plain", "role": "P", "instructions": "Close."},
                ],
            },
        }
    )


class Agents:
    """Agents echo, and the reviewer loads the skill; their requests and results are kept."""

    def __init__(self) -> None:
        self.requests: list[AgentRequest] = []

    def __call__(self, tools: ToolExecutor | None) -> FakeRuntime:
        load: list[Any] = [CallTool("skills.load", {"name": "adr"}), Message(text="ok"), ECHO_USAGE]
        runtime = FakeRuntime({"reviewer": load, "writer": load}, tools=tools)
        runtime.requests = self.requests
        return runtime

    def of(self, node_id: str) -> list[AgentRequest]:
        return [r for r in self.requests if r.node_id == node_id]


async def workspace_with_skill(sessions: Sessions) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"ws-{workspace_id.hex[:6]}"))
    await create_skill(sessions, workspace_id, parse_skill_md(md(V1), [("ref/a.md", "A")]), [])
    await publish_version(sessions, workspace_id, "adr", 1)
    return workspace_id


async def queue(redis_url: str, run_id: UUID) -> None:
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        await enqueue_run(redis, run_id)
    finally:
        await redis.aclose()


def sandboxes(tmp_path: Path) -> tuple[FakeSandboxManager, RepoSource]:
    repos, boxes = tmp_path / "repos", tmp_path / "boxes"
    make_repo(repos / "app", {"README.md": "# App\n"})
    boxes.mkdir()
    return FakeSandboxManager(local_root=repos, base_dir=boxes), RepoSource(url=str(repos / "app"))


def outputs(events: list[Any], node_id: str) -> list[str]:
    return [
        str(e.payload["output"]) for e in events if e.type == "tool_result" and e.node_id == node_id
    ]


async def test_a_resume_and_a_rerun_from_a_step_tell_the_version_the_run_was_created_with(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    manager, repo = sandboxes(tmp_path)
    workspace_id = await workspace_with_skill(sessions)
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
        run_id = await create_run(sessions, spec(1), "Write it", repo, workspace_id=workspace_id)
        await queue(redis_url, run_id)
        await wait_for_status(sessions, run_id, "waiting")
        # A newer version is added and published while the run waits.
        await add_version(sessions, workspace_id, "adr", parse_skill_md(md(V2), []), [])
        await publish_version(sessions, workspace_id, "adr", 2)
        await record_approval(sessions, run_id, "approve", GateDecision(decision="approve"))
        await queue(redis_url, run_id)
        await wait_for_status(sessions, run_id, "completed")

    [writer] = agents.of("writer")
    [reviewer] = agents.of("reviewer")
    [plain] = agents.of("plain")
    for request in (writer, reviewer):
        assert [(s.name, s.version) for s in request.skills] == [("adr", 1)]
        assert request.tools == ["skills.load", "skills.read_file"]
    assert plain.skills == [] and plain.tools == []
    events = list(await list_run_events(sessions, run_id))
    for node in ("writer", "reviewer"):
        [text] = outputs(events, node)
        assert V1 in text and "Risks" not in text  # the version the run was pinned to
        [started] = [e for e in events if e.type == "node_started" and e.node_id == node]
        assert started.payload["skills"] == [{"id": "adr", "version": 1}]
    stored = await get_run(sessions, run_id)
    assert stored is not None and stored.skills == {
        "writer": [{"id": "adr", "version": 1}],
        "reviewer": [{"id": "adr", "version": 1}],
    }

    from_step = await create_rerun(sessions, run_id, from_step=RerunFromStep(node_id="reviewer"))
    async with working():
        await queue(redis_url, from_step)
        await wait_for_status(sessions, from_step, "completed")

    assert [[s.version for s in r.skills] for r in agents.of("reviewer")] == [[1], [1]]

    # A pin set on a rerun from a step is checked as a new run's is.
    def pin(version: int) -> RerunFromStep:
        return RerunFromStep(
            node_id="reviewer", set_params=[("skills", [{"id": "adr", "version": version}])]
        )

    with pytest.raises(PolicyViolationError, match=r"unknown_skill|99"):
        await create_rerun(sessions, run_id, from_step=pin(99))
    bumped = await create_rerun(sessions, run_id, from_step=pin(2))
    again = await get_run(sessions, bumped)
    assert again is not None and again.skills == {
        "writer": [{"id": "adr", "version": 1}],
        "reviewer": [{"id": "adr", "version": 2}],
    }


async def test_a_pinned_version_that_is_not_stored_fails_the_run_setup(
    sessions: Sessions,
) -> None:
    from agentic_worker.errors import RunSetupError

    workspace_id = await workspace_with_skill(sessions)
    run_id = await create_run(sessions, spec(7), "x", None, workspace_id=workspace_id)
    stored = await get_run(sessions, run_id)
    assert stored is not None

    with pytest.raises(RunSetupError, match="version 7"):
        await load_pins(sessions, stored)


async def test_a_run_with_no_skills_loads_none(sessions: Sessions) -> None:
    plain = parse_spec(
        {
            "spec_version": "0",
            "id": "p",
            "name": "P",
            "root": {"type": "agent", "id": "a", "role": "R", "instructions": "Go."},
        }
    )
    run_id = await create_run(sessions, plain, "x", None)
    stored = await get_run(sessions, run_id)
    assert stored is not None and stored.skills is None

    assert await load_pins(sessions, stored) is None


async def test_the_pins_are_copied_read_only_into_the_sandbox(tmp_path: Path) -> None:
    manager, repo = sandboxes(tmp_path)
    parsed = parse_skill_md(md(V1), [("ref/a.md", "A"), ("scripts/check.sh", "echo hi\n")])
    from agentic_runtime.skills import SkillVersionData

    version = SkillVersionData(
        skill_id="adr",
        version=3,
        name="adr",
        description=parsed.description,
        body=parsed.body,
        files=parsed.files,
    )
    pins = PinnedSkills({"writer": [SkillRef(id="adr", version=3)]}, [version])

    async with manager.open(uuid4(), repo) as box:
        await copy_skills(box, pins)

        base = Path(box.skills_dir) / "adr" / "v3"
        assert (base / "ref" / "a.md").read_text() == "A"
        assert (base / "scripts" / "check.sh").read_text() == "echo hi\n"  # copied, never run
        assert (base / "SKILL.md").read_text().startswith("---\nname: adr\ndescription:")
        with pytest.raises(PermissionError):
            (base / "SKILL.md").write_text("x")


async def test_a_copy_that_fails_is_logged_and_does_not_fail_the_run(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Broken:
        async def put_skill(self, name: str, version: int, files: Mapping[str, bytes]) -> str:
            raise SandboxError("the sandbox is not available")

    from agentic_runtime.skills import SkillVersionData

    version = SkillVersionData(
        skill_id="adr", version=1, name="adr", description="d", body="b", files=()
    )
    pins = PinnedSkills({"n": [SkillRef(id="adr", version=1)]}, [version])

    with caplog.at_level(logging.WARNING):
        await copy_skills(Broken(), pins)  # pyright: ignore[reportArgumentType]

    assert "skill adr v1 was not copied" in caplog.text


def test_the_copied_skill_md_keeps_a_description_with_quotes_and_colons() -> None:
    from agentic_runtime.skills import SkillVersionData

    version = SkillVersionData(
        skill_id="adr", version=1, name="adr", description='Say "hi": now', body="b"
    )

    parsed = parse_skill_md(skill_md(version))

    assert (parsed.name, parsed.description, parsed.body) == ("adr", 'Say "hi": now', "b")
