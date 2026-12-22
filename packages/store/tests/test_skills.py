"""Skills (15.3): append-only versions and publications, the catalogue a check reads, the pins a
run keeps, and audit entries that carry sizes and never text."""

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.spec import SkillEntry, WorkflowSpec, parse_spec
from agentic_runtime.skills import parse_skill_md
from agentic_store import (
    AuditEvent,
    PolicyViolationError,
    RerunFromStep,
    Run,
    RunEventRow,
    SkillExistsError,
    SkillNameMismatchError,
    SkillNotFoundError,
    SkillVersionNotFoundError,
    WorkspaceNotFoundError,
    create_rerun,
    create_run,
    create_skill,
    create_workspace,
    get_run,
    get_skill,
    latest_published,
    list_skills,
    load_catalogue,
    load_versions,
)
from agentic_store.skills import (
    add_version,
    list_versions,
    publish_version,
    read_file,
)
from agentic_store.workflows import AlreadyPublishedError

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
SECRET = "the-body-text-nobody-may-log"
FILE_SECRET = "the-file-text-nobody-may-log"


def skill_md(name: str = "adr-writer", body: str = SECRET) -> str:
    description = "Write an ADR when asked for a decision record."
    return f"---\nname: {name}\ndescription: {description}\n---\n{body}\n"


def parsed(name: str = "adr-writer", body: str = SECRET, *files: tuple[str, str]) -> Any:
    return parse_skill_md(skill_md(name, body), files)


async def new_workspace(sessions: Sessions) -> UUID:
    return (await create_workspace(sessions, f"skills-{uuid4().hex[:8]}")).id


def spec_of(*skills: tuple[str, int], tools: list[str] | None = None) -> WorkflowSpec:
    node: dict[str, Any] = {
        "type": "agent",
        "id": "a",
        "role": "Dev",
        "instructions": "Work.",
        "skills": [{"id": s, "version": v} for s, v in skills],
    }
    if tools:
        node["tools"] = tools
    root = {"type": "sequence", "id": "seq", "steps": [node]}
    return parse_spec({"spec_version": "0", "id": "w", "name": "W", "root": root})


async def test_versions_are_numbered_from_one(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)

    first = await create_skill(sessions, workspace_id, parsed(), ["repo.read_file"])
    second = await add_version(sessions, workspace_id, "adr-writer", parsed(body="v2"))

    assert (first.version, second.version) == (1, 2)
    assert first.tools == ["repo.read_file"] and second.tools == []
    assert [v.version for v in await list_versions(sessions, workspace_id, "adr-writer")] == [2, 1]
    assert (await get_skill(sessions, workspace_id, "adr-writer")).version == 2
    assert (await get_skill(sessions, workspace_id, "adr-writer", 1)).body == SECRET
    with pytest.raises(SkillExistsError):
        await create_skill(sessions, workspace_id, parsed())
    with pytest.raises(SkillNotFoundError):
        await add_version(sessions, workspace_id, "other", parsed("other"))
    with pytest.raises(SkillNameMismatchError):
        await add_version(sessions, workspace_id, "adr-writer", parsed("other"))
    with pytest.raises(SkillVersionNotFoundError):
        await get_skill(sessions, workspace_id, "adr-writer", 9)
    with pytest.raises(WorkspaceNotFoundError):
        await create_skill(sessions, uuid4(), parsed())


async def test_versions_and_publications_cannot_change(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await create_skill(sessions, workspace_id, parsed())
    await publish_version(sessions, workspace_id, "adr-writer", 1)

    for statement in (
        "UPDATE skill_versions SET body = 'x' WHERE workspace_id = :w",
        "DELETE FROM skill_versions WHERE workspace_id = :w",
        "UPDATE skill_publications SET version = 1 WHERE workspace_id = :w",
        "DELETE FROM skill_publications WHERE workspace_id = :w",
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            async with sessions.begin() as session:
                await session.execute(text(statement), {"w": workspace_id})


async def test_a_version_publishes_once(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await create_skill(sessions, workspace_id, parsed())

    published = await publish_version(sessions, workspace_id, "adr-writer", 1)

    assert published.published_at is not None
    assert (await get_skill(sessions, workspace_id, "adr-writer")).published_at is not None
    with pytest.raises(AlreadyPublishedError):
        await publish_version(sessions, workspace_id, "adr-writer", 1)
    with pytest.raises(SkillVersionNotFoundError):
        await publish_version(sessions, workspace_id, "adr-writer", 2)
    with pytest.raises(SkillNotFoundError):
        await publish_version(sessions, workspace_id, "nope", 1)


async def test_the_list_shows_the_latest_version_and_the_highest_published(
    sessions: Sessions,
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_skill(sessions, workspace_id, parsed())
    await add_version(sessions, workspace_id, "adr-writer", parsed())
    await create_skill(sessions, workspace_id, parsed("pr-style"))
    await publish_version(sessions, workspace_id, "adr-writer", 1)

    listed = await list_skills(sessions, workspace_id)

    assert [(s.skill_id, s.latest_version, s.published_version) for s in listed] == [
        ("adr-writer", 2, 1),
        ("pr-style", 1, None),
    ]
    assert await list_skills(sessions, await new_workspace(sessions)) == []


async def test_the_catalogue_marks_drafts_of_a_published_skill(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await create_skill(sessions, workspace_id, parsed(), ["repo.read_file"])
    await add_version(sessions, workspace_id, "adr-writer", parsed())
    await create_skill(sessions, workspace_id, parsed("never"))
    await add_version(sessions, workspace_id, "never", parsed("never"))
    await publish_version(sessions, workspace_id, "adr-writer", 1)
    await add_version(sessions, workspace_id, "adr-writer", parsed())

    got = await load_catalogue(
        sessions,
        workspace_id,
        [
            ("adr-writer", 1),
            ("adr-writer", 2),
            ("adr-writer", 3),
            ("never", 1),
            ("never", 2),
            ("missing", 1),
            ("adr-writer", 9),
        ],
    )

    assert got == {
        ("adr-writer", 1): SkillEntry(tools=("repo.read_file",), attachable=True),
        ("adr-writer", 2): SkillEntry(tools=(), attachable=False),
        ("adr-writer", 3): SkillEntry(tools=(), attachable=False),
        ("never", 1): SkillEntry(tools=(), attachable=True),
        ("never", 2): SkillEntry(tools=(), attachable=True),
    }
    assert await load_catalogue(sessions, workspace_id, []) == {}
    async with sessions() as session:  # a session works too
        assert len(await load_catalogue(session, workspace_id, [("never", 1)])) == 1


async def test_another_workspace_s_skill_is_not_found(sessions: Sessions) -> None:
    mine, theirs = await new_workspace(sessions), await new_workspace(sessions)
    await create_skill(sessions, mine, parsed("adr-writer", "x", ("references/a.md", FILE_SECRET)))
    await publish_version(sessions, mine, "adr-writer", 1)

    with pytest.raises(SkillNotFoundError):
        await get_skill(sessions, theirs, "adr-writer")
    with pytest.raises(SkillNotFoundError):
        await list_versions(sessions, theirs, "adr-writer")
    with pytest.raises(SkillNotFoundError):
        await read_file(sessions, theirs, "adr-writer", "references/a.md")
    with pytest.raises(SkillNotFoundError):
        await publish_version(sessions, theirs, "adr-writer", 1)
    with pytest.raises(SkillVersionNotFoundError):
        await load_versions(sessions, theirs, [("adr-writer", 1)])
    assert await load_catalogue(sessions, theirs, [("adr-writer", 1)]) == {}
    assert await latest_published(sessions, theirs) == []
    # ...and the same id can be created there, as another skill
    created = await create_skill(sessions, theirs, parsed())
    assert created.version == 1


async def test_files_are_read_whole_by_path_and_listed_without_content(
    sessions: Sessions,
) -> None:
    workspace_id = await new_workspace(sessions)
    made = await create_skill(
        sessions,
        workspace_id,
        parsed("adr-writer", "b", ("references/a.md", FILE_SECRET), ("scripts/c.sh", "echo")),
    )

    assert [(f.path, f.size) for f in made.files] == [
        ("references/a.md", len(FILE_SECRET)),
        ("scripts/c.sh", 4),
    ]
    assert FILE_SECRET not in made.model_dump_json()
    file = await read_file(sessions, workspace_id, "adr-writer", "references/a.md")
    assert file.content == FILE_SECRET
    with pytest.raises(SkillVersionNotFoundError):
        await read_file(sessions, workspace_id, "adr-writer", "references/none.md")
    (data,) = await load_versions(sessions, workspace_id, [("adr-writer", 1), ("adr-writer", 1)])
    assert data.file("scripts/c.sh") is not None and data.body == "b"
    with pytest.raises(SkillVersionNotFoundError, match="'adr-writer' version 3"):
        await load_versions(sessions, workspace_id, [("adr-writer", 3)])


async def test_the_architect_sees_each_skill_at_its_latest_published_version(
    sessions: Sessions,
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_skill(sessions, workspace_id, parsed(body="one"), ["repo.read_file"])
    await add_version(sessions, workspace_id, "adr-writer", parsed(body="two"))
    await add_version(sessions, workspace_id, "adr-writer", parsed(body="three"))
    await create_skill(sessions, workspace_id, parsed("draft-only"))
    await create_skill(sessions, workspace_id, parsed("z-skill"))
    await publish_version(sessions, workspace_id, "adr-writer", 1)
    await publish_version(sessions, workspace_id, "adr-writer", 2)
    await publish_version(sessions, workspace_id, "z-skill", 1)

    got = await latest_published(sessions, workspace_id)

    assert [(s.skill_id, s.version, s.body) for s in got] == [
        ("adr-writer", 2, "two"),
        ("z-skill", 1, SECRET),
    ]


async def test_audit_entries_carry_sizes_and_never_text(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    with_file = parsed("adr-writer", SECRET, ("a.md", FILE_SECRET))
    await create_skill(sessions, workspace_id, with_file, ["repo.read_file"])
    await add_version(sessions, workspace_id, "adr-writer", parsed())
    await publish_version(sessions, workspace_id, "adr-writer", 2)

    async with sessions() as session:
        rows = list(
            await session.scalars(
                select(AuditEvent)
                .where(AuditEvent.workspace_id == workspace_id)
                .order_by(AuditEvent.at, AuditEvent.id)
            )
        )

    assert [r.action for r in rows] == ["skill.created", "skill.versioned", "skill.published"]
    assert rows[0].details == {
        "skill_id": "adr-writer",
        "version": 1,
        "file_count": 1,
        "body_chars": len(SECRET),
        "file_bytes": len(FILE_SECRET),
        "tools": ["repo.read_file"],
    }
    assert rows[2].details["version"] == 2
    dumped = json.dumps([r.details for r in rows])
    assert SECRET not in dumped and FILE_SECRET not in dumped


async def test_a_run_keeps_the_versions_its_nodes_are_pinned_to(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)

    run_id = await create_run(
        sessions, spec_of(("adr-writer", 1), ("pr-style", 3)), workspace_id=workspace_id
    )
    none_id = await create_run(sessions, spec_of(), workspace_id=workspace_id)

    run = await get_run(sessions, run_id)
    assert run is not None
    pins = {"a": [{"id": "adr-writer", "version": 1}, {"id": "pr-style", "version": 3}]}
    assert run.skills == pins
    async with sessions() as session:
        assert (await session.get_one(Run, run_id)).skills == pins
        assert (await session.get_one(Run, none_id)).skills is None
    assert (await get_run(sessions, none_id)).skills is None  # type: ignore[union-attr]


async def test_a_rerun_keeps_the_pins_of_the_spec_it_holds(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    original = await create_run(sessions, spec_of(("adr-writer", 1)), workspace_id=workspace_id)
    plain = await create_run(sessions, spec_of(), workspace_id=workspace_id)
    async with sessions.begin() as session:
        await session.execute(
            update(Run).where(Run.id.in_([original, plain])).values(status="completed")
        )
    # a newer version is published meanwhile: the rerun does not move
    await create_skill(sessions, workspace_id, parsed())
    await add_version(sessions, workspace_id, "adr-writer", parsed())
    await publish_version(sessions, workspace_id, "adr-writer", 2)

    again = await create_rerun(sessions, original)
    again_plain = await create_rerun(sessions, plain)

    kept = await get_run(sessions, again)
    assert kept is not None and kept.skills == {"a": [{"id": "adr-writer", "version": 1}]}
    assert (await get_run(sessions, again_plain)).skills is None  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("path", "value", "code"),
    [
        ("skills[0].version", 2, "skill_unpublished"),
        ("skills", [{"id": "adr-writer", "version": 2}], "skill_unpublished"),
        ("tools", [], "skill_tool_not_granted"),
    ],
)
async def test_a_rerun_from_a_step_checks_what_its_edits_change_about_skills(
    sessions: Sessions, path: str, value: Any, code: str
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_skill(sessions, workspace_id, parsed(), ["repo.read_file"])
    await publish_version(sessions, workspace_id, "adr-writer", 1)
    await add_version(sessions, workspace_id, "adr-writer", parsed(), ["repo.read_file"])
    spec = spec_of(("adr-writer", 1), tools=["repo.read_file"])
    original = await create_run(sessions, spec, workspace_id=workspace_id)
    async with sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == original).values(status="failed"))
        session.add(
            RunEventRow(
                run_id=original, seq=1, type="node_started", node_id="a", payload={},
                created_at=datetime.now(UTC),
            )
        )  # fmt: skip

    with pytest.raises(PolicyViolationError) as refused:
        await create_rerun(sessions, original, from_step=RerunFromStep("a", [(path, value)]))

    assert [i.code for i in refused.value.issues] == [code]


async def test_a_rerun_edit_does_not_judge_another_step_s_pin(sessions: Sessions) -> None:
    workspace_id = await new_workspace(sessions)
    await create_skill(sessions, workspace_id, parsed())
    await add_version(sessions, workspace_id, "adr-writer", parsed())
    spec = parse_spec(
        {
            "spec_version": "0",
            "id": "w",
            "name": "W",
            "root": {
                "type": "sequence",
                "id": "seq",
                "steps": [
                    {"type": "agent", "id": "a", "role": "Dev", "instructions": "Work."},
                    {
                        "type": "agent",
                        "id": "b",
                        "role": "Dev",
                        "instructions": "Work.",
                        "skills": [{"id": "adr-writer", "version": 1}],
                    },
                ],
            },
        }
    )
    original = await create_run(sessions, spec, workspace_id=workspace_id)
    async with sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == original).values(status="failed"))
        session.add(
            RunEventRow(
                run_id=original, seq=1, type="node_started", node_id="a", payload={},
                created_at=datetime.now(UTC),
            )
        )  # fmt: skip
    # v2 is published meanwhile, so b's v1 is a draft now
    await publish_version(sessions, workspace_id, "adr-writer", 2)

    edit = RerunFromStep("a", [("tools", ["repo.read_file"])])
    assert await create_rerun(sessions, original, from_step=edit)
