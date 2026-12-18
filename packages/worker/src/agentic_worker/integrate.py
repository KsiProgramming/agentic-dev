"""The `BranchIntegrator` of a run with a repo (6.3): an orchestrator's completed task branches
merged into its integration branch, `agent/<run>/<orchestrator>`, in the run's sandbox, and (6.9)
a later loop iteration's task branches started from it."""

import logging
from collections.abc import Sequence
from uuid import UUID

from agentic_engine.integrate import Integration, IntegrationError, MergeRequest, StartedBranch
from agentic_sandbox import (
    MergeSource,
    Sandbox,
    SandboxError,
    branch_log,
    integrate_branches,
    start_branches,
    start_writer,
)
from agentic_sandbox.review import BranchNotFoundError
from agentic_sandbox.worktree import branch_name

log = logging.getLogger("agentic_worker")


class SandboxIntegrator:
    """Implements `BranchIntegrator` over `sandbox` for run `run_id`."""

    def __init__(self, sandbox: Sandbox, run_id: UUID, workflow: str | None = None) -> None:
        self._sandbox = sandbox
        self._run_id = run_id
        self._workflow = workflow  # the run's `Agentic-Workflow` ref (14.1)

    async def integrate(self, orchestrator_id: str, sources: Sequence[MergeRequest]) -> Integration:
        merges = [MergeSource(key=s.key, message=s.message) for s in sources]
        try:
            outcome = await integrate_branches(
                self._sandbox, self._run_id, orchestrator_id, merges, self._workflow
            )
        except SandboxError as e:
            raise IntegrationError(str(e)) from e
        log.info(
            "run %s: %s merged %d task branches into %s (%d conflicts)",
            self._run_id,
            orchestrator_id,
            len(outcome.merged),
            outcome.branch,
            len(outcome.conflicts),
        )
        return Integration(
            branch=outcome.branch,
            head=outcome.head,
            merged=outcome.merged,
            empty=outcome.empty,
            conflicts=outcome.conflicts,
        )

    async def start_tasks(self, orchestrator_id: str, keys: Sequence[str]) -> None:
        try:
            started = await start_branches(self._sandbox, self._run_id, orchestrator_id, keys)
        except SandboxError as e:
            raise IntegrationError(str(e)) from e
        if started:
            log.info(
                "run %s: %d tasks of %s start from its integration branch",
                self._run_id,
                len(keys),
                orchestrator_id,
            )

    async def start_writer(
        self, node_id: str, source: str, *, orchestrator: bool = False
    ) -> StartedBranch:
        try:
            started = await start_writer(
                self._sandbox, self._run_id, node_id, source, worktree=orchestrator
            )
        except SandboxError as e:
            raise IntegrationError(str(e)) from e
        log.info("run %s: %s starts from the work of %s", self._run_id, node_id, source)
        return StartedBranch(start=started.start, files=started.files)

    async def log(self, node_id: str, limit: int) -> list[str]:
        try:
            return await branch_log(self._sandbox, branch_name(self._run_id, node_id), limit=limit)
        except BranchNotFoundError:
            return []
        except SandboxError as e:
            raise IntegrationError(str(e)) from e
