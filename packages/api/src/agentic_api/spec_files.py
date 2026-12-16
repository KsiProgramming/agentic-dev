"""A Markdown file a person gives the platform as text to work from: a run's spec file (7.7) and
an Architect draft's goal file (9.11). One rule for what such a file is, so a name or path check
cannot drift between the two.

`load_spec_file` takes the request's `{source: upload | repo}` and returns the stored shape
`{source, name, path, ref, size, sha256, text}`, or raises `SpecFileError`, which each route turns
into its own HTTP error. The file is data: it is read, checked and kept, never interpreted.
"""

import hashlib
from typing import Annotated, Literal
from uuid import UUID

from fastapi import status
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_github import GithubApiError, InstallationNotFoundError, NotAFileError
from agentic_github.platform import GithubPlatform
from agentic_store import get_github_installation

MAX_SPEC_FILE_BYTES = 256 * 1024
"""The largest spec file a run may be given (7.7), as UTF-8."""

SPEC_FILE_EXTENSIONS = (".md", ".markdown")
"""What a spec file's name may end with."""

NO_GITHUB = (
    "the workflow uses github.* tools, but the workspace has no GitHub connection; "
    "install the GitHub App first"
)
NO_GITHUB_FOR_FILE = (
    "a file from the repo needs the workspace's GitHub connection; install the GitHub App first"
)


class SpecFileUpload(BaseModel):
    """A Markdown spec file the person starting the run uploads (7.7)."""

    model_config = ConfigDict(extra="forbid")

    source: Literal["upload"]
    name: str = Field(
        min_length=1,
        max_length=255,
        description="The file's name, ending in `.md` or `.markdown`, with no folder.",
        examples=["csv-export.md"],
    )
    content: str = Field(description="The file's text, at most 256 KB as UTF-8, not empty.")


class SpecFileFromRepo(BaseModel):
    """A Markdown spec file in the run's repo, read at the run's ref when it is created (7.7)."""

    model_config = ConfigDict(extra="forbid")

    source: Literal["repo"]
    path: str = Field(
        min_length=1,
        max_length=1024,
        description="The file's path from the repo's root, ending in `.md` or `.markdown`.",
        examples=["docs/spec.md"],
    )


type SpecFileSource = Annotated[SpecFileUpload | SpecFileFromRepo, Field(discriminator="source")]


class RunSpecFile(BaseModel):
    """The spec file a run was given (7.7), without its text: that is the run artifact
    `spec-input.md`."""

    source: Literal["upload", "repo"]
    name: str = Field(description="The file's name: the uploaded one, or the path's last part.")
    path: str | None = Field(default=None, description="Its path in the repo, if read from it.")
    ref: str | None = Field(
        default=None, description="The branch it was read at; `null` for the default branch."
    )
    size: int = Field(description="Its size in bytes, as UTF-8.")
    sha256: str


class SpecFileError(Exception):
    """A file that cannot be used: `code` is a fixed word, `status` the HTTP status it maps to
    (422 for the file, 409 with no GitHub connection, 502 when GitHub fails)."""

    def __init__(
        self, code: str, message: str, http_status: int = status.HTTP_422_UNPROCESSABLE_CONTENT
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = http_status


def repo_path(raw: str) -> str:
    """`raw` as a path from the repo's root (a leading `/` dropped), or `path_invalid`."""
    path = raw.strip().lstrip("/")
    parts = path.split("/")
    if (
        not path
        or "\\" in path
        or any(part in {"", ".", ".."} or part.lower() == ".git" for part in parts)
    ):
        raise SpecFileError(
            "path_invalid",
            f"{raw!r} is not a path in the repo; give one like docs/spec.md, with no '..'",
        )
    return path


def _too_large(what: str, max_bytes: int, code: str) -> SpecFileError:
    return SpecFileError(code, f"{what} is over {max_bytes // 1024} KB")


async def load_spec_file(
    given: SpecFileUpload | SpecFileFromRepo,
    *,
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    github: GithubPlatform | None,
    full_name: str | None,
    ref: str | None,
    max_bytes: int = MAX_SPEC_FILE_BYTES,
    too_large_code: str = "spec_file_invalid",
    no_github: str = NO_GITHUB,
    no_repo: str = "a spec file from the repo needs the run's repo, on GitHub",
) -> dict[str, JsonValue]:
    """The checked file: uploaded, or read from `full_name` at `ref` (the default branch when
    `None`) through the GitHub App. Raises `SpecFileError`: `spec_file_invalid` (not Markdown, not
    UTF-8, empty, a name with a folder), `too_large_code` over `max_bytes`, `path_invalid`,
    `path_not_found`, `not_a_file`, `409` with no GitHub connection and `502` when GitHub could
    not be asked."""
    path: str | None = None
    file_ref: str | None = None
    text = ""
    if isinstance(given, SpecFileUpload):
        name, text = given.name.strip(), given.content
        if "/" in name or "\\" in name:
            raise SpecFileError("spec_file_invalid", "the file's name must not name a folder")
    else:
        path = repo_path(given.path)
        name = path.rsplit("/", 1)[-1]
        file_ref = ref
    if not name.lower().endswith(SPEC_FILE_EXTENSIONS):
        raise SpecFileError("spec_file_invalid", f"{name} is not a Markdown file (.md)")
    if path is not None:  # read only once the name is known to be Markdown
        text = await _read_repo_file(
            sessions,
            workspace_id,
            github,
            full_name,
            ref,
            path,
            max_bytes,
            too_large_code,
            no_github,
            no_repo,
        )
    try:
        data = text.encode()
    except UnicodeEncodeError:
        raise SpecFileError("spec_file_invalid", f"{name} is not UTF-8 text") from None
    if not text.strip():
        raise SpecFileError("spec_file_invalid", f"{name} is empty")
    if len(data) > max_bytes:
        raise _too_large(name, max_bytes, too_large_code)
    return {
        "source": given.source,
        "name": name,
        "path": path,
        "ref": file_ref,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "text": text,
    }


async def _read_repo_file(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    github: GithubPlatform | None,
    full_name: str | None,
    ref: str | None,
    path: str,
    max_bytes: int,
    too_large_code: str,
    no_github: str,
    no_repo: str,
) -> str:
    if full_name is None:
        raise SpecFileError("path_invalid", no_repo)
    installation = await get_github_installation(sessions, workspace_id)
    if installation is None or github is None:
        raise SpecFileError("no_github", no_github, status.HTTP_409_CONFLICT)
    where = f"{full_name} at {ref}" if ref else f"{full_name}'s default branch"
    try:
        found = await github.file_at(installation, full_name, path, ref)
    except NotAFileError:
        raise SpecFileError("not_a_file", f"{path} is not a file in {where}") from None
    except (GithubApiError, InstallationNotFoundError) as e:
        raise SpecFileError(
            "github_error",
            f"GitHub could not be asked for {path}: {e}",
            status.HTTP_502_BAD_GATEWAY,
        ) from None
    if found is None:
        raise SpecFileError("path_not_found", f"{path} is not in {where}")
    if found.content is None or found.size > max_bytes:
        raise _too_large(path, max_bytes, too_large_code)
    try:
        return found.content.decode()
    except UnicodeDecodeError:
        raise SpecFileError("spec_file_invalid", f"{path} is not UTF-8 text") from None
