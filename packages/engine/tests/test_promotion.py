"""The promotion rule of 9.9 against the shared cases (`schemas/fixtures/promotion-cases.json`)."""

import json
from pathlib import Path
from typing import Any, cast

import pytest

from agentic_engine.learning import MIN_COMPLETED, MIN_RUNS, MIN_UPS, Evidence, is_highly_rated

FIXTURE = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "promotion-cases.json"
DATA = cast(dict[str, Any], json.loads(FIXTURE.read_text(encoding="utf-8")))


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda c: c["name"])
def test_the_rule_gives_the_fixtures_answer(case: dict[str, Any]) -> None:
    assert is_highly_rated(Evidence(**case["evidence"])) == case["expect"]


def test_the_fixture_states_the_thresholds_the_code_uses() -> None:
    assert DATA["thresholds"] == {
        "min_runs": MIN_RUNS,
        "min_completed": MIN_COMPLETED,
        "min_ups": MIN_UPS,
    }
