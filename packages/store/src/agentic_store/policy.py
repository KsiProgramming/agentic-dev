"""A workspace's run limits: the platform policy (`agentic_engine.policy.PLATFORM_POLICY`) with
the workspace's own, lower limits on top. A run gets the effective policy when it is created and
keeps it, so changing the workspace's limits never changes a run that already exists."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.adapt import with_adaptation
from agentic_engine.policy import (
    BUDGET_MAX_USD,
    BUDGET_MIN_USD,
    BreakerOverrides,
    Policy,
    PolicyOverrides,
    effective_policy,
    with_breakers,
    with_budget,
)
from agentic_engine.providers import ResolvedProviders
from agentic_engine.spec import (
    ValidationIssue,
    WorkflowSpec,
    budget_issues,
    messages,
    on_subflows,
    policy_issues,
    resolve_from,
    validate_workflow,
)
from agentic_runtime import Provider
from agentic_runtime.claude import DEFAULT_MODEL
from agentic_store.audit import audit
from agentic_store.connections import WorkspaceNotFoundError
from agentic_store.custom_tools import load_custom_catalogue
from agentic_store.models import Run, RunEventRow, Workspace, WorkspacePolicy
from agentic_store.pricing import price_table
from agentic_store.prompt_pins import connection_kinds, load_prompt_catalogue
from agentic_store.skills import load_skill_catalogue
from agentic_store.subflows import load_drafts, load_subflows


class PolicyViolationError(Exception):
    """The workflow cannot run under the workspace's policy; `issues` says why, one per problem,
    and `errors` says it for people."""

    def __init__(self, issues: list[ValidationIssue]) -> None:
        self.issues = issues
        self.errors = messages(issues)
        super().__init__("; ".join(self.errors))


async def get_policy_overrides(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID
) -> PolicyOverrides:
    """The workspace's own limits. Raises `WorkspaceNotFoundError`."""
    async with sessions() as session:
        if await session.get(Workspace, workspace_id) is None:
            raise WorkspaceNotFoundError(workspace_id)
        return await _overrides(session, workspace_id)


async def replace_policy_overrides(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, overrides: PolicyOverrides
) -> None:
    """Make `overrides` the workspace's own limits; all `None` resets it to the platform policy.
    Raises `WorkspaceNotFoundError`."""
    async with sessions.begin() as session:
        workspace = await session.get(Workspace, workspace_id, with_for_update=True)
        if workspace is None:
            raise WorkspaceNotFoundError(workspace_id)
        before = await _overrides(session, workspace_id)
        if before != overrides:
            audit(
                session,
                workspace_id,
                "policy.updated",
                details={
                    "before": before.model_dump(mode="json"),
                    "after": overrides.model_dump(mode="json"),
                },
            )
        row = await session.get(WorkspacePolicy, workspace_id)
        if row is None:
            row = WorkspacePolicy(workspace_id=workspace_id)
            session.add(row)
        for name, value in overrides.model_dump().items():
            setattr(row, name, value)
        if overrides.breakers is not None:
            row.breakers = overrides.breakers.model_dump(exclude_none=True) or None
        row.updated_at = datetime.now(UTC)


async def run_policy(
    session: AsyncSession,
    workspace_id: UUID,
    spec: WorkflowSpec,
    budget_usd: Decimal | None = None,
    resolved: ResolvedProviders | None = None,
) -> Policy:
    """The policy a new run of `spec` in the workspace gets, with the run's own `budget_usd` in
    place of the workspace's if it set one, else the spec's own `budget_usd`. Raises
    `PolicyViolationError` if the spec is above it, or if it has a budget and an agent's model
    has no price in the workspace (an agent with no `model` runs on the platform's default). A
    spec that calls other workflows is checked expanded, each issue inside one on its call."""
    overrides = await _overrides(session, workspace_id)
    policy = with_budget(effective_policy(overrides), budget_usd, spec.budget_usd)
    policy = with_breakers(
        policy, spec.breakers.model_dump(exclude_none=True) if spec.breakers else None
    )
    policy = with_adaptation(policy, spec)  # frozen on the run (9.8)
    issues = policy_issues(spec.root, policy)
    if policy.budget_usd is not None:
        prices = await price_table(session, workspace_id)
        on: dict[str, tuple[Provider, str | None]] | None = (
            {node_id: (n.provider, n.model) for node_id, n in resolved.nodes.items()}
            if resolved is not None
            else None
        )
        issues += budget_issues(spec.root, policy, prices.__contains__, DEFAULT_MODEL, on)
    if issues:
        raise PolicyViolationError(on_subflows(spec.root, issues))
    return policy


async def check_workflow(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    raw: object,
    budget_usd: Decimal | None = None,
    has_copilot_connection: bool | None = None,
) -> tuple[Policy, list[ValidationIssue]]:
    """Why the decoded workflow document `raw` could not run in the workspace now
    (`validate_workflow`), with the policy a run of it would get: the workspace's, with
    `budget_usd` in place of its budget if given, else the document's own `budget_usd`. The
    workflows it calls (6.5) are read from the workspace. Agents are checked on the provider they
    would run on under the workspace's default (8.3); with `has_copilot_connection`, one that
    would run on Copilot with no connection is a `copilot_connection_required` issue. Writes
    nothing. Raises `WorkspaceNotFoundError`."""
    async with sessions() as session:
        workspace = await session.get(Workspace, workspace_id)
        if workspace is None:
            raise WorkspaceNotFoundError(workspace_id)
        default_provider = workspace.default_provider
        overrides = await _overrides(session, workspace_id)
        prices = await price_table(session, workspace_id)
        called = await load_subflows(session, workspace_id, raw)
        drafts = await load_drafts(session, workspace_id, called.keys())
        skills = await load_skill_catalogue(session, workspace_id, raw, called)
        custom = await load_custom_catalogue(session, workspace_id, raw, called)
        connections = await connection_kinds(session, workspace_id)
        prompts = await load_prompt_catalogue(session, workspace_id, raw, called)
    policy = with_budget(effective_policy(overrides), budget_usd, _document_budget(raw))
    issues = validate_workflow(
        raw,
        policy=policy,
        priced=prices.__contains__,
        default_model=DEFAULT_MODEL,
        resolve=resolve_from(called),
        drafts=drafts,
        skills=skills,
        custom_tools=custom,
        connections=connections,
        prompts=prompts,
        workspace_default="copilot" if default_provider == "copilot" else None,
        has_copilot_connection=has_copilot_connection,
    )
    return policy, issues


def _document_budget(raw: object) -> float | None:
    """The `budget_usd` a decoded workflow document sets, if it is a number in range; a bad one is
    left to `validate_workflow` to report."""
    match raw:
        case {"budget_usd": int() | float() as usd} if not isinstance(usd, bool):
            return float(usd) if BUDGET_MIN_USD <= usd <= BUDGET_MAX_USD else None
        case _:
            return None


async def active_seconds(sessions: async_sessionmaker[AsyncSession], run_id: UUID) -> float:
    """How long the run has spent executing so far, for its `wall_time_s` limit: its `active_ms`
    (see `sink.time_values`), plus a stretch still open up to the run's last event. Time paused
    at a gate, and the gap between a cut-off attempt's last event and the next attempt, do not
    count."""
    last = (
        select(func.max(RunEventRow.created_at))
        .where(RunEventRow.run_id == run_id)
        .scalar_subquery()
    )
    async with sessions() as session:
        row = (
            await session.execute(
                select(Run.active_ms, Run.active_since, last.label("last")).where(Run.id == run_id)
            )
        ).one_or_none()
    if row is None:
        return 0.0
    total = (row.active_ms or 0) / 1000
    if row.active_since is not None and row.last is not None:
        total += (row.last - row.active_since).total_seconds()
    return total


async def _overrides(session: AsyncSession, workspace_id: UUID) -> PolicyOverrides:
    row = await session.scalar(
        select(WorkspacePolicy).where(WorkspacePolicy.workspace_id == workspace_id)
    )
    if row is None:
        return PolicyOverrides()
    return PolicyOverrides(
        agents_alive=row.agents_alive,
        agents_spawned=row.agents_spawned,
        max_depth=row.max_depth,
        loop_iterations=row.loop_iterations,
        wall_time_s=row.wall_time_s,
        approval_ttl_s=row.approval_ttl_s,
        budget_usd=row.budget_usd,
        sandbox_ttl_s=row.sandbox_ttl_s,
        branch_retention_days=row.branch_retention_days,
        review_rounds=row.review_rounds,
        feature_passes=row.feature_passes,
        breakers=BreakerOverrides.model_validate(row.breakers) if row.breakers else None,
        allow_autonomous=row.allow_autonomous,
        adapt_runs=row.adapt_runs,
        max_adaptations=row.max_adaptations,
    )
