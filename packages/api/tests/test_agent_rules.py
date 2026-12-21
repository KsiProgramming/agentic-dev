"""The workspace's rules for its agents (15.1): read and written through
`GET`/`PUT /workspaces/{id}/agent-rules`, audited by length never by text, and what
`GET /runs/{id}` returns of the rule files a run was told."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_engine.spec import parse_spec
from agentic_store import Run, create_run
from agentic_store.models import AuditEvent

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
SPECS = Path(__file__).resolve().parents[2] / "engine" / "tests" / "fixtures" / "specs" / "valid"
SECRET = "Always say please. SECRET-RULE-TEXT"


@pytest.fixture
async def client(
    postgres_url: str, redis_url: str, sessions: Sessions
) -> AsyncIterator[AsyncClient]:
    app = create_app(Settings(database_url=postgres_url, redis_url=redis_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client


async def new_workspace(client: AsyncClient) -> UUID:
    created = await client.post("/workspaces", json={"name": f"ar-{uuid4().hex[:8]}"})
    assert created.status_code == 201, created.text
    return UUID(created.json()["id"])


async def audit_rows(sessions: Sessions, workspace_id: UUID) -> list[AuditEvent]:
    async with sessions() as session:
        rows = await session.scalars(
            select(AuditEvent)
            .where(AuditEvent.workspace_id == workspace_id)
            .order_by(AuditEvent.id)
        )
        return [r for r in rows if r.action == "workspace.agent_rules_changed"]


async def test_the_rules_are_empty_until_put_and_the_change_is_audited_without_the_text(
    client: AsyncClient, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    url = f"/workspaces/{workspace}/agent-rules"
    assert (await client.get(url)).json() == {"text": ""}

    put = await client.put(url, json={"text": f"  {SECRET}\n"})
    same = await client.put(url, json={"text": SECRET})

    assert put.status_code == 200 and put.json() == {"text": SECRET}
    assert same.status_code == 200
    assert (await client.get(url)).json() == {"text": SECRET}
    [row] = await audit_rows(sessions, workspace)  # once: the second put changed nothing
    assert row.details == {"chars_before": 0, "chars_after": len(SECRET)}
    assert "SECRET-RULE-TEXT" not in json.dumps(row.details)
    listed = await client.get(f"/workspaces/{workspace}/audit")
    assert listed.status_code == 200 and "SECRET-RULE-TEXT" not in listed.text


async def test_a_blank_text_unsets_the_rules(client: AsyncClient, sessions: Sessions) -> None:
    workspace = await new_workspace(client)
    url = f"/workspaces/{workspace}/agent-rules"
    await client.put(url, json={"text": SECRET})

    cleared = await client.put(url, json={"text": "  \n "})

    assert cleared.json() == {"text": ""}
    assert (await client.get(url)).json() == {"text": ""}
    assert [r.details for r in await audit_rows(sessions, workspace)][-1] == {
        "chars_before": len(SECRET),
        "chars_after": 0,
    }


async def test_the_rules_are_capped_and_the_workspace_must_exist(client: AsyncClient) -> None:
    workspace = await new_workspace(client)
    url = f"/workspaces/{workspace}/agent-rules"

    assert (await client.put(url, json={"text": "x" * 8000})).status_code == 200
    assert (await client.put(url, json={"text": "x" * 8001})).status_code == 422
    assert (await client.put(url, json={"text": "x", "extra": 1})).status_code == 422
    missing = f"/workspaces/{uuid4()}/agent-rules"
    assert (await client.get(missing)).status_code == 404
    assert (await client.put(missing, json={"text": "x"})).status_code == 404


async def test_a_run_returns_the_rule_files_it_was_told(
    client: AsyncClient, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    spec = parse_spec(json.loads((SPECS / "single-agent.json").read_text(encoding="utf-8")))
    run_id = await create_run(sessions, spec, "go", workspace_id=workspace)
    before = await client.get(f"/runs/{run_id}")
    assert before.status_code == 200 and before.json()["rule_files"] is None

    stored = {
        "workspace": "Write in British English.",
        "root": {"path": "AGENTS.md", "text": "Use pnpm.", "chars": 9, "cut": False},
        "folders": [
            {"path": "packages/app/AGENTS.md", "text": "Use vitest.", "chars": 11, "cut": True}
        ],
        "truncated": True,
    }
    async with sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == run_id).values(rule_files=stored))

    got = (await client.get(f"/runs/{run_id}")).json()["rule_files"]

    assert got == {
        "workspace": "Write in British English.",
        "root": {"path": "AGENTS.md", "chars": 9, "cut": False, "text": "Use pnpm."},
        "folders": [{"path": "packages/app/AGENTS.md", "chars": 11, "cut": True, "text": None}],
        "truncated": True,
    }
