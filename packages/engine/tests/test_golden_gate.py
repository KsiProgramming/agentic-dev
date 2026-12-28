"""The publishing gate's rule (17.3): every row of the fixture, and the cases of a team workflow."""

import json
from pathlib import Path
from typing import Any

import pytest

from agentic_engine.golden import (
    GoldenResult,
    JudgedItem,
    Score,
    Trajectory,
    TrajectoryScore,
    UnmetFloor,
    WorkflowCase,
    check_case,
    decide,
    next_step,
    typical,
)
from agentic_engine.golden.rubric import Rubric, Verdict
from agentic_engine.spec import GateNode, WorkflowInput, WorkflowSpec, iter_nodes
from agentic_engine.templates import get_template

FIXTURE = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "publish-gate.json"
ROWS = json.loads(FIXTURE.read_text(encoding="utf-8"))


def _score(raw: dict[str, Any] | None) -> Score | None:
    return None if raw is None else Score.model_validate(raw)


@pytest.mark.parametrize("row", ROWS, ids=[r["name"] for r in ROWS])
def test_the_gate_answers_as_the_fixture_says(row: dict[str, Any]) -> None:
    cases: list[str] = row["cases"]
    before = {k: _score(v) for k, v in row["before"].items()}
    after = {k: [Score.model_validate(s) for s in v] for k, v in row["after"].items()}
    comparing = bool(row["comparing"])

    decision = decide(cases, before, after, comparing=comparing)
    step = next_step(cases, before, after, comparing=comparing)

    assert decision.status == row["status"]
    assert {c.case: c.verdict for c in decision.cases} == row["verdicts"]
    assert (step.model_dump() if step else None) == row["next"]


def test_a_worse_case_shows_a_worse_run_beside_the_one_before() -> None:
    passed, failed = Score(status="passed", score=1.0), Score(status="failed", score=0.5)

    decision = decide(["a"], {"a": passed}, {"a": [failed, passed, failed]})

    (case,) = decision.named("worse")
    assert (case.before, case.after) == (passed, failed)


def test_the_bar_is_the_middle_run_and_not_the_unjudged_one() -> None:
    passed, failed = Score(status="passed", score=1.0), Score(status="failed", score=0.5)
    error = Score(status="error")

    assert typical([failed, passed, passed]) == passed
    assert typical([passed, failed]) == failed
    assert typical([error, passed]) == passed
    assert typical([error]) == error
    assert typical([]) is None


def _case(**more: object) -> WorkflowCase:
    return WorkflowCase.model_validate(
        {
            "id": "docs",
            "repo": "https://github.com/pypa/sampleproject",
            "sha": "a" * 40,
            "expect": {"ends": "completed"},
            "budget_usd": 1,
            "timeout_s": 60,
            **more,
        }
    )


def _spec(**changes: object) -> WorkflowSpec:
    template = get_template("generate-docs")
    assert template is not None
    spec = template.build_spec({})
    return spec.model_copy(update=changes)


def test_a_case_is_checked_against_the_version_it_runs_on() -> None:
    spec = _spec()
    gate = next(n.id for n in _gates(spec))

    assert check_case(_case(expect={"ends": gate}), spec, has_rubric=False) == []
    (gone,) = check_case(_case(expect={"ends": "no_such_gate"}), spec, has_rubric=False)
    assert "no_such_gate" in gone
    (evidence,) = check_case(
        _case(expect={"ends": "completed", "tests_pass": True}), spec, has_rubric=False
    )
    assert "tests_pass" in evidence
    (rubric,) = check_case(_case(min_judge=0.5), spec, has_rubric=False)
    assert "rubric" in rubric
    assert check_case(_case(min_judge=0.5), spec, has_rubric=True) == []


@pytest.mark.parametrize("kind", ["jira_issue", "spec_file"])
def test_an_input_a_case_cannot_give_is_refused(kind: str) -> None:
    spec = _spec(input=WorkflowInput(label="Ticket", kind=kind))  # pyright: ignore[reportArgumentType]

    (problem,) = check_case(_case(input="AC-1"), spec, has_rubric=False)

    assert "cannot give yet" in problem


def _gates(spec: WorkflowSpec) -> list[GateNode]:
    return [n for _, n in iter_nodes(spec.root) if isinstance(n, GateNode)]


def test_the_hash_of_a_case_follows_what_changes_its_result() -> None:
    case = _case()

    assert case.hash == _case(sealed=True, tags=["x"], sets=["full", "fast"]).hash
    assert case.hash != _case(input="Document it").hash
    assert case.hash != _case(judge_reads=["src/**"]).hash
    assert case.hash != _case(expect={"ends": "completed", "files": ["docs/a.md"]}).hash


def test_a_rubric_of_a_workflow_needs_no_template_and_old_hashes_stand() -> None:
    root = Path(__file__).resolve().parents[3]
    path = root / "evals" / "generate-docs" / "rubric.json"
    rubric = Rubric.model_validate_json(path.read_text(encoding="utf-8"))
    recording = next((root / "evals" / "generate-docs" / "recordings").glob("*.json"))
    recorded = json.loads(recording.read_text(encoding="utf-8"))["verdict"]["rubric"]

    assert rubric.hash == recorded
    Rubric.model_validate({"criteria": rubric.model_dump()["criteria"]})


def test_a_score_keeps_the_floors_the_run_did_not_reach() -> None:
    verdict = Verdict(rubric="r", levels={"a": 1, "b": 2})
    missed = JudgedItem(
        check="min_judge", what="min_judge: 0.6", kind="required", held=False, reason="low"
    )
    check = JudgedItem(check="files", what="README.md", kind="scored", held=False, reason="no")
    result = GoldenResult(
        case="c", template="t", status="failed", score=1.0, items=[check, missed], verdict=verdict
    )

    score = Score.of(result, "run")

    assert score.unmet == [UnmetFloor(check="min_judge", floor=0.6, score=0.5)]
    held = missed.model_copy(update={"held": True, "reason": ""})
    assert Score.of(result.model_copy(update={"items": [held]}), None).unmet == []
    # A result stored before the floors were kept still loads.
    assert Score.model_validate({"status": "failed", "score": 1.0}).unmet == []


def test_a_score_keeps_a_trajectory_floor_too() -> None:
    missed = JudgedItem(
        check="min_trajectory", what="min_trajectory: 0.9", kind="required", held=False, reason="x"
    )
    result = GoldenResult(
        case="c",
        template="t",
        status="failed",
        score=1.0,
        items=[missed],
        trajectory=TrajectoryScore(score=0.5, counts=Trajectory()),
    )

    assert Score.of(result, None).unmet == [
        UnmetFloor(check="min_trajectory", floor=0.9, score=0.5)
    ]
