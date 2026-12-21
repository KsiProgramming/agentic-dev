"""The worker's run record source (14.5): what `github.pushRunRecord` pushes, read from Postgres.
The run is still `running` at its record step; the record says `completed`, holds the pull
request, holds prompts only with the setting, and has the worker's live secrets redacted."""

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.spec import parse_spec
from agentic_sandbox import RepoSource
from agentic_secrets import registered
from agentic_store import PostgresEventSink, create_run
from agentic_worker.run_record import StoredRecordSource

pytestmark = pytest.mark.integration

PR = "https://github.com/acme/shop/pull/7"
SECRET = "sk-live-0123456789abcdefSECRET"
BRIEF = f"Summarise the repo; the key is {SECRET}"


async def a_run(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    spec = parse_spec(
        {
            "spec_version": "0",
            "id": "w",
            "name": "W",
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [
                    {"type": "agent", "id": "writer", "role": "W", "instructions": "Write."},
                ],
            },
        }
    )
    run_id = await create_run(
        sessions,
        spec,
        BRIEF,
        repo=RepoSource(url="https://github.com/acme/shop.git", ref="main"),
        trigger="manual",
    )
    sink = PostgresEventSink(sessions)
    events: list[tuple[str, str | None, dict[str, Any]]] = [
        ("run_started", None, {}),
        ("node_started", "writer", {"provider": "copilot", "model": "gpt-5"}),
        ("node_completed", "writer", {}),
        ("pr_opened", "publish", {"url": PR, "number": 7, "head": "h", "base": "main"}),
        ("node_started", "run_record", {}),
    ]
    for seq, (kind, node, payload) in enumerate(events, start=1):
        await sink.emit(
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


@pytest.mark.parametrize("prompts", [False, True])
async def test_the_source_builds_the_record_the_tool_pushes(
    sessions: async_sessionmaker[AsyncSession], prompts: bool
) -> None:
    run_id = await a_run(sessions)

    with registered(SecretStr(SECRET)):
        built = await StoredRecordSource(sessions, run_id, include_prompts=prompts)()

    assert built.include_prompts is prompts
    assert sorted(built.files) == [f"runs/{run_id}/record.json", f"runs/{run_id}/summary.md"]
    text = b"".join(built.files.values()).decode()
    assert SECRET not in text
    record = json.loads(built.files[f"runs/{run_id}/record.json"])
    assert record["run"]["status"] == "completed"
    assert PR in text
    assert ("Summarise the repo; the key is" in text) is prompts  # the secret redacted in it
