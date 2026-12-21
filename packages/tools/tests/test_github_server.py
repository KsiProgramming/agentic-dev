"""`github.openPR`: a writer's branch bundled out of the sandbox (fake and Docker, see conftest),
pushed to a bare repo standing in for GitHub, and a pull request opened on a fake GitHub."""

import os
import subprocess
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue

from agentic_github import GithubApiError, InstallationNotFoundError, PullRequestError
from agentic_runtime import ToolOutput
from agentic_runtime.plans import WritePlan, compare
from agentic_sandbox import Sandbox
from agentic_tools.github import GithubTarget, PullRequestTarget, open_github_tools
from agentic_tools.repo import open_repo_tools
from agentic_tools.routing import RunTools
from agentic_tools.testing import FakeGithub, bare_remote

TOKEN = "ghs_servertoken0004"


def git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def remote(repos: Path, tmp_path: Path) -> Path:
    bare_remote(repos / "hello", tmp_path / "remote.git")
    return tmp_path / "remote.git"


@pytest.fixture
def remote_url(remote: Path) -> str:
    return remote.resolve().as_uri()


@pytest.fixture
def github() -> FakeGithub:
    return FakeGithub(TOKEN)


@pytest.fixture
def open_tools(
    sandbox: Sandbox, run_id: UUID, remote_url: str, github: FakeGithub
) -> Callable[[], AbstractAsyncContextManager[RunTools]]:
    """Opens the run's `repo.*` and `github.*` tools; used inside each test, since the MCP
    clients must close in the task that opened them."""

    @asynccontextmanager
    async def open_() -> AsyncGenerator[RunTools]:
        target = GithubTarget(installation_id=42, full_name="acme/hello", remote_url=remote_url)
        async with (
            open_repo_tools(sandbox, run_id=run_id, writers={"writer"}) as repo,
            open_github_tools(github, target, sandbox, run_id=run_id, writers={"writer"}) as gh,
        ):
            yield RunTools([repo, gh])

    return open_


type OpenTools = Callable[[], AbstractAsyncContextManager[RunTools]]


async def write_and_commit(tools: RunTools) -> None:
    calls: list[tuple[str, dict[str, JsonValue]]] = [
        ("repo.write_file", {"path": "NOTES.md", "content": "notes\n"}),
        ("repo.commit", {"message": "Add notes"}),
    ]
    for name, args in calls:
        output = await tools.call(name, args, node_id="writer")
        assert not output.is_error, output.text


async def open_pr(tools: RunTools, **args: JsonValue) -> ToolOutput:
    arguments: dict[str, JsonValue] = {"from_node": "writer", "title": "Add notes", **args}
    return await tools.call("github.openPR", arguments, node_id="publish")


async def test_open_pr_pushes_the_branch_and_opens_a_pull_request(
    open_tools: OpenTools, run_id: UUID, remote: Path, github: FakeGithub
) -> None:
    async with open_tools() as tools:
        await write_and_commit(tools)

        output = await open_pr(tools, body="Please review.")

        branch = f"agent/{run_id}/writer"
        assert not output.is_error, output.text
        assert output.data is not None
        assert output.data["url"] == "https://github.com/acme/hello/pull/1"
        assert output.data["number"] == 1
        assert output.data["head"] == branch
        assert output.data["base"] == "main"  # the branch the run cloned
        assert output.data["commit"] == git(remote, "rev-parse", f"refs/heads/{branch}")
        assert git(remote, "show", f"{branch}:NOTES.md") == "notes"
        assert github.opened == [
            {
                "repo": "acme/hello",
                "head": branch,
                "base": "main",
                "title": "Add notes",
                "body": "Please review.",
            }
        ]
        assert TOKEN not in output.text


async def test_the_base_can_be_chosen(open_tools: OpenTools, github: FakeGithub) -> None:
    async with open_tools() as tools:
        await write_and_commit(tools)

        output = await open_pr(tools, base="develop")

        assert not output.is_error, output.text
        assert github.opened[0]["base"] == "develop"


async def test_opening_it_again_pushes_nothing_new(open_tools: OpenTools) -> None:
    async with open_tools() as tools:
        await write_and_commit(tools)
        first = await open_pr(tools)

        again = await open_pr(tools)

        assert not again.is_error, again.text
        assert again.data is not None and first.data is not None
        assert again.data["commit"] == first.data["commit"]


async def test_a_writer_without_commits_has_nothing_to_publish(
    open_tools: OpenTools, github: FakeGithub
) -> None:
    async with open_tools() as tools:
        output = await open_pr(tools)

        assert output.is_error
        assert "nothing to publish" in output.text
        assert github.tokens_issued == 0
        assert github.opened == []


async def test_only_writers_of_the_run_can_be_published(open_tools: OpenTools) -> None:
    async with open_tools() as tools:
        output = await open_pr(tools, from_node="reader")

        assert output.is_error
        assert "node 'reader' is not a writer of this run" in output.text


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (PullRequestError("GitHub refused the pull request: No commits"), "No commits"),
        (GithubApiError("GitHub returned 502"), "GitHub returned 502"),
        (InstallationNotFoundError(42), "installation is gone"),
    ],
)
async def test_github_errors_are_tool_errors(
    open_tools: OpenTools, github: FakeGithub, error: Exception, message: str
) -> None:
    async with open_tools() as tools:
        await write_and_commit(tools)
        github.refuse = error

        output = await open_pr(tools)

        assert output.is_error
        assert message in output.text


async def test_a_branch_taken_on_the_remote_is_not_overwritten(
    open_tools: OpenTools, run_id: UUID, remote: Path, repos: Path
) -> None:
    branch = f"agent/{run_id}/writer"
    git(remote, "branch", branch, "main")  # another branch of the same name
    async with open_tools() as tools:
        await write_and_commit(tools)

        output = await open_pr(tools)

        assert output.is_error
        assert "already exists" in output.text
        assert git(remote, "rev-parse", branch) == git(repos / "hello", "rev-parse", "HEAD")


async def test_the_tool_offers_an_example_and_strict_arguments(
    sandbox: Sandbox, run_id: UUID, github: FakeGithub
) -> None:
    target = GithubTarget(installation_id=1, full_name="acme/hello")
    async with open_github_tools(github, target, sandbox, run_id=run_id, writers=()) as gh:
        definitions = {d.name: d for d in gh.definitions()}

    assert sorted(definitions) == ["github.createRepo", "github.openPR"]
    definition = definitions["github.openPR"]
    assert definition.input_schema["examples"] == [
        {
            "from_node": "writer",
            "title": "Add NOTES.md",
            "body": "Written by an agent.",
            "description": "Open the pull request for the notes",
        }
    ]
    assert definition.input_schema["additionalProperties"] is False
    assert "description" in str(definition.input_schema["properties"])


async def test_run_tools_route_by_tool_and_refuse_unknown_ones(open_tools: OpenTools) -> None:
    async with open_tools() as tools:
        names = {d.name for d in tools.definitions()}
        unknown = await tools.call("github.mergePR", {}, node_id="publish")

        assert {"github.openPR", "repo.read_file", "repo.commit"} <= names
        assert (unknown.is_error, unknown.text) == (True, "unknown tool: github.mergePR")


# --- A follow-up of a pull request review (7.6) ------------------------------------------------


@pytest.fixture
def open_follow_up(
    sandbox: Sandbox, run_id: UUID, remote_url: str, github: FakeGithub
) -> Callable[[PullRequestTarget], AbstractAsyncContextManager[RunTools]]:
    """Opens the tools of a follow-up that publishes onto `review`'s pull request."""

    @asynccontextmanager
    async def open_(review: PullRequestTarget) -> AsyncGenerator[RunTools]:
        target = GithubTarget(
            installation_id=42, full_name="acme/hello", remote_url=remote_url, review=review
        )
        async with (
            open_repo_tools(sandbox, run_id=run_id, writers={"writer"}) as repo,
            open_github_tools(github, target, sandbox, run_id=run_id, writers={"writer"}) as gh,
        ):
            yield RunTools([repo, gh])

    return open_


async def commit_more(tools: RunTools) -> None:
    calls: list[tuple[str, dict[str, JsonValue]]] = [
        ("repo.write_file", {"path": "NOTES.md", "content": "notes, as reviewed\n"}),
        ("repo.commit", {"message": "Address the review"}),
    ]
    for name, args in calls:
        output = await tools.call(name, args, node_id="writer")
        assert not output.is_error, output.text


async def test_a_follow_up_pushes_onto_the_pull_request_and_replies_once(
    open_tools: OpenTools,
    open_follow_up: Callable[[PullRequestTarget], AbstractAsyncContextManager[RunTools]],
    run_id: UUID,
    remote: Path,
    github: FakeGithub,
) -> None:
    branch = f"agent/{run_id}/writer"
    async with open_tools() as tools:
        await write_and_commit(tools)
        first = await open_pr(tools)
    assert first.data is not None
    review = PullRequestTarget(
        number=1,
        url="https://github.com/acme/hello/pull/1",
        head_branch=branch,
        after_sha=str(first.data["commit"]),
        author="alice",
        run_url=f"https://agentic.example/runs/{run_id}",
    )

    async with open_follow_up(review) as tools:
        await commit_more(tools)
        output = await open_pr(tools)
        again = await open_pr(tools)  # the step run again

    assert not output.is_error, output.text
    assert output.data is not None
    assert output.data["updated"] is True
    assert (output.data["url"], output.data["number"]) == (review.url, 1)
    pushed = git(remote, "rev-parse", f"refs/heads/{branch}")
    assert output.data["commit"] == pushed != review.after_sha
    assert git(remote, "merge-base", "--is-ancestor", review.after_sha, pushed) == ""
    assert git(remote, "show", f"{branch}:NOTES.md") == "notes, as reviewed"
    assert len(github.opened) == 1  # no new pull request
    assert not again.is_error, again.text
    assert github.posted == [
        (
            "acme/hello",
            1,
            f"Pushed `{pushed[:7]}` for @alice's review, run "
            f"[{str(run_id)[:8]}](https://agentic.example/runs/{run_id}).",
        )
    ]
    assert TOKEN not in output.text


async def test_a_follow_up_whose_pull_request_moved_pushes_nothing(
    open_tools: OpenTools,
    open_follow_up: Callable[[PullRequestTarget], AbstractAsyncContextManager[RunTools]],
    run_id: UUID,
    remote: Path,
    github: FakeGithub,
) -> None:
    branch = f"agent/{run_id}/writer"
    async with open_tools() as tools:
        await write_and_commit(tools)
        first = await open_pr(tools)
    assert first.data is not None
    review = PullRequestTarget(
        number=1,
        url="https://github.com/acme/hello/pull/1",
        head_branch=branch,
        after_sha="b" * 40,  # someone else pushed since: the run expected another commit
        author="alice",
    )

    async with open_follow_up(review) as tools:
        await commit_more(tools)
        output = await open_pr(tools)

    assert output.is_error
    assert output.text.startswith("pr_head_moved:") or "pr_head_moved:" in output.text
    assert git(remote, "rev-parse", f"refs/heads/{branch}") == first.data["commit"]
    assert github.posted == []


# --- plan mode (13.8) ---------------------------------------------------------------------------


def plan_data(output: ToolOutput) -> WritePlan:
    assert not output.is_error, output.text
    assert output.data is not None
    return WritePlan.model_validate(output.data)


async def test_the_pull_request_plan_matches_what_the_real_call_does(
    open_tools: OpenTools, run_id: UUID, remote: Path, github: FakeGithub
) -> None:
    async with open_tools() as tools:
        await write_and_commit(tools)

        plan = plan_data(await open_pr(tools, body="Please review.", plan=True))
        assert github.opened == []
        assert github.tokens_issued == 0
        assert not (remote / "refs" / "heads" / "agent").exists()
        real = await open_pr(tools, body="Please review.", expect=plan.expect)

    assert real.data is not None
    assert plan.action == "open_pr"
    assert plan.target.label == "acme/hello"
    assert plan.fields["head"] == f"agent/{run_id}/writer"
    assert plan.fields["base"] == "main"
    assert plan.fields["commits"] == 1
    assert plan.body == "Please review."
    assert compare(plan, real.data) == []


async def test_the_plan_says_when_a_pull_request_is_open_from_the_branch(
    open_tools: OpenTools,
) -> None:
    async with open_tools() as tools:
        await write_and_commit(tools)
        await open_pr(tools)

        plan = plan_data(await open_pr(tools, plan=True))

    assert plan.fields["existing_pr"] == 1
    assert "#1" in plan.summary


async def test_a_pull_request_is_refused_when_the_branch_moved_since_the_plan(
    open_tools: OpenTools, github: FakeGithub
) -> None:
    async with open_tools() as tools:
        await write_and_commit(tools)
        plan = plan_data(await open_pr(tools, plan=True))
        await commit_more(tools)

        output = await open_pr(tools, expect=plan.expect)

    assert output.is_error
    assert "plan_stale" in output.text
    assert github.opened == []
    assert github.tokens_issued == 0


async def test_a_follow_up_plan_is_a_fast_forward_from_the_commit_the_run_pushed(
    open_tools: OpenTools,
    open_follow_up: Callable[[PullRequestTarget], AbstractAsyncContextManager[RunTools]],
    run_id: UUID,
    remote: Path,
    github: FakeGithub,
) -> None:
    branch = f"agent/{run_id}/writer"
    async with open_tools() as tools:
        await write_and_commit(tools)
        first = await open_pr(tools)
    assert first.data is not None
    review = PullRequestTarget(
        number=1,
        url="https://github.com/acme/hello/pull/1",
        head_branch=branch,
        after_sha=str(first.data["commit"]),
        author="alice",
    )
    github.head_of = lambda full_name, head: str(first.data["commit"]) if first.data else None

    async with open_follow_up(review) as tools:
        await commit_more(tools)
        plan = plan_data(await open_pr(tools, plan=True))
        assert github.posted == []
        real = await open_pr(tools, expect=plan.expect)

    assert real.data is not None
    assert plan.action == "push_to_pr"
    assert plan.error is None
    assert plan.fields["pr_head"] == review.after_sha
    assert plan.body is not None and "for @alice's review" in plan.body
    assert compare(plan, real.data) == []
    assert git(remote, "rev-parse", f"refs/heads/{branch}") == real.data["commit"]


async def test_a_follow_up_plan_whose_pull_request_moved_would_fail(
    open_tools: OpenTools,
    open_follow_up: Callable[[PullRequestTarget], AbstractAsyncContextManager[RunTools]],
    run_id: UUID,
    github: FakeGithub,
) -> None:
    branch = f"agent/{run_id}/writer"
    async with open_tools() as tools:
        await write_and_commit(tools)
        first = await open_pr(tools)
    assert first.data is not None
    review = PullRequestTarget(
        number=1,
        url="https://github.com/acme/hello/pull/1",
        head_branch=branch,
        after_sha=str(first.data["commit"]),
        author="alice",
    )
    github.head_of = lambda full_name, head: "c" * 40

    async with open_follow_up(review) as tools:
        await commit_more(tools)
        plan = plan_data(await open_pr(tools, plan=True))

    assert plan.error is not None
    assert plan.error.code == "pr_head_moved"


@pytest.fixture
def open_provenance_tools(
    sandbox: Sandbox, run_id: UUID, remote_url: str, github: FakeGithub
) -> Callable[[], AbstractAsyncContextManager[RunTools]]:
    """Like `open_tools`, for a run whose commits and pull request carry its provenance (14.1)."""

    @asynccontextmanager
    async def open_() -> AsyncGenerator[RunTools]:
        target = GithubTarget(
            installation_id=42,
            full_name="acme/hello",
            remote_url=remote_url,
            workflow="build@v3",
            run_url=f"https://agentic.example/runs/{run_id}",
        )
        async with (
            open_repo_tools(sandbox, run_id=run_id, writers={"writer"}, workflow="build@v3") as r,
            open_github_tools(github, target, sandbox, run_id=run_id, writers={"writer"}) as gh,
        ):
            yield RunTools([r, gh])

    return open_


def parse_trailers(text: str) -> list[str]:
    done = subprocess.run(
        ["git", "interpret-trailers", "--parse"], input=text, capture_output=True, text=True
    )
    return done.stdout.splitlines()


async def test_the_body_ends_with_the_runs_trailer_block(
    open_provenance_tools: OpenTools, run_id: UUID, github: FakeGithub
) -> None:
    async with open_provenance_tools() as tools:
        await write_and_commit(tools)
        output = await open_pr(tools, body="Please review.")

    assert not output.is_error, output.text
    body = github.opened[0]["body"]
    assert body.startswith("Please review.\n\nOpened by agentic-dev run [")
    assert f"(https://agentic.example/runs/{run_id})" in body
    assert parse_trailers(body) == [
        f"Agentic-Run: {run_id}",
        "Agentic-Workflow: build@v3",
        "Agentic-Node: writer",
    ]
    assert output.data is not None and output.data["body"] == body


async def test_a_long_body_is_trimmed_and_the_block_survives(
    open_provenance_tools: OpenTools, github: FakeGithub
) -> None:
    async with open_provenance_tools() as tools:
        await write_and_commit(tools)
        await open_pr(tools, body="x" * 65536)

    body = github.opened[0]["body"]
    assert len(body) <= 65536
    assert parse_trailers(body)[-1] == "Agentic-Node: writer"


async def test_the_plan_shows_the_body_the_real_call_posts(
    open_provenance_tools: OpenTools, github: FakeGithub
) -> None:
    async with open_provenance_tools() as tools:
        await write_and_commit(tools)
        plan = plan_data(await open_pr(tools, body="Please review.", plan=True))
        real = await open_pr(tools, body="Please review.", expect=plan.expect)

    assert real.data is not None
    assert plan.body == github.opened[0]["body"]
    assert "Agentic-Node: writer" in (plan.body or "")
    assert compare(plan, real.data) == []


async def test_a_follow_ups_comment_lists_the_trailers_of_what_it_pushed(
    open_tools: OpenTools,
    sandbox: Sandbox,
    run_id: UUID,
    remote_url: str,
    github: FakeGithub,
) -> None:
    branch = f"agent/{run_id}/writer"
    async with open_tools() as tools:
        await write_and_commit(tools)
        first = await open_pr(tools)
    assert first.data is not None
    review = PullRequestTarget(
        number=1,
        url="https://github.com/acme/hello/pull/1",
        head_branch=branch,
        after_sha=str(first.data["commit"]),
        author="alice",
    )
    target = GithubTarget(
        installation_id=42,
        full_name="acme/hello",
        remote_url=remote_url,
        review=review,
        workflow="build@v3",
    )

    async with (
        open_repo_tools(sandbox, run_id=run_id, writers={"writer"}, workflow="build@v3") as repo,
        open_github_tools(github, target, sandbox, run_id=run_id, writers={"writer"}) as gh,
    ):
        tools = RunTools([repo, gh])
        await commit_more(tools)
        plan = plan_data(await open_pr(tools, plan=True))
        output = await open_pr(tools, expect=plan.expect)

    assert not output.is_error, output.text
    (_, _, comment) = github.posted[0]
    assert comment == plan.body
    assert f"Agentic-Run: {run_id}\nAgentic-Workflow: build@v3\nAgentic-Node: writer" in comment
    assert "Edited-by" not in comment and "alice" in comment


async def test_the_body_names_the_run_record_when_the_engine_plans_it(
    open_provenance_tools: OpenTools, run_id: UUID, github: FakeGithub
) -> None:
    """14.5: `record` is the engine's (no agent sees it); the line goes before the trailers."""
    async with open_provenance_tools() as tools:
        definition = next(d for d in tools.definitions() if d.name == "github.openPR")
        await write_and_commit(tools)
        plan = plan_data(await open_pr(tools, body="Please review.", plan=True, record=True))
        real = await open_pr(tools, body="Please review.", expect=plan.expect, record=True)

    properties = definition.input_schema["properties"]
    assert isinstance(properties, dict) and "record" not in properties
    body = github.opened[0]["body"]
    assert f"Its run record: `runs/{run_id}/` on the `agentic/runs/v1` branch" in body
    assert parse_trailers(body)[-1] == "Agentic-Node: writer"
    assert plan.body == body
    assert real.data is not None and compare(plan, real.data) == []
