"""A workflow's golden cases, its evaluations and the publishing gate (17.3), on a real Postgres."""

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import JsonValue
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.edit_share import sum_counts
from agentic_engine.events import RunEvent
from agentic_engine.gate import GateDecision
from agentic_engine.golden import GoldenResult, WorkflowCase
from agentic_engine.golden.gate import Side
from agentic_engine.golden.rubric import Rubric
from agentic_engine.spec import parse_spec
from agentic_store import (
    CaseExistsError,
    CaseLimitError,
    CaseSealedError,
    CurrentRun,
    EvaluationRunError,
    EvaluationRunningError,
    GateRefusedError,
    PostgresEventSink,
    RubricNeededError,
    RunNotRatableError,
    StoredEvaluation,
    WorkflowHistory,
    add_case,
    add_result,
    baselines,
    claim_evaluation,
    count_runs,
    create_evaluation,
    create_run,
    create_workflow,
    current_json,
    delete_case,
    delete_rubric,
    due_evaluations,
    evaluations,
    finish_evaluation,
    forget_case_run,
    gate_for,
    get_offered,
    held_evaluation,
    held_version,
    list_changed_run_summaries,
    list_run_summaries,
    max_event_seq,
    previous_version,
    publish_template,
    publish_workflow,
    record_approval,
    refresh,
    replace_case,
    search_runs,
    set_rating,
    set_rubric,
    unpublish_template,
    workflow_histories,
)
from agentic_store.answers import waiting_runs
from agentic_store.architect_metrics import plan_samples
from agentic_store.baselines import baselines_in, plan_baselines_in
from agentic_store.edit_share import edit_share_history
from agentic_store.evaluations import reusable_results
from agentic_store.models import (
    DEFAULT_WORKSPACE_ID,
    AuditEvent,
    Run,
    RunEventRow,
    RunLearning,
    Workflow,
    WorkflowEvaluationRow,
    WorkflowPublication,
    WorkflowVersion,
)
from agentic_store.pr_review import latest_pr_run
from agentic_store.record_setting import RunRecordSetting, put_run_record_setting
from agentic_store.run_search import run_stats_by_source

pytestmark = pytest.mark.integration

W = DEFAULT_WORKSPACE_ID
Sessions = async_sessionmaker[AsyncSession]


def flow_spec(workflow_id: str) -> dict[str, JsonValue]:
    agent = {"type": "agent", "role": "R", "instructions": "Go."}
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Docs flow",
        "root": {"type": "sequence", "id": "main", "steps": [{**agent, "id": "a"}]},
    }


async def a_workflow(sessions: async_sessionmaker[AsyncSession], versions: int = 1) -> str:
    """A stored workflow with `versions` versions."""
    workflow_id = f"tpl-{uuid4().hex[:10]}"
    await create_workflow(sessions, DEFAULT_WORKSPACE_ID, flow_spec(workflow_id))
    for version in range(2, versions + 1):
        async with sessions.begin() as session:
            session.add(
                WorkflowVersion(
                    workspace_id=DEFAULT_WORKSPACE_ID,
                    workflow_id=workflow_id,
                    version=version,
                    spec=flow_spec(workflow_id),
                    base_version=version - 1,
                    ops=[],
                )
            )
            await session.flush()
            await session.execute(
                update(Workflow)
                .where(Workflow.workspace_id == DEFAULT_WORKSPACE_ID, Workflow.id == workflow_id)
                .values(latest_version=version)
            )
    return workflow_id


async def ended_run(
    sessions: async_sessionmaker[AsyncSession],
    workflow_id: str,
    version: int,
    event: str = "run_completed",
    payload: dict[str, JsonValue] | None = None,
) -> UUID:
    """A run of the version that ended through the sink, as a worker ends one."""
    run_id = await create_run(
        sessions,
        parse_spec(flow_spec(workflow_id)),
        "go",
        workflow_version=(workflow_id, version),
    )
    sink = PostgresEventSink(sessions)
    now = datetime.now(UTC)
    await sink.emit(RunEvent(run_id=run_id, seq=1, type="run_started", created_at=now))
    seq = await max_event_seq(sessions, run_id)
    await sink.emit(
        RunEvent(run_id=run_id, seq=seq + 1, type=event, payload=payload or {}, created_at=now)
    )
    return run_id


async def rate(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    value: str,
    note: str | None = None,
    workspace_id: UUID = DEFAULT_WORKSPACE_ID,
) -> None:
    async with sessions.begin() as session:
        await set_rating(session, workspace_id, run_id, value, note)  # pyright: ignore[reportArgumentType]


async def good_version(
    sessions: async_sessionmaker[AsyncSession], workflow_id: str, version: int, runs: int = 3
) -> list[UUID]:
    """`runs` completed runs of the version, the first two rated up: it passes the rule."""
    ids = [await ended_run(sessions, workflow_id, version) for _ in range(runs)]
    for run_id in ids[:2]:
        await rate(sessions, run_id, "up")
    return ids


async def offered(sessions: async_sessionmaker[AsyncSession], workflow_id: str) -> int | None:
    async with sessions() as session:
        template = await get_offered(session, DEFAULT_WORKSPACE_ID, workflow_id)
    return template.version if template else None


async def audited(
    sessions: async_sessionmaker[AsyncSession], workflow_id: str, prefix: str
) -> list[AuditEvent]:
    async with sessions() as session:
        rows = await session.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.workspace_id == DEFAULT_WORKSPACE_ID,
                AuditEvent.action.startswith(prefix),
                AuditEvent.details["workflow_id"].astext == workflow_id,
            )
            .order_by(AuditEvent.id)
        )
        return list(rows)


def case(case_id: str = "docs", **more: object) -> WorkflowCase:
    return WorkflowCase.model_validate(
        {
            "id": case_id,
            "repo": "https://github.com/acme/demo",
            "sha": "a" * 40,
            "expect": {"ends": "completed"},
            "budget_usd": 1,
            "timeout_s": 60,
            **more,
        }
    )


async def with_case(sessions: Sessions, workflow_id: str, *cases: WorkflowCase) -> None:
    for one in cases or (case(),):
        async with sessions.begin() as session:
            await add_case(session, W, workflow_id, one)


def _result(one: WorkflowCase, status: str) -> GoldenResult:
    score = {"passed": 1.0, "failed": 0.5, "error": None}[status]
    return GoldenResult(case=one.id, template="", status=status, score=score)  # pyright: ignore[reportArgumentType]


async def evaluate(
    sessions: Sessions,
    workflow_id: str,
    version: int,
    new: dict[str, Sequence[str]],
    previous: dict[str, str] | None = None,
    target: str = "composite",
    provider: str = "claude",
) -> StoredEvaluation:
    """An evaluation as a worker leaves it: `new` statuses of each case's runs of `version`, and
    `previous` of the previous version's where it was not reused."""
    async with sessions.begin() as session:
        created = await create_evaluation(
            session,
            W,
            workflow_id,
            version=version,
            target=target,  # pyright: ignore[reportArgumentType]
            provider=provider,  # pyright: ignore[reportArgumentType]
            copilot_connection=None,
        )
    claimed = await claim_evaluation(sessions, created.id, "w", 60)
    assert claimed is not None
    async with sessions.begin() as session:
        row = await held_evaluation(session, created.id, "w")
        assert row is not None
        before = dict(row.before)
        cases = {c.id: c for c in claimed.cases}
        sides: list[tuple[Side, str, Sequence[str]]] = [
            *[("previous", k, [v]) for k, v in (previous or {}).items()],
            *[("new", k, v) for k, v in new.items()],
        ]
        for side, case_id, statuses in sides:
            for attempt, status in enumerate(statuses, 1):
                result = _result(cases[case_id], status)
                add_result(
                    session,
                    claimed,
                    side=side,
                    case=cases[case_id],
                    attempt=attempt,
                    result=result,
                    run_id=None,
                )
                if side == "previous":
                    before[case_id] = {"status": status, "score": result.score}
        row.before = before
        finish_evaluation(session, row, "completed")
    return created


async def gate(sessions: Sessions, workflow_id: str, version: int, target: str = "composite"):
    async with sessions() as session:
        return await gate_for(session, W, workflow_id, version, target)  # pyright: ignore[reportArgumentType]


async def publications(sessions: Sessions, workflow_id: str) -> dict[int, Any]:
    async with sessions() as session:
        rows = await session.execute(
            select(WorkflowPublication.version, WorkflowPublication.gate).where(
                WorkflowPublication.workflow_id == workflow_id
            )
        )
        return {version: stored for version, stored in rows.all()}


# --- cases -------------------------------------------------------------------------------------


async def test_cases_are_added_replaced_and_deleted_with_an_audit_of_ids_only(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions)
    secret = case(sealed=True, expect={"ends": "completed", "files": ["docs/SECRET.md"]})
    await with_case(sessions, workflow_id, secret)
    with pytest.raises(CaseExistsError):
        await with_case(sessions, workflow_id, secret)
    with pytest.raises(CaseSealedError):
        async with sessions.begin() as session:
            await replace_case(session, W, workflow_id, case())
    async with sessions.begin() as session:
        await replace_case(session, W, workflow_id, case(sealed=True, input="again"))
    async with sessions.begin() as session:
        await delete_case(session, W, workflow_id, "docs")

    rows = await audited(sessions, workflow_id, "workflow.case")

    assert [r.action for r in rows] == [
        "workflow.case_added",
        "workflow.case_replaced",
        "workflow.case_deleted",
    ]
    assert "SECRET" not in str([r.details for r in rows])


async def test_a_workflow_has_at_most_twenty_cases(sessions: Sessions) -> None:
    workflow_id = await a_workflow(sessions)
    await with_case(sessions, workflow_id, *[case(f"c{n}") for n in range(20)])

    with pytest.raises(CaseLimitError):
        await with_case(sessions, workflow_id, case("one-more"))


async def test_a_rubric_a_case_needs_cannot_be_removed(sessions: Sessions) -> None:
    workflow_id = await a_workflow(sessions)
    levels = ["0", "1", "2", "3"]
    rubric = Rubric.model_validate(
        {"criteria": [{"id": i, "question": "?", "levels": levels} for i in ("a", "b", "c")]}
    )
    async with sessions.begin() as session:
        await set_rubric(session, W, workflow_id, rubric)
    await with_case(sessions, workflow_id, case(min_judge=0.5))

    with pytest.raises(RubricNeededError):
        async with sessions.begin() as session:
            await delete_rubric(session, W, workflow_id)


@pytest.mark.parametrize("floor", [None, 0.5])
async def test_a_sealed_case_keeps_the_rubric_whether_or_not_it_sets_a_floor(
    sessions: Sessions, floor: float | None
) -> None:
    workflow_id = await a_workflow(sessions)
    levels = ["0", "1", "2", "3"]
    rubric = Rubric.model_validate(
        {"criteria": [{"id": i, "question": "?", "levels": levels} for i in ("a", "b", "c")]}
    )
    async with sessions.begin() as session:
        await set_rubric(session, W, workflow_id, rubric)
    await with_case(sessions, workflow_id, case(sealed=True, min_judge=floor))

    with pytest.raises(RubricNeededError) as refused:
        async with sessions.begin() as session:
            await delete_rubric(session, W, workflow_id)

    assert str(refused.value) == "the rubric stays while the workflow has sealed cases"


# --- the gate ----------------------------------------------------------------------------------


async def test_without_cases_or_an_earlier_publication_anything_is_published(
    sessions: Sessions,
) -> None:
    plain = await a_workflow(sessions, versions=2)
    await publish_workflow(sessions, W, plain, 1)
    await publish_workflow(sessions, W, plain, 2)
    assert await publications(sessions, plain) == {1: None, 2: None}

    fresh = await a_workflow(sessions)
    await with_case(sessions, fresh)
    await publish_workflow(sessions, W, fresh, 1)
    assert (await publications(sessions, fresh))[1]["state"] == "not_evaluated"


async def test_a_version_must_be_evaluated_and_not_worse_than_the_published_one(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions, versions=3)
    await with_case(sessions, workflow_id)
    await publish_workflow(sessions, W, workflow_id, 1)

    with pytest.raises(GateRefusedError) as refused:
        await publish_workflow(sessions, W, workflow_id, 2)
    assert refused.value.report.code == "not_evaluated"
    with pytest.raises(GateRefusedError):  # no override before an evaluation
        await publish_workflow(sessions, W, workflow_id, 2, "I know better")

    await evaluate(sessions, workflow_id, 2, {"docs": ["failed"] * 3}, {"docs": "passed"})
    with pytest.raises(GateRefusedError) as refused:
        await publish_workflow(sessions, W, workflow_id, 2)
    assert refused.value.report.code == "scored_worse"
    (named,) = refused.value.report.decision.named("worse")
    assert (named.case, named.before and named.before.status) == ("docs", "passed")

    await evaluate(sessions, workflow_id, 3, {"docs": ["passed"]}, {"docs": "passed"})
    await publish_workflow(sessions, W, workflow_id, 3)
    assert (await publications(sessions, workflow_id))[3]["state"] == "passed"


async def test_an_override_needs_a_reason_and_is_kept(sessions: Sessions) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await with_case(sessions, workflow_id)
    await publish_workflow(sessions, W, workflow_id, 1)
    await evaluate(sessions, workflow_id, 2, {"docs": ["failed"] * 3}, {"docs": "passed"})

    with pytest.raises(GateRefusedError):
        await publish_workflow(sessions, W, workflow_id, 2, "   ")
    await publish_workflow(sessions, W, workflow_id, 2, "The case is wrong")

    stored = (await publications(sessions, workflow_id))[2]
    assert (stored["state"], stored["override_reason"], stored["worse"]) == (
        "override",
        "The case is wrong",
        ["docs"],
    )
    (published,) = [
        r
        for r in await audited(sessions, workflow_id, "workflow.published")
        if r.details["version"] == 2
    ]
    assert published.details["gate"]["override_reason"] == "The case is wrong"  # pyright: ignore


async def test_a_case_that_could_not_be_judged_refuses_and_can_be_overridden(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await with_case(sessions, workflow_id)
    await publish_workflow(sessions, W, workflow_id, 1)
    await evaluate(sessions, workflow_id, 2, {"docs": ["error"]}, {"docs": "passed"})

    with pytest.raises(GateRefusedError) as refused:
        await publish_workflow(sessions, W, workflow_id, 2)

    assert refused.value.report.code == "evaluation_incomplete"
    await publish_workflow(sessions, W, workflow_id, 2, "The provider was down")


async def test_a_changed_or_added_case_makes_the_evaluation_stale(sessions: Sessions) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await with_case(sessions, workflow_id)
    await publish_workflow(sessions, W, workflow_id, 1)
    await evaluate(sessions, workflow_id, 2, {"docs": ["passed"]}, {"docs": "passed"})
    assert (await gate(sessions, workflow_id, 2)).allowed

    async with sessions.begin() as session:
        await replace_case(session, W, workflow_id, case(input="something else"))
    assert (await gate(sessions, workflow_id, 2)).code == "not_evaluated"

    await evaluate(sessions, workflow_id, 2, {"docs": ["passed"]}, {"docs": "passed"})
    await with_case(sessions, workflow_id, case("more"))
    assert (await gate(sessions, workflow_id, 2)).code == "not_evaluated"
    async with sessions.begin() as session:
        await delete_case(session, W, workflow_id, "more")  # the audited way round
    assert (await gate(sessions, workflow_id, 2)).allowed


async def test_the_previous_versions_results_are_reused_only_while_they_hold(
    sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow_id = await a_workflow(sessions, versions=4)
    await with_case(sessions, workflow_id)
    await evaluate(sessions, workflow_id, 1, {"docs": ["passed"]})
    await publish_workflow(sessions, W, workflow_id, 1)

    reused = await evaluate(sessions, workflow_id, 2, {"docs": ["passed"]})
    assert (await gate(sessions, workflow_id, 2)).allowed
    assert reused.before["docs"] is not None

    async with sessions.begin() as session:  # a changed case has no result yet
        await replace_case(session, W, workflow_id, case(input="x"))
    changed = await evaluate(sessions, workflow_id, 3, {"docs": ["passed"]}, {"docs": "passed"})
    assert changed.before == {}

    async with sessions() as session:
        now = await reusable_results(session, W, workflow_id, 1, [case(input="x")], "", "claude")
        other = await reusable_results(session, W, workflow_id, 1, [case()], "", "copilot")
    assert now["docs"].status == "passed"  # version 1 was run on the changed case
    async with sessions() as session:
        held = await reusable_results(session, W, workflow_id, 1, [case()], "", "claude")
        monkeypatch.setattr(evaluations, "REUSE_DAYS", 0)
        expired = await reusable_results(session, W, workflow_id, 1, [case()], "", "claude")
    assert held["docs"].status == "passed"
    assert (other, expired) == ({}, {})


async def test_the_template_measures_against_the_last_one_offered_even_unpublished(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await with_case(sessions, workflow_id)
    meta: dict[str, Any] = {"name": "Docs", "description": "", "icon": "book-open"}
    async with sessions.begin() as session:
        await publish_template(session, W, workflow_id, 1, **meta, parameters=[])
    async with sessions.begin() as session:
        await unpublish_template(session, W, workflow_id)

    async with sessions() as session:
        assert await previous_version(session, W, workflow_id, "template") == 1
        assert await previous_version(session, W, workflow_id, "composite") is None
    with pytest.raises(GateRefusedError):
        async with sessions.begin() as session:
            await publish_template(session, W, workflow_id, 2, **meta, parameters=[])


async def test_a_case_cannot_change_between_the_check_and_the_publication(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await with_case(sessions, workflow_id)
    await publish_workflow(sessions, W, workflow_id, 1)
    await evaluate(sessions, workflow_id, 2, {"docs": ["passed"]}, {"docs": "passed"})
    added = asyncio.Event()

    async def add_another() -> None:
        async with sessions.begin() as session:
            await add_case(session, W, workflow_id, case("late"))
            added.set()
            await asyncio.sleep(0.5)

    writer = asyncio.create_task(add_another())
    await added.wait()
    # The publication waits for the case's transaction, then sees the new case.
    with pytest.raises(GateRefusedError):
        await publish_workflow(sessions, W, workflow_id, 2)
    await writer


async def test_one_evaluation_of_a_workflow_at_a_time(sessions: Sessions) -> None:
    workflow_id = await a_workflow(sessions)
    await with_case(sessions, workflow_id)

    async def start() -> None:
        async with sessions.begin() as session:
            await create_evaluation(
                session,
                W,
                workflow_id,
                version=1,
                target="composite",
                provider="claude",
                copilot_connection=None,
            )

    await start()
    with pytest.raises(EvaluationRunningError):
        await start()


# --- promotion ---------------------------------------------------------------------------------


async def test_a_newer_version_is_promoted_only_when_the_gate_allows_it(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await good_version(sessions, workflow_id, 1)
    assert await offered(sessions, workflow_id) == 1
    await with_case(sessions, workflow_id)

    await good_version(sessions, workflow_id, 2)

    assert await offered(sessions, workflow_id) == 1
    async with sessions() as session:
        assert await held_version(session, W, workflow_id) == (2, "not_evaluated")

    await evaluate(
        sessions, workflow_id, 2, {"docs": ["failed"] * 3}, {"docs": "passed"}, "template"
    )
    async with sessions.begin() as session:
        assert await refresh(session, W, workflow_id) == "unchanged"
        assert await held_version(session, W, workflow_id) == (2, "scored_worse")

    await evaluate(sessions, workflow_id, 2, {"docs": ["passed"]}, {"docs": "passed"}, "template")
    async with sessions.begin() as session:
        assert await refresh(session, W, workflow_id) == "moved"
        assert await held_version(session, W, workflow_id) is None
    assert await offered(sessions, workflow_id) == 2


async def test_a_cancelled_evaluation_is_no_bar(sessions: Sessions) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await with_case(sessions, workflow_id)
    await evaluate(sessions, workflow_id, 1, {"docs": ["passed"]}, None)
    stopped = await evaluate(sessions, workflow_id, 1, {"docs": ["failed"]}, None)
    async with sessions.begin() as session:
        await session.execute(
            update(WorkflowEvaluationRow)
            .where(WorkflowEvaluationRow.id == stopped.id)
            .values(status="cancelled")
        )

    async with sessions() as session:
        held = await reusable_results(session, W, workflow_id, 1, [case()], "", "claude")

    assert held["docs"].status == "passed"


async def test_the_sweep_stops_a_case_run_that_outlives_its_time_or_its_evaluation(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions)
    await with_case(sessions, workflow_id)
    spec = parse_spec(flow_spec(workflow_id))
    run_id = await create_run(sessions, spec, "go", trigger="evaluation")
    async with sessions.begin() as session:
        started = await create_evaluation(
            session,
            W,
            workflow_id,
            version=1,
            target="composite",
            provider="claude",
            copilot_connection=None,
        )
    current = current_json(CurrentRun("docs", "new", 1, run_id))
    mine = update(WorkflowEvaluationRow).where(WorkflowEvaluationRow.id == started.id)
    long_ago = func.now() - timedelta(hours=1)
    async with sessions.begin() as session:
        await session.execute(mine.values(status="waiting", current=current))
        await session.execute(
            update(Run).where(Run.id == run_id).values(status="running", started_at=long_ago)
        )

    due = await due_evaluations(sessions, 60)
    assert run_id in due.overrun and started.id in due.evaluations

    # The step that reads it keeps dying: the evaluation ends and its run is still to be stopped.
    async with sessions.begin() as session:
        await session.execute(mine.values(status="running", lease_expires_at=long_ago, attempt=3))
    due = await due_evaluations(sessions, 60)
    assert (started.id, run_id) in due.orphaned
    await forget_case_run(sessions, started.id)
    assert (started.id, run_id) not in (await due_evaluations(sessions, 60)).orphaned


# --- evaluation runs stay out ------------------------------------------------------------------


async def test_an_evaluations_run_is_left_out_of_everything_people_count(
    sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same run is read by every reader as a person's, and by none as an evaluation's."""
    monkeypatch.setattr(baselines, "MIN_RUNS", 1)
    workflow_id = await a_workflow(sessions)
    spec = parse_spec(flow_spec(workflow_id))
    run_id = await create_run(sessions, spec, "go", workflow_version=(workflow_id, 1))
    pr_url = f"https://github.com/acme/demo/pull/{uuid4().int % 10**9}"
    now = datetime.now(UTC)
    mine = update(Run).where(Run.id == run_id)
    events: list[tuple[str, str | None, dict[str, JsonValue]]] = [
        ("node_started", "a", {}),
        ("usage", "a", {"estimated_usd": "0.5"}),
        ("plan_made", "a", {"round": 1, "tasks": [{}, {}]}),
        ("pr_opened", "a", {"head": "b", "commit": "c" * 40}),
    ]
    async with sessions.begin() as session:
        for seq, (kind, node, payload) in enumerate(events, 1):
            session.add(
                RunEventRow(
                    run_id=run_id,
                    seq=seq,
                    type=kind,
                    node_id=node,
                    payload=payload,
                    created_at=now,
                )
            )
        await session.execute(
            mine.values(
                status="completed",
                finished_at=now,
                pr_url=pr_url,
                edit_counts=sum_counts([]).model_dump(mode="json"),
                estimated_usd=1,
                jira_issue={"cloud_id": "site", "key": "AB-1"},
            )
        )

    async def seen_by() -> dict[str, bool]:
        async with sessions() as session:
            found = {
                "cost baselines": await baselines_in(session, W, workflow_id, {"a"}, min_runs=1)
                is not None,
                "plan baselines": await plan_baselines_in(session, W, workflow_id, {"a"})
                is not None,
                "edit share": bool(
                    (await edit_share_history(session, W, workflow_id=workflow_id)).by_version
                ),
                "plan samples": any(
                    p.run_id == str(run_id) for p in await plan_samples(session, W)
                ),
            }
        listed, _ = await list_run_summaries(sessions, W, limit=200)
        changed = await list_changed_run_summaries(sessions, W, since=now - timedelta(1))
        hits = await search_runs(sessions, W, workflow_id=workflow_id)
        stats = await run_stats_by_source(sessions, W, sources=[workflow_id])
        found["runs list"] = run_id in [r.id for r in listed]
        found["changes feed"] = run_id in [r.id for _, r in changed]
        found["search"] = run_id in [h.id for h in hits]
        found["stats"] = bool(stats)
        found["pull request"] = await latest_pr_run(sessions, [W], pr_url) is not None
        async with sessions.begin() as session:
            await session.execute(
                mine.values(
                    status="waiting",
                    waiting_gate={
                        "node_id": "a",
                        "wait_for": {"after_comment_id": "1", "issue": {"key": "AB-1"}},
                    },
                )
            )
        found["waiting for an answer"] = bool(await waiting_runs(sessions, run_id=run_id))
        async with sessions.begin() as session:
            await session.execute(mine.values(status="completed", waiting_gate=None))
        return found

    before = await seen_by()
    assert all(before.values()), before
    counted = await count_runs(sessions, W)
    async with sessions.begin() as session:
        await session.execute(mine.values(trigger="evaluation"))
    after = await seen_by()
    assert not any(after.values()), after
    assert await count_runs(sessions, W) != counted


async def test_an_evaluations_run_has_no_record_learning_approval_or_rating(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions)
    await put_run_record_setting(sessions, W, RunRecordSetting(enabled=True))
    spec = parse_spec(flow_spec(workflow_id))
    try:
        run_id = await create_run(
            sessions,
            spec,
            "go",
            workflow_version=(workflow_id, 1),
            trigger="evaluation",
            evaluation={"evaluation_id": str(uuid4()), "case": "docs", "workflow_id": workflow_id},
        )
        async with sessions() as session:
            run = await session.get_one(Run, run_id)
    finally:
        await put_run_record_setting(sessions, W, RunRecordSetting())
    assert run.run_record is not None and run.run_record["enabled"] is False
    assert run.policy["sandbox_ttl_s"] == 1
    sink = PostgresEventSink(sessions)
    for seq, event in enumerate(["run_started", "run_completed"], 1):
        await sink.emit(RunEvent(run_id=run_id, seq=seq, type=event, created_at=datetime.now(UTC)))
    async with sessions() as session:
        assert await session.get(RunLearning, run_id) is None
    with pytest.raises(RunNotRatableError):
        async with sessions.begin() as session:
            await set_rating(session, W, run_id, "up")
    with pytest.raises(EvaluationRunError):
        await record_approval(
            sessions, run_id, "gate", GateDecision(decision="approve", decided_by="x")
        )


# --- history (17.4) ----------------------------------------------------------------------------


async def history(
    sessions: Sessions, workflow_id: str, provider: str | None = None, workspace: UUID = W
) -> WorkflowHistory:
    async with sessions() as session:
        [found] = await workflow_histories(session, workspace, workflow_id, provider)
    return found


def statuses(found: WorkflowHistory) -> dict[int, dict[str, list[str]]]:
    return {
        v.version: {c.case: [r.status for r in c.runs] for c in v.cases} for v in found.versions
    }


async def test_a_version_only_measured_as_the_previous_side_has_its_results(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await publish_workflow(sessions, W, workflow_id, 1)
    await with_case(sessions, workflow_id)
    await evaluate(sessions, workflow_id, 2, {"docs": ["failed"] * 3}, {"docs": "passed"})

    found = await history(sessions, workflow_id)

    assert statuses(found) == {1: {"docs": ["passed"]}, 2: {"docs": ["failed"] * 3}}
    assert (found.cases, found.providers, found.provider) == (1, ["claude"], "claude")


async def test_a_version_carries_what_it_was_compared_with_and_is_dated_by_its_own_runs(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await with_case(sessions, workflow_id)
    await evaluate(sessions, workflow_id, 1, {"docs": ["passed"]})
    await publish_workflow(sessions, W, workflow_id, 1)
    # Reused: the evaluation of version 2 runs nothing on version 1.
    await evaluate(sessions, workflow_id, 2, {"docs": ["failed"] * 2})

    first, second = (await history(sessions, workflow_id)).versions

    assert first.cases[0].before is None
    before = second.cases[0].before
    assert before is not None and (before.status, before.score) == ("passed", 1.0)
    # Version 1 was measured again only by being compared with: its date is its own run's.
    assert first.evaluated_at < second.evaluated_at


async def test_a_later_evaluation_does_not_change_what_a_version_was_compared_with(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions, versions=3)
    await with_case(sessions, workflow_id)
    await evaluate(sessions, workflow_id, 1, {"docs": ["passed"]})
    await publish_workflow(sessions, W, workflow_id, 1)
    await evaluate(sessions, workflow_id, 2, {"docs": ["passed"]})
    await publish_workflow(sessions, W, workflow_id, 2)
    # Version 2 is now measured by version 3's evaluation, as its previous side.
    await evaluate(sessions, workflow_id, 3, {"docs": ["passed"]})

    second = (await history(sessions, workflow_id)).versions[1]

    before = second.cases[0].before
    assert before is not None and (before.status, before.score) == ("passed", 1.0)


async def test_a_reused_result_is_found_however_old_it_is(sessions: Sessions) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await with_case(sessions, workflow_id)
    await evaluate(sessions, workflow_id, 1, {"docs": ["passed"]})
    await publish_workflow(sessions, W, workflow_id, 1)
    # Reused: the evaluation of version 2 runs nothing on version 1.
    await evaluate(sessions, workflow_id, 2, {"docs": ["failed"]})
    async with sessions.begin() as session:
        # The table is append only; only a test ages a row.
        await session.execute(text("set local session_replication_role = replica"))
        await session.execute(
            text(
                "update evaluation_results set created_at = now() - interval '90 days' "
                "where workflow_id = :id and version = 1"
            ),
            {"id": workflow_id},
        )

    found = await history(sessions, workflow_id)

    assert statuses(found) == {1: {"docs": ["passed"]}, 2: {"docs": ["failed"]}}


async def test_the_newest_completed_evaluation_counts_and_a_cancelled_one_does_not(
    sessions: Sessions,
) -> None:
    workflow_id = await a_workflow(sessions)
    await with_case(sessions, workflow_id)
    await evaluate(sessions, workflow_id, 1, {"docs": ["failed"]})
    await evaluate(sessions, workflow_id, 1, {"docs": ["passed"]})
    stopped = await evaluate(sessions, workflow_id, 1, {"docs": ["error"]})
    async with sessions.begin() as session:
        await session.execute(
            update(WorkflowEvaluationRow)
            .where(WorkflowEvaluationRow.id == stopped.id)
            .values(status="cancelled")
        )

    assert statuses(await history(sessions, workflow_id)) == {1: {"docs": ["passed"]}}


async def test_providers_are_never_mixed(sessions: Sessions) -> None:
    workflow_id = await a_workflow(sessions)
    await with_case(sessions, workflow_id)
    await evaluate(sessions, workflow_id, 1, {"docs": ["failed"]}, provider="claude")
    await evaluate(sessions, workflow_id, 1, {"docs": ["passed"]}, provider="copilot")

    newest = await history(sessions, workflow_id)
    other = await history(sessions, workflow_id, provider="claude")

    assert (newest.providers, newest.provider) == (["copilot", "claude"], "copilot")
    assert statuses(newest) == {1: {"docs": ["passed"]}}
    assert statuses(other) == {1: {"docs": ["failed"]}}


async def test_a_case_replaced_under_the_same_name_is_another_case(sessions: Sessions) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await with_case(sessions, workflow_id)
    await evaluate(sessions, workflow_id, 1, {"docs": ["passed"]})
    async with sessions.begin() as session:
        await replace_case(session, W, workflow_id, case(input="more"))
    await evaluate(sessions, workflow_id, 2, {"docs": ["passed"]})

    first, second = (await history(sessions, workflow_id)).versions

    assert first.cases[0].case_hash != second.cases[0].case_hash


async def test_a_case_sealed_in_any_evaluation_stays_sealed(sessions: Sessions) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await with_case(sessions, workflow_id, case(sealed=True))
    await evaluate(sessions, workflow_id, 1, {"docs": ["passed"]})
    async with sessions.begin() as session:
        await delete_case(session, W, workflow_id, "docs")
    await with_case(sessions, workflow_id)
    await evaluate(sessions, workflow_id, 2, {"docs": ["passed"]})

    found = await history(sessions, workflow_id)

    assert [c.sealed for v in found.versions for c in v.cases] == [True, True]


async def test_the_list_and_the_gate_records(sessions: Sessions) -> None:
    evaluated = await a_workflow(sessions)
    only_cases = await a_workflow(sessions)
    neither = await a_workflow(sessions)
    await with_case(sessions, evaluated)
    await with_case(sessions, only_cases)
    await evaluate(sessions, evaluated, 1, {"docs": ["passed"]})
    await publish_workflow(sessions, W, evaluated, 1)

    async with sessions() as session:
        listed = {h.workflow_id: h for h in await workflow_histories(session, W)}
        elsewhere = await workflow_histories(session, uuid4())
        theirs = await workflow_histories(session, uuid4(), evaluated)

    assert len(listed[evaluated].versions) == 1
    assert listed[evaluated].name == "Docs flow"
    assert (listed[only_cases].cases, listed[only_cases].versions) == (1, [])
    assert neither not in listed
    assert elsewhere == [] and theirs == []
    # One workflow asked for is answered with neither, and with its gate records.
    assert (await history(sessions, neither)).versions == []
    [record] = (await history(sessions, evaluated)).gates
    assert (record.version, record.target, record.gate["state"]) == (1, "composite", "passed")
