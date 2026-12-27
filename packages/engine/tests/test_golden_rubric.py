"""The judge's rubric, its answer and which model is asked (17.2)."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from agentic_engine.golden.rubric import (
    Rubric,
    Verdict,
    choose_judge,
    parse_answer,
    vendor_of,
)

EVALS = Path(__file__).parents[3] / "evals"


def rubric(*ids: str) -> Rubric:
    return Rubric.model_validate(
        {
            "template": "generate-docs",
            "criteria": [
                {"id": i, "question": f"{i}?", "levels": ["none", "some", "most", "all"]}
                for i in ids
            ],
        }
    )


RUBRIC = rubric("accuracy", "coverage", "usefulness")


def answer(**levels: Any) -> str:
    return json.dumps({k: {"reason": f"because {k}", "level": v} for k, v in levels.items()})


GOOD = answer(accuracy=3, coverage=2, usefulness=1)


@pytest.mark.parametrize("template", ["generate-docs", "audit-codebase"])
def test_the_rubrics_of_the_golden_set_load(template: str) -> None:
    text = (EVALS / template / "rubric.json").read_text(encoding="utf-8")
    assert Rubric.model_validate_json(text).template == template


def test_a_rubric_needs_three_to_five_distinct_criteria_of_four_levels() -> None:
    with pytest.raises(ValidationError):
        rubric("a", "b")
    with pytest.raises(ValidationError):
        rubric("a", "b", "c", "d", "e", "f")
    with pytest.raises(ValidationError):
        rubric("a", "a", "b")
    data = RUBRIC.model_dump()
    data["criteria"][0]["levels"] = ["no", "yes"]
    with pytest.raises(ValidationError):
        Rubric.model_validate(data)


def test_any_word_of_a_rubric_changes_its_hash() -> None:
    data = RUBRIC.model_dump()
    data["criteria"][1]["levels"][2] = "most of it"
    assert Rubric.model_validate(data).hash != RUBRIC.hash
    assert rubric("accuracy", "coverage", "usefulness").hash == RUBRIC.hash


def test_the_answer_schema_names_every_criterion() -> None:
    schema: Any = RUBRIC.answer_schema()
    assert schema["required"] == ["accuracy", "coverage", "usefulness"]
    assert list(schema["properties"]["accuracy"]["properties"]) == ["reason", "level"]


def test_a_full_answer_is_read_fenced_or_not() -> None:
    for text in (GOOD, f"```json\n{GOOD}\n```"):
        levels, reasons = parse_answer(text, RUBRIC)
        assert levels == {"accuracy": 3, "coverage": 2, "usefulness": 1}
        assert reasons["coverage"] == "because coverage"


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("I think it is good.", "not JSON"),
        ("[1]", "not a JSON object"),
        (answer(accuracy=3, coverage=2), "no answer for usefulness"),
        (answer(accuracy=3, coverage=2, usefulness=1, style=3), "no criterion 'style'"),
        (GOOD[:-1] + ', "accuracy": {"reason": "again", "level": 0}}', "answered twice"),
        (answer(accuracy=4, coverage=2, usefulness=1), "level of accuracy"),
        (answer(accuracy=True, coverage=2, usefulness=1), "level of accuracy"),
        (answer(accuracy=1.5, coverage=2, usefulness=1), "level of accuracy"),
        (GOOD.replace("because coverage", " "), "coverage has no reason"),
    ],
)
def test_a_wrong_answer_is_refused(text: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        parse_answer(text, RUBRIC)


def test_the_score_is_the_mean_level_of_three() -> None:
    verdict = Verdict(rubric=RUBRIC.hash, levels={"accuracy": 3, "coverage": 2, "usefulness": 1})
    assert verdict.score == pytest.approx(2 / 3)
    assert Verdict(rubric=RUBRIC.hash, not_judged="no provider").score is None
    assert Verdict(rubric=RUBRIC.hash).score is None


@pytest.mark.parametrize(
    ("model", "vendor"),
    [
        ("claude-sonnet-5.5", "anthropic"),
        ("gemini-4-hydrogen", "google"),
        ("gpt-6-luna", "openai"),
        ("mai-code-2-flash", "microsoft"),
        ("zed-1", "zed"),
    ],
)
def test_a_model_s_vendor_is_read_from_its_name(model: str, vendor: str) -> None:
    assert vendor_of(model) == vendor


def test_the_judge_is_from_a_vendor_that_did_not_serve_the_run() -> None:
    judges = ("gemini-4-hydrogen", "claude-sonnet-5.5")
    assert choose_judge(judges, ["gpt-6-luna", "mai-code-2-flash"]) == (judges[0], False)
    assert choose_judge(judges, ["gemini-4-neon"]) == (judges[1], False)
    assert choose_judge(judges, ["gemini-4-neon", "claude-haiku-5.5"]) == (judges[0], True)
    assert choose_judge(judges, []) == (judges[0], False)
