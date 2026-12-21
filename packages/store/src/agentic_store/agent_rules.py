"""The workspace's rules for its agents (15.1): plain Markdown the workspace's team writes in
Settings (`workspaces.agent_rules`, `None` is unset).

It is instructions, like a node's: a person on the team wrote it, so it goes in every agent's
system prompt as "# Workspace rules". Each run reads it once, before its first step, and stores it
with the repo's rule files (`runs.rule_files`), so a change never moves a run that has started.
The audit log records that the rules changed and their length, never their text.
"""

from typing import Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_runtime.rules import WORKSPACE_RULES_CAP
from agentic_store.audit import audit
from agentic_store.connections import WorkspaceNotFoundError
from agentic_store.models import Workspace

AGENT_RULES_CAP: Final = WORKSPACE_RULES_CAP


class AgentRulesTooLongError(ValueError):
    """The rules are longer than `AGENT_RULES_CAP` characters."""


def normalise_agent_rules(text: str | None) -> str | None:
    """The text to store: trimmed, and `None` when blank. Raises `AgentRulesTooLongError`."""
    cleaned = (text or "").strip()
    if len(cleaned) > AGENT_RULES_CAP:
        raise AgentRulesTooLongError(f"at most {AGENT_RULES_CAP} characters")
    return cleaned or None


async def get_agent_rules(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID
) -> str | None:
    """The workspace's rules, or `None`. Raises `WorkspaceNotFoundError`."""
    async with sessions() as session:
        workspace = await session.get(Workspace, workspace_id)
        if workspace is None:
            raise WorkspaceNotFoundError(workspace_id)
        return workspace.agent_rules


async def put_agent_rules(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, text: str | None
) -> str | None:
    """Replace the workspace's rules (blank unsets them), with a `workspace.agent_rules_changed`
    audit entry holding the length before and after, never the text, when they changed. Raises
    `WorkspaceNotFoundError` and `AgentRulesTooLongError`."""
    new = normalise_agent_rules(text)
    async with sessions.begin() as session:
        workspace = await session.get(Workspace, workspace_id, with_for_update=True)
        if workspace is None:
            raise WorkspaceNotFoundError(workspace_id)
        before = workspace.agent_rules
        if before != new:
            audit(
                session,
                workspace_id,
                "workspace.agent_rules_changed",
                details={"chars_before": len(before or ""), "chars_after": len(new or "")},
            )
        workspace.agent_rules = new
        return new
