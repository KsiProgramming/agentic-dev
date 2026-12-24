"""What the engine's checks and a run read of the team prompts and tool connections (15.9).
The registry's writes are in `agentic_store.prompts`."""

from collections.abc import Iterable, Mapping
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.spec import Node, WorkflowSpec
from agentic_engine.spec.mcp_resources import resource_grants
from agentic_engine.spec.prompts import PromptCatalogue, PromptEntry, prompt_pins, prompt_refs
from agentic_runtime.custom_tools import ToolEndpoint
from agentic_runtime.prompts import (
    PinnedPrompts,
    PromptArgument,
    PromptRef,
    PromptVersionData,
)
from agentic_store.custom_tools import ToolConnectionNotUsableError, connections_usable
from agentic_store.models import PromptPublication, PromptVersion, ToolConnection


class PromptPinNotFoundError(LookupError):
    """A run pins a prompt version the workspace does not have."""


async def load_prompt_catalogue(
    session: AsyncSession,
    workspace_id: UUID,
    raw: object,
    called_documents: Mapping[str, JsonValue] | None = None,
) -> PromptCatalogue:
    """The catalogue for the decoded workflow document `raw` and the documents it calls: the
    prompt versions any of them uses."""
    refs = set(prompt_refs(raw))
    for document in (called_documents or {}).values():
        refs.update(prompt_refs(document))
    if not refs:
        return {}
    rows = await session.scalars(
        select(PromptVersion).where(
            PromptVersion.workspace_id == workspace_id,
            tuple_(PromptVersion.prompt_id, PromptVersion.version).in_(sorted(refs)),
        )
    )
    found = {(r.prompt_id, r.version): r for r in rows}
    if not found:
        return {}
    published = await session.execute(
        select(PromptPublication.prompt_id, PromptPublication.version).where(
            PromptPublication.workspace_id == workspace_id,
            PromptPublication.prompt_id.in_(sorted({p for p, _ in found})),
        )
    )
    done = {(prompt_id, version) for prompt_id, version in published}
    return {
        key: PromptEntry(
            arguments=tuple(
                (a.name, a.required)
                for a in (PromptArgument.model_validate(x) for x in row.arguments)
            ),
            published=key in done,
        )
        for key, row in found.items()
    }


async def load_prompt_versions(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    refs: Iterable[tuple[str, int]],
) -> list[PromptVersionData]:
    """The stored data of each `(prompt id, version)` in `refs`, once each. Raises
    `PromptPinNotFoundError` naming one the workspace does not have."""
    ordered = list(dict.fromkeys(refs))
    if not ordered:
        return []
    async with sessions() as session:
        rows = await session.scalars(
            select(PromptVersion).where(
                PromptVersion.workspace_id == workspace_id,
                tuple_(PromptVersion.prompt_id, PromptVersion.version).in_(ordered),
            )
        )
        found = {(r.prompt_id, r.version): r for r in rows}
    out: list[PromptVersionData] = []
    for ref in ordered:
        row = found.get(ref)
        if row is None:
            raise PromptPinNotFoundError(f"prompt {ref[0]!r} version {ref[1]} is not stored")
        out.append(
            PromptVersionData(
                prompt_id=row.prompt_id,
                version=row.version,
                text=row.text,
                arguments=tuple(PromptArgument.model_validate(a) for a in row.arguments),
            )
        )
    return out


async def pinned_prompts(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    root: Node,
    stored: Mapping[str, JsonValue] | None,
) -> PinnedPrompts:
    """The prompts a run's agents take their instructions from: the run's `stored` pins, and the
    spec's (`root`) for a node they do not name (one an adaptation added). Raises
    `PromptPinNotFoundError`, or `ValueError` for a pin that cannot be read."""
    merged: dict[str, JsonValue] = {**prompt_pins(root), **(stored or {})}
    by_node = {node_id: PromptRef.model_validate(ref) for node_id, ref in merged.items()}
    versions = await load_prompt_versions(
        sessions, workspace_id, [(r.prompt, r.version) for r in by_node.values()]
    )
    return PinnedPrompts(by_node, versions)


async def connection_kinds(session: AsyncSession, workspace_id: UUID) -> dict[str, str]:
    """The workspace's tool connections, each id with its kind (`ConnectionCatalogue`)."""
    rows = await session.execute(
        select(ToolConnection.connection_id, ToolConnection.kind).where(
            ToolConnection.workspace_id == workspace_id
        )
    )
    return {connection_id: kind for connection_id, kind in rows}


async def pin_resources(
    session: AsyncSession, workspace_id: UUID, spec: WorkflowSpec
) -> dict[str, JsonValue] | None:
    """What `runs.mcp_resources` holds for `spec` (the expanded one): each node's grants. Raises
    `ToolConnectionNotUsableError` when a granted connection needs a secret it does not have."""
    grants = resource_grants(spec.root)
    if not grants:
        return None
    blocked = await connections_usable(
        session,
        workspace_id,
        {str(g["connection"]) for node in grants.values() for g in node},
    )
    if blocked:
        raise ToolConnectionNotUsableError(blocked)
    return {node_id: list(node) for node_id, node in grants.items()}


async def connection_endpoints(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, connection_ids: Iterable[str]
) -> dict[str, ToolEndpoint]:
    """The endpoint of each connection in `connection_ids` the workspace has. A connection's URL,
    kind and auth never change, so a run needs only its id."""
    wanted = sorted(set(connection_ids))
    if not wanted:
        return {}
    async with sessions() as session:
        rows = await session.scalars(
            select(ToolConnection).where(
                ToolConnection.workspace_id == workspace_id,
                ToolConnection.connection_id.in_(wanted),
            )
        )
        return {
            row.connection_id: ToolEndpoint.model_validate(
                {name: getattr(row, name) for name in ToolEndpoint.model_fields}
            )
            for row in rows
        }
