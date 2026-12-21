"""The run record setting (14.5): whether a run writes a record of itself into its repo, and
whether the record holds prompts.

The workspace keeps `{enabled, include_prompts}` (`workspaces.run_record`; `NULL` is off). A run
resolves it when it is created: each field is the workflow's value (`spec.run_record`), else the
workspace's, else off, and a run that is not on a GitHub repo is never enabled. The result is
frozen on the run (`runs.run_record`), as its policy is, so a resume or a change of the workspace
setting never moves a run: `frozen_run_record` reads it back. The event sink adds the outcome
(`status`, `reason`, `url`, `commit`) to the same column as the record's events arrive
(`apply_outcome`)."""

from dataclasses import dataclass
from typing import Final, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.spec import WorkflowSpec
from agentic_store.audit import audit
from agentic_store.connections import WorkspaceNotFoundError
from agentic_store.models import Run, Workspace

GITHUB_HOST: Final = "github.com"

type RecordStatus = Literal["pending", "pushed", "skipped", "failed"]

OUTCOME_FIELDS: Final = ("status", "reason", "url", "commit")


@dataclass(frozen=True)
class RunRecordSetting:
    """The setting: both off by default."""

    enabled: bool = False
    include_prompts: bool = False

    def as_json(self) -> dict[str, JsonValue]:
        return {"enabled": self.enabled, "include_prompts": self.include_prompts}


def _setting(raw: dict[str, JsonValue] | None) -> RunRecordSetting:
    raw = raw or {}
    return RunRecordSetting(
        enabled=raw.get("enabled") is True, include_prompts=raw.get("include_prompts") is True
    )


async def get_run_record_setting(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID
) -> RunRecordSetting:
    """The workspace's setting. Raises `WorkspaceNotFoundError`."""
    async with sessions() as session:
        workspace = await session.get(Workspace, workspace_id)
        if workspace is None:
            raise WorkspaceNotFoundError(workspace_id)
        return _setting(workspace.run_record)


async def put_run_record_setting(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, setting: RunRecordSetting
) -> RunRecordSetting:
    """Replace the workspace's setting, with a `workspace.run_record_changed` audit entry holding
    `before` and `after` when it changed. Raises `WorkspaceNotFoundError`."""
    async with sessions.begin() as session:
        workspace = await session.get(Workspace, workspace_id, with_for_update=True)
        if workspace is None:
            raise WorkspaceNotFoundError(workspace_id)
        before = _setting(workspace.run_record)
        if before != setting:
            audit(
                session,
                workspace_id,
                "workspace.run_record_changed",
                details={"before": before.as_json(), "after": setting.as_json()},
            )
        workspace.run_record = setting.as_json()
        return setting


def is_github_repo(url: str | None) -> bool:
    """Whether `url` is a repo on GitHub (a run record is pushed with the installation's token)."""
    if not url:
        return False
    host = urlsplit(url).hostname
    return host is not None and host.lower() in (GITHUB_HOST, f"www.{GITHUB_HOST}")


async def resolve_run_record(
    session: AsyncSession,
    workspace_id: UUID,
    spec: WorkflowSpec,
    repo_url: str | None,
) -> dict[str, JsonValue]:
    """The setting a new run of `spec` on `repo_url` is created with: each field the workflow's
    value, else the workspace's, else off; never enabled off GitHub. Raises
    `WorkspaceNotFoundError`."""
    workspace = await session.get(Workspace, workspace_id)
    if workspace is None:
        raise WorkspaceNotFoundError(workspace_id)
    workspace_setting = _setting(workspace.run_record)
    own = spec.run_record
    enabled = own.enabled if own is not None and own.enabled is not None else None
    prompts = own.include_prompts if own is not None and own.include_prompts is not None else None
    resolved = RunRecordSetting(
        enabled=(workspace_setting.enabled if enabled is None else enabled)
        and is_github_repo(repo_url),
        include_prompts=workspace_setting.include_prompts if prompts is None else prompts,
    )
    return resolved.as_json()


def frozen_run_record(run: Run) -> RunRecordSetting:
    """The setting `run` was created with; off for runs from before 14.5. This is what the engine
    reads: `enabled` decides whether the run has a record step, `include_prompts` what it holds."""
    return _setting(run.run_record)


def with_outcome(
    current: dict[str, JsonValue] | None,
    status: RecordStatus,
    *,
    reason: str | None = None,
    url: str | None = None,
    commit: str | None = None,
) -> dict[str, JsonValue]:
    """`current` (the frozen setting) with the outcome set."""
    return {
        **(current or {}),
        "status": status,
        "reason": reason,
        "url": url,
        "commit": commit,
    }


async def apply_outcome(
    session: AsyncSession,
    run_id: UUID,
    status: RecordStatus,
    *,
    reason: str | None = None,
    url: str | None = None,
    commit: str | None = None,
) -> None:
    """Set the outcome of the run's record in `session`."""
    run = await session.get(Run, run_id, with_for_update=True)
    if run is not None:
        run.run_record = with_outcome(run.run_record, status, reason=reason, url=url, commit=commit)
