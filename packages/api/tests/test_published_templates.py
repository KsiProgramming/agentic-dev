"""Templates as published workflows over HTTP (15.2): publish with parameters, start from the
gallery with values, a newer publish replaces it, unpublish."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_engine.events import RunEvent
from agentic_engine.spec import parse_spec
from agentic_store import (
    PostgresEventSink,
    Workspace,
    create_run,
    create_workflow,
    max_event_seq,
)
from agentic_store.models import AuditEvent, Run

pytestmark = pytest.mark.integration


@pytest.fixture
async def client(
    postgres_url: str, redis_url: str, sessions: async_sessionmaker[AsyncSession]
) -> AsyncIterator[AsyncClient]:
    """`sessions` migrates the database first."""
    app = create_app(Settings(database_url=postgres_url, redis_url=redis_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
async def workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"publish-{workspace_id.hex[:6]}"))
    return workspace_id


def flow_spec(workflow_id: str, instructions: str = "Document the code.") -> dict[str, JsonValue]:
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Docs flow",
        "description": "Documents the code.",
        "root": {
            "type": "sequence",
            "id": "main",
            "steps": [
                {
                    "type": "agent",
                    "id": "writer",
                    "role": "Writer",
                    "instructions": instructions,
                },
                {
                    "type": "loop",
                    "id": "fix",
                    "body": {
                        "type": "agent",
                        "id": "reviewer",
                        "role": "Reviewer",
                        "instructions": "Review the draft.",
                    },
                    "until": "iteration >= 2",
                    "max_iterations": 2,
                },
            ],
        },
    }


FOCUS: dict[str, JsonValue] = {
    "key": "focus",
    "title": "What to document",
    "description": "Tell the writer what matters.",
    "required": True,
    "targets": [{"node_id": "writer", "path": "instructions"}],
}
PERSON: dict[str, JsonValue] = {
    "key": "person",
    "title": "Who writes and reviews",
    "required": False,
    "targets": [
        {"node_id": "writer", "path": "role"},
        {"node_id": "reviewer", "path": "role"},
    ],
}
ROUNDS: dict[str, JsonValue] = {
    "key": "rounds",
    "title": "Review rounds",
    "required": False,
    "targets": [{"node_id": "fix", "path": "max_iterations"}],
}


def ws(workspace: UUID) -> dict[str, str]:
    return {"workspace_id": str(workspace)}


async def a_workflow(
    sessions: async_sessionmaker[AsyncSession],
    client: AsyncClient,
    workspace: UUID,
    versions: int = 2,
) -> str:
    """A stored workflow with `versions` versions (each a rename of the writer's role)."""
    workflow_id = f"docs-{uuid4().hex[:8]}"
    await create_workflow(sessions, workspace, flow_spec(workflow_id))
    for version in range(1, versions):
        patched = await client.patch(
            f"/workflows/{workflow_id}",
            params=ws(workspace),
            json={
                "base_version": version,
                "ops": [
                    {
                        "op": "setParam",
                        "node_id": "writer",
                        "path": "instructions",
                        "value": f"Document the code, version {version + 1}.",
                    }
                ],
            },
        )
        assert patched.status_code == 201, patched.text
    return workflow_id


async def publish(
    client: AsyncClient,
    workspace: UUID,
    workflow_id: str,
    version: int,
    parameters: list[dict[str, JsonValue]] | None = None,
    name: str = "Docs template",
) -> Any:
    return await client.post(
        f"/workflows/{workflow_id}/template",
        params=ws(workspace),
        json={
            "version": version,
            "name": name,
            "description": "Documents things for the team.",
            "icon": "book-open",
            "parameters": [FOCUS, PERSON, ROUNDS] if parameters is None else parameters,
        },
    )


async def gallery(client: AsyncClient, workspace: UUID) -> list[dict[str, Any]]:
    listed: list[dict[str, Any]] = (await client.get("/templates", params=ws(workspace))).json()
    return [t for t in listed if t["source"] == "workspace"]


async def run_row(sessions: async_sessionmaker[AsyncSession], run_id: str) -> Run:
    async with sessions() as session:
        return (await session.execute(select(Run).where(Run.id == UUID(run_id)))).scalar_one()


def steps(spec: Any) -> list[dict[str, Any]]:
    return cast(list[dict[str, Any]], spec["root"]["steps"])


async def test_the_done_when_sequence(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    """Publish with parameters (one on two paths), start from the gallery with other values, then
    a newer version replaces it."""
    workflow_id = await a_workflow(sessions, client, workspace, versions=3)

    published = await publish(client, workspace, workflow_id, 2)
    assert published.status_code == 201, published.text
    body = published.json()
    assert (body["version"], body["template_version"], body["icon"]) == (2, 1, "book-open")
    assert body["replaces"] is None and body["requires"] == ["claude"]
    assert set(body["parameters_schema"]["properties"]) == {"focus", "person", "rounds"}

    [card] = await gallery(client, workspace)
    assert (card["id"], card["origin"], card["name"]) == (
        f"workspace:{workflow_id}",
        "published",
        "Docs template",
    )
    assert (card["icon"], card["template_version"], card["workflow"]["version"]) == (
        "book-open",
        1,
        2,
    )
    assert card["description"] == "Documents things for the team."
    focus = card["parameters"]["properties"]["focus"]
    assert focus["default"] == "Document the code, version 2."
    assert card["parameters"]["required"] == ["focus"]
    assert card["parameters"]["properties"]["rounds"]["default"] == 2
    assert card["published_at"] is not None

    started = await client.post(
        "/runs",
        json={
            "stored_workflow": {
                "id": workflow_id,
                "version": 2,
                "parameters": {"focus": "The public API only.", "person": "Dana", "rounds": 1},
            },
            "workspace_id": str(workspace),
        },
    )
    assert started.status_code == 202, started.text
    run_id = started.json()["run_id"]
    row = await run_row(sessions, run_id)
    spec = row.spec
    assert steps(spec)[0]["instructions"] == "The public API only."
    assert (steps(spec)[0]["role"], steps(spec)[1]["body"]["role"]) == ("Dana", "Dana")
    assert steps(spec)[1]["max_iterations"] == 1
    assert (row.workflow_id, row.workflow_version, row.template_id) == (workflow_id, 2, None)
    assert row.template_parameters == {
        "template_version": 1,
        "values": [
            {"key": "focus", "title": "What to document", "value": "The public API only."},
            {"key": "person", "title": "Who writes and reviews", "value": "Dana"},
            {"key": "rounds", "title": "Review rounds", "value": 1},
        ],
    }
    detail = (await client.get(f"/runs/{run_id}")).json()
    assert detail["template_parameters"]["template_version"] == 1
    assert [v["key"] for v in detail["template_parameters"]["values"]] == [
        "focus",
        "person",
        "rounds",
    ]

    # A rerun runs the same spec.
    sink = PostgresEventSink(sessions)
    now = datetime.now(UTC)
    await sink.emit(RunEvent(run_id=UUID(run_id), seq=1, type="run_started", created_at=now))
    seq = await max_event_seq(sessions, UUID(run_id))
    await sink.emit(
        RunEvent(run_id=UUID(run_id), seq=seq + 1, type="run_completed", created_at=now)
    )
    rerun = await client.post(f"/runs/{run_id}/rerun")
    assert rerun.status_code == 202, rerun.text
    again = await run_row(sessions, rerun.json()["run_id"])
    assert again.spec == spec and again.template_parameters == row.template_parameters

    # A newer version replaces it in the gallery.
    newer = await publish(client, workspace, workflow_id, 3, name="Docs template, newer")
    assert newer.status_code == 201
    assert newer.json()["template_version"] == 2
    assert newer.json()["replaces"] == {"version": 2, "template_version": 1}
    [card] = await gallery(client, workspace)
    assert (card["name"], card["workflow"]["version"], card["template_version"]) == (
        "Docs template, newer",
        3,
        2,
    )
    stale = await client.post(
        "/runs",
        json={
            "stored_workflow": {"id": workflow_id, "version": 2, "parameters": {"focus": "x"}},
            "workspace_id": str(workspace),
        },
    )
    assert stale.status_code == 409
    assert stale.json()["detail"].startswith("template_not_offered")


async def test_a_run_with_no_parameters_uses_the_defaults(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    workflow_id = await a_workflow(sessions, client, workspace)
    await publish(client, workspace, workflow_id, 2)

    started = await client.post(
        "/runs",
        json={"stored_workflow": {"id": workflow_id, "version": 2}, "workspace_id": str(workspace)},
    )
    assert started.status_code == 202, started.text
    row = await run_row(sessions, started.json()["run_id"])
    assert steps(row.spec)[0]["instructions"] == "Document the code, version 2."
    assert row.template_parameters is None


async def test_values_that_do_not_fit_are_refused_on_their_parameter(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    workflow_id = await a_workflow(sessions, client, workspace)
    await publish(client, workspace, workflow_id, 2)
    before = (await client.get("/runs", params=ws(workspace))).json()["items"]

    async def start(parameters: dict[str, Any]) -> Any:
        return await client.post(
            "/runs",
            json={
                "stored_workflow": {"id": workflow_id, "version": 2, "parameters": parameters},
                "workspace_id": str(workspace),
            },
        )

    missing = await start({})
    wrong = await start({"focus": "x", "rounds": "many"})
    too_many = await start({"focus": "x", "rounds": 9})
    unknown = await start({"focus": "x", "other": 1})
    for response, key in (
        (missing, "focus"),
        (wrong, "rounds"),
        (too_many, "rounds"),
        (unknown, "other"),
    ):
        assert response.status_code == 422, response.text
        assert response.json()["detail"][0]["loc"] == [
            "body",
            "stored_workflow",
            "parameters",
            key,
        ]
    assert (await client.get("/runs", params=ws(workspace))).json()["items"] == before


async def test_parameters_for_a_version_no_template_offers_are_refused(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    workflow_id = await a_workflow(sessions, client, workspace)
    unpublished = await client.post(
        "/runs",
        json={
            "stored_workflow": {"id": workflow_id, "version": 2, "parameters": {"focus": "x"}},
            "workspace_id": str(workspace),
        },
    )
    assert unpublished.status_code == 409
    await publish(client, workspace, workflow_id, 2)
    other_version = await client.post(
        "/runs",
        json={
            "stored_workflow": {"id": workflow_id, "version": 1, "parameters": {"focus": "x"}},
            "workspace_id": str(workspace),
        },
    )
    assert other_version.status_code == 409


async def test_a_name_of_spaces_is_refused(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    workflow_id = await a_workflow(sessions, client, workspace)
    refused = await publish(client, workspace, workflow_id, 2, name="   ")
    assert refused.status_code == 422, refused.text


async def test_publishing_is_refused_with_its_reasons(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    workflow_id = await a_workflow(sessions, client, workspace)

    def target(node_id: str | None, path: str) -> list[JsonValue]:
        return [{"node_id": node_id, "path": path}]

    def param(key: str, targets: list[JsonValue]) -> dict[str, JsonValue]:
        return {"key": key, "title": key, "required": False, "targets": targets}

    cases = {
        "parameter_path_not_allowed": [param("t", target("writer", "tools"))],
        "parameter_unknown_node": [param("t", target("nope", "role"))],
        "parameter_invalid_path": [param("t", target("writer", "a b"))],
        "parameter_kinds_differ": [
            param("t", target("writer", "role") + target("fix", "max_iterations"))
        ],
        "parameter_target_twice": [
            param("a", target("writer", "role")),
            param("b", target("writer", "role")),
        ],
        "parameter_duplicate_key": [
            param("a", target("writer", "role")),
            param("a", target("reviewer", "role")),
        ],
    }
    for code, parameters in cases.items():
        response = await publish(client, workspace, workflow_id, 2, parameters)
        assert response.status_code == 422, (code, response.text)
        detail = response.json()["detail"]
        assert detail["code"] == "invalid_parameters"
        assert code in [i["code"] for i in detail["parameter_issues"]], code
    assert await gallery(client, workspace) == []

    bad_icon = await client.post(
        f"/workflows/{workflow_id}/template",
        params=ws(workspace),
        json={"version": 2, "name": "x", "icon": "<script>", "parameters": []},
    )
    assert bad_icon.status_code == 422
    no_name = await client.post(
        f"/workflows/{workflow_id}/template",
        params=ws(workspace),
        json={"version": 2, "name": "", "icon": "rocket", "parameters": []},
    )
    assert no_name.status_code == 422
    assert (await publish(client, workspace, workflow_id, 9)).status_code == 404
    assert (await publish(client, workspace, "nope", 1)).status_code == 404


async def test_a_version_that_cannot_run_cannot_be_published(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    workflow_id = f"broken-{uuid4().hex[:8]}"
    spec = flow_spec(workflow_id)
    cast(list[dict[str, Any]], cast(dict[str, Any], spec["root"])["steps"])[0]["tools"] = [
        "nope.tool"
    ]
    created = await client.post("/workflows", params=ws(workspace), json={"spec": spec})
    assert created.status_code == 201, created.text
    assert created.json()["valid"] is False

    response = await publish(client, workspace, workflow_id, 1, [])

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "cannot_publish"
    assert response.json()["detail"]["issues"]
    assert await gallery(client, workspace) == []


async def test_a_publish_replaces_a_promoted_template_and_the_rule_leaves_it_alone(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    workflow_id = await a_workflow(sessions, client, workspace)
    runs: list[UUID] = []
    for _ in range(3):
        run_id = await create_run(
            sessions,
            parse_spec(flow_spec(workflow_id)),
            "go",
            workspace_id=workspace,
            workflow_version=(workflow_id, 1),
        )
        sink = PostgresEventSink(sessions)
        now = datetime.now(UTC)
        await sink.emit(RunEvent(run_id=run_id, seq=1, type="run_started", created_at=now))
        seq = await max_event_seq(sessions, run_id)
        await sink.emit(RunEvent(run_id=run_id, seq=seq + 1, type="run_completed", created_at=now))
        runs.append(run_id)
    for run_id in runs[:2]:
        rated = await client.put(
            f"/runs/{run_id}/rating", params=ws(workspace), json={"value": "up"}
        )
        assert rated.status_code == 200
    [promoted] = await gallery(client, workspace)
    assert (promoted["origin"], promoted["workflow"]["version"]) == ("promoted", 1)
    assert promoted["icon"] is None and promoted["template_version"] is None

    published = await publish(client, workspace, workflow_id, 2)
    assert published.json()["replaces"] == {"version": 1, "template_version": None}

    # Down ratings that would withdraw a promoted version do not touch a published one.
    for run_id in runs[:2]:
        await client.put(f"/runs/{run_id}/rating", params=ws(workspace), json={"value": "down"})
    [card] = await gallery(client, workspace)
    assert (card["origin"], card["workflow"]["version"], card["template_version"]) == (
        "published",
        2,
        1,
    )
    # Hide is for a promoted template; a published one is unpublished.
    hide = await client.post(
        f"/workspace-templates/{workflow_id}/hide", params=ws(workspace), json={"version": 2}
    )
    assert hide.status_code == 404


async def test_unpublish_withdraws_it_and_keeps_the_history(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    workflow_id = await a_workflow(sessions, client, workspace, versions=3)
    await publish(client, workspace, workflow_id, 2)
    await publish(client, workspace, workflow_id, 3)

    info = (
        await client.get(
            f"/workflows/{workflow_id}/template", params={**ws(workspace), "version": 3}
        )
    ).json()
    assert info["live"]["template_version"] == 2
    assert [
        (h["template_version"], h["withdrawn_reason"], h["replaced_by"]) for h in info["history"]
    ] == [
        (2, None, None),
        (1, "replaced", 2),
    ]
    assert info["evidence"] == {"runs": 0, "completed": 0}

    path = f"/workflows/{workflow_id}/template/unpublish"
    assert (await client.post(path, params=ws(workspace))).status_code == 204
    assert await gallery(client, workspace) == []
    assert (await client.post(path, params=ws(workspace))).status_code == 404
    after = (await client.get(f"/workflows/{workflow_id}/template", params=ws(workspace))).json()
    assert after["live"] is None
    assert [(h["template_version"], h["withdrawn_reason"]) for h in after["history"]] == [
        (2, "unpublished"),
        (1, "replaced"),
    ]
    # The workflow and its versions are untouched, and can be published again.
    assert (await client.get(f"/workflows/{workflow_id}", params=ws(workspace))).status_code == 200
    again = await publish(client, workspace, workflow_id, 3)
    assert again.json()["template_version"] == 3


async def test_a_second_workspace_cannot_reach_it(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    workflow_id = await a_workflow(sessions, client, workspace)
    await publish(client, workspace, workflow_id, 2)
    elsewhere = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=elsewhere, name=f"other-{elsewhere.hex[:6]}"))

    assert await gallery(client, elsewhere) == []
    assert (await publish(client, elsewhere, workflow_id, 2)).status_code == 404
    assert (
        await client.post(f"/workflows/{workflow_id}/template/unpublish", params=ws(elsewhere))
    ).status_code == 404
    assert (
        await client.get(f"/workflows/{workflow_id}/template", params=ws(elsewhere))
    ).status_code == 404
    started = await client.post(
        "/runs",
        json={
            "stored_workflow": {"id": workflow_id, "version": 2, "parameters": {"focus": "x"}},
            "workspace_id": str(elsewhere),
        },
    )
    assert started.status_code == 409
    assert len(await gallery(client, workspace)) == 1


async def test_publishing_writes_no_composite_publication_and_the_audit_holds_no_text(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession], workspace: UUID
) -> None:
    workflow_id = await a_workflow(sessions, client, workspace)
    await publish(client, workspace, workflow_id, 2, name="SECRET-TEMPLATE-NAME")
    await client.post(f"/workflows/{workflow_id}/template/unpublish", params=ws(workspace))

    version = (
        await client.get(f"/workflows/{workflow_id}", params={**ws(workspace), "version": 2})
    ).json()
    assert version["published_at"] is None  # not a composite
    async with sessions() as session:
        rows = list(
            await session.scalars(
                select(AuditEvent)
                .where(
                    AuditEvent.workspace_id == workspace, AuditEvent.action.startswith("template.")
                )
                .order_by(AuditEvent.id)
            )
        )
    assert [r.action for r in rows] == ["template.published", "template.unpublished"]
    assert rows[0].details["parameters"] == 3
    text = str([r.details for r in rows])
    assert "SECRET-TEMPLATE-NAME" not in text and "Document the code" not in text
    log = (await client.get(f"/workspaces/{workspace}/audit")).json()
    assert {e["action"] for e in log["items"]} >= {"template.published", "template.unpublished"}
    assert "SECRET-TEMPLATE-NAME" not in str(log)
