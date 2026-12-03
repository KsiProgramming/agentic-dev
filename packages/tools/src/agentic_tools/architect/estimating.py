"""The estimate of a spec in a workspace (9.6): the estimator's inputs, read from the store.

`estimate_in_workspace` reads what `estimate_spec` needs and nothing the model could change: the
workspace's price table (its overrides included), the providers the spec's nodes resolve to under
the workspace's default, the module count of the repo's newest profile, and the baselines (what
each node cost, and how long it was active, in past runs) of the template or workflow the spec is
based on. Nothing is written.
"""

from typing import cast
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.estimate import Estimate, EstimateInputs, estimate_spec
from agentic_engine.providers import resolve_providers
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_store import (
    estimate_baselines,
    get_provider_settings,
    latest_profile,
    workspace_price_table,
)


def module_count(facts: dict[str, object] | None) -> int | None:
    """How many modules a stored profile's facts list; `None` when there are none to count."""
    modules = (facts or {}).get("modules")
    return len(cast(list[object], modules)) or None if isinstance(modules, list) else None


async def estimate_in_workspace(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    spec: dict[str, object] | WorkflowSpec,
    *,
    baseline_key: str | None = None,
    based_on: str | None = None,
    repo: str | None = None,
) -> Estimate:
    """The estimate of one run of `spec` in the workspace. `baseline_key` is the template or
    workflow whose past runs give the node baselines, `based_on` how the estimate names it, and
    `repo` the repository whose profile gives the module count. Raises `pydantic.ValidationError`
    for a spec that does not parse and `WorkspaceNotFoundError` for an unknown workspace."""
    parsed = spec if isinstance(spec, WorkflowSpec) else parse_spec(spec)
    settings = await get_provider_settings(sessions, workspace_id)
    resolved = resolve_providers(parsed, workspace_default=settings.default_provider)
    prices = await workspace_price_table(sessions, workspace_id)
    profile = await latest_profile(sessions, workspace_id, repo) if repo else None
    baselines = await estimate_baselines(sessions, workspace_id, baseline_key, resolved.nodes)
    return estimate_spec(
        parsed,
        EstimateInputs(
            providers=resolved,
            prices=prices,
            module_count=module_count(cast("dict[str, object] | None", profile.facts))
            if profile
            else None,
            baselines=baselines,
            based_on=based_on or baseline_key,
        ),
    )
