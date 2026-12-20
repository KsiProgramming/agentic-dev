"""The run record (14.5): the workspace setting and its audit, the setting frozen on a run (and on
its rerun), `approve_writes` and its 422s, the event sink's outcome and audit rows, and what
`GET /runs` and `GET /runs/{id}` return."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_engine.events import RunEvent
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_sandbox import RepoSource
from agentic_store import PostgresEventSink, Run, create_run
from agentic_store.models import Approval, AuditEvent

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
SPECS = Path(__file__).resolve().parents[2] / "engine" / "tests" / "fixtures" / "specs" / "valid"
GITHUB = RepoSource(url="https://github.com/acme/hello")
GITLAB = RepoSource(url="https://gitlab.com/acme/hello")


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


def spec(**extra: Any) -> WorkflowSpec:
    base = json.loads((SPECS / "single-agent.json").read_text(encoding="utf-8"))
    return parse_spec({**base, **extra})


async def new_workspace(client: AsyncClient) -> UUID:
    created = await client.post("/workspaces", json={"name": f"rr-{uuid4().hex[:8]}"})
    assert created.status_code == 201, created.text
    return UUID(created.json()["id"])


async def audit_rows(sessions: Sessions, workspace_id: UUID, prefix: str) -> list[AuditEvent]:
    async with sessions() as session:
        rows = await session.scalars(
            select(AuditEvent)
            .where(AuditEvent.workspace_id == workspace_id)
            .order_by(AuditEvent.id)
        )
        return [r for r in rows if r.action.startswith(prefix)]


# The workspace setting


async def test_the_setting_is_off_until_it_is_put_and_the_change_is_audited(
    client: AsyncClient, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    off = await client.get(f"/workspaces/{workspace}/run-record")
    assert off.status_code == 200 and off.json() == {"enabled": False, "include_prompts": False}

    put = await client.put(
        f"/workspaces/{workspace}/run-record", json={"enabled": True, "include_prompts": False}
    )
    again = await client.put(
        f"/workspaces/{workspace}/run-record", json={"enabled": True, "include_prompts": False}
    )

    assert put.status_code == 200 and put.json() == {"enabled": True, "include_prompts": False}
    assert again.status_code == 200
    got = await client.get(f"/workspaces/{workspace}/run-record")
    assert got.json() == {"enabled": True, "include_prompts": False}
    [row] = await audit_rows(sessions, workspace, "workspace.run_record_changed")  # once only
    assert row.details == {
        "before": {"enabled": False, "include_prompts": False},
        "after": {"enabled": True, "include_prompts": False},
    }


async def test_the_setting_refuses_a_missing_field_an_unknown_one_and_an_unknown_workspace(
    client: AsyncClient,
) -> None:
    workspace = await new_workspace(client)
    url = f"/workspaces/{workspace}/run-record"
    assert (await client.put(url, json={"enabled": True})).status_code == 422
    body = {"enabled": True, "include_prompts": True, "x": 1}
    assert (await client.put(url, json=body)).status_code == 422
    missing = f"/workspaces/{uuid4()}/run-record"
    assert (await client.get(missing)).status_code == 404
    assert (
        await client.put(missing, json={"enabled": True, "include_prompts": True})
    ).status_code == 404


# The setting frozen on a run


async def frozen(sessions: Sessions, run_id: UUID) -> dict[str, Any] | None:
    async with sessions() as session:
        run = await session.get(Run, run_id)
        assert run is not None
        return run.run_record


async def put(client: AsyncClient, workspace: UUID, enabled: bool, prompts: bool) -> None:
    response = await client.put(
        f"/workspaces/{workspace}/run-record",
        json={"enabled": enabled, "include_prompts": prompts},
    )
    assert response.status_code == 200, response.text


async def test_a_run_freezes_the_workspace_setting_and_a_github_repo_is_needed(
    client: AsyncClient, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    off = await create_run(sessions, spec(), "go", GITHUB, workspace_id=workspace)
    await put(client, workspace, True, True)
    on = await create_run(sessions, spec(), "go", GITHUB, workspace_id=workspace)
    elsewhere = await create_run(sessions, spec(), "go", GITLAB, workspace_id=workspace)
    no_repo = await create_run(sessions, spec(), "go", None, workspace_id=workspace)
    await put(client, workspace, False, False)  # later changes never move a run

    assert await frozen(sessions, off) == {"enabled": False, "include_prompts": False}
    assert await frozen(sessions, on) == {"enabled": True, "include_prompts": True}
    assert await frozen(sessions, elsewhere) == {"enabled": False, "include_prompts": True}
    assert await frozen(sessions, no_repo) == {"enabled": False, "include_prompts": True}


async def test_a_workflow_overrides_each_field_over_the_workspace(
    client: AsyncClient, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    await put(client, workspace, True, False)
    prompts_on = await create_run(
        sessions,
        spec(run_record={"include_prompts": True}),
        "go",
        GITHUB,
        workspace_id=workspace,
    )
    disabled = await create_run(
        sessions, spec(run_record={"enabled": False}), "go", GITHUB, workspace_id=workspace
    )
    await put(client, workspace, False, False)
    enabled = await create_run(
        sessions, spec(run_record={"enabled": True}), "go", GITHUB, workspace_id=workspace
    )

    assert await frozen(sessions, prompts_on) == {"enabled": True, "include_prompts": True}
    assert await frozen(sessions, disabled) == {"enabled": False, "include_prompts": False}
    assert await frozen(sessions, enabled) == {"enabled": True, "include_prompts": False}


async def test_a_rerun_takes_the_setting_as_it_is_then(
    client: AsyncClient, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    await put(client, workspace, True, False)
    original = await create_run(sessions, spec(), "go", GITHUB, workspace_id=workspace)
    async with sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == original).values(status="completed"))
    await put(client, workspace, True, True)

    response = await client.post(f"/runs/{original}/rerun")

    assert response.status_code == 202, response.text
    rerun = UUID(response.json()["run_id"])
    assert await frozen(sessions, original) == {"enabled": True, "include_prompts": False}
    assert await frozen(sessions, rerun) == {"enabled": True, "include_prompts": True}


# What the API returns


async def test_the_runs_say_what_became_of_their_record_and_old_runs_say_nothing(
    client: AsyncClient, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    await put(client, workspace, True, False)
    on = await create_run(sessions, spec(), "go", GITHUB, workspace_id=workspace)
    off = await create_run(sessions, spec(), "go", GITLAB, workspace_id=workspace)
    old = await create_run(sessions, spec(), "go", GITHUB, workspace_id=workspace)
    async with sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == old).values(run_record=None))

    pending = (await client.get(f"/runs/{on}")).json()["run_record"]
    disabled = (await client.get(f"/runs/{off}")).json()["run_record"]
    legacy = (await client.get(f"/runs/{old}")).json()["run_record"]
    listed = (await client.get("/runs", params={"workspace_id": str(workspace)})).json()["items"]

    assert pending == {
        "enabled": True,
        "include_prompts": False,
        "status": "pending",
        "reason": None,
        "url": None,
        "commit": None,
    }
    assert disabled["enabled"] is False and disabled["status"] is None
    assert legacy is None
    assert {r["id"]: r["run_record"] is not None for r in listed} == {
        str(on): True,
        str(off): True,
        str(old): False,
    }


async def emit(
    sessions: Sessions,
    run_id: UUID,
    seq: int,
    type: str,
    payload: dict[str, Any],
    node: str = "run_record",
) -> None:
    await PostgresEventSink(sessions).emit(
        RunEvent(
            run_id=run_id,
            seq=seq,
            type=type,
            node_id=node,
            payload=payload,
            created_at=datetime.now(UTC),
        )
    )


async def test_the_sink_sets_the_outcome_and_audits_codes_and_paths_only(
    client: AsyncClient, sessions: Sessions
) -> None:
    workspace = await new_workspace(client)
    await put(client, workspace, True, False)
    pushed = await create_run(sessions, spec(), "go", GITHUB, workspace_id=workspace)
    skipped = await create_run(sessions, spec(), "go", GITHUB, workspace_id=workspace)
    failed = await create_run(sessions, spec(), "go", GITHUB, workspace_id=workspace)
    url = "https://github.com/acme/hello/blob/agentic/runs/v1/runs/x/summary.md"
    await emit(
        sessions,
        pushed,
        1,
        "run_record_pushed",
        {"branch": "agentic/runs/v1", "path": "runs/x", "commit": "abc123", "url": url},
    )
    await emit(sessions, skipped, 1, "run_record_skipped", {"reason": "not_approved"})
    await emit(
        sessions,
        failed,
        1,
        "run_record_failed",
        {"code": "push_refused", "message": "remote: secret token ghp_SHOULDNOTBEAUDITED"},
    )

    body = {
        r: (await client.get(f"/runs/{r}")).json()["run_record"] for r in (pushed, skipped, failed)
    }
    assert (body[pushed]["status"], body[pushed]["url"], body[pushed]["commit"]) == (
        "pushed",
        url,
        "abc123",
    )
    assert (body[skipped]["status"], body[skipped]["reason"]) == ("skipped", "not_approved")
    assert (body[failed]["status"], body[failed]["reason"]) == ("failed", "push_refused")
    assert body[failed]["include_prompts"] is False  # the frozen setting survives the outcome

    rows = await audit_rows(sessions, workspace, "run_record.")
    assert sorted(r.action for r in rows) == [
        "run_record.failed",
        "run_record.pushed",
        "run_record.skipped",
    ]
    by_action = {r.action: r for r in rows}
    assert by_action["run_record.pushed"].details == {
        "branch": "agentic/runs/v1",
        "path": "runs/x",
        "commit": "abc123",
        "url": url,
    }
    assert by_action["run_record.skipped"].details == {"reason": "not_approved"}
    assert by_action["run_record.failed"].details == {"code": "push_refused"}
    assert "ghp_" not in json.dumps([r.details for r in rows])


# `approve_writes`


def plan(node_id: str, optional: bool) -> dict[str, Any]:
    return {
        "node_id": node_id,
        "tool": "github.pushRunRecord" if optional else "github.openPR",
        "action": "push_record" if optional else "open_pr",
        "summary": "x",
        "target": {"kind": "branch", "ref": "agentic/runs/v1"},
        "optional": optional,
    }


async def waiting(client: AsyncClient, sessions: Sessions) -> UUID:
    workspace = await new_workspace(client)
    run_id = await create_run(sessions, spec(), "go", GITHUB, workspace_id=workspace)
    async with sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == run_id).values(status="waiting"))
    await emit(
        sessions,
        run_id,
        1,
        "gate_waiting",
        {
            "title": "Approve",
            "artifact": "",
            "changes": [],
            "plans": [plan("open_pr", False), plan("run_record", True)],
        },
        node="gate",
    )
    return run_id


async def decide(client: AsyncClient, run_id: UUID, **body: Any) -> Any:
    return await client.post(
        f"/runs/{run_id}/approvals", json={"node_id": "gate", "decision": "approve", **body}
    )


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"approve_writes": ["nope"]}, "unknown_write"),
        ({"approve_writes": ["open_pr"]}, "write_not_optional"),
        ({"decision": "reject", "approve_writes": ["run_record"]}, "approve_writes_with_reject"),
    ],
)
async def test_approve_writes_that_do_not_fit_the_gate_are_refused_and_the_run_stays_paused(
    client: AsyncClient, sessions: Sessions, body: dict[str, Any], code: str
) -> None:
    run_id = await waiting(client, sessions)

    response = await decide(client, run_id, **body)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == code
    async with sessions() as session:
        run = await session.get(Run, run_id)
        assert run is not None and run.status == "waiting"
        assert (
            await session.scalars(select(Approval).where(Approval.run_id == run_id))
        ).all() == []


async def test_an_approval_lists_the_optional_write_and_it_is_stored_and_audited(
    client: AsyncClient, sessions: Sessions
) -> None:
    run_id = await waiting(client, sessions)

    response = await decide(client, run_id, approve_writes=["run_record", "run_record"])

    assert response.status_code == 202, response.text
    async with sessions() as session:
        [approval] = (
            await session.scalars(select(Approval).where(Approval.run_id == run_id))
        ).all()
        [audit] = (
            await session.scalars(
                select(AuditEvent).where(
                    AuditEvent.run_id == run_id, AuditEvent.action == "gate.approved"
                )
            )
        ).all()
    assert approval.approved_writes == ["run_record"]
    assert audit.details["approved_writes"] == ["run_record"]


async def test_an_approval_without_approve_writes_stores_none(
    client: AsyncClient, sessions: Sessions
) -> None:
    run_id = await waiting(client, sessions)

    response = await decide(client, run_id)

    assert response.status_code == 202, response.text
    async with sessions() as session:
        [approval] = (
            await session.scalars(select(Approval).where(Approval.run_id == run_id))
        ).all()
        [audit] = (
            await session.scalars(
                select(AuditEvent).where(
                    AuditEvent.run_id == run_id, AuditEvent.action == "gate.approved"
                )
            )
        ).all()
    assert approval.approved_writes is None
    assert "approved_writes" not in audit.details
