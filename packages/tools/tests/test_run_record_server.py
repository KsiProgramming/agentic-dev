"""The `run` server (14.4): each answer's shape, the fixed refusals, the scoping to one run and
one cut of its record, redaction and the session's record of what it returned. Called through a
real in-memory MCP client on the migrated test database. Set `UPDATE_FIXTURES=1` to rewrite the
fixtures these tests compare with (then read them)."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from mcp import Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.spec import parse_spec
from agentic_engine.tool_manifests import RUN_RECORD_MANIFESTS
from agentic_store import PostgresEventSink, Run, create_run
from agentic_tools.run_record import (
    MAX_ANSWER_CHARS,
    RUN_RECORD_TOOL_NAMES,
    RecordSession,
    build_run_record_server,
)

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "run-record"
SPEC = (
    Path(__file__).resolve().parents[2]
    / "engine"
    / "tests"
    / "fixtures"
    / "specs"
    / "valid"
    / "single-agent.json"
)
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
TOKEN = "ghp_0123456789abcdefghijABCDEFGHIJ012345"
PEM = "-----BEGIN PRIVATE KEY-----\nMIIFAKE\n-----END PRIVATE KEY-----"
ANT = "sk-ant-api03-FAKEFAKEFAKEFAKEFAKE-fake_0123"


def check_fixture(name: str, found: Any) -> None:
    path = FIXTURES / name
    if os.environ.get("UPDATE_FIXTURES"):
        path.write_text(
            json.dumps(found, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
    assert found == json.loads(path.read_text(encoding="utf-8")), name


def _write(path: str, content: str, call_id: str, why: str) -> dict[str, Any]:
    args = {"path": path, "content": content, "description": why}
    return {"call_id": call_id, "name": "repo.write_file", "arguments": args}


async def seed(sessions: async_sessionmaker[AsyncSession]) -> tuple[UUID, UUID]:
    """A run whose writer `w` wrote `a.txt` twice, with a token, a key and an Anthropic key planted
    in its events, then a reviewer `r`. Returns the workspace and the run."""
    run_id = await create_run(sessions, parse_spec(json.loads(SPEC.read_text("utf-8"))), "go")
    events: list[tuple[str, str, dict[str, Any]]] = [
        ("node_started", "w", {}),
        ("reasoning_delta", "w", {"text": "Keep the change small."}),
        ("tool_call", "w", _write("a.txt", "one\ntwo\n", "c1", "Add a")),
        ("tool_result", "w", {"call_id": "c1", "output": f"ok {TOKEN}", "is_error": False}),
        ("message", "w", {"text": f"Added a.txt\nwith the key {PEM}"}),
        ("text_delta", "w", {"text": "Second"}),
        ("tool_call", "w", _write("a.txt", "one\n", "c2", "Trim a")),
        ("tool_result", "w", {"call_id": "c2", "output": "ok", "is_error": False}),
        ("message", "w", {"text": f"Trimmed a.txt, as {ANT} asked"}),
        (
            "usage",
            "w",
            {"type": "usage", "input_tokens": 1, "output_tokens": 1, "estimated_usd": 0.25},
        ),
        ("node_completed", "w", {}),
        ("node_started", "r", {}),
        ("message", "r", {"text": "Looks fine"}),
        ("node_completed", "r", {}),
    ]
    for seq, (kind, node, payload) in enumerate(events, start=1):
        await PostgresEventSink(sessions).emit(
            RunEvent(
                run_id=run_id,
                seq=seq,
                type=kind,
                node_id=node,
                payload=payload,
                created_at=T0 + timedelta(seconds=seq),
            )
        )
    async with sessions() as session:
        run = await session.get(Run, run_id)
        assert run is not None
        return run.workspace_id, run_id


async def call(
    sessions: async_sessionmaker[AsyncSession],
    ids: tuple[UUID, UUID],
    tool: str,
    session: RecordSession | None = None,
    as_of: int = 14,
    **arguments: Any,
) -> tuple[bool, Any]:
    server = build_run_record_server(sessions, ids[0], ids[1], as_of, session or RecordSession())
    async with Client(server) as client:
        result = await client.call_tool(tool, arguments)
    text = "\n".join(c.text for c in result.content if c.type == "text")
    if result.is_error:
        return True, text.removeprefix(f"Error executing tool {tool}: ")
    return False, json.loads(text)


async def test_each_answer_has_its_shape(sessions: async_sessionmaker[AsyncSession]) -> None:
    ids = await seed(sessions)
    cases: list[tuple[str, str, dict[str, Any]]] = [
        ("steps.json", "list_steps", {}),
        ("turns.json", "list_turns", {"step": "w"}),
        ("turn.json", "read_turn", {"seq": 1}),
        ("output.json", "read_output", {"step": "w"}),
        ("history.json", "file_history", {"path": "a.txt"}),
        ("search.json", "search_events", {"query": "trim"}),
    ]
    for name, tool, args in cases:
        failed, found = await call(sessions, ids, tool, **args)
        assert not failed, found
        check_fixture(name, found)


async def test_refusals_are_fixed_texts(sessions: async_sessionmaker[AsyncSession]) -> None:
    ids = await seed(sessions)
    assert await call(sessions, ids, "list_turns", step="x") == (True, "no step 'x' in this run")
    assert await call(sessions, ids, "read_output", step="x") == (True, "no step 'x' in this run")
    assert await call(sessions, ids, "read_turn", seq=99) == (True, "no turn at seq 99")
    assert await call(sessions, ids, "file_history", path="z") == (
        True,
        "no writes recorded for 'z'",
    )
    assert await call(sessions, ids, "read_diff", node="w") == (
        True,
        "'w' is not a writer of this run (this run has no writers)",
    )


async def test_the_tools_take_no_run_or_workspace_and_refuse_unknown_arguments(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ids = await seed(sessions)
    server = build_run_record_server(sessions, ids[0], ids[1], 14, RecordSession())
    async with Client(server) as client:
        listed = (await client.list_tools()).tools
        assert {f"run.{t.name}" for t in listed} == RUN_RECORD_TOOL_NAMES
        for tool in listed:
            names = set(tool.input_schema.get("properties", {}))
            assert not names & {"run", "run_id", "workspace", "workspace_id", "as_of_seq"}
            assert tool.input_schema["additionalProperties"] is False
            assert tool.input_schema["examples"]
            assert "description" in names  # the intent
    failed, text = await call(sessions, ids, "list_steps", run_id=str(uuid4()))
    assert failed and "run_id" in text


async def test_another_workspaces_run_is_not_found(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    _, run_id = await seed(sessions)
    assert await call(sessions, (uuid4(), run_id), "list_steps") == (True, "this run was not found")


async def test_an_event_after_the_cut_is_never_returned(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ids = await seed(sessions)
    _, steps = await call(sessions, ids, "list_steps", as_of=5)
    assert [s["step"] for s in steps["steps"]] == ["w"]
    _, history = await call(sessions, ids, "file_history", as_of=5, path="a.txt")
    assert [w["seq"] for w in history["writes"]] == [3]
    assert await call(sessions, ids, "read_turn", as_of=5, seq=7) == (True, "no turn at seq 7")
    _, found = await call(sessions, ids, "search_events", as_of=5, query="Trimmed")
    assert found["hits"] == []


async def test_a_token_planted_in_the_record_reaches_no_answer(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ids = await seed(sessions)
    answers = [
        await call(sessions, ids, "read_turn", seq=1),
        await call(sessions, ids, "read_turn", seq=6),
        await call(sessions, ids, "list_steps"),
        await call(sessions, ids, "read_output", step="w"),
        await call(sessions, ids, "search_events", query="ghp_"),
        await call(sessions, ids, "search_events", query="sk-ant"),
        await call(sessions, ids, "search_events", query="PRIVATE KEY"),
    ]
    text = json.dumps(answers)
    for secret in (TOKEN, ANT, "MIIFAKE"):
        assert secret not in text
    assert "[REDACTED:github]" in text and "[REDACTED:private_key]" in text


async def test_the_session_keeps_the_turns_the_tools_returned(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ids = await seed(sessions)
    session = RecordSession()
    await call(sessions, ids, "list_steps", session)
    assert session.returned == set()
    await call(sessions, ids, "list_turns", session, step="w")
    assert session.returned == {1, 6}
    await call(sessions, ids, "read_turn", session, seq=7)
    await call(sessions, ids, "read_turn", session, seq=6)
    assert session.read == [6]
    assert session.calls == 4
    await call(sessions, ids, "read_turn", session, seq=99)  # refused: nothing returned
    assert session.returned == {1, 6}


def test_an_answer_over_the_cap_is_wrapped() -> None:
    from agentic_tools.run_record.server import answer_text

    small = json.loads(answer_text({"a": 1}))
    assert small == {"a": 1, "truncated": False}
    wrapped = json.loads(answer_text({"text": "x" * (MAX_ANSWER_CHARS + 10)}))
    assert wrapped["truncated"] is True and len(wrapped["text"]) == MAX_ANSWER_CHARS


def test_the_manifests_match_the_server() -> None:
    assert set(RUN_RECORD_MANIFESTS) == RUN_RECORD_TOOL_NAMES
    for m in RUN_RECORD_MANIFESTS.values():
        assert (m.reads_private, m.reads_untrusted, m.sends_out) == (True, True, False)
