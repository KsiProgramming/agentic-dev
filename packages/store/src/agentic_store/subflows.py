"""The stored workflows a spec calls (6.5): read from the workspace before a run or a check, and
kept with a run (`runs.subflows`) so it runs, resumes and reruns what it was created with.

The engine's checks are synchronous, so every version a spec calls, and those they call in turn,
is read first (`load_subflows`), and the engine resolves the spec from those copies. Which of them
are drafts of a composite (6.6) is read with them (`load_drafts`).
"""

from collections.abc import Collection, Mapping
from typing import cast
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.spec import (
    PLATFORM_TOOLS,
    ExpandedWorkflow,
    WorkflowSpec,
    custom_refs,
    expand_workflow,
    parse_spec,
    resolve_from,
    skill_refs,
    subflow_key,
    subflow_refs,
)
from agentic_engine.spec.prompts import prompt_refs
from agentic_engine.spec.subflows import MAX_CALL_NESTING
from agentic_store.custom_tools import load_custom_catalogue
from agentic_store.models import WorkflowPublication, WorkflowVersion
from agentic_store.prompt_pins import connection_kinds, load_prompt_catalogue
from agentic_store.skills import load_skill_catalogue


async def load_subflows(
    session: AsyncSession, workspace_id: UUID, raw: object
) -> dict[str, JsonValue]:
    """The spec of each stored workflow version the decoded document `raw` calls, and those they
    call, by `subflow_key`, as deep as calls are resolved (`MAX_CALL_NESTING`). A version the
    workspace does not have is left out; the engine reports it."""
    found: dict[str, JsonValue] = {}
    wanted: set[tuple[str, int]] = set(subflow_refs(raw))
    for _ in range(MAX_CALL_NESTING + 1):
        wanted = {(w, v) for w, v in wanted if subflow_key(w, v) not in found}
        if not wanted:
            break
        query = select(
            WorkflowVersion.workflow_id, WorkflowVersion.version, WorkflowVersion.spec
        ).where(
            WorkflowVersion.workspace_id == workspace_id,
            tuple_(WorkflowVersion.workflow_id, WorkflowVersion.version).in_(sorted(wanted)),
        )
        rows = (await session.execute(query)).tuples()
        wanted = set()
        for workflow_id, version, spec in rows:
            found[subflow_key(workflow_id, version)] = spec
            wanted.update(subflow_refs(spec))
    return found


async def load_drafts(
    session: AsyncSession, workspace_id: UUID, keys: Collection[str]
) -> frozenset[str]:
    """Of the called versions `keys` (`subflow_key`s), those that are drafts of a composite (6.6):
    unpublished versions of a workflow that has a published one. A version of a workflow never
    published is not a draft: any of its versions may be called."""
    refs = {key.rpartition("@") for key in keys}
    workflow_ids = sorted({workflow_id for workflow_id, _, _ in refs})
    if not workflow_ids:
        return frozenset()
    rows = await session.execute(
        select(WorkflowPublication.workflow_id, WorkflowPublication.version).where(
            WorkflowPublication.workspace_id == workspace_id,
            WorkflowPublication.workflow_id.in_(workflow_ids),
        )
    )
    published = {subflow_key(w, v) for w, v in rows.all()}
    composites = {key.rpartition("@")[0] for key in published}
    return frozenset(
        key for key in keys if key.rpartition("@")[0] in composites and key not in published
    )


async def resolve_workflow(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    spec: WorkflowSpec,
    known_tools: Collection[str] = PLATFORM_TOOLS,
) -> ExpandedWorkflow:
    """`spec` with the workflows it calls resolved from the workspace (`expand_workflow`): the
    expanded spec, the copies a run keeps, and why it cannot run (a composite's draft among
    them, 6.6), and the skills it attaches (15.3), those inside called workflows too, are checked
    against the workspace's. Its MCP resource grants and prompts (15.9) are checked too. A spec
    with none of these reads nothing."""
    raw = spec.model_dump(mode="json", by_alias=True)
    calls = next(subflow_refs(raw), None) is not None
    if (
        not calls
        and next(skill_refs(raw), None) is None
        and next(custom_refs(raw), None) is None
        and next(prompt_refs(raw), None) is None
        and not _grants_resources(raw)
    ):
        return ExpandedWorkflow(spec)
    async with sessions() as session:
        documents = await load_subflows(session, workspace_id, raw) if calls else {}
        drafts = await load_drafts(session, workspace_id, documents.keys())
        skills = await load_skill_catalogue(session, workspace_id, raw, documents)
        custom = await load_custom_catalogue(session, workspace_id, raw, documents)
        connections = await connection_kinds(session, workspace_id)
        prompts = await load_prompt_catalogue(session, workspace_id, raw, documents)
    return expand_workflow(
        spec,
        resolve_from(documents),
        known_tools,
        drafts,
        skills,
        custom,
        connections,
        prompts,
    )


def _grants_resources(raw: object) -> bool:
    """Whether any node of the decoded document `raw` grants an MCP resource (15.9)."""
    match raw:
        case {"type": "agent", "resources": [_, *_]}:  # pyright: ignore[reportUnknownVariableType]
            return True
        case dict():
            return any(_grants_resources(v) for v in cast(dict[str, object], raw).values())
        case list():
            return any(_grants_resources(v) for v in cast(list[object], raw))
        case _:
            return False


def run_spec(
    spec: Mapping[str, JsonValue], subflows: Mapping[str, JsonValue] | None
) -> WorkflowSpec:
    """A run's spec, expanded from the copies it was created with. They were checked then, so a
    call they do not hold is left unresolved, and the engine refuses to compile it."""
    parsed = parse_spec(spec)
    if not subflows:
        return parsed
    return expand_workflow(parsed, resolve_from(subflows)).spec
