"""What a golden run's judge reads (17.2): what the run was asked for, the repo's files at the
pinned commit and what the run produced. All of it, or a reason why not: nothing is cut."""

import asyncio
import subprocess
import tempfile
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Final
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.golden import CaseBase, GoldenCase, short_reason
from agentic_engine.templates import get_template
from agentic_runtime.paths import first_match
from agentic_store import get_run_artifact, saved_changes
from agentic_worker.golden_eval.collect import FINDINGS, fetch_commit, git_in

Sessions = async_sessionmaker[AsyncSession]

REPORT: Final = "report.md"
MAX_REPO_BYTES: Final = 200_000
MAX_OUTPUT_CHARS: Final = 150_000


@dataclass(frozen=True)
class TextFile:
    path: str
    text: str | None
    """`None` for a binary file: it is listed by name."""


RepoContents = Callable[[str, str], Awaitable[list[TextFile]]]
"""The files of a repo (`url`) at a commit, with their text."""


@dataclass(frozen=True)
class Material:
    asked: dict[str, JsonValue]
    repo: tuple[TextFile, ...]
    output: tuple[TextFile, ...]

    def with_output(self, output: list[TextFile]) -> "Material":
        return replace(self, output=tuple(output))


def fenced(text: str) -> str:
    """`text` in a Markdown code fence it cannot close, so that nothing in it is rendered."""
    fence = "~~~~"
    while fence in text:
        fence += "~"
    return f"{fence}markdown\n{text.rstrip()}\n{fence}\n"


class TooLargeError(Exception):
    """The repo or the output is over the cap."""


def _decoded(data: bytes) -> str | None:
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def read_tree(folder: str, ref: str, reads: Sequence[str] = ()) -> list[TextFile]:
    """The files of the commit `ref` of the repo in `folder`; with `reads`, only those under one
    of its globs. The size cap applies to what is read."""
    listed = git_in(folder, "ls-tree", "-r", "-z", "-l", ref).decode("utf-8", "replace")
    files: list[TextFile] = []
    size = 0
    for entry in filter(None, listed.split("\0")):
        meta, path = entry.split("\t", 1)
        _mode, kind, blob, _length = meta.split()
        if reads and first_match(tuple(reads), path) is None:
            continue
        if kind != "blob":  # a submodule
            files.append(TextFile(path, None))
            continue
        text = _decoded(git_in(folder, "cat-file", "blob", blob))
        if text is not None:
            size += len(text.encode())
            if size > MAX_REPO_BYTES:
                raise TooLargeError(f"the repo's text is over {MAX_REPO_BYTES} bytes")
        files.append(TextFile(path, text))
    return files


def _contents(url: str, sha: str) -> list[TextFile]:
    with tempfile.TemporaryDirectory() as folder:
        fetch_commit(folder, url, sha)
        return read_tree(folder, "FETCH_HEAD")


async def repo_contents(url: str, sha: str) -> list[TextFile]:
    """Anonymously: golden repos are public."""
    return await asyncio.to_thread(_contents, url, sha)


def asked_of(case: GoldenCase) -> dict[str, JsonValue]:
    """What the run was asked to do: the template, its options as they took effect (the models
    left out) and the input."""
    template = get_template(case.template)
    assert template is not None  # the case was validated
    options = template.params.model_validate(case.parameters).model_dump(mode="json")
    return {
        "template": template.name,
        "description": template.description,
        "options": {
            key: value for key, value in options.items() if value is not None and "model" not in key
        },
        "input": case.input,
    }


async def _output(sessions: Sessions, run_id: UUID) -> list[TextFile] | str:
    files: dict[str, str] = {}
    for row in await saved_changes(sessions, run_id):
        if row.kind == "wip":
            continue
        if row.changes is None:
            return "a saved branch has no list of its changes"
        for change in row.changes:
            if change.status == "deleted":
                files[change.path] = "(deleted by the run)"
            elif change.after is None:
                return f"the content of {change.path} was not kept"
            else:
                files[change.path] = change.after
    for name in (FINDINGS, REPORT):
        found = await get_run_artifact(sessions, run_id, name)
        if found is not None:
            files[name] = found[0].content
    if not files:
        return "the run produced no output"
    if sum(map(len, files.values())) > MAX_OUTPUT_CHARS:
        return f"the output is over {MAX_OUTPUT_CHARS} characters"
    return [TextFile(path, files[path]) for path in sorted(files)]


async def gather(
    sessions: Sessions,
    run_id: UUID,
    case: CaseBase,
    contents: RepoContents = repo_contents,
    asked: dict[str, JsonValue] | None = None,
) -> Material | str:
    """The material of one run, or the reason there is none. `asked` says what the run was asked
    to do; a template's case builds its own."""
    output = await _output(sessions, run_id)
    if isinstance(output, str):
        return output
    try:
        repo = await contents(case.repo, case.sha)
    except TooLargeError as e:
        return str(e)
    except (OSError, subprocess.SubprocessError) as e:
        return short_reason(f"the repo at {case.sha[:7]} could not be read: {e}")
    if asked is None:
        assert isinstance(case, GoldenCase)
        asked = asked_of(case)
    return Material(asked=asked, repo=tuple(repo), output=tuple(output))
