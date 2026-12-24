"""A run's team prompts and MCP resource grants (15.9), read once when an attempt starts.

Both are the run's stored pins, and the spec's for a node they do not name (one an adaptation
added). A connection's URL, kind and auth never change, so its id is enough; its secret is read
when a call needs it.
"""

from pydantic import JsonValue, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.spec.mcp_resources import resource_grants
from agentic_runtime.mcp_resources import PinnedResources, ResourceGrant
from agentic_runtime.prompts import PinnedPrompts
from agentic_store import StoredRun
from agentic_store.prompt_pins import PromptPinNotFoundError, pinned_prompts
from agentic_worker.errors import RunSetupError


async def load_prompts(
    sessions: async_sessionmaker[AsyncSession], run: StoredRun
) -> PinnedPrompts | None:
    """The `PinnedPrompts` of `run`, or `None` when no node takes a prompt. Raises
    `RunSetupError` when a pinned version is not stored."""
    try:
        pins = await pinned_prompts(sessions, run.workspace_id, run.spec.root, run.prompts)
    except PromptPinNotFoundError as e:
        raise RunSetupError(str(e)) from None
    except (ValidationError, ValueError):
        raise RunSetupError("the run's pinned prompts are not readable") from None
    return pins or None


def load_resources(run: StoredRun) -> PinnedResources | None:
    """The `PinnedResources` of `run`, or `None` when no node is granted any. Raises
    `RunSetupError` for stored grants that cannot be read."""
    spec_grants: dict[str, JsonValue] = {
        k: list(v) for k, v in resource_grants(run.spec.root).items()
    }
    merged = {**spec_grants, **(run.mcp_resources or {})}
    found: dict[str, list[ResourceGrant]] = {}
    for node_id, grants in merged.items():
        try:
            assert isinstance(grants, list)
            found[node_id] = [ResourceGrant.model_validate(g) for g in grants]
        except (AssertionError, ValidationError):
            raise RunSetupError(f"the resource grants of {node_id!r} are not readable") from None
    return PinnedResources(found) or None
