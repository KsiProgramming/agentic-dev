"""17.3: an evaluation on a fake worker. One worker takes it a step at a time, a case's run is read
while it waits and then cancelled, nothing is approved, and what a case expects reaches no agent."""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.golden import WorkflowCase
from agentic_engine.golden.rubric import Rubric
from agentic_engine.spec import SetParam, parse_spec
from agentic_engine.templates import get_template
from agentic_github import FAKE_INSTALLATION_ID
from agentic_runtime import AgentRequest, Completed, Message
from agentic_runtime.fake import ECHO_USAGE, CallTool, Delay, FakeRuntime, Script
from agentic_sandbox import RepoSource, SandboxError
from agentic_store import (
    Approval,
    GateRefusedError,
    StoredEvaluation,
    add_case,
    create_evaluation,
    create_run,
    create_workflow,
    create_workspace,
    enqueue_evaluation,
    enqueue_run,
    gate_for,
    get_evaluation,
    get_run,
    list_audit_events,
    list_run_summaries,
    publish_workflow,
    put_github_connection,
    request_evaluation_cancel,
    results_of,
    set_rubric,
    update_workflow,
)
from agentic_store.models import Run
from agentic_worker import evaluation_jobs
from agentic_worker.main import RuntimeFactory

from .test_golden_runner import FULL_NAME, REPO_URL, Demo
from .test_worker import worker

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
PAGE = "<!-- module: . -->\n# demo\n\nSee `src/app.py`.\n"


class Agents:
    """What every agent of the stack's runs received, with a script a test can change."""

    def __init__(self) -> None:
        self.requests: list[AgentRequest] = []
        self.terse = False
        self.slow = False

    def factory(self) -> RuntimeFactory:
        def make(tools: Any) -> FakeRuntime:
            written = (
                ["docs/repository.md"] if self.terse else ["docs/repository.md", "docs/README.md"]
            )
            writer: Script = [
                *([Delay(3)] if self.slow else []),
                *[CallTool("repo.write_file", {"path": p, "content": PAGE}) for p in written],
                CallTool("repo.commit", {"message": "docs"}),
                Message(text="committed"),
                ECHO_USAGE,
                Completed(),
            ]
            judge_answer = {
                c: {"reason": "fine", "level": 3} for c in ("accuracy", "coverage", "clarity")
            }
            runtime = FakeRuntime(
                {
                    "document_module": [Message(text=PAGE), ECHO_USAGE, Completed()],
                    "writer": writer,
                    "golden_judge": [
                        Message(text=json.dumps(judge_answer)),
                        ECHO_USAGE,
                        Completed(),
                    ],
                },
                tools=tools,
            )
            start = runtime.start

            def recorded(request: AgentRequest):
                self.requests.append(request)
                return start(request)

            runtime.start = recorded  # pyright: ignore[reportAttributeAccessIssue]
            return runtime

        return make


@asynccontextmanager
async def stack(
    demo: Demo, postgres_url: str, redis_url: str, agents: Agents, **more: Any
) -> AsyncGenerator[Redis]:
    redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    try:
        async with worker(
            postgres_url,
            redis_url,
            make_runtime=agents.factory(),
            agentic_github="fake",
            sandbox_local_root=demo.root,
            evaluation_sweep_s=0.05,
            **more,
        ):
            yield redis
    finally:
        await redis.aclose()


class Team:
    """A workspace with a stored docs workflow whose writer stops at a gate."""

    def __init__(self, workspace: UUID, workflow_id: str, demo: Demo) -> None:
        self.workspace = workspace
        self.workflow_id = workflow_id
        self.demo = demo

    def case(self, case_id: str = "docs", **more: Any) -> WorkflowCase:
        return WorkflowCase.model_validate(
            {
                "id": case_id,
                "repo": REPO_URL,
                "sha": self.demo.sha,
                "expect": {"ends": "approve", "files": ["docs/README.md"]},
                "budget_usd": 5,
                "timeout_s": 120,
                **more,
            }
        )

    async def add(self, sessions: Sessions, *cases: WorkflowCase) -> None:
        for case in cases or (self.case(),):
            async with sessions.begin() as session:
                await add_case(session, self.workspace, self.workflow_id, case)

    async def version_2(self, sessions: Sessions) -> None:
        await update_workflow(
            sessions,
            self.workspace,
            self.workflow_id,
            1,
            [SetParam(op="setParam", node_id="writer", path="instructions", value="Write less.")],
        )

    async def start(
        self, sessions: Sessions, redis: Redis, version: int, target: str = "composite"
    ) -> UUID:
        async with sessions.begin() as session:
            evaluation = await create_evaluation(
                session,
                self.workspace,
                self.workflow_id,
                version=version,
                target=target,  # pyright: ignore[reportArgumentType]
                provider="claude",
                copilot_connection=None,
            )
        await enqueue_evaluation(redis, evaluation.id)
        return evaluation.id

    async def wait(
        self, sessions: Sessions, evaluation_id: UUID, *statuses: str
    ) -> StoredEvaluation:
        async with asyncio.timeout(90):
            while True:
                async with sessions() as session:
                    found = await get_evaluation(
                        session, self.workspace, self.workflow_id, evaluation_id
                    )
                if found.status in (statuses or ("completed", "failed", "cancelled")):
                    return found
                await asyncio.sleep(0.1)

    async def evaluate(self, sessions: Sessions, redis: Redis, version: int) -> StoredEvaluation:
        return await self.wait(sessions, await self.start(sessions, redis, version))


async def new_team(sessions: Sessions, demo: Demo) -> Team:
    workspace = await create_workspace(sessions, f"eval-{uuid4().hex[:6]}")
    await put_github_connection(
        sessions, workspace.id, FAKE_INSTALLATION_ID, FULL_NAME.split("/")[0]
    )
    template = get_template("generate-docs")
    assert template is not None
    workflow_id = f"docs-{uuid4().hex[:8]}"
    spec = template.build_spec({}).model_dump(mode="json", by_alias=True)
    await create_workflow(sessions, workspace.id, {**spec, "id": workflow_id})
    return Team(workspace.id, workflow_id, demo)


async def evaluation_runs(sessions: Sessions, workspace: UUID) -> list[Run]:
    async with sessions() as session:
        rows = await session.scalars(
            select(Run)
            .where(Run.workspace_id == workspace, Run.trigger == "evaluation")
            .order_by(Run.created_at)
        )
        return list(rows)


async def test_a_worse_version_is_refused_and_nothing_is_approved_or_listed(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo, agents = Demo(tmp_path), Agents()
    team = await new_team(sessions, demo)
    await team.add(sessions)
    async with stack(demo, postgres_url, redis_url, agents) as redis:
        first = await team.evaluate(sessions, redis, 1)
        assert first.status == "completed"
        await publish_workflow(sessions, team.workspace, team.workflow_id, 1)
        await team.version_2(sessions)
        agents.terse = True
        second = await team.evaluate(sessions, redis, 2)

    assert second.status == "completed"
    # The first version's result was reused, so only version 2 ran: once, then again, and two
    # worse runs of three confirm the drop without the third.
    runs = await evaluation_runs(sessions, team.workspace)
    assert [r.workflow_version for r in runs] == [1, 2, 2]
    async with sessions() as session:
        report = await gate_for(session, team.workspace, team.workflow_id, 2, "composite")
        results = await results_of(session, second.id)
    assert report.code == "scored_worse"
    assert [r.result.status for r in results] == ["failed", "failed"]
    with pytest.raises(GateRefusedError):
        await publish_workflow(sessions, team.workspace, team.workflow_id, 2)

    # Every run was cancelled at its gate, with no record and no approval, and none is listed.
    for run in runs:
        assert run.status == "cancelled", run.failure_reason
        assert run.run_record is not None and run.run_record["enabled"] is False
    async with sessions() as session:
        approvals = await session.scalars(
            select(Approval).where(Approval.run_id.in_([r.id for r in runs]))
        )
        assert list(approvals) == []
    listed, _ = await list_run_summaries(sessions, team.workspace)
    assert listed == []
    assert demo.git("for-each-ref", "--format=%(refname)", "refs/heads") == "refs/heads/main"


async def test_the_previous_version_is_run_first_when_it_has_no_result(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo, agents = Demo(tmp_path), Agents()
    team = await new_team(sessions, demo)
    await publish_workflow(sessions, team.workspace, team.workflow_id, 1)
    await team.add(sessions)
    await team.version_2(sessions)
    async with stack(demo, postgres_url, redis_url, agents) as redis:
        done = await team.evaluate(sessions, redis, 2)

    runs = await evaluation_runs(sessions, team.workspace)
    assert [r.workflow_version for r in runs] == [1, 2]
    assert done.before["docs"] is not None and done.before["docs"].status == "passed"
    async with sessions() as session:
        report = await gate_for(session, team.workspace, team.workflow_id, 2, "composite")
    assert report.allowed and report.state == "passed"


async def test_a_run_started_meanwhile_finishes_too_and_agents_are_told_nothing_of_a_test(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo, agents = Demo(tmp_path), Agents()
    team = await new_team(sessions, demo)
    await team.add(sessions)
    spec = parse_spec(get_template("generate-docs").build_spec({}).model_dump(mode="json"))  # pyright: ignore[reportOptionalMemberAccess]
    async with stack(demo, postgres_url, redis_url, agents) as redis:
        evaluation_id = await team.start(sessions, redis, 1)
        ordinary = await create_run(
            sessions,
            spec,
            "",
            RepoSource(url=REPO_URL),
            team.workspace,
            workflow_version=(team.workflow_id, 1),
            base_sha=demo.sha,
        )
        await enqueue_run(redis, ordinary)
        done = await team.wait(sessions, evaluation_id)
        async with asyncio.timeout(60):
            while (await get_run(sessions, ordinary)).status != "waiting":  # noqa: ASYNC110  # pyright: ignore[reportOptionalMemberAccess]
                await asyncio.sleep(0.1)

    assert done.status == "completed"
    (mine,) = await evaluation_runs(sessions, team.workspace)

    # Both runs were of the same version on the same commit and input, so each request was
    # made exactly twice: nothing in the evaluation's says it is a test. (The repo's profile is
    # made once a commit.)
    seen = [
        (r.node_id, r.instructions, r.input, tuple(r.tools), str(r.context))
        for r in agents.requests
        if r.node_id != "repo_profile"
    ]
    assert mine is not None and seen
    assert all(seen.count(one) == 2 for one in seen), seen


async def test_what_a_sealed_case_expects_reaches_no_agent_no_audit_entry_and_no_log(
    sessions: Sessions,
    postgres_url: str,
    redis_url: str,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    demo, agents = Demo(tmp_path), Agents()
    team = await new_team(sessions, demo)
    levels = ["0", "1", "2", "3"]
    rubric = Rubric.model_validate(
        {
            "criteria": [
                {"id": i, "question": "How good?", "levels": levels}
                for i in ("accuracy", "coverage", "clarity")
            ]
        }
    )
    async with sessions.begin() as session:
        await set_rubric(session, team.workspace, team.workflow_id, rubric)
    marker = "MARKER" + uuid4().hex
    await team.add(
        sessions,
        team.case(
            sealed=True,
            expect={
                "ends": "approve",
                "files": [f"docs/{marker}.md"],
                "unchanged": [f"{marker}-unchanged/**"],
                "only_changes": ["**", f"{marker}-only"],
                "findings": [{"path": f"{marker}.py", "categories": ["security"]}],
            },
            tags=[f"{marker}tag"],
            judge_reads=["README.md"],
            min_judge=0.5,
        ),
    )
    caplog.set_level(logging.DEBUG)
    async with stack(demo, postgres_url, redis_url, agents) as redis:
        done = await team.evaluate(sessions, redis, 1)

    assert done.status == "completed"
    assert any(r.node_id == "golden_judge" for r in agents.requests)
    assert marker not in "".join(r.model_dump_json() for r in agents.requests)
    events, _ = await list_audit_events(sessions, team.workspace, limit=200)
    assert marker not in str([e.details for e in events])
    assert marker not in caplog.text
    # The judge was given only what `judge_reads` names, and told it is a selection.
    (judged,) = [r for r in agents.requests if r.node_id == "golden_judge"]
    assert 'path="README.md"' in judged.input
    assert 'path="src/app.py"' not in judged.input.split("<output>")[0]
    assert "selection" in judged.input
    async with sessions() as session:
        (result,) = await results_of(session, done.id)
    assert result.result.verdict is not None and result.result.verdict.score == 1.0


async def test_a_restarted_worker_does_not_run_a_finished_case_again(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo, agents = Demo(tmp_path), Agents()
    team = await new_team(sessions, demo)
    await team.add(sessions, team.case("one"), team.case("two"))
    async with stack(demo, postgres_url, redis_url, agents) as redis:
        evaluation_id = await team.start(sessions, redis, 1)
        async with asyncio.timeout(60):
            while True:
                async with sessions() as session:
                    if await results_of(session, evaluation_id):
                        break
                await asyncio.sleep(0.05)
    async with stack(demo, postgres_url, redis_url, agents) as redis:
        await enqueue_evaluation(redis, evaluation_id)
        done = await team.wait(sessions, evaluation_id)

    assert done.status == "completed"
    async with sessions() as session:
        results = await results_of(session, evaluation_id)
    assert sorted(r.case_id for r in results) == ["one", "two"]
    runs = await evaluation_runs(sessions, team.workspace)
    cases = sorted(str(r.evaluation["case"]) for r in runs if r.evaluation)
    assert cases == ["one", "two"]


async def test_cancelling_an_evaluation_cancels_its_run(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo, agents = Demo(tmp_path), Agents()
    agents.slow = True
    team = await new_team(sessions, demo)
    await team.add(sessions, team.case("one"), team.case("two"))
    async with stack(demo, postgres_url, redis_url, agents) as redis:
        evaluation_id = await team.start(sessions, redis, 1)
        await team.wait(sessions, evaluation_id, "waiting")
        async with sessions.begin() as session:
            await request_evaluation_cancel(
                session, team.workspace, team.workflow_id, evaluation_id
            )
        await enqueue_evaluation(redis, evaluation_id)
        done = await team.wait(sessions, evaluation_id)
        async with asyncio.timeout(30):
            while any(  # noqa: ASYNC110
                r.status not in ("cancelled", "failed")
                for r in await evaluation_runs(sessions, team.workspace)
            ):
                await asyncio.sleep(0.1)

    assert done.status == "cancelled"
    assert len(await evaluation_runs(sessions, team.workspace)) == 1


async def test_a_private_repos_token_goes_to_git_by_its_environment_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "ghs_" + "a" * 36
    seen: list[tuple[str, str]] = []

    async def clone(source: RepoSource, dest: Path, **more: Any) -> None:
        seen.append((source.url, json.dumps(more["git_env"])))
        raise SandboxError("repository not found")

    async def installation_token(*_: Any) -> SecretStr:
        return SecretStr(token)

    monkeypatch.setattr(evaluation_jobs, "clone_shallow", clone)
    monkeypatch.setattr(evaluation_jobs, "_installation_token", installation_token)

    class Stand:
        clone_source = None

        class settings:
            sandbox_local_root = None

    repo = evaluation_jobs._Repo(Stand(), None)  # pyright: ignore

    with pytest.raises(OSError) as failed:
        await repo.files("https://github.com/acme/private", "a" * 40)

    ((url, env),) = seen
    assert token not in url and token not in str(failed.value)
    assert "Authorization" in env or "AUTHORIZATION" in env


async def test_a_case_run_past_its_time_is_stopped_by_the_only_worker(
    sessions: Sessions, postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    demo, agents = Demo(tmp_path), Agents()
    agents.slow = True
    team = await new_team(sessions, demo)
    await team.add(sessions, team.case(timeout_s=1))
    async with stack(demo, postgres_url, redis_url, agents, lease_heartbeat_s=0.2) as redis:
        done = await team.evaluate(sessions, redis, 1)

    async with sessions() as session:
        (result,) = await results_of(session, done.id)
    assert (result.result.status, result.result.error) == ("error", "timed out after 1 s")
    (run,) = await evaluation_runs(sessions, team.workspace)
    assert run.status == "cancelled"
