"""17.4: a version's score and cost on its golden cases."""

import json
from pathlib import Path
from typing import Any

import pytest

from agentic_engine.golden import (
    CaseRun,
    CaseRuns,
    Score,
    UnmetFloor,
    comparable,
    decide,
    typical,
    version_figures,
)

FIXTURES: list[dict[str, Any]] = json.loads(
    (Path(__file__).parents[3] / "schemas" / "fixtures" / "eval-figures.json").read_text(
        encoding="utf-8"
    )
)


@pytest.mark.parametrize("row", FIXTURES, ids=[r["name"] for r in FIXTURES])
def test_figures(row: dict[str, Any]) -> None:
    figures = version_figures([CaseRuns.model_validate(c) for c in row["cases"]])

    for name, expected in row["expect"].items():
        found = getattr(figures, name)
        if isinstance(expected, float):
            assert found == pytest.approx(expected), name
        else:
            assert found == expected, name


def _run(status: str, score: float | None, **more: object) -> CaseRun:
    return CaseRun.model_validate({"status": status, "score": score, **more})


def test_a_case_takes_the_result_the_gate_takes() -> None:
    runs = [
        _run("passed", 1.0, judge=1.0, run_id="a"),
        _run(
            "failed",
            0.5,
            judge=0.4,
            run_id="b",
            unmet=[UnmetFloor(check="min_judge", floor=0.6, score=0.4)],
        ),
        _run("passed", 0.9, judge=0.8, run_id="c"),
    ]
    [case] = version_figures([CaseRuns(case="x", runs=runs)]).cases

    gate = typical([Score(status=r.status, score=r.score, run_id=r.run_id) for r in runs])
    assert gate is not None
    assert (case.status, case.score) == (gate.status, gate.score) == ("passed", 0.9)
    # The other scores are of that same run.
    assert case.judge == 0.8
    assert case.unmet == []
    assert [r.run_id for r in case.runs] == ["a", "b", "c"]


def _version(**hashes: str) -> list[CaseRuns]:
    return [
        CaseRuns(case=name, case_hash=value, rubric_hash="r1", runs=[_run("passed", 1.0)])
        for name, value in hashes.items()
    ]


def test_comparable() -> None:
    before = _version(a="1", b="2")

    assert comparable(before, _version(b="2", a="1")) == "same"
    assert comparable(before, _version(a="1", b="3")) == "cases_changed"
    assert comparable(before, _version(a="1")) == "cases_changed"
    assert comparable(before, _version(a="1", b="2", c="3")) == "cases_changed"
    other = [c.model_copy(update={"rubric_hash": "r2"}) for c in before]
    assert comparable(before, other) == "rubric_changed"


@pytest.mark.parametrize(
    "scores",
    [
        [0.5, 0.67, 1.0],  # two of three worse, by different amounts
        [1.0, 1.0],
        [0.5, 1.0, 1.0],
        [0.5, 0.5, 0.5],
    ],
)
def test_the_result_is_the_one_the_gate_shows_against_the_same_version_before(
    scores: list[float],
) -> None:
    before = Score(status="passed", score=1.0)
    runs = [_run("passed" if s == 1.0 else "failed", s) for s in scores]

    [case] = version_figures([CaseRuns(case="x", runs=runs, before=before)]).cases

    decision = decide(
        ["x"],
        {"x": before},
        {"x": [Score(status=r.status, score=r.score) for r in runs]},
    )
    shown = decision.cases[0].after
    assert shown is not None
    assert (case.status, case.score) == (shown.status, shown.score)
