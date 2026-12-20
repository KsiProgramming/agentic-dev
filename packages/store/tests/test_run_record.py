"""What a run's record answers to the questions asked of it (14.4)."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.spec import parse_spec
from agentic_store import PostgresEventSink, create_run, run_record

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


USAGE = {"type": "usage", "input_tokens": 1, "output_tokens": 1, "estimated_usd": 0.25}


def _write(path: str, content: str, call_id: str, why: str) -> dict[str, Any]:
    args = {"path": path, "content": content, "description": why}
    return {"call_id": call_id, "name": "repo.write_file", "arguments": args}


async def _run(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    run_id = await create_run(sessions, parse_spec(json.loads(SPEC.read_text("utf-8"))), "go")
    events: list[tuple[str, str, dict[str, Any]]] = [
        ("node_started", "w", {}),
        ("reasoning_delta", "w", {"text": "I should "}),
        ("reasoning_delta", "w", {"text": "keep it small."}),
        ("tool_call", "w", _write("a.txt", "one\ntwo\n", "c1", "Add a")),
        ("tool_result", "w", {"call_id": "c1", "output": "ok", "is_error": False}),
        ("message", "w", {"text": "Added a.txt\nwith two lines"}),
        ("text_delta", "w", {"text": "Second"}),
        ("tool_call", "w", _write("a.txt", "one\n", "c2", "Trim a")),
        ("tool_result", "w", {"call_id": "c2", "output": "ok token ghp_x", "is_error": False}),
        ("message", "w", {"text": "Trimmed a.txt"}),
        (
            "usage",
            "w",
            {"type": "usage", "input_tokens": 1, "output_tokens": 1, "estimated_usd": 0.25},
        ),
        ("node_completed", "w", {}),
        ("node_started", "r", {}),
        ("message", "r", {"text": "Looks fine"}),
    ]
    for seq, (kind, node, payload) in enumerate(events, start=1):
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
    return run_id


async def test_steps_turns_and_a_turns_events(sessions: async_sessionmaker[AsyncSession]) -> None:
    run_id = await _run(sessions)
    last = await run_record.last_seq(sessions, run_id)
    assert last == 14

    steps = {s["step"]: s for s in await run_record.list_steps(sessions, run_id, last)}
    assert steps["w"]["status"] == "completed" and steps["w"]["turns"] == 2
    assert steps["w"]["cost_usd"] == 0.25 and steps["w"]["line"] == "Trimmed a.txt"
    assert steps["r"]["status"] == "running"

    turns = await run_record.list_turns(sessions, run_id, last, "w")
    assert turns is not None
    assert [(t["seq"], t["last_seq"]) for t in turns] == [(1, 6), (7, 10)]
    assert turns[0]["summary"] == "Added a.txt"
    assert turns[0]["paths_written"] == ["a.txt"] and turns[0]["calls"] == {"repo.write_file": 1}
    assert await run_record.list_turns(sessions, run_id, last, "nope") is None

    turn = await run_record.read_turn(sessions, run_id, last, 4)  # any seq of the turn
    assert turn is not None and turn["seq"] == 1
    events = turn["events"]
    assert isinstance(events, list)
    assert [e["type"] for e in events if isinstance(e, dict)] == [
        "reasoning",
        "tool_call",
        "tool_result",
        "message",
    ]
    assert isinstance(events[0], dict) and events[0]["text"] == "I should keep it small."
    assert await run_record.read_turn(sessions, run_id, last, 999) is None


async def test_nothing_after_the_cut_is_read(sessions: async_sessionmaker[AsyncSession]) -> None:
    run_id = await _run(sessions)
    steps = {s["step"]: s for s in await run_record.list_steps(sessions, run_id, 6)}
    assert steps["w"]["status"] == "running" and "r" not in steps
    assert await run_record.read_turn(sessions, run_id, 6, 9) is None
    assert await run_record.search_events(sessions, run_id, 6, "Trim") == []


async def test_output_history_and_search(sessions: async_sessionmaker[AsyncSession]) -> None:
    run_id = await _run(sessions)
    out = await run_record.read_output(sessions, run_id, 14, "w")
    assert out is not None and out["answer"] == "Trimmed a.txt" and out["answer_seq"] == 7

    history = await run_record.file_history(sessions, run_id, 14, "a.txt")
    assert history is not None
    writes = history["writes"]
    assert isinstance(writes, list)
    assert [(w["seq"], w["turn"], w["lines"]) for w in writes if isinstance(w, dict)] == [
        (4, 1, 2),
        (8, 7, 1),
    ]
    assert await run_record.file_history(sessions, run_id, 14, "zzz") is None

    hits = await run_record.search_events(sessions, run_id, 14, "trim")
    assert [(h["seq"], h["turn"], h["step"]) for h in hits] == [(10, 7, "w"), (8, 7, "w")]
    only = await run_record.search_events(sessions, run_id, 14, "TRIM", type="message")
    assert [h["seq"] for h in only] == [10]
    assert await run_record.search_events(sessions, run_id, 14, "100%_") == []


async def test_a_step_that_is_not_a_writer_has_no_diff(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await _run(sessions)
    with pytest.raises(run_record.NotWriterError) as caught:
        await run_record.read_diff(sessions, run_id, "w", None)
    assert caught.value.writers == []


async def test_a_writers_saved_diff_and_the_keys_file_history_names(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    from agentic_store import RunBranch

    run_id = await _run(sessions)
    change = {
        "node_id": "orch.task",
        "path": "a.txt",
        "status": "modified",
        "editable": True,
        "before": "one\ntwo\n",
        "after": "one\n",
    }
    async with sessions() as session:
        session.add(
            RunBranch(
                run_id=run_id,
                branch=f"agent/{run_id}/orch.task",
                version=1,
                node_key="orch.task",
                kind="writer",
                base_sha="a" * 40,
                head_sha="b" * 40,
                commits=1,
                size=1,
                changes=[change],
            )
        )
        await session.commit()

    history = await run_record.file_history(sessions, run_id, 14, "a.txt")
    assert history is not None and history["writers"] == ["orch.task"]

    listing = await run_record.read_diff(sessions, run_id, "orch.task", None)
    assert isinstance(listing, dict)
    files = listing["files"]
    assert isinstance(files, list) and [f["path"] for f in files if isinstance(f, dict)] == [
        "a.txt"
    ]
    one = await run_record.read_diff(sessions, run_id, "orch.task", "a.txt")
    assert isinstance(one, dict)
    file = one["file"]
    assert isinstance(file, dict) and "-two" in str(file["diff"])
    assert await run_record.read_diff(sessions, run_id, "orch.task", "zzz") == "no_file"
    with pytest.raises(run_record.NotWriterError) as caught:
        await run_record.read_diff(sessions, run_id, "w", None)
    assert caught.value.writers == ["orch.task"]
