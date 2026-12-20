"""The share of lines edited at a gate is counted with the approval and summed on the run (14.3)."""

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.gate import FileChange, FileEdit, GateComment, GateDecision, GateReview
from agentic_engine.graph import checkpoint_serde, run_workflow
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_runtime import Message
from agentic_runtime.fake import ECHO_USAGE, FakeRuntime
from agentic_store import (
    Approval,
    PostgresEventSink,
    Run,
    create_run,
    edit_share_history,
    get_run_summary,
    record_approval,
)
from agentic_store.models import DEFAULT_WORKSPACE_ID, AuditEvent, RunEventRow

pytestmark = pytest.mark.integration

SPEC = (
    Path(__file__).resolve().parents[2]
    / "engine"
    / "tests"
    / "fixtures"
    / "specs"
    / "valid"
    / "gate-approval.json"
)
PAGE = FileChange(
    node_id="writer", path="docs/a.md", status="added", editable=True, after="# A\nb\nc\n"
)
LOGO = FileChange(
    node_id="writer", path="logo.png", status="added", editable=False, reason="binary"
)


class Shows:
    def __init__(self, *changes: FileChange) -> None:
        self._changes = list(changes)

    async def changes(self, ran: Sequence[str]) -> list[FileChange]:
        return self._changes

    async def commit(self, edits: Sequence[FileEdit], message: str) -> dict[str, str]:
        return {"writer": "0" * 40}

    async def apply(self, gate_id: str, edits: Sequence[FileEdit]) -> dict[str, str]:
        return {"writer": "0" * 40}


def gated_spec() -> WorkflowSpec:
    data = json.loads(SPEC.read_text(encoding="utf-8"))
    data["root"]["steps"][0]["tools"] = []
    data["root"]["steps"][2] = {"type": "agent", "id": "list", "role": "L", "instructions": "Go."}
    return parse_spec(data)


async def paused_run(sessions: async_sessionmaker[AsyncSession], review: GateReview) -> UUID:
    spec = gated_spec()
    run_id = await create_run(sessions, spec, "go")
    result = await run_workflow(
        spec,
        FakeRuntime({"writer": [Message(text="notes"), ECHO_USAGE]}),
        "go",
        run_id=run_id,
        sink=PostgresEventSink(sessions),
        checkpointer=InMemorySaver(serde=checkpoint_serde()),
        review=review,
    )
    assert result.status == "waiting"
    return run_id


async def test_an_approval_with_edits_is_counted_and_summed_on_the_run(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await paused_run(sessions, Shows(PAGE, LOGO))
    edit = FileEdit(node_id="writer", path="docs/a.md", content="# A\nX\nc\nnew\n")

    await record_approval(sessions, run_id, "gate", GateDecision(decision="approve", edits=[edit]))

    summary = await get_run_summary(sessions, run_id)
    assert summary is not None and summary.edit_counts is not None
    counts = summary.edit_counts
    assert {k: counts[k] for k in ("gates", "gates_unedited", "files", "files_skipped")} == {
        "gates": 1,
        "gates_unedited": 0,
        "files": 1,
        "files_skipped": 1,
    }
    assert (counts["agent"], counts["kept"], counts["edited"], counts["added"]) == (3, 2, 1, 1)
    async with sessions() as session:
        approval = await session.scalar(select(Approval).where(Approval.run_id == run_id))
        audit = (await session.scalars(select(AuditEvent))).all()
    assert approval is not None and approval.edit_counts is not None
    assert approval.edit_counts["by_file"][0]["path"] == "docs/a.md"  # type: ignore[index]
    details = [a.details for a in audit if a.run_id == run_id and a.action == "gate.approved"]
    assert details and details[0]["edit_counts"]["edited"] == 1  # type: ignore[index]
    assert "X" not in json.dumps(details)


async def test_an_approval_without_edits_counts_at_zero(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await paused_run(sessions, Shows(PAGE))

    await record_approval(sessions, run_id, "gate", GateDecision(decision="approve"))

    summary = await get_run_summary(sessions, run_id)
    assert summary is not None and summary.edit_counts is not None
    assert summary.edit_counts["gates_unedited"] == 1
    assert summary.edit_counts["edited"] == 0 and summary.edit_counts["added"] == 0


@pytest.mark.parametrize("decision", ["reject", "changes"])
async def test_a_reject_and_a_request_for_changes_count_nothing(
    sessions: async_sessionmaker[AsyncSession], decision: str
) -> None:
    run_id = await paused_run(sessions, Shows(PAGE))
    if decision == "changes":
        async with sessions.begin() as session:
            row = await session.scalar(
                select(RunEventRow).where(
                    RunEventRow.run_id == run_id, RunEventRow.type == "gate_waiting"
                )
            )
            assert row is not None
            row.payload = {**row.payload, "on_changes": 2}
    await record_approval(
        sessions,
        run_id,
        "gate",
        GateDecision(
            decision="reject" if decision == "reject" else "changes",  # type: ignore[arg-type]
            comment="no",
            comments=[] if decision == "reject" else [GateComment(item="spec", text="redo")],
        ),
    )
    summary = await get_run_summary(sessions, run_id)
    assert summary is not None and summary.edit_counts is None


async def test_a_gate_with_only_binary_files_counts_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await paused_run(sessions, Shows(LOGO))

    await record_approval(sessions, run_id, "gate", GateDecision(decision="approve"))

    summary = await get_run_summary(sessions, run_id)
    assert summary is not None and summary.edit_counts is None


def counts(edited: int, added: int, agent: int, gates: int = 1) -> dict[str, object]:
    return {
        "gates": gates,
        "gates_unedited": 0 if edited + added else gates,
        "files": 1,
        "files_skipped": 0,
        "diff_fallback": False,
        "agent": agent,
        "kept": agent - edited,
        "edited": edited,
        "added": added,
    }


async def ended_run(
    sessions: async_sessionmaker[AsyncSession],
    finished: datetime,
    version: int,
    edit_counts: dict[str, object] | None,
) -> None:
    run_id = await create_run(sessions, gated_spec(), "go")
    async with sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id == run_id)
            .values(
                workflow_id="wf-share",
                workflow_version=version,
                status="completed",
                finished_at=finished,
                edit_counts=edit_counts,
            )
        )


async def test_history_by_version_and_by_week_with_empty_weeks(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)  # a Sunday
    await ended_run(sessions, now - timedelta(days=1), 2, counts(1, 1, 4))
    await ended_run(sessions, now - timedelta(days=2), 2, counts(0, 0, 4))
    await ended_run(sessions, now - timedelta(days=60), 1, counts(2, 0, 4))
    await ended_run(sessions, now - timedelta(days=3), 2, None)  # not counted

    async with sessions() as session:
        history = await edit_share_history(
            session, DEFAULT_WORKSPACE_ID, workflow_id="wf-share", now=now
        )

    assert (history.last_30_days.runs, history.all_time.runs) == (2, 3)
    assert history.last_30_days.share == pytest.approx(2 / 9)
    assert [(v.version, v.bucket.runs) for v in history.by_version] == [(2, 2), (1, 1)]
    assert len(history.by_week) == 12
    assert history.by_week[-1].week_start.isoformat() == "2026-12-14"
    assert history.by_week[-1].bucket.runs == 2
    assert history.by_week[0].bucket.runs == 0 and history.by_week[0].bucket.share is None


async def test_history_weeks_follow_the_time_zone(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    # Sunday 23:30 UTC is already Monday in Auckland: the next ISO week.
    await ended_run(sessions, datetime(2026, 12, 20, 23, 30, tzinfo=UTC), 1, counts(1, 0, 2))
    async with sessions() as session:
        utc = await edit_share_history(
            session, DEFAULT_WORKSPACE_ID, workflow_id="wf-share", now=now
        )
        nz = await edit_share_history(
            session,
            DEFAULT_WORKSPACE_ID,
            workflow_id="wf-share",
            tz="Pacific/Auckland",
            now=now + timedelta(hours=12),
        )
    assert utc.by_week[-1].week_start.isoformat() == "2026-12-14"
    assert nz.by_week[-1].week_start.isoformat() == "2026-12-21"
    assert nz.by_week[-1].bucket.runs == 1
