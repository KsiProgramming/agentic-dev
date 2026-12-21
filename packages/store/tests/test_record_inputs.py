"""What the record of a run (14.5) is built from, read from Postgres."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.run_record import build_record, record_files, record_path, summary_path
from agentic_engine.spec import parse_spec
from agentic_sandbox import RepoSource
from agentic_store import (
    Approval,
    PostgresEventSink,
    RunBranch,
    RunNotFoundError,
    create_run,
    record_base_sha,
    record_inputs,
)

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
T0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
BASE = "0123456789abcdef0123456789abcdef01234567"
HEAD = "89abcdef0123456789abcdef0123456789abcdef"
PR = "https://github.com/acme/shop/pull/7"
OUTPUT = "AGENT OUTPUT that is never read"
CONTENT = "FILE CONTENT the gate showed"


def _at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


async def _emit(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    events: list[tuple[float, str, str | None, dict[str, Any]]],
) -> None:
    sink = PostgresEventSink(sessions)
    for seq, (seconds, kind, node, payload) in enumerate(events, start=1):
        await sink.emit(
            RunEvent(
                run_id=run_id,
                seq=seq,
                type=kind,
                node_id=node,
                payload=payload,
                created_at=_at(seconds),
            )
        )


async def _new_run(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    return await create_run(
        sessions,
        parse_spec(json.loads(SPEC.read_text("utf-8"))),
        "Summarise the repo",
        repo=RepoSource(url="https://github.com/acme/shop.git", ref="main"),
        template_id="gate-approval",
        trigger="manual",
    )


async def _run(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    """A run of writer -> gate -> list, approved with edits, with its PR opened and a saved
    branch; still running in its last step (as at the record step)."""
    run_id = await _new_run(sessions)
    await record_base_sha(sessions, run_id, BASE)
    usage = {
        "type": "usage",
        "model": "gpt-5",
        "input_tokens": 100,
        "output_tokens": 20,
        "estimated_usd": 0.25,
    }
    waiting = {
        "title": "Approve the notes",
        "changes": [{"path": "NOTES.md", "status": "added", "after": CONTENT}],
    }
    checked: dict[str, Any] = {
        "gate": "gate",
        "plan": {"action": "open_pr"},
        "outcome": "as_planned",
        "differences": [],
    }
    opened = {"url": PR, "number": 7, "head": f"agent/{run_id}/writer", "base": "main"}
    await _emit(
        sessions,
        run_id,
        [
            (0, "run_started", None, {}),
            (0, "node_started", "writer", {"provider": "copilot", "model": "gpt-5"}),
            (5, "message", "writer", {"text": OUTPUT}),
            (9, "usage", "writer", usage),
            (10, "node_completed", "writer", {}),
            (10, "node_started", "gate", {}),
            (10, "gate_waiting", "gate", waiting),
            (70, "run_resumed", None, {}),
            (70, "gate_decided", "gate", {"decision": "approve"}),
            (70, "node_completed", "gate", {}),
            (70, "node_started", "list", {}),
            (71, "write_checked", "gate", checked),
            (72, "pr_opened", "list", opened),
            (73, "node_completed", "list", {}),
        ],
    )
    async with sessions.begin() as session:
        session.add(
            Approval(
                run_id=run_id,
                node_id="gate",
                iteration=1,
                decision="approve",
                comment="Ship it.",
                edits=[
                    {"path": "b.md", "content": CONTENT},
                    {"path": "a.md", "content": CONTENT},
                    {"path": "b.md", "content": CONTENT},
                ],
                edit_counts={
                    "gates": 1,
                    "gates_unedited": 0,
                    "files": 2,
                    "diff_fallback": False,
                    "by_file": [{"path": "a.md", "agent": 3}],
                },
                created_at=_at(69),
            )
        )
        commit = {
            "sha": HEAD,
            "subject": "Add NOTES.md",
            "trailers": [
                {"key": "Agentic-Run", "value": str(run_id)},
                {"key": "Agentic-Workflow", "value": "gate-approval@template"},
                {"key": "Agentic-Node", "value": "writer"},
            ],
        }
        for version, head, log in ((1, BASE[::-1], None), (2, HEAD, [commit])):
            session.add(
                RunBranch(
                    run_id=run_id,
                    branch=f"agent/{run_id}/writer",
                    version=version,
                    node_key="writer",
                    kind="writer",
                    base_sha=BASE,
                    head_sha=head,
                    commits=1,
                    size=3,
                    data=b"abc",
                    commit_log=log,
                    step="writer",
                )
            )
        session.add(
            RunBranch(
                run_id=run_id,
                branch=f"wip/{run_id}/writer",
                version=1,
                node_key="writer",
                kind="wip",
                base_sha=BASE,
                head_sha=HEAD[::-1],
                commits=1,
                size=3,
                data=b"abc",
                step="writer",
            )
        )
    return run_id


async def test_the_inputs_of_a_run(sessions: async_sessionmaker[AsyncSession]) -> None:
    run_id = await _run(sessions)
    inputs = await record_inputs(sessions, run_id, recorded_at=_at(80))

    run = inputs.run
    assert run.id == str(run_id) and run.recorded_at == "2026-12-20T10:01:20Z"
    assert run.status == "running" and run.trigger == "manual"
    assert run.workflow_ref == "gate-approval@template" and run.template == "gate-approval"
    assert run.workflow_name == "Write a file, then wait for approval"
    assert run.models == ["gpt-5"]
    assert (run.repo, run.base, run.base_sha) == ("acme/shop", "main", BASE)
    assert run.rerun_of is None and run.rerun_from_step is None

    # Active and waiting time apart: the minute at the gate is waiting, never active.
    assert inputs.totals.active_ms == 20_000 and inputs.totals.waiting_ms == 60_000
    usage = inputs.totals.usage
    assert (usage.input_tokens, usage.output_tokens) == (100, 20)
    assert usage.estimated_usd == "0.25" and usage.cost_complete

    steps = {s.node_id: s for s in inputs.steps}
    assert [s.node_id for s in inputs.steps] == ["writer", "gate", "list"]
    writer, gate, listing = steps["writer"], steps["gate"], steps["list"]
    assert (writer.type, writer.name, writer.status) == ("agent", "Technical writer", "completed")
    assert writer.active_ms == 10_000
    assert writer.usage.input_tokens == 100 and writer.usage.estimated_usd == "0.25"
    assert writer.instructions is not None and writer.instructions.startswith("Read the README")
    assert (gate.type, gate.name, gate.status, gate.active_ms) == (
        "gate",
        "Approve the notes",
        "completed",
        0,
    )
    assert listing.status == "completed" and listing.active_ms == 3_000
    assert listing.usage.estimated_usd is None
    # Only the first step is given the run's input.
    assert writer.input == "Summarise the repo"
    assert gate.input is None and listing.input is None

    [approval] = inputs.approvals
    assert approval.node_id == "gate" and approval.decision == "approved"
    assert approval.decided_at == "2026-12-20T10:01:09Z" and approval.waiting_ms == 59_000
    assert approval.actor == "workspace" and approval.edited_files == ["a.md", "b.md"]
    assert approval.edit_counts == {
        "gates": 1,
        "gates_unedited": 0,
        "files": 2,
        "diff_fallback": False,
    }
    assert approval.selection_count is None and approval.comment == "Ship it."

    [branch] = inputs.branches  # the latest version; uncommitted work is left out
    assert branch.name == f"agent/{run_id}/writer" and branch.head == HEAD and branch.version == 2
    assert [(c.sha, c.subject, c.node_id) for c in branch.commit_log] == [
        (HEAD, "Add NOTES.md", "writer")
    ]

    assert [(e["type"], e["node_id"]) for e in inputs.events] == [
        ("write_checked", "gate"),
        ("pr_opened", "list"),
    ]

    # Agent output and file contents are never read.
    dumped = inputs.model_dump_json()
    assert OUTPUT not in dumped and CONTENT not in dumped


async def test_the_record_built_from_them(sessions: async_sessionmaker[AsyncSession]) -> None:
    run_id = await _run(sessions)
    inputs = await record_inputs(sessions, run_id, recorded_at=_at(80))

    record = build_record(inputs)
    assert record.writes.pull_request is not None and record.writes.pull_request.url == PR
    assert record.writes.pull_request.number == 7
    assert [g.node_id for g in record.gates] == ["gate"] and record.gates[0].waiting_ms == 59_000
    assert record.prompts is None
    assert [(c.action, c.outcome) for c in record.writes.checks] == [("open_pr", "as_planned")]

    files = record_files(record)
    written = json.loads(files[record_path(str(run_id))])
    assert written["writes"]["pull_request"]["url"] == PR
    assert written["totals"]["waiting_ms"] == 60_000
    summary = files[summary_path(str(run_id))].decode("utf-8")
    assert PR in summary and "Ship it." not in summary

    with_prompts = build_record(inputs, include_prompts=True)
    assert with_prompts.prompts is not None
    assert with_prompts.prompts.steps["writer"]["input"] == "Summarise the repo"
    assert with_prompts.prompts.comments == {"gate": "Ship it."}


async def test_a_run_that_has_not_started(sessions: async_sessionmaker[AsyncSession]) -> None:
    run_id = await _new_run(sessions)
    inputs = await record_inputs(sessions, run_id)
    assert [s.status for s in inputs.steps] == ["not_run", "not_run", "not_run"]
    assert all(s.active_ms == 0 for s in inputs.steps)
    assert inputs.steps[0].input == "Summarise the repo"
    assert inputs.totals.active_ms == 0 and inputs.totals.usage.estimated_usd == "0.00"
    assert inputs.approvals == [] and inputs.branches == [] and inputs.events == []
    assert inputs.run.status == "queued" and inputs.run.base_sha is None


async def test_a_missing_run(sessions: async_sessionmaker[AsyncSession]) -> None:
    with pytest.raises(RunNotFoundError):
        await record_inputs(sessions, uuid4())
