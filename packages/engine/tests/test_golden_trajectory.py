"""The trajectory score (17.2), from `schemas/fixtures/golden-trajectory.json`."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from agentic_engine.golden import GoldenUsage, Usual
from agentic_engine.golden.trajectory import Event, read_trajectory, score_trajectory

FIXTURE = Path(__file__).parents[3] / "schemas" / "fixtures" / "golden-trajectory.json"
SCENARIOS: list[dict[str, Any]] = json.loads(FIXTURE.read_text(encoding="utf-8"))["scenarios"]


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s["name"] for s in SCENARIOS])
def test_scenario(scenario: dict[str, Any]) -> None:
    events = cast("list[Event]", [SimpleNamespace(**e) for e in scenario["events"]])
    counts = read_trajectory(events, scenario["ends"])
    assert counts.model_dump() == scenario["counts"]

    usual = Usual.model_validate(scenario["usual"]) if scenario["usual"] else None
    usage = GoldenUsage(cost_usd=scenario["cost_usd"])
    scored = score_trajectory(counts, usual, usage, scenario["seconds"])
    assert scored.parts == pytest.approx(scenario["parts"])
    assert sorted(scored.left_out) == scenario["left_out"]
    assert all(scored.left_out.values())
    assert scored.score == pytest.approx(scenario["score"])
