"""17.1: judging an outcome against a golden case. The scenarios are in
`schemas/fixtures/golden-judge.json`."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from agentic_engine.golden import (
    GoldenCase,
    GoldenOutcome,
    GoldenReport,
    GoldenResult,
    judge,
    new_report,
    read_page,
    regressions,
)

FIXTURE = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "golden-judge.json"
SCENARIOS: list[dict[str, Any]] = json.loads(FIXTURE.read_text(encoding="utf-8"))["scenarios"]
CHECKS = {
    "ends",
    "only_changes",
    "unchanged",
    "findings",
    "no_findings",
    "files",
    "docs",
    "tests_pass",
}


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s["name"])
def test_a_scenario(scenario: dict[str, Any]) -> None:
    case = GoldenCase.model_validate(scenario["case"])
    result = judge(case, GoldenOutcome.model_validate(scenario["outcome"]))

    assert result.status == scenario["status"]
    assert result.score == pytest.approx(scenario["score"])
    assert [i.what for i in result.items if not i.held] == scenario["failing"]
    assert all(i.reason for i in result.items if not i.held)


def test_the_fixture_holds_and_breaks_every_check() -> None:
    seen: dict[bool, set[str]] = {True: set(), False: set()}
    for scenario in SCENARIOS:
        case = GoldenCase.model_validate(scenario["case"])
        for item in judge(case, GoldenOutcome.model_validate(scenario["outcome"])).items:
            seen[item.held].add(item.check)
    assert seen[True] == CHECKS
    assert seen[False] == CHECKS


def case(**more: Any) -> dict[str, Any]:
    return {**SCENARIOS[0]["case"], "template": "audit-codebase", **more}


@pytest.mark.parametrize(
    ("more", "why"),
    [
        ({"sets": ["fast"]}, "the full set"),
        ({"sets": []}, "at least 1"),
        ({"sha": "main"}, "pattern"),
        ({"template": "nope"}, "unknown template"),
        ({"parameters": {"checks": ["spelling"]}}, "checks"),
        ({"parameters": {"nope": 1}}, "nope"),
        ({"expect": {"ends": "approve"}}, "nor a gate"),
        ({"expect": {"ends": "completed", "tests_pass": True}}, "evidence pack"),
        (
            {
                "template": "generate-docs",
                "expect": {"ends": "approve", "tests_pass": True},
            },
            "evidence pack",
        ),
        ({"expect": {}}, "ends"),
        ({"expect": {"ends": "completed", "only_changes": ["/abs"]}}, "absolute"),
        ({"repo": "git@github.com:a/b.git"}, "pattern"),
        ({"surprise": 1}, "Extra inputs"),
    ],
)
def test_a_wrong_case_is_refused(more: dict[str, Any], why: str) -> None:
    with pytest.raises(ValidationError, match=why):
        GoldenCase.model_validate(case(**more))


def test_tests_pass_is_allowed_where_the_gate_has_evidence() -> None:
    GoldenCase.model_validate(
        case(
            template="plan-build-review",
            parameters={"checks": True},
            expect={"ends": "approve_pr", "tests_pass": True},
        )
    )


def report(**by_case: float | None) -> GoldenReport:
    """A report where each case scored the given share; `None` marks an error."""
    results: list[GoldenResult] = []
    for name, score in by_case.items():
        one = GoldenCase.model_validate(
            case(id=name, min_score=0.5, expect={"ends": "completed", "files": ["a", "b"]})
        )
        if score is None:
            outcome = GoldenOutcome(error="no provider")
        else:
            changes = [{"path": p, "status": "added"} for p in ["a", "b"][: int(score * 2)]]
            outcome = GoldenOutcome.model_validate({"status": "completed", "changes": changes})
        results.append(judge(one, outcome))
    return new_report("replay", results, set_name="full")


def test_a_regression_is_a_case_that_passed_and_now_does_not_or_scores_lower() -> None:
    baseline = report(same=1.0, lower=1.0, failing=1.0, gone=1.0, broken=1.0, wasfailing=0.0)
    now = report(same=1.0, lower=0.5, failing=0.0, broken=None, wasfailing=0.0, extra=0.0)

    found = regressions(now, baseline)

    assert [line.split(":")[0] for line in found] == ["lower", "failing", "gone", "broken"]
    assert "from 1.00 to 0.50" in found[0]
    assert "no recording" in found[2]
    assert regressions(baseline, baseline) == []


def test_a_report_counts_passes_and_only_priced_cost() -> None:
    made = report(a=1.0, b=None)
    assert (made.passed, made.total, made.cost_usd) == (1, 2, None)


FILES = ["README.md", "src/sample/__init__.py", "src/sample/simple.py", "tests/test_simple.py"]
PAGE = """<!-- module: . -->
# sample

See [the readme](../README.md), [the tests](../tests/), [gone](gone.md), [a site](https://x.dev),
[here](#usage) and ![an image](missing.png).

It lives in `src/sample/simple.py`, `sample/__init__.py`, `simple.py` and `src/nope.py`.
Run `pytest tests/test_simple.py`, `pip install .`, `example.com`, `@scope/pkg` or `Simple.add`.

```bash
cat `not/in/prose.py`
```
"""


def test_a_page_s_links_and_cited_paths_are_read() -> None:
    page = read_page("docs/repository.md", PAGE, FILES, ["docs/repository.md"])

    assert {link.target: link.resolves for link in page.links} == {
        "../README.md": True,
        "../tests/": True,
        "gone.md": False,
    }
    assert {c.path: c.exists for c in page.cited} == {
        "src/sample/simple.py": True,
        "sample/__init__.py": True,
        "simple.py": True,
        "src/nope.py": False,
    }


def test_a_path_may_be_relative_to_the_page_s_module() -> None:
    text = "<!-- module: src/sample -->\n`simple.py` and `./__init__.py`"
    page = read_page("docs/src-sample.md", text, FILES, [])
    assert [c.exists for c in page.cited] == [True, True]


def test_code_that_only_looks_like_a_path_is_not_cited() -> None:
    text = (
        "`application/json` `read/write` `origin/main` `ubuntu/latest` "
        "`src/gone` `src/gone.py:12` `nowhere/at/all.py`"
    )
    page = read_page("docs/README.md", text, ["src/app.py"], [])
    # A folder of the repo, or a known file extension, makes a token a path; a line number is not
    # part of it.
    assert {c.path: c.exists for c in page.cited} == {
        "src/gone": False,
        "src/gone.py": False,
        "nowhere/at/all.py": False,
    }
