"""Pushing a run's record to the record branch of its repo (14.5), on the worker host.

The record branch (`agentic/runs` by default) is an orphan: no code, one folder per run
(`runs/<run_id>/record.json` and `summary.md`). Each push builds one commit with git plumbing in a
throwaway repo (a depth-1 fetch of the tip, a temporary index, `commit-tree -p <tip>`), and pushes
it as a plain fast-forward, never forced. When another run's record landed first the push is
rejected as a non-fast-forward: fetch again and retry, up to `MAX_RETRIES` times.

The token reaches git through the environment like `push_bundle` does. Errors carry a fixed
message and a code, never git's own words, so no token or host path can leak.
"""

import asyncio
import contextlib
import os
import re
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pydantic import SecretStr

from agentic_github.push import PUSH_TIMEOUT_S, auth_env

MAX_RETRIES = 3
DEFAULT_AUTHOR = ("Agentic", "agentic@users.noreply.github.com")

PUSH_REFUSED = "push_refused"
PUSH_FAILED = "push_failed"
RETRIES_EXHAUSTED = "retries_exhausted"

README = """\
# Agentic run records

This branch is a record of agentic runs. It holds no code: it is not meant to be merged or
checked out into a working tree.

There is one folder per run, `runs/<run id>/`:

- `summary.md` is the readable account of the run: what was asked, what was done, what it cost.
  Start there.
- `record.json` is the same record as data.

Commits are added by the platform, one per run, and the branch is never rewritten.
"""

_MESSAGES = {
    PUSH_REFUSED: "GitHub refused the run record push (branch protection, a ruleset or a hook)",
    PUSH_FAILED: "the run record could not be pushed",
    RETRIES_EXHAUSTED: "the run record branch kept moving; gave up after several attempts",
}
_BRANCH = re.compile(r"^[A-Za-z0-9._/][A-Za-z0-9._/-]*$")
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_REFUSED = (
    "remote rejected",
    "protected branch",
    "gh006",
    "gh013",
    "pre-receive hook declined",
    "hook declined",
)
_MOVED = (
    "non-fast-forward",
    "fetch first",
    "stale info",
    "failed to update ref",  # a concurrent push holds the ref lock
    "cannot lock ref",
    "reference already exists",  # two runs created the branch at once
)


class RecordPushError(RuntimeError):
    """The record could not be pushed. `code` is `push_refused`, `push_failed` or
    `retries_exhausted`; the message is fixed text, never git's output."""

    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(message or _MESSAGES.get(code, _MESSAGES[PUSH_FAILED]))
        self.code = code


@dataclass(frozen=True)
class RecordPushResult:
    commit: str
    """The commit on the record branch that holds the record (the tip when already recorded)."""
    already_recorded: bool


@dataclass(frozen=True)
class _Out:
    code: int
    stdout: str
    stderr: str


class _Runner:
    def __init__(
        self, repo: Path, remote_url: str, token: SecretStr | None, timeout_s: float
    ) -> None:
        self.repo = repo
        self._timeout_s = timeout_s
        protocols = ["-c", "protocol.allow=never", "-c", "protocol.https.allow=always"]
        if remote_url.startswith("file://"):
            protocols += ["-c", "protocol.file.allow=always"]
        self._options = [
            *protocols,
            "-c", "core.hooksPath=" + os.devnull,
            "-c", "core.fsmonitor=false",
            "-c", "credential.helper=",
            "-c", "commit.gpgsign=false",
        ]  # fmt: skip
        self._env = {
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            **(auth_env(token) if token is not None else {}),
        }

    async def run(
        self,
        *args: str,
        stdin: bytes | None = None,
        env: Mapping[str, str] | None = None,
        cwd: Path | None = None,
        check: bool = True,
    ) -> _Out:
        try:
            proc = await asyncio.create_subprocess_exec(
                "git",
                *self._options,
                *args,
                cwd=cwd or self.repo,
                stdin=asyncio.subprocess.DEVNULL if stdin is None else asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={**self._env, **(env or {})},
            )
        except OSError:
            raise RecordPushError(PUSH_FAILED, "git is not available on this worker") from None
        try:
            async with asyncio.timeout(self._timeout_s):
                out, err = await proc.communicate(stdin)
        except TimeoutError:
            raise RecordPushError(PUSH_FAILED) from None
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
        result = _Out(
            proc.returncode or 0,
            out.decode("utf-8", errors="replace"),
            err.decode("utf-8", errors="replace"),
        )
        if check and result.code != 0:
            raise RecordPushError(PUSH_FAILED)
        return result


async def push_record(
    remote_url: str,
    token: SecretStr | None,
    branch: str,
    files: Mapping[str, bytes],
    message: str,
    run_id: str,
    *,
    author: tuple[str, str] = DEFAULT_AUTHOR,
    timeout_s: float = PUSH_TIMEOUT_S,
) -> RecordPushResult:
    """Add `runs/<run_id>/<name>` for every `files` entry (`record.json`, `summary.md`) to
    `branch` of `remote_url` as one commit with `message` (trailers already in), authored and
    committed by `author` (name, email). Creates the branch as an orphan with a `README.md` when
    it is absent. Nothing is pushed when `runs/<run_id>/record.json` is already on the tip.
    Raises `RecordPushError`."""
    if not _BRANCH.match(branch) or ".." in branch:
        raise RecordPushError(PUSH_FAILED, "not a branch name we push")
    if not _RUN_ID.match(run_id) or ".." in run_id:
        raise RecordPushError(PUSH_FAILED, "not a run id we record")
    if not (remote_url.startswith("https://") or remote_url.startswith("file://")):
        raise RecordPushError(PUSH_FAILED, "only https remotes are supported")
    for name in files:
        if "/" in name or name in {"", ".", ".."} or name.startswith("-"):
            raise RecordPushError(PUSH_FAILED, "not a record file name")
    ref = f"refs/heads/{branch}"
    folder = f"runs/{run_id}"
    work = Path(tempfile.mkdtemp(prefix="agentic-record-"))
    git = _Runner(work / "repo", remote_url, token, timeout_s)
    try:
        await git.run("init", "-q", str(work / "repo"), cwd=work)
        for _ in range(MAX_RETRIES + 1):
            tip = await _fetch_tip(git, remote_url, ref)
            if tip is not None:
                seen = await git.run("ls-tree", tip, f"{folder}/record.json")
                if seen.stdout.strip():
                    return RecordPushResult(tip, already_recorded=True)
            commit = await _commit(git, work, tip, folder, files, message, author)
            pushed = await git.run(
                "push", "--porcelain", "-q", remote_url, f"{commit}:{ref}", check=False
            )
            if pushed.code == 0:
                return RecordPushResult(commit, already_recorded=False)
            text = f"{pushed.stdout}\n{pushed.stderr}".lower()
            if any(word in text for word in _MOVED):
                continue
            if any(word in text for word in _REFUSED):
                raise RecordPushError(PUSH_REFUSED)
            raise RecordPushError(PUSH_FAILED)
        raise RecordPushError(RETRIES_EXHAUSTED)
    finally:
        await asyncio.to_thread(shutil.rmtree, work, ignore_errors=True)


async def _fetch_tip(git: _Runner, remote_url: str, ref: str) -> str | None:
    """The branch's tip, fetched at depth 1, or `None` when the branch does not exist."""
    listed = (await git.run("ls-remote", remote_url, ref)).stdout.split()
    if not listed:
        return None
    sha = listed[0]
    if not _SHA.match(sha):
        raise RecordPushError(PUSH_FAILED)
    await git.run("fetch", "-q", "--no-tags", "--depth", "1", remote_url, sha)
    return sha


async def _commit(
    git: _Runner,
    work: Path,
    tip: str | None,
    folder: str,
    files: Mapping[str, bytes],
    message: str,
    author: tuple[str, str],
) -> str:
    entries = {f"{folder}/{name}": data for name, data in files.items()}
    if tip is None:
        entries["README.md"] = README.encode()
    index = {"GIT_INDEX_FILE": str(work / "index")}
    (work / "index").unlink(missing_ok=True)
    if tip is not None:
        await git.run("read-tree", tip, env=index)
    for path, data in entries.items():
        blob = (await git.run("hash-object", "-w", "--stdin", stdin=data)).stdout.strip()
        await git.run("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=index)
    tree = (await git.run("write-tree", env=index)).stdout.strip()
    name, email = author
    identity = {
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
    }
    parent = ["-p", tip] if tip is not None else []
    made = await git.run(
        "commit-tree", tree, *parent, "-F", "-", stdin=message.encode(), env=identity
    )
    return made.stdout.strip()
