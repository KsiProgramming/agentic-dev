"""What the evaluations share (9.10, 17.1): the provider credential of an evaluation's own
workspace, writing a report as JSON and naming the commit that was evaluated.

A token is never printed or written to a report."""

import asyncio
import json
import os
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_github import GithubUserAuth, UserGrant, user_access_token
from agentic_secrets import KeyProvider
from agentic_store import get_github_user_connection, put_connection, put_github_user_connection

COPILOT_TOKEN_ENV = "AGENTIC_EVAL_COPILOT_TOKEN"
CLAUDE_KEY_ENV = "ANTHROPIC_API_KEY"
GITHUB_USER_URL = "https://api.github.com/user"


class SeedError(Exception):
    """The workspace could not be given what the evaluation needs; `str(e)` says what."""


async def connect_copilot(
    sessions: async_sessionmaker[AsyncSession],
    keys: KeyProvider,
    workspace_id: UUID,
    *,
    source: tuple[UUID, UUID, GithubUserAuth | None] | None = None,
) -> tuple[UUID, str]:
    """Give the workspace a personal Copilot connection and return `(id, login)`.

    With `source` (`(workspace id, connection id, OAuth app)`) the token of that connection of
    the dev stack is copied; otherwise the token in `AGENTIC_EVAL_COPILOT_TOKEN` is used, and
    GitHub says whose it is. Raises `SeedError` when neither is there."""
    if source is not None:
        source_workspace, connection_id, auth = source
        found = await get_github_user_connection(sessions, source_workspace, connection_id)
        if found is None or auth is None:
            raise SeedError(
                "that personal connection was not found, or the worker has no GitHub OAuth app "
                "to read it (GITHUB_USER_CLIENT_ID)"
            )
        token = await user_access_token(sessions, keys, auth, source_workspace, connection_id)
        user_id, login = found.github_user_id, found.login
    else:
        found_token = token_from_env()
        if found_token is None:
            raise SeedError(
                f"set {COPILOT_TOKEN_ENV}, or pass --connection with --source-workspace"
            )
        token = found_token
        user_id, login = await _github_user(token)
    info = await put_github_user_connection(
        sessions,
        keys,
        workspace_id,
        github_user_id=user_id,
        login=login,
        scopes=None,
        secret=UserGrant(token).to_secret(),
    )
    return info.id, info.login


async def connect_claude(
    sessions: async_sessionmaker[AsyncSession], keys: KeyProvider, workspace_id: UUID
) -> None:
    """Store `ANTHROPIC_API_KEY` as the workspace's Claude connection."""
    key = os.environ.get(CLAUDE_KEY_ENV)
    if not key:
        raise SeedError(f"set {CLAUDE_KEY_ENV} to run the evaluation on Claude")
    await put_connection(sessions, keys, workspace_id, "claude", SecretStr(key))


def token_from_env() -> SecretStr | None:
    """The token of `AGENTIC_EVAL_COPILOT_TOKEN`, trimmed. One with a space or a line break inside
    is refused here: the HTTP client's own error would print it."""
    raw = os.environ.get(COPILOT_TOKEN_ENV, "").strip()
    if not raw:
        return None
    if not raw.isprintable() or any(c.isspace() for c in raw):
        raise SeedError(f"{COPILOT_TOKEN_ENV} is not a token: it holds spaces or line breaks")
    return SecretStr(raw)


def _fetch_user(token: str) -> tuple[int, str]:
    request = urllib.request.Request(
        GITHUB_USER_URL,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = json.loads(response.read())
    except urllib.error.HTTPError as e:
        raise SeedError(f"GitHub refused the token (HTTP {e.code})") from None
    except OSError as e:
        raise SeedError(f"GitHub could not be reached: {type(e).__name__}") from None
    return int(body["id"]), str(body["login"])


async def _github_user(token: SecretStr) -> tuple[int, str]:
    """Whose token it is: `(id, login)`, from GitHub."""
    return await asyncio.to_thread(_fetch_user, token.get_secret_value())


def write_json(path: Path, model: BaseModel) -> None:
    """`model` as indented JSON with LF line ends, keys in the model's order."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(json.loads(model.model_dump_json()), indent=2, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def git_commit() -> str | None:
    """The commit of the checkout this runs in, or `None` outside one."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None
