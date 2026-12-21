"""Ratings and the workspace templates they promote (9.9), on a real Postgres."""

from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from pydantic import JsonValue
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.spec import parse_spec
from agentic_store import (
    NoteTooLongError,
    PostgresEventSink,
    RunNotFoundError,
    RunNotRatableError,
    TemplateNotOfferedError,
    TemplateVersionNotFoundError,
    clear_rating,
    create_run,
    create_workflow,
    get_offered,
    hide,
    list_offered,
    max_event_seq,
    publish_template,
    rating_of,
    refresh,
    set_rating,
    template_history,
    template_start_in,
    unpublish_template,
)
from agentic_store.models import (
    DEFAULT_WORKSPACE_ID,
    AuditEvent,
    Workflow,
    WorkflowVersion,
    Workspace,
    WorkspaceTemplate,
)

pytestmark = pytest.mark.integration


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


# --- ratings -----------------------------------------------------------------------------------


async def test_a_rating_is_set_changed_and_cleared(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await ended_run(sessions, workflow_id, 1)

    async with sessions() as session:
        assert await rating_of(session, DEFAULT_WORKSPACE_ID, run_id) is None
    await rate(sessions, run_id, "up", "  Worked well.  ")
    async with sessions() as session:
        first = await rating_of(session, DEFAULT_WORKSPACE_ID, run_id)
    assert first is not None and (first.value, first.note) == ("up", "Worked well.")

    await rate(sessions, run_id, "down", "   ")  # a blank note is no note
    async with sessions() as session:
        changed = await rating_of(session, DEFAULT_WORKSPACE_ID, run_id)
    assert changed is not None and (changed.value, changed.note) == ("down", None)
    assert changed.rated_at == first.rated_at

    async with sessions.begin() as session:
        assert await clear_rating(session, DEFAULT_WORKSPACE_ID, run_id) is True
    async with sessions.begin() as session:
        assert await clear_rating(session, DEFAULT_WORKSPACE_ID, run_id) is False
        assert await rating_of(session, DEFAULT_WORKSPACE_ID, run_id) is None


async def test_an_unended_run_cannot_be_rated(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await create_run(sessions, parse_spec(flow_spec("never-ended")), "go")
    async with sessions.begin() as session:
        with pytest.raises(RunNotRatableError):
            await set_rating(session, DEFAULT_WORKSPACE_ID, run_id, "up")
    async with sessions.begin() as session:
        with pytest.raises(RunNotRatableError):
            await clear_rating(session, DEFAULT_WORKSPACE_ID, run_id)


async def test_a_note_over_500_characters_is_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await ended_run(sessions, workflow_id, 1)
    async with sessions.begin() as session:
        with pytest.raises(NoteTooLongError):
            await set_rating(session, DEFAULT_WORKSPACE_ID, run_id, "up", "x" * 501)
        await set_rating(session, DEFAULT_WORKSPACE_ID, run_id, "up", "x" * 500)


async def test_a_rating_is_scoped_to_its_workspace(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await ended_run(sessions, workflow_id, 1)
    other = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other, name=f"ws-{other.hex[:6]}"))
    await rate(sessions, run_id, "up")

    async with sessions.begin() as session:
        with pytest.raises(RunNotFoundError):
            await set_rating(session, other, run_id, "down")
    async with sessions.begin() as session:
        with pytest.raises(RunNotFoundError):
            await clear_rating(session, other, run_id)
    async with sessions() as session:
        assert await rating_of(session, other, run_id) is None
        mine = await rating_of(session, DEFAULT_WORKSPACE_ID, run_id)
    assert mine is not None and mine.value == "up"


async def test_the_audit_holds_the_value_and_never_the_note(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    run_id = await ended_run(sessions, workflow_id, 1)
    await rate(sessions, run_id, "up", "SECRET-NOTE-TEXT")
    async with sessions.begin() as session:
        await clear_rating(session, DEFAULT_WORKSPACE_ID, run_id)
    async with sessions() as session:
        rows = list(
            await session.scalars(
                select(AuditEvent)
                .where(AuditEvent.run_id == run_id, AuditEvent.action.startswith("run.rat"))
                .order_by(AuditEvent.id)
            )
        )
    assert [(r.action, r.details) for r in rows] == [
        ("run.rated", {"value": "up"}),
        ("run.rating_cleared", {"value": "up"}),
    ]
    assert "SECRET-NOTE-TEXT" not in str([r.details for r in rows])


# --- templates ---------------------------------------------------------------------------------


async def test_a_version_that_crosses_the_rule_is_promoted(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    runs = [await ended_run(sessions, workflow_id, 1) for _ in range(3)]
    await rate(sessions, runs[0], "up")
    assert await offered(sessions, workflow_id) is None  # one up is too few

    await rate(sessions, runs[1], "up")

    assert await offered(sessions, workflow_id) == 1
    async with sessions() as session:
        [template] = [
            t
            for t in await list_offered(session, DEFAULT_WORKSPACE_ID)
            if t.workflow_id == workflow_id
        ]
    assert template.evidence == {
        "runs": 3,
        "completed": 3,
        "cancelled_by_person": 0,
        "ups": 2,
        "downs": 0,
    }
    [promoted] = await audited(sessions, workflow_id, "template.")
    assert promoted.action == "template.promoted"
    assert promoted.details["version"] == 1 and promoted.details["name"] == "Docs flow"


async def test_a_down_rating_withdraws_it_and_an_older_passing_version_takes_its_place(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await good_version(sessions, workflow_id, 1)
    assert await offered(sessions, workflow_id) == 1
    v2_runs = await good_version(sessions, workflow_id, 2, runs=4)
    assert await offered(sessions, workflow_id) == 2  # the newest passing version

    await rate(sessions, v2_runs[2], "down")
    assert await offered(sessions, workflow_id) == 2  # 2 ups, 1 down: still passes
    await rate(sessions, v2_runs[3], "down")
    assert await offered(sessions, workflow_id) == 1  # ups equal downs: version 1 again

    actions = [
        (a.action, a.details["version"]) for a in await audited(sessions, workflow_id, "template.")
    ]
    assert actions == [
        ("template.promoted", 1),
        ("template.promoted", 2),
        ("template.promoted", 1),
    ]
    moved = (await audited(sessions, workflow_id, "template."))[1]
    assert moved.details["replaces"] == 1


async def test_a_rating_that_breaks_the_rule_withdraws_the_only_version(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    runs = await good_version(sessions, workflow_id, 1)
    assert await offered(sessions, workflow_id) == 1

    await rate(sessions, runs[2], "down")
    await rate(sessions, runs[1], "down")  # 1 up, 2 down

    assert await offered(sessions, workflow_id) is None
    last = (await audited(sessions, workflow_id, "template."))[-1]
    assert last.action == "template.withdrawn"
    assert last.details["reason"] == "too_few_ups" and last.details["version"] == 1


async def test_clearing_a_rating_can_withdraw_it(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    runs = await good_version(sessions, workflow_id, 1)
    assert await offered(sessions, workflow_id) == 1
    async with sessions.begin() as session:
        await clear_rating(session, DEFAULT_WORKSPACE_ID, runs[0])
    assert await offered(sessions, workflow_id) is None


async def test_a_failing_run_withdraws_it(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    await good_version(sessions, workflow_id, 1, runs=4)  # 4 of 4 completed
    assert await offered(sessions, workflow_id) == 1
    await ended_run(sessions, workflow_id, 1, "run_failed", {"error": "boom"})  # 4 of 5 = 80%
    assert await offered(sessions, workflow_id) == 1
    await ended_run(
        sessions, workflow_id, 1, "run_cancelled", {"reason": "Approval expired", "expired": True}
    )
    assert await offered(sessions, workflow_id) is None  # 4 of 6 = 67%


async def test_a_run_a_person_cancelled_does_not_count_against_it(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    await good_version(sessions, workflow_id, 1, runs=3)
    await ended_run(sessions, workflow_id, 1, "run_cancelled", {"reason": "cancelled by user"})
    assert await offered(sessions, workflow_id) == 1


async def test_a_hidden_version_is_never_offered_again_and_a_newer_passing_one_is(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions, versions=3)
    await good_version(sessions, workflow_id, 2)
    assert await offered(sessions, workflow_id) == 2

    async with sessions.begin() as session:
        with pytest.raises(TemplateNotOfferedError):
            await hide(session, DEFAULT_WORKSPACE_ID, workflow_id, 1)
    async with sessions.begin() as session:
        await hide(session, DEFAULT_WORKSPACE_ID, workflow_id, 2)
    assert await offered(sessions, workflow_id) is None

    # More good runs of the hidden version change nothing.
    await ended_run(sessions, workflow_id, 2)
    async with sessions.begin() as session:
        await refresh(session, DEFAULT_WORKSPACE_ID, workflow_id)
    assert await offered(sessions, workflow_id) is None

    await good_version(sessions, workflow_id, 3)
    assert await offered(sessions, workflow_id) == 3
    [hidden] = await audited(sessions, workflow_id, "template.hidden")
    assert hidden.details["version"] == 2


async def test_another_workspace_sees_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    await good_version(sessions, workflow_id, 1)
    other = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other, name=f"ws-{other.hex[:6]}"))
    async with sessions.begin() as session:
        assert await list_offered(session, other) == []
        assert await get_offered(session, other, workflow_id) is None
        assert await refresh(session, other, workflow_id) == "none"
        with pytest.raises(TemplateNotOfferedError):
            await hide(session, other, workflow_id, 1)
    assert await offered(sessions, workflow_id) == 1


# --- published templates (15.2) ----------------------------------------------------------------

PARAMETERS: list[dict[str, JsonValue]] = [
    {
        "key": "focus",
        "title": "Focus",
        "required": True,
        "targets": [{"node_id": "a", "path": "instructions"}],
    }
]


async def publish_it(
    sessions: async_sessionmaker[AsyncSession],
    workflow_id: str,
    version: int,
    name: str = "Docs template",
    workspace_id: UUID = DEFAULT_WORKSPACE_ID,
) -> int:
    async with sessions.begin() as session:
        row = await publish_template(
            session,
            workspace_id,
            workflow_id,
            version,
            name=name,
            description="Documents things.",
            icon="book-open",
            parameters=PARAMETERS,
        )
    assert row.template_version is not None
    return row.template_version


async def live(sessions: async_sessionmaker[AsyncSession], workflow_id: str):
    async with sessions() as session:
        return await get_offered(session, DEFAULT_WORKSPACE_ID, workflow_id)


async def test_publishing_over_nothing_offers_it_as_template_version_1(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions, versions=2)

    assert await publish_it(sessions, workflow_id, 2) == 1

    template = await live(sessions, workflow_id)
    assert template is not None
    assert (template.origin, template.version, template.template_version) == ("published", 2, 1)
    assert (template.name, template.description, template.icon) == (
        "Docs template",
        "Documents things.",
        "book-open",
    )
    assert list(template.parameters) == PARAMETERS
    assert template.published_at is not None
    assert template.spec["id"] == workflow_id  # the spec is the version's, never a copy
    [event] = await audited(sessions, workflow_id, "template.published")
    assert event.details == {
        "workflow_id": workflow_id,
        "version": 2,
        "template_version": 1,
        "parameters": 1,
    }


async def test_publishing_over_a_published_row_replaces_it_and_keeps_the_history(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions, versions=3)
    await publish_it(sessions, workflow_id, 2, name="First")
    assert await publish_it(sessions, workflow_id, 3, name="Second") == 2
    assert (
        await publish_it(sessions, workflow_id, 3, name="Third") == 3
    )  # new metadata, same version

    template = await live(sessions, workflow_id)
    assert template is not None
    assert (template.name, template.version, template.template_version) == ("Third", 3, 3)
    async with sessions() as session:
        history = await template_history(session, DEFAULT_WORKSPACE_ID, workflow_id)
    assert [
        (h.template_version, h.version, h.withdrawn_reason, h.replaced_by) for h in history
    ] == [
        (3, 3, None, None),
        (2, 3, "replaced", 3),
        (1, 2, "replaced", 2),
    ]
    events = await audited(sessions, workflow_id, "template.published")
    assert events[1].details["replaces"] == 2
    assert events[1].details["replaces_template_version"] == 1


async def test_publishing_over_a_promoted_row_replaces_it(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await good_version(sessions, workflow_id, 1)
    assert await offered(sessions, workflow_id) == 1
    assert (await live(sessions, workflow_id)).origin == "promoted"  # type: ignore[union-attr]

    await publish_it(sessions, workflow_id, 2)

    template = await live(sessions, workflow_id)
    assert template is not None and (template.origin, template.version) == ("published", 2)
    async with sessions() as session:
        reasons = list(
            await session.scalars(
                select(WorkspaceTemplate.withdrawn_reason).where(
                    WorkspaceTemplate.workflow_id == workflow_id,
                    WorkspaceTemplate.origin == "promoted",
                )
            )
        )
    assert reasons == ["replaced"]
    [event] = await audited(sessions, workflow_id, "template.published")
    assert event.details["replaces"] == 1 and "replaces_template_version" not in event.details


async def test_refresh_never_moves_or_withdraws_a_published_row_but_counts_its_runs(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions, versions=2)
    await publish_it(sessions, workflow_id, 1)
    # A newer version that passes the rule does not take its place.
    await good_version(sessions, workflow_id, 2)
    assert await offered(sessions, workflow_id) == 1
    # A failing run of the published version does not withdraw it, but is counted.
    await ended_run(sessions, workflow_id, 1, "run_failed")
    await ended_run(sessions, workflow_id, 1)

    template = await live(sessions, workflow_id)
    assert template is not None and template.origin == "published"
    assert template.version == 1
    assert (template.evidence["runs"], template.evidence["completed"]) == (2, 1)
    async with sessions.begin() as session:
        assert await refresh(session, DEFAULT_WORKSPACE_ID, workflow_id) == "unchanged"
    assert await audited(sessions, workflow_id, "template.withdrawn") == []


async def test_unpublish_withdraws_it_and_hides_that_version_and_older_ones(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions, versions=3)
    await good_version(sessions, workflow_id, 1)
    await publish_it(sessions, workflow_id, 2)

    async with sessions.begin() as session:
        await unpublish_template(session, DEFAULT_WORKSPACE_ID, workflow_id)

    # Version 1 passes the rule, but it is hidden with the version unpublished.
    assert await offered(sessions, workflow_id) is None
    async with sessions.begin() as session:
        assert await refresh(session, DEFAULT_WORKSPACE_ID, workflow_id) == "none"
    assert await offered(sessions, workflow_id) is None
    async with sessions() as session:
        history = await template_history(session, DEFAULT_WORKSPACE_ID, workflow_id)
    assert [(h.withdrawn_reason, h.replaced_by) for h in history] == [("unpublished", None)]
    # A newer version that passes may still come back, and the workflow is untouched.
    await good_version(sessions, workflow_id, 3)
    assert await offered(sessions, workflow_id) == 3
    [event] = await audited(sessions, workflow_id, "template.unpublished")
    assert event.details == {"workflow_id": workflow_id, "version": 2, "template_version": 1}


async def test_unpublish_needs_a_published_template_and_hide_does_not_take_one(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    await good_version(sessions, workflow_id, 1)
    async with sessions.begin() as session:
        with pytest.raises(TemplateNotOfferedError):  # promoted, not published
            await unpublish_template(session, DEFAULT_WORKSPACE_ID, workflow_id)
    await publish_it(sessions, workflow_id, 1)
    async with sessions.begin() as session:
        with pytest.raises(TemplateNotOfferedError):  # published rows are unpublished
            await hide(session, DEFAULT_WORKSPACE_ID, workflow_id, 1)


async def test_publishing_an_unknown_workflow_or_version_is_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    for target, version in ((workflow_id, 9), ("no-such-workflow", 1)):
        async with sessions.begin() as session:
            with pytest.raises(TemplateVersionNotFoundError):
                await publish_template(
                    session,
                    DEFAULT_WORKSPACE_ID,
                    target,
                    version,
                    name="x",
                    description="",
                    icon="rocket",
                    parameters=[],
                )


async def test_a_second_workspace_never_reads_or_writes_a_published_template(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    await publish_it(sessions, workflow_id, 1)
    other = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other, name=f"ws-{other.hex[:6]}"))
    async with sessions.begin() as session:
        assert await list_offered(session, other) == []
        assert await template_history(session, other, workflow_id) == []
        with pytest.raises(TemplateNotOfferedError):
            await unpublish_template(session, other, workflow_id)
        with pytest.raises(TemplateVersionNotFoundError):
            await publish_template(
                session,
                other,
                workflow_id,
                1,
                name="x",
                description="",
                icon="rocket",
                parameters=[],
            )
    template = await live(sessions, workflow_id)
    assert template is not None and template.template_version == 1


async def test_the_audit_rows_carry_counts_and_never_text(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workflow_id = await a_workflow(sessions)
    await publish_it(sessions, workflow_id, 1, name="SECRET-TEMPLATE-NAME")
    async with sessions.begin() as session:
        await unpublish_template(session, DEFAULT_WORKSPACE_ID, workflow_id)
    rows = await audited(sessions, workflow_id, "template.")
    assert [r.action for r in rows] == ["template.published", "template.unpublished"]
    assert "SECRET-TEMPLATE-NAME" not in str([r.details for r in rows])
    assert "instructions" not in str([r.details for r in rows])


async def test_a_draft_from_a_published_template_starts_from_the_bound_spec(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Accepting or launching the draft makes version 1 from the spec the Architect saw, even
    after the template was replaced or unpublished."""
    workflow_id = await a_workflow(sessions)
    await publish_it(sessions, workflow_id, 1)
    based_on: dict[str, JsonValue] = {
        "template_id": f"workspace:{workflow_id}",
        "parameters": {"focus": "Only the API."},
        "workflow": {"id": workflow_id, "version": 1},
        "bindings": cast(JsonValue, PARAMETERS),
    }
    async with sessions.begin() as session:
        await unpublish_template(session, DEFAULT_WORKSPACE_ID, workflow_id)

    async with sessions() as session:
        start = await template_start_in(
            session, DEFAULT_WORKSPACE_ID, {"id": "mine", "name": "Mine"}, based_on
        )

    assert (start["id"], start["name"]) == ("mine", "Mine")
    steps = cast(dict[str, Any], start["root"])["steps"]
    assert steps[0]["instructions"] == "Only the API."
