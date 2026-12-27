"""The workspace an evaluation runs in (9.10).

`seed_eval_workspace` makes a new workspace of its own (never a real one, so no eval draft shows
up in a team's Architect pages and the results do not depend on a team's data), stores the
recorded repo profiles of the cases as its profile cache, and each chat case's stored workflow as
version 1. It adds no workspace templates: the Architect is offered the built-in ones only, so a
run's result does not depend on what a team has rated. Its drafts are never stored (`propose_ops`
stores nothing).

`agentic_worker.evaluation` gives the workspace the provider's credentials.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import JsonValue, TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.architect_eval import ArchitectEvalCase
from agentic_engine.spec import GraphOp
from agentic_store import (
    ProfileKey,
    create_workflow,
    create_workspace,
    insert_facts,
    set_summary,
)
from agentic_tools.architect import DraftBase
from agentic_worker.architect import GoalFile
from agentic_worker.architect_eval.loader import load_goal_file, load_profile

_OPS = TypeAdapter[list[GraphOp]](list[GraphOp])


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
