"""The floors a case may set on the trajectory score and the judge's (17.2)."""

from typing import Any

import pytest

from agentic_engine.golden import GoldenCase, GoldenOutcome, GoldenReport, Trajectory, judge
from agentic_engine.golden.rubric import Verdict


def case(**floors: Any) -> GoldenCase:
    return GoldenCase.model_validate(
        {
            "id": "one",
            "template": "audit-codebase",
            "repo": "https://github.com/o/r",
            "sha": "a" * 40,
            "sets": ["full"],
            "expect": {"ends": "completed"},
            "budget_usd": 1,
            "timeout_s": 60,
            **floors,
        }
    )


# Waste 0.5 and gates 1: a trajectory score of 0.75.
RAN = GoldenOutcome(
    status="completed", trajectory=Trajectory(agents=1, tool_calls=4, wasted_calls=2)
)
# Levels 2, 2, 2: a judge's score of 2/3.
JUDGED = Verdict(rubric="r", levels={"a": 2, "b": 2, "c": 2})
NOT_JUDGED = Verdict(rubric="r", not_judged="no answer within 300 s")


def test_with_no_floor_the_scores_are_only_reported() -> None:
    result = judge(case(), RAN, verdict=NOT_JUDGED)
    assert result.status == "passed" and result.error is None
    assert result.trajectory is not None and result.trajectory.score == 0.75
    assert [i.check for i in result.items] == ["ends"]


@pytest.mark.parametrize(
    ("floors", "status"),
    [
        ({"min_trajectory": 0.75, "min_judge": 2 / 3}, "passed"),
        ({"min_trajectory": 0.76}, "failed"),
        ({"min_judge": 0.67}, "failed"),
    ],
)
def test_a_score_under_its_floor_fails_the_case(floors: dict[str, float], status: str) -> None:
    result = judge(case(**floors), RAN, verdict=JUDGED)
    assert result.status == status
    assert result.score == 1.0  # the output score is untouched
    assert all(i.kind == "required" for i in result.items)


@pytest.mark.parametrize(
    ("floors", "outcome", "why"),
    [
        ({"min_judge": 0.5}, RAN, "no answer within 300 s"),
        ({"min_trajectory": 0.5}, GoldenOutcome(status="completed"), "not counted"),
    ],
)
def test_a_floor_with_no_score_is_an_error_that_keeps_the_other_scores(
    floors: dict[str, float], outcome: GoldenOutcome, why: str
) -> None:
    result = judge(case(**floors), outcome, verdict=NOT_JUDGED)
    assert result.status == "error" and why in str(result.error)
    assert result.score == 1.0


def test_a_judge_s_floor_is_not_looked_at_when_no_judge_was_asked() -> None:
    result = judge(case(min_judge=0.9), RAN)
    assert result.status == "passed"
    assert result.unchecked == ["min_judge: no judge was asked"]


def test_a_17_1_report_still_loads() -> None:
    old = {
        "version": 1,
        "kind": "live",
        "generated_at": "2026-12-27T00:00:00Z",
        "set": "full",
        "passed": 1,
        "total": 1,
        "results": [{"case": "one", "template": "audit-codebase", "status": "passed", "score": 1}],
    }
    report = GoldenReport.model_validate(old)
    assert report.results[0].trajectory is None and report.results[0].verdict is None


def test_a_case_that_failed_anyway_stays_failed_without_the_floor_s_score() -> None:
    ran = GoldenOutcome(status="failed", trajectory=RAN.trajectory)
    result = judge(case(min_judge=0.5), ran, verdict=NOT_JUDGED)
    assert result.status == "failed" and result.error is None
    assert result.unchecked == ["min_judge 0.5 has no score: no answer within 300 s"]
