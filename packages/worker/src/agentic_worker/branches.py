"""The `BranchSaver` a run's attempt gives the engine (12.2): it saves the run's writer and
integration branches from its sandbox to Postgres as git bundles, each time its tip moved, with
the files each version changed (12.3), and, when the run fails or is cancelled, each writer's
uncommitted work (`save_uncommitted`)."""

import asyncio
import logging
from collections.abc import Collection
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.branches import BranchSaved, BranchSaveFailed, BranchSaves
from agentic_engine.gate import FileChange, GateReviewError
from agentic_sandbox import (
    EmptyBranchError,
    Sandbox,
    SandboxError,
    branch_commit_log,
    branch_heads,
    branch_name,
    export_branch,
    snapshot_worktrees,
)
from agentic_store import (
    BranchKind,
    BundleTooLargeError,
    SavedCommit,
    list_saved_branches,
    save_branch,
)
from agentic_worker.review import branch_file_changes
from agentic_worker.why import RunWhy

log = logging.getLogger("agentic_worker")


class SandboxBranchSaver:
    """Saves the branches `agent/<run>/…` of the run's `sandbox`. A branch is bundled only when
    its tip differs from the one saved last (or that last failed to save); one with no commits of
    its own is skipped. `integrations` are the orchestrators whose tasks write: their own branch
    is an integration branch. Saves run one at a time, as steps end concurrently."""

    def __init__(
        self,
        sandbox: Sandbox,
        sessions: async_sessionmaker[AsyncSession],
        run_id: UUID,
        integrations: Collection[str],
        why: RunWhy | None = None,
    ) -> None:
        self._why = why  # which turn wrote each line (14.2)
        self._sandbox = sandbox
        self._sessions = sessions
        self._run_id = run_id
        self._integrations = frozenset(integrations)
        self._prefix = branch_name(run_id, "")
        self._seen: dict[str, str] | None = None  # branch → the tip last saved or tried
        self._lock = asyncio.Lock()

    async def save(self, *, step: str | None = None) -> BranchSaves:
        async with self._lock:
            if self._seen is None:
                saved = await list_saved_branches(self._sessions, self._run_id)
                self._seen = {s.branch: s.head_sha for s in saved}
            try:
                heads = await branch_heads(self._sandbox, self._prefix)
            except SandboxError as e:
                log.warning("run %s: cannot list its branches to save them: %s", self._run_id, e)
                return BranchSaves()
            saves = BranchSaves()
            for branch, head in sorted(heads.branches.items()):
                if self._seen.get(branch) != head:
                    await self._save(branch, head, saves, step)
            return saves

    async def _save(self, branch: str, head: str, saves: BranchSaves, step: str | None) -> None:
        assert self._seen is not None
        key = branch.removeprefix(self._prefix)
        kind = "integration" if key in self._integrations else "writer"
        try:
            bundle = await export_branch(self._sandbox, branch)
            changes, error = await self._changes(key, branch)
            row = await save_branch(
                self._sessions,
                self._run_id,
                key,
                kind,
                bundle,
                changes,
                error,
                step=step,
                commit_log=await self._commit_log(branch),
            )
        except EmptyBranchError:
            self._seen[branch] = head
            return
        except (SandboxError, BundleTooLargeError) as e:
            log.warning("run %s: branch %s not saved: %s", self._run_id, branch, e)
            self._seen[branch] = head
            saves.failed.append(BranchSaveFailed(key=key, branch=branch, error=str(e)))
            return
        self._seen[branch] = bundle.head_sha
        if row is not None:
            saves.saved.append(
                BranchSaved(
                    key=key,
                    branch=branch,
                    kind=kind,
                    version=row.version,
                    head=row.head_sha,
                    commits=row.commits,
                    size=row.size,
                )
            )

    async def _changes(self, key: str, branch: str) -> tuple[list[FileChange] | None, str | None]:
        """The files `branch` changed, as a gate shows them, or why they could not be read: a
        version is saved either way."""
        try:
            changes = await branch_file_changes(self._sandbox, key, branch)
            return (changes if self._why is None else await self._why.annotate(changes)), None
        except (GateReviewError, SandboxError) as e:
            log.warning("run %s: changes of %s not read: %s", self._run_id, branch, e)
            return None, str(e)

    async def _commit_log(self, branch: str) -> list[SavedCommit] | None:
        """The newest commits of `branch` with their trailers (14.1), or `None` if they could
        not be read: a version is saved either way."""
        try:
            commits = await branch_commit_log(self._sandbox, branch)
        except SandboxError as e:
            log.warning("run %s: commits of %s not read: %s", self._run_id, branch, e)
            return None
        return [
            SavedCommit.model_validate(
                {
                    "sha": c.sha,
                    "subject": c.subject,
                    "trailers": [{"key": k, "value": v} for k, v in c.trailers],
                }
            )
            for c in commits
        ]

    async def save_uncommitted(self, step: str | None = None) -> int:
        """Save each writer's uncommitted work as a `wip` version of `wip/<run>/<key>` (12.3),
        for a run that failed or was cancelled in the top-level `step` (12.4: a rerun from that
        step may start from it); returns how many were saved. A failure is logged, never raised:
        the run ends either way."""
        async with self._lock:
            try:
                snapshots = await snapshot_worktrees(self._sandbox, self._run_id)
            except SandboxError as e:
                log.warning("run %s: uncommitted work not recorded: %s", self._run_id, e)
                return 0
            saved = 0
            for snapshot in snapshots:
                kind: BranchKind = "wip"
                try:
                    bundle = await export_branch(self._sandbox, snapshot.branch)
                    changes, error = await self._changes(snapshot.key, snapshot.branch)
                    row = await save_branch(
                        self._sessions,
                        self._run_id,
                        snapshot.key,
                        kind,
                        bundle,
                        changes,
                        error,
                        step=step,
                        commit_log=await self._commit_log(snapshot.branch),
                    )
                except (SandboxError, BundleTooLargeError) as e:
                    log.warning(
                        "run %s: uncommitted work of %s not saved: %s",
                        self._run_id,
                        snapshot.key,
                        e,
                    )
                    continue
                saved += row is not None
            if saved:
                log.info("run %s: uncommitted work of %d writer(s) saved", self._run_id, saved)
            return saved
