"""`github.pushRunRecord` (14.5): the run record pushed to `agentic/runs/v1` of a bare repo that
stands in for GitHub, with the real `push_record`; its plan; its errors. No sandbox: the record is
pushed from the worker, never from inside the run's container."""

import os
import subprocess
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue, SecretStr

from agentic_github import InstallationNotFoundError, RecordPushError, RepoInfo
from agentic_github.record import RecordPushResult
from agentic_runtime import ToolOutput
from agentic_runtime.plans import WritePlan, compare
from agentic_tools.github import GithubTarget, RunRecordFiles, open_github_tools
from agentic_tools.testing import FakeGithub

TOKEN = "ghs_recordtoken0005"
RUN = UUID("00000000-0000-4000-8000-000000000145")


def git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    path = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(path))
    return path.resolve()


class Source:
    """The worker's record source, as the tool sees it: the files as they are now."""

    def __init__(self, *, include_prompts: bool = False, fail: bool = False) -> None:
        self.include_prompts, self.fail, self.built = include_prompts, fail, 0
        self.summary = "# Run\n\n- Pull request: not yet\n"

    async def __call__(self) -> RunRecordFiles:
        if self.fail:
            raise RuntimeError("the database is gone")
        self.built += 1
        return RunRecordFiles(
            files={
                f"runs/{RUN}/record.json": b'{"schema_version": 1}\n',
                f"runs/{RUN}/summary.md": self.summary.encode(),
            },
            include_prompts=self.include_prompts,
        )


def public_repo(github: FakeGithub, *, private: bool) -> None:
    github.repos["acme/hello"] = RepoInfo(
        id=1,
        full_name="acme/hello",
        name="hello",
        owner="acme",
        private=private,
        default_branch="main",
        html_url="https://github.com/acme/hello",
    )


async def call(
    github: FakeGithub,
    remote: Path | None,
    source: Source | None,
    arguments: dict[str, JsonValue],
    **kwargs: object,
) -> ToolOutput:
    target = GithubTarget(
        installation_id=42,
        full_name="acme/hello",
        remote_url=remote.as_uri() if remote else None,
        workflow="audit@v2",
    )
    async with open_github_tools(
        github,
        target,
        None,
        run_id=RUN,
        writers=(),
        record=source,
        **kwargs,  # type: ignore[arg-type]
    ) as gh:
        return await gh.call("github.pushRunRecord", arguments, node_id="run_record")


async def test_the_tool_is_there_only_with_a_record_source() -> None:
    github = FakeGithub(TOKEN)
    target = GithubTarget(installation_id=1, full_name="acme/hello")
    async with open_github_tools(github, target, None, run_id=RUN, writers=()) as gh:
        without = {d.name for d in gh.definitions()}
    async with open_github_tools(
        github, target, None, run_id=RUN, writers=(), record=Source()
    ) as gh:
        definitions = {d.name: d for d in gh.definitions()}

    assert without == {"github.createRepo"}
    assert set(definitions) == {"github.createRepo", "github.pushRunRecord"}
    # Nothing an agent fills in: plan and expect are the engine's, as on `openPR`.
    shown = definitions["github.pushRunRecord"].input_schema.get("properties", {})
    assert isinstance(shown, dict) and set(shown) == {"description"}


async def test_it_pushes_the_record_to_the_orphan_branch_once(remote: Path) -> None:
    github = FakeGithub(TOKEN)
    source = Source()

    first = await call(github, remote, source, {})
    again = await call(github, remote, source, {})

    assert not first.is_error, first.text
    assert first.data is not None and again.data is not None
    commit = git(remote, "rev-parse", "refs/heads/agentic/runs/v1")
    assert first.data == {
        "branch": "agentic/runs/v1",
        "path": f"runs/{RUN}/",
        "commit": commit,
        "url": f"https://github.com/acme/hello/blob/{commit}/runs/{RUN}/summary.md",
        "repo": "acme/hello",
        "already_recorded": False,
    }
    assert git(remote, "show", f"agentic/runs/v1:runs/{RUN}/summary.md") == source.summary.strip()
    message = git(remote, "log", "-1", "--format=%B", "agentic/runs/v1")
    assert message.startswith(f"Record run {RUN}")
    assert f"Agentic-Run: {RUN}" in message and "Agentic-Node: run_record" in message
    assert "Agentic-Workflow: audit@v2" in message
    # The second call finds the folder on the branch and pushes nothing.
    assert again.data["already_recorded"] is True
    assert git(remote, "rev-parse", "refs/heads/agentic/runs/v1") == commit
    assert TOKEN not in first.text + again.text


async def test_the_plan_writes_nothing_and_matches_the_push(remote: Path) -> None:
    github = FakeGithub(TOKEN)
    public_repo(github, private=True)
    source = Source()

    output = await call(github, remote, source, {"plan": True})

    assert not output.is_error, output.text
    assert output.data is not None
    plan = WritePlan.model_validate(output.data)
    assert github.tokens_issued == 0
    assert git(remote, "for-each-ref") == ""
    assert plan.action == "push_record"
    assert plan.fields == {
        "repo": "acme/hello",
        "branch": "agentic/runs/v1",
        "path": f"runs/{RUN}/",
        "include_prompts": False,
        "public": False,
    }
    assert plan.body == source.summary
    assert plan.target.url == "https://github.com/acme/hello/tree/agentic/runs/v1"

    pushed = await call(github, remote, source, {"expect": plan.expect})
    assert pushed.data is not None
    assert compare(plan, pushed.data) == []


@pytest.mark.parametrize(
    ("private", "prompts", "public"),
    [(True, True, False), (False, False, True), (False, True, True)],
)
async def test_the_plan_says_whether_prompts_go_to_a_public_repo(
    private: bool, prompts: bool, public: bool
) -> None:
    """The gate warns when both are true; a repo the app cannot read counts as public."""
    github = FakeGithub(TOKEN)
    public_repo(github, private=private)

    output = await call(github, None, Source(include_prompts=prompts), {"plan": True})

    assert output.data is not None
    fields = WritePlan.model_validate(output.data).fields
    assert (fields["public"], fields["include_prompts"]) == (public, prompts)


async def test_an_unreadable_repo_counts_as_public() -> None:
    output = await call(FakeGithub(TOKEN), None, Source(), {"plan": True})

    assert output.data is not None
    assert WritePlan.model_validate(output.data).fields["public"] is True


def refusing(code: str):  # type: ignore[no-untyped-def]
    async def push(*args: object, **kwargs: object) -> RecordPushResult:
        raise RecordPushError(code, "the remote said no")

    return push


@pytest.mark.parametrize(
    ("code", "text"),
    [
        ("push_refused", "push_refused: "),
        ("push_failed", "push_failed: "),
    ],
)
async def test_a_refused_push_is_a_tool_error_with_its_code(code: str, text: str) -> None:
    output = await call(FakeGithub(TOKEN), None, Source(), {}, push_run_record=refusing(code))

    assert output.is_error
    assert text in output.text
    assert TOKEN not in output.text


async def test_a_missing_installation_is_not_connected() -> None:
    github = FakeGithub(TOKEN)
    github.refuse = InstallationNotFoundError(42)

    planned = await call(github, None, Source(), {"plan": True})

    assert planned.is_error and "github_not_connected" in planned.text


async def test_a_record_that_cannot_be_built_is_unavailable() -> None:
    output = await call(FakeGithub(TOKEN), None, Source(fail=True), {})

    assert output.is_error and "record_unavailable" in output.text
    assert "database" not in output.text


async def test_the_push_gets_the_installation_token(remote: Path) -> None:
    seen: list[tuple[str, SecretStr | None, str]] = []

    async def push(
        url: str,
        token: SecretStr | None,
        branch: str,
        files: object,
        message: str,
        run_id: str,
        **kwargs: object,
    ) -> RecordPushResult:
        seen.append((url, token, branch))
        assert sorted(files) == ["record.json", "summary.md"]  # type: ignore[call-overload]
        return RecordPushResult("d" * 40, already_recorded=False)

    github = FakeGithub(TOKEN)
    output = await call(github, remote, Source(), {}, push_run_record=push)

    assert not output.is_error, output.text
    [(url, token, branch)] = seen
    assert url == remote.as_uri() and branch == "agentic/runs/v1"
    assert token is not None and token.get_secret_value() == TOKEN
    assert github.tokens_issued == 1
