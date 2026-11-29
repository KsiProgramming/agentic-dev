"""The repo profile cache (9.1): a miss, then a hit; another commit, profiler version or
workspace each miss; two racing inserts leave one row; a summary is added after the facts."""

import asyncio
from uuid import UUID, uuid4

import pytest
from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_store import (
    ProfileKey,
    Workspace,
    get_profile,
    insert_facts,
    latest_profile,
    profile_at,
    set_summary,
    set_summary_error,
)

pytestmark = pytest.mark.integration

FACTS: dict[str, JsonValue] = {"sha": "a" * 40, "modules": []}


async def new_workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"ws-{workspace_id.hex[:6]}"))
    return workspace_id


def key(workspace_id: UUID, sha: str = "a" * 40, version: int = 1) -> ProfileKey:
    return ProfileKey(workspace_id, "acme/api", sha, version)


async def test_a_miss_then_a_hit(sessions: async_sessionmaker[AsyncSession]) -> None:
    k = key(await new_workspace(sessions))
    assert await get_profile(sessions, k) is None

    stored, wrote = await insert_facts(sessions, k, FACTS, None)

    assert wrote
    assert stored.facts == FACTS and stored.summary is None
    assert (await get_profile(sessions, k)) == stored


async def test_another_commit_version_or_workspace_misses(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await insert_facts(sessions, key(workspace_id), FACTS, None)

    assert await get_profile(sessions, key(workspace_id, sha="b" * 40)) is None
    assert await get_profile(sessions, key(workspace_id, version=2)) is None
    assert await get_profile(sessions, key(await new_workspace(sessions))) is None
    assert await get_profile(sessions, key(workspace_id)) is not None


async def test_two_runs_racing_leave_one_row_and_one_loses(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    k = key(await new_workspace(sessions))

    first, second = await asyncio.gather(
        insert_facts(sessions, k, {"n": 1}, None), insert_facts(sessions, k, {"n": 2}, None)
    )

    assert sorted([first[1], second[1]]) == [False, True]
    assert first[0].facts == second[0].facts  # both read the winner's row


async def test_a_summary_is_added_to_the_facts(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    k = key(await new_workspace(sessions))
    await insert_facts(sessions, k, FACTS, None)

    await set_summary_error(sessions, k, "provider_unavailable")
    failed = await get_profile(sessions, k)
    assert failed is not None and failed.summary is None
    assert failed.summary_error == "provider_unavailable"

    assert await set_summary(sessions, k, "A Python service.", "copilot", "gpt-5-mini")
    stored = await get_profile(sessions, k)
    assert stored is not None
    assert (stored.summary, stored.summary_provider, stored.summary_model) == (
        "A Python service.",
        "copilot",
        "gpt-5-mini",
    )
    assert stored.summary_error is None


async def test_a_summary_for_a_row_that_does_not_exist(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    k = key(await new_workspace(sessions))

    assert not await set_summary(sessions, k, "x", "claude", "m")
    assert not await set_summary_error(sessions, k, "x")


async def test_the_latest_profile_of_a_repo(sessions: async_sessionmaker[AsyncSession]) -> None:
    workspace_id = await new_workspace(sessions)
    assert await latest_profile(sessions, workspace_id, "acme/api") is None
    await insert_facts(sessions, key(workspace_id), FACTS, None)
    newer, _ = await insert_facts(sessions, key(workspace_id, sha="c" * 40), FACTS, None)

    latest = await latest_profile(sessions, workspace_id, "acme/api")

    assert latest == newer
    assert await latest_profile(sessions, workspace_id, "acme/other") is None


async def test_the_profile_at_a_commit_is_the_newest_version_s(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await insert_facts(sessions, key(workspace_id, version=1), {"v": 1}, None)
    await insert_facts(sessions, key(workspace_id, version=2), {"v": 2}, None)

    found = await profile_at(sessions, workspace_id, "acme/api", "a" * 40)

    assert found is not None and found.facts == {"v": 2}
    assert await profile_at(sessions, workspace_id, "acme/api", "b" * 40) is None
    assert await profile_at(sessions, await new_workspace(sessions), "acme/api", "a" * 40) is None
