"""The writes a run's log holds, for line attribution (14.2)."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import GATE_DECIDED, RunEvent
from agentic_engine.spec import parse_spec
from agentic_store import PostgresEventSink, create_run, run_writes
from agentic_store.models import Approval

pytestmark = pytest.mark.integration

SPEC = (
    Path(__file__).resolve().parents[2]
    / "engine"
    / "tests"
    / "fixtures"
    / "specs"
    / "valid"
    / "single-agent.json"
)


async def _emit(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    seq: int,
    kind: str,
    node: str,
    payload: dict[str, Any],
) -> None:
    await PostgresEventSink(sessions).emit(
        RunEvent(
            run_id=run_id,
            seq=seq,
            type=kind,
            node_id=node,
            payload=payload,
            created_at=datetime.now(UTC),
        )
    )


def _write(path: str, content: str, description: str | None = None) -> dict[str, Any]:
    args: dict[str, Any] = {"path": path, "content": content}
    if description:
        args["description"] = description
    return {"call_id": "", "name": "repo.write_file", "arguments": args}


async def test_calls_have_their_turns_note_and_failed_calls_are_left_out(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await create_run(sessions, parse_spec(json.loads(SPEC.read_text("utf-8"))), "go")
    events: list[tuple[str, str, dict[str, Any]]] = [
        ("text_delta", "w", {"text": "Adding the page"}),
        ("tool_call", "w", {**_write("a.txt", "one\n"), "call_id": "c1"}),
        ("tool_result", "w", {"call_id": "c1", "output": "ok", "is_error": False}),
        ("tool_call", "w", {**_write("a.txt", "bad\n", "Try"), "call_id": "c2"}),
        ("tool_result", "w", {"call_id": "c2", "output": "no", "is_error": True}),
        ("tool_call", "w", {**_write("b.txt", "two\n", "Intent b"), "call_id": "c3"}),
        ("tool_result", "w", {"call_id": "c3", "output": "ok", "is_error": False}),
        ("tool_call", "other", {**_write("c.txt", "x\n"), "call_id": "c4"}),
    ]
    for seq, (kind, node, payload) in enumerate(events, start=1000):
        await _emit(sessions, run_id, seq, kind, node, payload)

    got = await run_writes(sessions, run_id)
    assert [(c.call_id, c.path, c.note) for c in got.calls] == [
        ("c1", "a.txt", "Adding the page"),
        ("c3", "b.txt", "Adding the page"),
        ("c4", "c.txt", "Wrote `c.txt`"),
    ]
    only = await run_writes(sessions, run_id, steps={"other"}, as_run="r1")
    assert [(c.call_id, c.run_id) for c in only.calls] == [("c4", "r1")]


async def test_gate_edits_have_the_decisions_seq_and_pass(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await create_run(sessions, parse_spec(json.loads(SPEC.read_text("utf-8"))), "go")
    await _emit(sessions, run_id, 2000, GATE_DECIDED, "g", {})
    async with sessions() as session:
        session.add(
            Approval(
                run_id=run_id,
                node_id="g",
                iteration=1,
                decision="approve",
                edits=[{"node_id": "w", "path": "a.txt", "content": "edited\n"}],
            )
        )
        await session.commit()
    [(seq, edit)] = (await run_writes(sessions, run_id)).edits
    assert (seq, edit.gate, edit.pass_, edit.path, edit.node_id) == (2000, "g", 1, "a.txt", "w")


async def test_a_turn_runs_from_the_previous_answer_to_its_own_and_cuts_write_content(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    from agentic_store import turn_of

    run_id = await create_run(sessions, parse_spec(json.loads(SPEC.read_text("utf-8"))), "go")
    big = "".join(f"line {i}\n" for i in range(50))
    events: list[tuple[str, dict[str, Any]]] = [
        ("node_started", {}),
        ("text_delta", {"text": "first turn"}),
        ("message", {"text": "first turn"}),
        ("text_delta", {"text": "Writing"}),
        ("tool_call", {**_write("a.txt", big), "call_id": "c1"}),
        ("tool_result", {"call_id": "c1", "output": "ok", "is_error": False}),
        ("message", {"text": "Done"}),
        ("tool_call", {**_write("a.txt", "x\n"), "call_id": "c2"}),
        ("node_completed", {}),
    ]
    for seq, (kind, payload) in enumerate(events, start=3000):
        await _emit(sessions, run_id, seq, kind, "w", payload)

    turn = await turn_of(sessions, run_id, 3004)
    assert turn is not None and turn.step == "w"
    assert [e.seq for e in turn.events] == [3003, 3004, 3005, 3006]
    call = turn.events[1].payload["arguments"]
    assert isinstance(call, dict) and call["content_more_lines"] == 30
    assert str(call["content"]).count("\n") == 20
    assert await turn_of(sessions, run_id, 3005) is None  # a result, not a call
    assert await turn_of(sessions, run_id, 99999) is None
    last = await turn_of(sessions, run_id, 3007)
    assert last is not None and [e.seq for e in last.events] == [3007]
