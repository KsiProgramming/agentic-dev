"""The Autonomous hand-off (9.7): the guardrails, and what a worker does with a draft that ends
`valid` in `autonomous` mode. `propose_ops` is replaced by a canned outcome, so no agent runs and
the run the hand-off queues is not picked up: these tests read what was stored and announced."""

import asyncio
from collections.abc import AsyncIterator
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import JsonValue
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.policy import PolicyOverrides
from agentic_store import (
    RUN_QUEUE,
    StoredDraft,
    claim_draft,
    create_draft,
    create_workspace,
    get_draft,
    get_run,
    replace_policy_overrides,
    request_draft_cancel,
    requeue_stale_runs,
)
from agentic_store.models import Run, Workflow
from agentic_worker import architect_jobs
from agentic_worker.architect import ArchitectBase, ArchitectDraft
from agentic_worker.architect_jobs import autonomous_guardrails, process_draft

pytestmark = pytest.mark.integration

OPS: list[dict[str, JsonValue]] = [
    {"op": "setParam", "path": "description", "value": "Docs for the repo"}
]
ESTIMATE: dict[str, JsonValue] = {
    "agents": {"low": 3, "high": 6},
    "cost_usd": {"low": 0.4, "high": 1.5},
    "active_ms": {"low": 1000, "high": 5000},
    "basis": "past_runs",
    "runs_used": 1,
    "based_on": "generate-docs",
    "unpriced_nodes": [],
}


def outcome(**more: Any) -> ArchitectDraft:
    fields: dict[str, Any] = {
        "status": "valid",
        "base": ArchitectBase(name="Docs"),
        "ops": OPS,
        "spec": {"id": "docs", "input": {"kind": "text", "label": "Goal"}},
        "based_on": {"template_id": "generate-docs", "parameters": {}},
        "estimate": ESTIMATE,
    }
    return ArchitectDraft(**{**fields, **more})


# --- the guardrails (pure) --------------------------------------------------------------------


def test_a_draft_that_passes_every_guardrail_may_start() -> None:
    assert autonomous_guardrails(outcome(), Decimal("2")) is None


def test_a_draft_from_primitives_does_not_start() -> None:
    assert autonomous_guardrails(outcome(based_on=None), Decimal("2")) == "not_from_template"


def test_a_draft_from_a_workspace_template_counts_as_from_a_template() -> None:
    from_workspace = {
        "template_id": "workspace:docs",
        "parameters": {},
        "template_name": "Docs",
        "workflow": {"id": "docs", "version": 2},
    }
    assert autonomous_guardrails(outcome(based_on=from_workspace), Decimal("2")) is None


def test_a_missing_or_partial_estimate_is_unpriced() -> None:
    assert autonomous_guardrails(outcome(estimate=None), Decimal("2")) == "unpriced"
    partial = {**ESTIMATE, "unpriced_nodes": ["writer"]}
    assert autonomous_guardrails(outcome(estimate=partial), Decimal("2")) == "unpriced"


def test_the_high_end_of_the_estimate_must_fit_the_budget() -> None:
    assert autonomous_guardrails(outcome(), Decimal("1.5")) is None
    assert autonomous_guardrails(outcome(), Decimal("1.49")) == "over_budget"
    assert autonomous_guardrails(outcome(), None) == "over_budget"


@pytest.mark.parametrize("kind", ["jira_issue", "spec_file"])
def test_a_workflow_that_needs_more_than_the_goal_does_not_start(kind: str) -> None:
    spec: dict[str, JsonValue] = {"id": "docs", "input": {"kind": kind}}
    assert autonomous_guardrails(outcome(spec=spec), Decimal("2")) == "needs_input"


def test_the_guardrails_are_checked_in_order() -> None:
    spec: dict[str, JsonValue] = {"id": "docs", "input": {"kind": "jira_issue"}}
    broken = outcome(based_on=None, estimate=None, spec=spec)
    assert autonomous_guardrails(broken, Decimal("0.01")) == "not_from_template"
    assert autonomous_guardrails(outcome(estimate=None, spec=spec), Decimal("2")) == "unpriced"
    assert autonomous_guardrails(outcome(spec=spec), Decimal("0.01")) == "over_budget"


# --- process_draft ----------------------------------------------------------------------------


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
    await client.delete(RUN_QUEUE)
    yield client
    await client.delete(RUN_QUEUE)
    await client.aclose()


async def workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    return (await create_workspace(sessions, f"auto-{uuid4().hex[:8]}")).id


async def autonomous_draft(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    mode: str = "autonomous",
    goal_file: dict[str, JsonValue] | None = None,
) -> StoredDraft:
    draft = await create_draft(
        sessions,
        workspace_id,
        goal="Document every module of the repo",
        repo="acme/api",
        base_name=f"Docs {uuid4().hex[:6]}",
        base_workflow_id=None,
        base_version=None,
        provider="claude",
        mode=mode,
        budget_usd=Decimal("2"),
        goal_file=goal_file,
    )
    claimed = await claim_draft(sessions, draft.id, "w1", 300)
    assert claimed is not None
    return claimed


def worker_on(sessions: async_sessionmaker[AsyncSession]) -> Any:
    settings = SimpleNamespace(
        worker_id="w1", lease_heartbeat_s=30, lease_ttl_s=300, cancel_poll_s=0.05
    )
    return SimpleNamespace(sessions=sessions, settings=settings, open_runtime=None)


async def process(
    monkeypatch: pytest.MonkeyPatch,
    sessions: async_sessionmaker[AsyncSession],
    draft: StoredDraft,
    result: ArchitectDraft,
    redis: Redis | None,
    *,
    delay: float = 0,
) -> StoredDraft:
    async def canned(*args: Any, **kwargs: Any) -> ArchitectDraft:
        await asyncio.sleep(delay)
        return result

    monkeypatch.setattr(architect_jobs, "propose_ops", canned)
    await process_draft(worker_on(sessions), draft, asyncio.Event(), redis)
    done = await get_draft(sessions, draft.workspace_id, draft.id)
    assert done is not None
    return done


async def queued_runs(redis: Redis) -> list[UUID]:
    items: list[Any] = await redis.lrange(RUN_QUEUE, 0, -1)  # pyright: ignore[reportUnknownMemberType]
    return [UUID(bytes(i).decode()) for i in items]


async def count(sessions: async_sessionmaker[AsyncSession], table: Any, workspace_id: UUID) -> int:
    async with sessions() as session:
        return (
            await session.scalar(
                select(func.count()).select_from(table).where(table.workspace_id == workspace_id)
            )
            or 0
        )


async def test_a_valid_autonomous_draft_starts_a_queued_run_and_announces_it(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = await workspace(sessions)
    draft = await autonomous_draft(sessions, workspace_id)

    done = await process(monkeypatch, sessions, draft, outcome(), redis)

    assert (done.status, done.launch) == ("valid", {"started": True})
    assert done.run_id is not None and done.accepted_workflow_id is not None
    run = await get_run(sessions, done.run_id)
    assert run is not None and run.status == "queued"
    assert run.input == "Document every module of the repo"
    assert await queued_runs(redis) == [done.run_id]
    assert await count(sessions, Workflow, workspace_id) == 1


async def test_a_guardrail_that_fails_leaves_the_draft_valid_with_its_reason(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = await workspace(sessions)
    draft = await autonomous_draft(sessions, workspace_id)

    done = await process(monkeypatch, sessions, draft, outcome(based_on=None), redis)

    assert done.status == "valid"
    assert done.launch == {"started": False, "reason": "not_from_template"}
    assert (done.run_id, done.accepted_workflow_id) == (None, None)
    assert await queued_runs(redis) == []
    assert await count(sessions, Run, workspace_id) == 0
    assert await count(sessions, Workflow, workspace_id) == 0


@pytest.mark.parametrize("status", ["invalid", "no_proposal", "failed"])
async def test_a_draft_that_is_not_valid_starts_nothing(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
) -> None:
    workspace_id = await workspace(sessions)
    draft = await autonomous_draft(sessions, workspace_id)
    result = outcome(status=status, failure="provider_failed" if status == "failed" else None)

    done = await process(monkeypatch, sessions, draft, result, redis)

    assert (done.status, done.launch, done.run_id) == (status, None, None)
    assert await queued_runs(redis) == []
    assert await count(sessions, Run, workspace_id) == 0


async def test_a_cancelled_draft_starts_nothing(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = await workspace(sessions)
    draft = await autonomous_draft(sessions, workspace_id)
    await request_draft_cancel(sessions, workspace_id, draft.id)

    done = await process(monkeypatch, sessions, draft, outcome(), redis)

    assert (done.status, done.failure, done.run_id) == ("failed", "cancelled", None)
    assert await count(sessions, Run, workspace_id) == 0


async def test_an_assisted_draft_is_never_launched(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = await workspace(sessions)
    draft = await autonomous_draft(sessions, workspace_id, mode="assisted")

    done = await process(monkeypatch, sessions, draft, outcome(), redis)

    assert (done.status, done.launch, done.run_id) == ("valid", None, None)
    assert await count(sessions, Run, workspace_id) == 0


async def test_a_run_the_workspace_limits_refuse_is_recorded_as_refused(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = await workspace(sessions)
    await replace_policy_overrides(sessions, workspace_id, PolicyOverrides(agents_alive=1))
    draft = await autonomous_draft(sessions, workspace_id)

    done = await process(monkeypatch, sessions, draft, outcome(), redis)

    assert done.status == "valid"
    assert done.launch == {"started": False, "reason": "run_refused"}
    assert (done.run_id, done.accepted_workflow_id) == (None, None)
    assert await count(sessions, Workflow, workspace_id) == 0  # nothing half done


async def test_a_run_whose_announcement_was_lost_is_queued_by_the_sweep(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = await workspace(sessions)
    draft = await autonomous_draft(sessions, workspace_id)

    done = await process(monkeypatch, sessions, draft, outcome(), None)  # killed before the push

    assert done.run_id is not None and await queued_runs(redis) == []
    await asyncio.sleep(0.05)
    await requeue_stale_runs(sessions, redis, 0.01)
    assert done.run_id in await queued_runs(redis)


# --- 9.11: a goal file is the run's spec file ----------------------------------------------------

GOAL_FILE: dict[str, JsonValue] = {
    "source": "upload",
    "name": "export.md",
    "path": None,
    "ref": None,
    "size": 12,
    "sha256": "abc",
    "text": "# Export\n\nDo it.\n",
}
SDD_BASED_ON: dict[str, JsonValue] = {"template_id": "sdd-spec-file", "parameters": {}}


def spec_input(kind: str) -> dict[str, JsonValue]:
    return {"id": "sdd", "input": {"kind": kind, "label": "Spec"}}


def test_a_goal_file_is_the_spec_file_a_workflow_wants_but_not_a_jira_issue() -> None:
    spec_file = outcome(spec=spec_input("spec_file"))
    jira = outcome(spec=spec_input("jira_issue"))

    assert autonomous_guardrails(spec_file, Decimal("2")) == "needs_input"  # no file: a person
    assert autonomous_guardrails(spec_file, Decimal("2"), has_goal_file=True) is None
    assert autonomous_guardrails(jira, Decimal("2"), has_goal_file=True) == "needs_input"


async def test_a_draft_with_a_goal_file_starts_a_run_whose_spec_file_is_that_file(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = await workspace(sessions)
    draft = await autonomous_draft(sessions, workspace_id, goal_file=GOAL_FILE)

    done = await process(
        monkeypatch,
        sessions,
        draft,
        outcome(spec=spec_input("spec_file"), based_on=SDD_BASED_ON),
        redis,
    )

    assert (done.status, done.launch) == ("valid", {"started": True})
    assert done.run_id is not None
    run = await get_run(sessions, done.run_id)
    assert run is not None and run.status == "queued"
    assert run.spec_file == GOAL_FILE  # the same source, name, path, ref, hash and text
    assert run.input == "export.md"  # the file's name, as in 7.7
    assert await queued_runs(redis) == [done.run_id]


async def test_a_jira_input_draft_with_a_goal_file_still_needs_a_person(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = await workspace(sessions)
    draft = await autonomous_draft(sessions, workspace_id, goal_file=GOAL_FILE)

    done = await process(
        monkeypatch, sessions, draft, outcome(spec=spec_input("jira_issue")), redis
    )

    assert done.launch == {"started": False, "reason": "needs_input"}
    assert done.run_id is None and await queued_runs(redis) == []
