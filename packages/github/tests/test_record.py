"""`push_record` against a local bare repo standing in for GitHub (a `file://` remote)."""

import asyncio
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from agentic_github import RecordPushError, push_record

BRANCH = "agentic/runs"
TOKEN = SecretStr("ghs_recordtoken0042")
_ENV = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
_ID = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *_ID, *args], cwd=cwd, env=_ENV, check=check, capture_output=True, text=True
    )


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    """A bare repo with one commit on `main`."""
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "-q", "-b", "main")
    (source / "code.py").write_text("print('hi')\n")
    git(source, "add", "-A")
    git(source, "commit", "-q", "-m", "one")
    bare = (tmp_path / "remote.git").resolve()
    git(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    return bare


def files(run_id: str) -> dict[str, bytes]:
    return {"record.json": b'{"run": "%s"}\n' % run_id.encode(), "summary.md": b"# Run\n"}


async def record(bare: Path, run_id: str, *, branch: str = BRANCH):
    return await push_record(
        bare.as_uri(),
        TOKEN,
        branch,
        files(run_id),
        f"Record run {run_id}\n\nAgentic-Run: {run_id}\n",
        run_id,
        author=("Agent Bot", "agent@example.invalid"),
    )


def tree(bare: Path, ref: str = BRANCH) -> list[str]:
    return git(bare, "ls-tree", "-r", "--name-only", ref).stdout.split()


async def test_first_push_creates_an_orphan_with_a_readme(remote: Path) -> None:
    result = await record(remote, "run-1")
    assert not result.already_recorded
    assert git(remote, "rev-parse", BRANCH).stdout.strip() == result.commit
    assert git(remote, "rev-list", "--parents", "-n1", BRANCH).stdout.split() == [result.commit]
    assert git(remote, "merge-base", BRANCH, "main", check=False).returncode != 0
    assert tree(remote) == ["README.md", "runs/run-1/record.json", "runs/run-1/summary.md"]
    assert git(remote, "show", f"{BRANCH}:runs/run-1/record.json").stdout == '{"run": "run-1"}\n'
    assert "Agentic-Run: run-1" in git(remote, "log", "-1", "--format=%B", BRANCH).stdout
    assert git(remote, "log", "-1", "--format=%an <%ae>|%cn <%ce>", BRANCH).stdout.strip() == (
        "Agent Bot <agent@example.invalid>|Agent Bot <agent@example.invalid>"
    )


async def test_second_run_adds_a_commit_and_keeps_the_rest(remote: Path) -> None:
    first = await record(remote, "run-1")
    second = await record(remote, "run-2")
    assert git(remote, "rev-parse", f"{BRANCH}^").stdout.strip() == first.commit
    assert second.commit != first.commit
    assert tree(remote) == [
        "README.md",
        "runs/run-1/record.json",
        "runs/run-1/summary.md",
        "runs/run-2/record.json",
        "runs/run-2/summary.md",
    ]


async def test_concurrent_pushes_both_land(remote: Path) -> None:
    a, b = await asyncio.gather(record(remote, "run-a"), record(remote, "run-b"))
    assert not a.already_recorded and not b.already_recorded
    names = tree(remote)
    for run in ("run-a", "run-b"):
        assert f"runs/{run}/record.json" in names
    assert "README.md" in names


async def test_repeated_call_pushes_nothing(remote: Path) -> None:
    first = await record(remote, "run-1")
    again = await record(remote, "run-1")
    assert again.already_recorded
    assert again.commit == first.commit
    assert git(remote, "rev-parse", BRANCH).stdout.strip() == first.commit
    assert git(remote, "rev-list", "--count", BRANCH).stdout.strip() == "1"


async def test_refusing_hook_gives_push_refused(remote: Path) -> None:
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'secret nope' >&2\nexit 1\n", newline="\n")
    hook.chmod(0o755)
    with pytest.raises(RecordPushError) as raised:
        await record(remote, "run-1")
    assert raised.value.code == "push_refused"
    assert TOKEN.get_secret_value() not in str(raised.value)
    assert "secret nope" not in str(raised.value)
    assert git(remote, "rev-parse", "--verify", "-q", BRANCH, check=False).returncode != 0


async def test_unreachable_remote_gives_push_failed_without_the_token(tmp_path: Path) -> None:
    with pytest.raises(RecordPushError) as raised:
        await record(tmp_path / "missing.git", "run-1")
    assert raised.value.code == "push_failed"
    assert TOKEN.get_secret_value() not in str(raised.value)
    assert str(tmp_path) not in str(raised.value)


async def test_retries_are_bounded(remote: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A tip that moves under every attempt ends in `retries_exhausted`."""
    import agentic_github.record as module

    await record(remote, "run-0")
    real = module._fetch_tip  # pyright: ignore[reportPrivateUsage]
    calls = 0

    async def moving(git: Any, remote_url: str, ref: str) -> str | None:
        nonlocal calls
        tip = await real(git, remote_url, ref)
        calls += 1
        # Someone else lands a record between our fetch and our push.
        monkeypatch.setattr(module, "_fetch_tip", real)
        await record(remote, f"other-{calls}")
        monkeypatch.setattr(module, "_fetch_tip", moving)
        return tip

    monkeypatch.setattr(module, "_fetch_tip", moving)
    with pytest.raises(RecordPushError) as raised:
        await record(remote, "run-1")
    assert raised.value.code == "retries_exhausted"
    assert calls == module.MAX_RETRIES + 1


@pytest.mark.parametrize(
    ("url", "branch", "run_id"),
    [
        ("http://example.invalid/x.git", BRANCH, "run-1"),
        ("file:///x", "-bad", "run-1"),
        ("file:///x", "a..b", "run-1"),
        ("file:///x", BRANCH, "../run"),
    ],
)
async def test_rejects_bad_inputs(url: str, branch: str, run_id: str) -> None:
    with pytest.raises(RecordPushError) as raised:
        await push_record(url, TOKEN, branch, files("x"), "m", run_id)
    assert raised.value.code == "push_failed"
