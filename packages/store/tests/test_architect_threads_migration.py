"""Migration `0049_architect_threads`: every draft that existed gets a thread of its own."""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer

pytestmark = pytest.mark.integration

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "api" / "alembic.ini"


@pytest.fixture
def own_postgres_url() -> Iterator[str]:
    with PostgresContainer("postgres:16-alpine", driver="asyncpg") as pg:
        yield pg.get_connection_url()


async def test_the_backfill_gives_each_draft_a_thread_bound_to_its_workflow(
    own_postgres_url: str,
) -> None:
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", own_postgres_url)
    await asyncio.to_thread(command.upgrade, config, "0048_architect_drafts")
    engine = create_async_engine(own_postgres_url)
    workspace = uuid4()
    accepted, edit, blank = uuid4(), uuid4(), uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO workspaces (id, name) VALUES (:id, 'w')"), {"id": workspace}
        )
        insert = text(
            "INSERT INTO architect_drafts (id, workspace_id, goal, repo, base_name, "
            "base_workflow_id, provider, status, accepted_workflow_id) "
            "VALUES (:id, :ws, 'g', 'o/r', :name, :wf, 'claude', 'valid', :acc)"
        )
        for draft, name, wf, acc in (
            (accepted, "Docs", None, "made"),
            (edit, None, "edited", None),
            (blank, "Other", None, None),
        ):
            await conn.execute(
                insert, {"id": draft, "ws": workspace, "name": name, "wf": wf, "acc": acc}
            )

    await asyncio.to_thread(command.upgrade, config, "head")

    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT d.id, d.kind, t.workflow_id, t.repo, t.provider "
                    "FROM architect_drafts d JOIN architect_threads t ON t.id = d.thread_id"
                )
            )
        ).all()
        threads = (
            await conn.execute(text("SELECT count(DISTINCT thread_id) FROM architect_drafts"))
        ).scalar()
    await engine.dispose()
    by_id = {r.id: r for r in rows}
    assert threads == 3
    assert (by_id[accepted].workflow_id, by_id[edit].workflow_id, by_id[blank].workflow_id) == (
        "made",
        "edited",
        None,
    )
    assert {r.kind for r in rows} == {"goal"} and {r.repo for r in rows} == {"o/r"}
