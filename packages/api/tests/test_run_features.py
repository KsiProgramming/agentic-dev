"""A run with a features loop (13.10): `GET /runs/{id}` returns the latest grading, read from the
`features_checked` events, with the loop's pass cap and the workspace's limit; and a run with no
features loop returns none."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_engine.templates import LongBuildParams, build_long_build_spec
from agentic_sandbox import RepoSource
from agentic_store import RunEventRow, create_run

pytestmark = pytest.mark.integration

SPECS = Path(__file__).resolve().parents[2] / "engine" / "tests" / "fixtures" / "specs" / "valid"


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


async def new_run(sessions: async_sessionmaker[AsyncSession], spec: WorkflowSpec) -> UUID:
    return await create_run(
        sessions, spec, "Build a todo app.", RepoSource(url="https://github.com/acme/hello")
    )


def graded(pass_: int, states: list[str]) -> dict[str, Any]:
    return {
        "loop": "build",
        "pass": pass_,
        "smoke": {"status": "passed", "exit_code": 0, "reason": None, "output_tail": ""}
        if pass_
        else None,
        "named": "F-002",
        "passing": states.count("passing"),
        "total": len(states),
        "features": [
            {
                "id": f"F-{i:03d}",
                "title": f"Feature {i}",
                "state": state,
                "tests": [f"tests.test_app::test_f_{i:03d}_works"],
                "first_passed_at_pass": pass_ if state == "passing" else None,
            }
            for i, state in enumerate(states, 1)
        ],
    }


async def add_checks(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, *payloads: dict[str, Any]
) -> None:
    async with sessions.begin() as session:
        for seq, payload in enumerate(payloads, 1):
            session.add(
                RunEventRow(
                    run_id=run_id,
                    seq=seq,
                    type="features_checked",
                    node_id="build",
                    payload=payload,
                    created_at=datetime.now(UTC),
                )
            )


async def test_the_latest_grading_is_returned_with_the_cap_and_the_workspace_limit(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    run_id = await new_run(sessions, build_long_build_spec(LongBuildParams(max_passes=12)))
    await add_checks(
        sessions,
        run_id,
        graded(0, ["failing", "failing", "failing"]),
        graded(1, ["passing", "failing", "failing"]),
        graded(2, ["passing", "regressed", "stuck"]),
    )

    body = (await client.get(f"/runs/{run_id}")).json()

    features = body["features"]
    assert (features["loop"], features["passes_used"], features["passes_cap"]) == ("build", 2, 12)
    assert features["policy_cap"] == 100
    assert (features["total"], features["passing"]) == (3, 1)
    assert features["counts"] == {
        "passing": 1,
        "failing": 0,
        "regressed": 1,
        "stuck": 1,
        "not_checked": 0,
    }
    assert features["smoke"]["status"] == "passed"
    assert [f["state"] for f in features["features"]] == ["passing", "regressed", "stuck"]
    assert features["features"][0]["first_passed_at_pass"] == 2


async def test_a_features_run_has_none_before_its_baseline(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    run_id = await new_run(sessions, build_long_build_spec(LongBuildParams()))

    assert (await client.get(f"/runs/{run_id}")).json()["features"] is None


async def test_a_run_with_no_features_loop_has_none(
    client: AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    spec = parse_spec(json.loads((SPECS / "single-agent.json").read_text(encoding="utf-8")))
    run_id = await new_run(sessions, spec)

    assert (await client.get(f"/runs/{run_id}")).json()["features"] is None
