"""Which turn wrote each line of a branch's files (14.2): reads the run's writes from its event
log and gives each editable change its `why` (`agentic_engine.provenance_lines`). A failure is
contained: a change that cannot be explained is shown without a `why`, and the gate or the save
goes on."""

import logging
from collections.abc import Callable, Collection, Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.gate import FileChange
from agentic_engine.graph.steps import top_step_of
from agentic_engine.provenance_lines import Write, attribute, branch_sources
from agentic_engine.spec import WorkflowSpec, task_writer_orchestrator
from agentic_store import RunWrites, run_writes

log = logging.getLogger("agentic_worker")


class RunWhy:
    """Adds `why` to the changes of run `run_id` of `spec`. `integrations` are the orchestrators
    whose own branch is an integration branch; `origin` is, for a rerun from a step (12.4), the
    original run and the top-level steps it carries over."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        run_id: UUID,
        spec: WorkflowSpec,
        integrations: Collection[str] = (),
        origin: tuple[UUID, Collection[str]] | None = None,
    ) -> None:
        self._sessions = sessions
        self._run_id = run_id
        self._spec = spec
        self._integrations = frozenset(integrations)
        self._origin = origin

    async def annotate(self, changes: Sequence[FileChange]) -> list[FileChange]:
        """`changes` with `why` on each editable one; unchanged if nothing can be explained."""
        if not any(c.editable for c in changes):
            return list(changes)
        try:
            return await self._annotate(changes)
        except Exception as e:  # a why that fails never stops a gate or a save
            log.warning("run %s: why_error: %s", self._run_id, e)
            return list(changes)

    async def _annotate(self, changes: Sequence[FileChange]) -> list[FileChange]:
        mine = await run_writes(self._sessions, self._run_id)
        theirs: RunWrites | None = None
        carried: Callable[[str], bool] = lambda _: False  # noqa: E731
        if self._origin is not None:
            origin_id, steps = self._origin
            theirs = await run_writes(self._sessions, origin_id, as_run=str(origin_id))
            owners = top_step_of(self._spec)
            carried = lambda node: (  # noqa: E731
                owners.get(task_writer_orchestrator(node) or node) in steps
            )
        out: list[FileChange] = []
        for c in changes:
            if not c.editable or c.after is None:
                out.append(c)
                continue
            sources = branch_sources(self._spec.root, c.node_id, self._integrations)
            ordered: list[Write] = []
            if theirs is not None:
                ordered += _ordered(theirs, c, _both(sources.counts, carried))
            ordered += _ordered(mine, c, sources.counts)
            why = attribute(c.before, c.after, ordered, merged=sources.merged)
            out.append(c.model_copy(update={"why": why}))
        return out


def _both(a: Callable[[str], bool], b: Callable[[str], bool]) -> Callable[[str], bool]:
    return lambda node: a(node) and b(node)


def _ordered(writes: RunWrites, change: FileChange, counts: Callable[[str], bool]) -> list[Write]:
    """The writes to `change`'s file that reach its branch, in the order they happened."""
    found: list[tuple[int, Write]] = [
        (c.seq, c) for c in writes.calls if c.path == change.path and counts(c.step)
    ]
    found += [
        (seq, e) for seq, e in writes.edits if e.path == change.path and e.node_id == change.node_id
    ]
    return [w for _, w in sorted(found, key=lambda t: t[0])]
