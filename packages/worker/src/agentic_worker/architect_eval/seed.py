"""The workspace an evaluation runs in (9.10).

`seed_eval_workspace` makes a new workspace of its own (never a real one, so no eval draft shows
up in a team's Architect pages and the results do not depend on a team's data), stores the
recorded repo profiles of the cases as its profile cache, and each chat case's stored workflow as
version 1. It adds no workspace templates: the Architect is offered the built-in ones only, so a
run's result does not depend on what a team has rated. Its drafts are never stored (`propose_ops`
stores nothing).

`connect_copilot` and `connect_claude` give the workspace the provider's credentials, from the
environment or a connection of the dev stack. A token is never printed or written to a report.
"""

import asyncio
import json
import os
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import JsonValue, SecretStr, TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.architect_eval import ArchitectEvalCase
from agentic_engine.spec import GraphOp
from agentic_github import GithubUserAuth, UserGrant, user_access_token
from agentic_secrets import KeyProvider
from agentic_store import (
    ProfileKey,
    create_workflow,
    create_workspace,
    get_github_user_connection,
    insert_facts,
    put_connection,
    put_github_user_connection,
    set_summary,
)
from agentic_tools.architect import DraftBase
from agentic_worker.architect import GoalFile
from agentic_worker.architect_eval.loader import load_goal_file, load_profile

COPILOT_TOKEN_ENV = "AGENTIC_EVAL_COPILOT_TOKEN"
CLAUDE_KEY_ENV = "ANTHROPIC_API_KEY"
GITHUB_USER_URL = "https://api.github.com/user"
_OPS = TypeAdapter[list[GraphOp]](list[GraphOp])


class SeedError(Exception):
    """The workspace could not be given what the evaluation needs; `str(e)` says what."""


@dataclass(frozen=True)
class EvalWorkspace:
    """A seeded workspace and the base each case starts from."""

    id: UUID
    bases: dict[str, DraftBase]
    goal_files: dict[str, GoalFile] = field(default_factory=dict[str, GoalFile])
    """The goal file of each case that has one (9.11), by case id."""


def draft_base(case: ArchitectEvalCase) -> DraftBase:
    """The base of a case: a new workflow, or its stored workflow (case id) at version 1 with the
    person's unsaved edits on top."""
    if case.base.spec is None:
        assert case.base.name is not None
        return DraftBase(name=case.base.name)
    pending = _OPS.validate_python(case.base.pending_ops) if case.base.pending_ops else None
    return DraftBase(
        workflow_id=case.id, base_version=1, pending_ops=tuple(pending) if pending else None
    )


async def seed_eval_workspace(
    sessions: async_sessionmaker[AsyncSession],
    cases: Sequence[ArchitectEvalCase],
    root: Path,
    *,
    name: str | None = None,
) -> EvalWorkspace:
    """A new workspace named `architect-eval-<date>-<id>` holding the profiles and stored bases
    of `cases`."""
    workspace = await create_workspace(
        sessions, name or f"architect-eval-{date.today().isoformat()}-{uuid4().hex[:6]}"
    )
    profiles = {c.profile for c in cases}
    for profile_name in sorted(profiles):
        doc = load_profile(root, profile_name)
        facts = doc.facts.model_dump(mode="json")
        key = ProfileKey(workspace.id, doc.repo, doc.sha, doc.facts.profiler_version)
        await insert_facts(sessions, key, facts, None)
        if doc.summary is not None:
            await set_summary(
                sessions, key, doc.summary, "recorded", doc.summary_model or "recorded"
            )
    bases: dict[str, DraftBase] = {}
    for case in cases:
        if case.base.spec is not None:
            spec: dict[str, JsonValue] = {**case.base.spec, "id": case.id}
            await create_workflow(sessions, workspace.id, spec)
        bases[case.id] = draft_base(case)
    return EvalWorkspace(
        workspace.id, bases, {c.id: load_goal_file(root, c) for c in cases if c.goal_file}
    )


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
        raw = os.environ.get(COPILOT_TOKEN_ENV)
        if not raw:
            raise SeedError(
                f"set {COPILOT_TOKEN_ENV}, or pass --connection with --source-workspace"
            )
        token = SecretStr(raw)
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
