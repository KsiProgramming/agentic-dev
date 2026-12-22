"""Skills (15.3): `POST /skills`, `POST /skills/{id}/versions`, `POST /skills/{id}/publish`,
`GET /skills`, `GET /skills/{id}`, `GET /skills/{id}/versions` and `GET /skills/{id}/files/{path}`;
the checks the engine makes of a spec that attaches a skill (`POST /workflows/{id}/validate`,
`POST /runs`); and audit entries that carry sizes and never text."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_store import RUN_QUEUE, AuditEvent, Run, Workspace

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
BODY = "BODY-TEXT-NOBODY-MAY-LOG"
FILE = "FILE-TEXT-NOBODY-MAY-LOG"


@pytest.fixture
async def client(
    postgres_url: str, redis_url: str, sessions: Sessions
) -> AsyncIterator[AsyncClient]:
    """`sessions` migrates the database first."""
    app = create_app(Settings(database_url=postgres_url, redis_url=redis_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
async def workspace(sessions: Sessions) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"skills-{workspace_id.hex[:6]}"))
    return workspace_id


def skill_md(name: str = "adr-writer", body: str = BODY) -> str:
    return f"---\nname: {name}\ndescription: Write an ADR when asked.\n---\n{body}\n"


def params(workspace: UUID) -> dict[str, str]:
    return {"workspace_id": str(workspace)}


async def create(
    client: AsyncClient, workspace: UUID, name: str = "adr-writer", **extra: Any
) -> dict[str, Any]:
    response = await client.post(
        "/skills", params=params(workspace), json={"skill_md": skill_md(name), **extra}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def publish(client: AsyncClient, workspace: UUID, name: str, version: int) -> Any:
    return await client.post(
        f"/skills/{name}/publish", params=params(workspace), json={"version": version}
    )


def workflow(*skills: tuple[str, int], tools: list[str] | None = None) -> dict[str, Any]:
    node: dict[str, Any] = {
        "type": "agent",
        "id": "writer",
        "role": "Writer",
        "instructions": "Write.",
        "skills": [{"id": s, "version": v} for s, v in skills],
    }
    if tools is not None:
        node["tools"] = tools
    root = {"type": "sequence", "id": "main", "steps": [node]}
    return {"spec_version": "0", "id": "uses-skills", "name": "Uses skills", "root": root}


async def issues_of(client: AsyncClient, workspace: UUID, spec: dict[str, Any]) -> list[Any]:
    response = await client.post(
        "/workflows/uses-skills/validate", json={"workflow": spec, **params(workspace)}
    )
    assert response.status_code == 200, response.text
    return [(i["code"], i["path"]) for i in response.json()["issues"]]


async def test_import_makes_version_one_and_a_new_import_the_next(
    client: AsyncClient, workspace: UUID
) -> None:
    first = await client.post(
        "/skills",
        params=params(workspace),
        json={
            "skill_md": skill_md(),
            "files": [{"path": "references/t.md", "content": FILE}],
            "tools": ["repo.read_file"],
        },
    )
    second = await client.post(
        "/skills/adr-writer/versions",
        params=params(workspace),
        json={"skill_md": skill_md(body="second")},
    )

    assert first.status_code == 201, first.text
    one = first.json()
    assert (one["skill_id"], one["version"], one["name"], one["tools"]) == (
        "adr-writer",
        1,
        "adr-writer",
        ["repo.read_file"],
    )
    assert one["body"] == BODY and one["published_at"] is None
    assert one["files"] == [
        {"path": "references/t.md", "size": len(FILE), "sha256": one["files"][0]["sha256"]}
    ]
    assert FILE not in first.text
    assert second.status_code == 201, second.text
    assert (second.json()["version"], second.json()["body"]) == (2, "second")


async def test_import_refuses_with_the_parsers_code_or_an_unknown_tool(
    client: AsyncClient, workspace: UUID
) -> None:
    async def refused(**body: Any) -> tuple[int, str]:
        response = await client.post("/skills", params=params(workspace), json=body)
        return response.status_code, response.json()["detail"]["code"]

    assert await refused(skill_md="no frontmatter") == (422, "skill_md_invalid")
    assert await refused(skill_md=skill_md("Bad Name")) == (422, "skill_name_invalid")
    assert await refused(skill_md="---\nname: x\n---\nbody") == (422, "skill_description_missing")
    assert await refused(skill_md=skill_md(body="x" * 32_001)) == (422, "skill_too_large")
    assert await refused(skill_md=skill_md(), files=[{"path": "../x", "content": "a"}]) == (
        422,
        "skill_path_invalid",
    )
    assert await refused(skill_md=skill_md(), files=[{"path": "SKILL.md", "content": "a"}]) == (
        422,
        "skill_path_invalid",
    )
    assert await refused(skill_md=skill_md(), files=[{"path": "a.bin", "content": "a\x00b"}]) == (
        422,
        "skill_file_not_text",
    )
    assert await refused(skill_md=skill_md(), tools=["skills.load"]) == (422, "unknown_tool")
    assert await refused(skill_md=skill_md(), tools=["nope"]) == (422, "unknown_tool")
    assert (await client.get("/skills", params=params(workspace))).json() == {"items": []}


async def test_a_skill_exists_once_and_a_new_version_keeps_its_name(
    client: AsyncClient, workspace: UUID
) -> None:
    await create(client, workspace)

    again = await client.post("/skills", params=params(workspace), json={"skill_md": skill_md()})
    mismatch = await client.post(
        "/skills/adr-writer/versions",
        params=params(workspace),
        json={"skill_md": skill_md("other")},
    )
    unknown = await client.post(
        "/skills/nope/versions", params=params(workspace), json={"skill_md": skill_md("nope")}
    )
    bad_tool = await client.post(
        "/skills/adr-writer/versions",
        params=params(workspace),
        json={"skill_md": skill_md(), "tools": ["nope"]},
    )

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "skill_exists"
    assert again.json()["detail"]["skill_id"] == "adr-writer"
    assert mismatch.status_code == 422
    assert mismatch.json()["detail"]["code"] == "skill_name_mismatch"
    assert unknown.status_code == 404
    assert (bad_tool.status_code, bad_tool.json()["detail"]["code"]) == (422, "unknown_tool")


async def test_publishing_marks_the_version_and_happens_once(
    client: AsyncClient, workspace: UUID
) -> None:
    await create(client, workspace)
    await client.post(
        "/skills/adr-writer/versions", params=params(workspace), json={"skill_md": skill_md()}
    )

    published = await publish(client, workspace, "adr-writer", 2)
    again = await publish(client, workspace, "adr-writer", 2)
    no_version = await publish(client, workspace, "adr-writer", 7)
    no_skill = await publish(client, workspace, "nope", 1)
    latest = await client.get("/skills/adr-writer", params=params(workspace))
    first = await client.get("/skills/adr-writer", params={**params(workspace), "version": 1})
    listed = await client.get("/skills", params=params(workspace))

    assert published.status_code == 200, published.text
    assert published.json()["published_at"] is not None
    assert (again.status_code, again.json()["detail"]["code"]) == (409, "already_published")
    assert (no_version.status_code, no_skill.status_code) == (404, 404)
    assert latest.json()["version"] == 2 and latest.json()["published_at"] is not None
    assert first.json()["version"] == 1 and first.json()["published_at"] is None
    (item,) = listed.json()["items"]
    assert (item["skill_id"], item["latest_version"], item["published_version"]) == (
        "adr-writer",
        2,
        2,
    )
    assert item["name"] == "adr-writer" and item["description"] == "Write an ADR when asked."


async def test_reading_a_skill_s_versions_and_files(client: AsyncClient, workspace: UUID) -> None:
    await create(client, workspace, files=[{"path": "scripts/c.sh", "content": FILE}])
    await client.post(
        "/skills/adr-writer/versions", params=params(workspace), json={"skill_md": skill_md()}
    )

    listed = await client.get("/skills/adr-writer/versions", params=params(workspace))
    file = await client.get(
        "/skills/adr-writer/files/scripts/c.sh", params={**params(workspace), "version": 1}
    )
    latest_file = await client.get(
        "/skills/adr-writer/files/scripts/c.sh", params=params(workspace)
    )
    missing = await client.get("/skills/adr-writer/files/scripts/none.sh", params=params(workspace))
    no_version = await client.get("/skills/adr-writer", params={**params(workspace), "version": 5})

    assert [v["version"] for v in listed.json()["items"]] == [2, 1]
    assert file.status_code == 200
    assert file.text == FILE
    assert file.headers["content-type"].startswith("text/plain")
    assert file.headers["x-content-type-options"] == "nosniff"
    assert latest_file.status_code == 404  # version 2 has no files
    assert missing.status_code == 404
    assert no_version.status_code == 404
    assert (await client.get("/skills/nope/versions", params=params(workspace))).status_code == 404


async def test_another_workspace_s_skill_is_a_404_everywhere(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await create(client, workspace, files=[{"path": "a.md", "content": FILE}])
    await publish(client, workspace, "adr-writer", 1)
    other_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other_id, name=f"other-{other_id.hex[:6]}"))
    other = params(other_id)

    responses = [
        await client.get("/skills/adr-writer", params=other),
        await client.get("/skills/adr-writer/versions", params=other),
        await client.get("/skills/adr-writer/files/a.md", params=other),
        await client.get("/skills/adr-writer/used-by", params=other),
        await client.post("/skills/adr-writer/publish", params=other, json={"version": 1}),
        await client.post(
            "/skills/adr-writer/versions", params=other, json={"skill_md": skill_md()}
        ),
    ]

    assert [r.status_code for r in responses] == [404] * 6
    assert (await client.get("/skills", params=other)).json() == {"items": []}
    assert (await client.get("/skills", params={"workspace_id": str(uuid4())})).status_code == 404
    assert FILE not in "".join(r.text for r in responses)


async def test_the_audit_log_carries_sizes_and_never_text(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    await create(
        client, workspace, files=[{"path": "a.md", "content": FILE}], tools=["repo.read_file"]
    )
    await client.post(
        "/skills/adr-writer/versions", params=params(workspace), json={"skill_md": skill_md()}
    )
    await publish(client, workspace, "adr-writer", 1)

    async with sessions() as session:
        rows = list(
            await session.scalars(
                select(AuditEvent)
                .where(AuditEvent.workspace_id == workspace)
                .order_by(AuditEvent.id)
            )
        )
    log = await client.get(f"/workspaces/{workspace}/audit")

    assert [r.action for r in rows] == ["skill.created", "skill.versioned", "skill.published"]
    assert rows[0].details == {
        "skill_id": "adr-writer",
        "version": 1,
        "file_count": 1,
        "body_chars": len(BODY),
        "file_bytes": len(FILE),
        "tools": ["repo.read_file"],
    }
    dumped = json.dumps([r.details for r in rows]) + log.text
    assert BODY not in dumped and FILE not in dumped
    assert {e["action"] for e in log.json()["items"]} >= {"skill.created", "skill.published"}


async def test_validation_checks_the_skills_a_workflow_attaches(
    client: AsyncClient, workspace: UUID
) -> None:
    await create(client, workspace, tools=["repo.read_file"])
    await client.post(
        "/skills/adr-writer/versions",
        params=params(workspace),
        json={"skill_md": skill_md(), "tools": ["repo.read_file"]},
    )
    path = "root.steps[0].skills[0]"

    unknown = await issues_of(client, workspace, workflow(("missing", 1)))
    other_version = await issues_of(client, workspace, workflow(("adr-writer", 9)))
    not_granted = await issues_of(client, workspace, workflow(("adr-writer", 1)))
    granted = await issues_of(
        client, workspace, workflow(("adr-writer", 1), tools=["repo.read_file"])
    )
    twice = await issues_of(
        client,
        workspace,
        workflow(("adr-writer", 1), ("adr-writer", 2), tools=["repo.read_file"]),
    )
    await publish(client, workspace, "adr-writer", 1)
    draft = await issues_of(
        client, workspace, workflow(("adr-writer", 2), tools=["repo.read_file"])
    )
    published = await issues_of(
        client, workspace, workflow(("adr-writer", 1), tools=["repo.read_file"])
    )

    assert unknown == [("unknown_skill", path)]
    assert other_version == [("unknown_skill", path)]
    assert not_granted == [("skill_tool_not_granted", path)]
    assert granted == []  # a draft of a skill never published is attachable
    assert twice == [("duplicate_skill", "root.steps[0].skills[1]")]
    assert draft == [("skill_unpublished", path)]
    assert published == []


async def test_a_run_pins_the_skills_it_was_started_with(
    client: AsyncClient, workspace: UUID, sessions: Sessions, redis_url: str
) -> None:
    await create(client, workspace)
    spec = workflow(("adr-writer", 1))

    unknown = await client.post(
        "/runs", json={"workflow": workflow(("missing", 1)), **params(workspace)}
    )
    started = await client.post("/runs", json={"workflow": spec, **params(workspace)})
    run_id = started.json().get("run_id")
    if started.status_code == 202:
        redis = Redis.from_url(redis_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await redis.lrem(RUN_QUEUE, 0, run_id)  # pyright: ignore[reportUnknownMemberType]
        finally:
            await redis.aclose()

    assert unknown.status_code == 422
    assert [i["code"] for i in unknown.json()["detail"]["issues"]] == ["unknown_skill"]
    assert started.status_code == 202, started.text
    async with sessions() as session:
        run = await session.get_one(Run, UUID(run_id))
    assert run.skills == {"writer": [{"id": "adr-writer", "version": 1}]}


async def test_a_version_beyond_the_database_integer_is_a_422_not_a_500(
    client: AsyncClient, workspace: UUID
) -> None:
    await create(client, workspace)

    asked = await client.get(
        "/skills/adr-writer", params={**params(workspace), "version": 99_999_999_999}
    )
    published = await client.post(
        "/skills/adr-writer/publish", params=params(workspace), json={"version": 10**12}
    )

    assert (asked.status_code, published.status_code) == (422, 422)


async def test_an_oversized_import_is_refused_before_it_is_parsed(
    client: AsyncClient, workspace: UUID
) -> None:
    too_many = [{"path": f"f{i}.md", "content": "x"} for i in range(51)]
    huge = await client.post(
        "/skills", params=params(workspace), json={"skill_md": skill_md(body="x" * 50_000)}
    )
    many = await client.post(
        "/skills", params=params(workspace), json={"skill_md": skill_md(), "files": too_many}
    )

    assert (huge.status_code, many.status_code) == (422, 422)


async def test_two_imports_of_one_name_at_once_are_a_409_and_a_201(
    client: AsyncClient, workspace: UUID
) -> None:
    import asyncio

    body = {"skill_md": skill_md("racer")}
    first, second = await asyncio.gather(
        client.post("/skills", params=params(workspace), json=body),
        client.post("/skills", params=params(workspace), json=body),
    )

    assert sorted([first.status_code, second.status_code]) == [201, 409]


async def listed(client: AsyncClient, workspace: UUID) -> list[dict[str, Any]]:
    response = await client.get("/skills", params=params(workspace))
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_the_list_describes_the_latest_version_and_the_published_one_apart(
    client: AsyncClient, workspace: UUID
) -> None:
    await create(client, workspace, tools=["repo.read_file"])
    await publish(client, workspace, "adr-writer", 1)
    await client.post(
        "/skills/adr-writer/versions",
        params=params(workspace),
        json={
            "skill_md": skill_md().replace("Write an ADR when asked.", "A draft of v2."),
            "files": [{"path": "a.md", "content": FILE}, {"path": "b.md", "content": "b"}],
        },
    )
    await create(client, workspace, "never-published")

    adr, draft = await listed(client, workspace)

    assert (adr["latest_version"], adr["description"], adr["files"]) == (2, "A draft of v2.", 2)
    assert adr["published_version"] == 1
    assert adr["published"] == {
        "version": 1,
        "description": "Write an ADR when asked.",
        "tools": ["repo.read_file"],
    }
    assert (draft["files"], draft["published_version"], draft["published"]) == (0, None, None)


async def test_used_by_lists_the_nodes_of_each_workflows_latest_version(
    client: AsyncClient, workspace: UUID
) -> None:
    await create(client, workspace)
    await create(client, workspace, "other")

    def agent(node_id: str, *skills: tuple[str, int]) -> dict[str, Any]:
        return {
            "type": "agent",
            "id": node_id,
            "role": "Writer",
            "instructions": "Write.",
            "skills": [{"id": s, "version": v} for s, v in skills],
        }

    def document(workflow_id: str, name: str, *steps: dict[str, Any]) -> dict[str, Any]:
        root = {"type": "sequence", "id": "main", "steps": list(steps)}
        return {"spec_version": "0", "id": workflow_id, "name": name, "root": root}

    async def save(spec: dict[str, Any]) -> None:
        response = await client.post("/workflows", params=params(workspace), json={"spec": spec})
        assert response.status_code == 201, response.text

    nested = [
        {
            "type": "loop",
            "id": "again",
            "max_iterations": 2,
            "until": "results.in_loop.text",
            "body": agent("in_loop", ("adr-writer", 1)),
        },
        {
            "type": "map",
            "id": "each",
            "over": "input.items",
            "max_concurrency": 2,
            "body": agent("in_map", ("adr-writer", 2), ("other", 1)),
        },
        {
            "type": "orchestrator",
            "id": "team",
            "max_workers": 2,
            "max_concurrency": 2,
            "hub": {"role": "Lead", "instructions": "Plan."},
            "body": agent("worker", ("adr-writer", 1)),
        },
    ]
    await save(document("nested", "Zebra", *nested))
    await save(document("flat", "Alpha", agent("a", ("adr-writer", 1))))
    await save(document("unrelated", "Beta", agent("b", ("other", 1))))
    # A workflow whose latest version no longer attaches it is not counted.
    await save(document("dropped", "Gamma", agent("c", ("adr-writer", 1))))
    patched = await client.patch(
        "/workflows/dropped",
        params=params(workspace),
        json={
            "base_version": 1,
            "ops": [{"op": "setParam", "node_id": "c", "path": "skills", "value": None}],
        },
    )
    assert patched.status_code == 201, patched.text

    response = await client.get("/skills/adr-writer/used-by", params=params(workspace))

    assert response.status_code == 200, response.text
    assert [
        (u["name"], u["workflow_id"], u["latest_version"]) for u in response.json()["items"]
    ] == [
        ("Alpha", "flat", 1),
        ("Zebra", "nested", 1),
    ]
    assert [(n["node_id"], n["version"]) for n in response.json()["items"][1]["nodes"]] == [
        ("in_loop", 1),
        ("in_map", 2),
        ("worker", 1),
    ]
    missing = await client.get("/skills/nope/used-by", params=params(workspace))
    assert missing.status_code == 404


SKILL_MD_CASES = json.loads(
    (
        Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "skill-md-cases.json"
    ).read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", SKILL_MD_CASES, ids=lambda c: c["name"])
async def test_a_skill_md_the_edit_form_composes_reads_back_the_same(
    client: AsyncClient, workspace: UUID, case: dict[str, str]
) -> None:
    response = await client.post(
        "/skills", params=params(workspace), json={"skill_md": case["skill_md"]}
    )

    assert response.status_code == 201, response.text
    stored = response.json()
    assert stored["name"] == case["name"]
    assert stored["description"] == " ".join(case["description"].split())
    assert stored["body"] == case["body"]
