"""The workspace a golden evaluation runs in (17.1): its own, so its runs never show up in a
team's Runs, Inbox or cost, with the provider's credential, a GitHub installation and a short
sandbox time to live, so the sandboxes of cancelled runs do not pile up."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.policy import PolicyOverrides
from agentic_github import FAKE_ACCOUNT, FAKE_INSTALLATION_ID
from agentic_runtime import Provider
from agentic_secrets import KeyProvider
from agentic_store import (
    create_workspace,
    get_github_installation,
    list_connections,
    list_github_user_connections,
    put_github_connection,
    replace_policy_overrides,
)
from agentic_worker.evaluation import (
    COPILOT_TOKEN_ENV,
    SeedError,
    connect_claude,
    connect_copilot,
)
from agentic_worker.main import WorkerSettings, build_github_user

Sessions = async_sessionmaker[AsyncSession]
SANDBOX_TTL_S: Final = 60


@dataclass(frozen=True)
class GoldenWorkspace:
    id: UUID
    provider: Provider
    copilot_connection: tuple[UUID, str] | None = None
    """Of the runs on Copilot, or of the judge alone when only it is on Copilot."""


async def pick_source(sessions: Sessions, workspace_id: UUID) -> UUID:
    """The only usable personal Copilot connection of `workspace_id`; `SeedError` when there is
    none or more than one."""
    usable = [
        c
        for c in await list_github_user_connections(sessions, workspace_id)
        if c.needs_attention is None
    ]
    if not usable:
        raise SeedError(
            f"workspace {workspace_id} has no usable Copilot connection: connect one in "
            f"Settings > Integrations, pass --source-workspace, or set {COPILOT_TOKEN_ENV}"
        )
    if len(usable) > 1:
        listed = ", ".join(f"{c.id} ({c.login})" for c in usable)
        raise SeedError(f"there are several Copilot connections, pass --connection: {listed}")
    return usable[0].id


async def seed_golden_workspace(
    sessions: Sessions,
    keys: KeyProvider,
    settings: WorkerSettings,
    *,
    provider: Provider,
    source_workspace: UUID,
    connection: UUID | None = None,
    token_in_env: bool = False,
    needs_github: Sequence[str] = (),
    judge_provider: Provider | None = None,
) -> GoldenWorkspace:
    """A new workspace `golden-eval-<date>-<id>`. `needs_github` names the cases whose template
    publishes: without a GitHub installation they cannot run. `judge_provider` is the judge's,
    whose credential the workspace also gets."""
    account = FAKE_ACCOUNT
    if settings.github == "fake":
        installation: int | None = FAKE_INSTALLATION_ID
    else:
        installation = await get_github_installation(sessions, source_workspace)
        for found in await list_connections(sessions, source_workspace):
            if found.provider == "github" and found.account_login:
                account = found.account_login
    if installation is None and needs_github:
        raise SeedError(
            f"workspace {source_workspace} has no GitHub connection, which "
            f"{', '.join(needs_github)} need: connect GitHub there, or pass --source-workspace"
        )
    name = f"golden-eval-{date.today().isoformat()}-{uuid4().hex[:6]}"
    workspace = await create_workspace(sessions, name)
    await replace_policy_overrides(
        sessions, workspace.id, PolicyOverrides(sandbox_ttl_s=SANDBOX_TTL_S)
    )
    if installation is not None:
        await put_github_connection(sessions, workspace.id, installation, account)
    providers = {provider, judge_provider or provider}
    if "claude" in providers:
        await connect_claude(sessions, keys, workspace.id)
    if "copilot" not in providers:
        return GoldenWorkspace(workspace.id, provider)
    source = None
    github_user = None
    if connection is not None or not token_in_env:
        github_user = build_github_user(settings)
        connection = connection or await pick_source(sessions, source_workspace)
        source = (source_workspace, connection, github_user)
    try:
        copilot = await connect_copilot(sessions, keys, workspace.id, source=source)
    finally:
        if github_user is not None:
            await github_user.aclose()
    return GoldenWorkspace(workspace.id, provider, copilot)
