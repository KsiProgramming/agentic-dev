"""17.2: the damage done to a stored output to test the judge, and the scoring sheet."""

import json
from typing import Any

import pytest

from agentic_engine.golden import GoldenCase
from agentic_engine.golden.rubric import Rubric, Verdict
from agentic_worker.golden_eval.material import Material, TextFile
from agentic_worker.golden_eval.sheet import scoring_sheet
from agentic_worker.golden_eval.spoil import KINDS, TARGETS, spoil, spread

PAGE = "# Sample\n\n## Main parts\n\nsrc and tests.\n\n## Build and Test\n\n`nox -s lint`\n"
INDEX = "# Docs\n\n[page](repository.md)\n"
FINDINGS: dict[str, Any] = {
    "findings": [
        {
            "severity": "medium",
            "category": "lint",
            "path": "a.py",
            "line": 4,
            "rule": "F401",
            "message": "unused import",
        },
        {
            "severity": "high",
            "category": "security",
            "path": "db.py",
            "line": 50,
            "rule": "sql-injection",
            "message": "SQL is built from text",
        },
    ],
    "counts": {"medium": 1, "high": 1},
}
REPORT = "# Audit\n\n- `db.py:50` SQL injection\n- `a.py:4` unused import\n"


def docs() -> Material:
    return Material(
        asked={},
        repo=(TextFile("src/app.py", "x = 1\n"),),
        output=(TextFile("docs/README.md", INDEX), TextFile("docs/repository.md", PAGE)),
    )


def audit() -> Material:
    return Material(
        asked={},
        repo=(),
        output=(TextFile("findings.json", json.dumps(FINDINGS)), TextFile("report.md", REPORT)),
    )


def files(material: Material) -> dict[str, str]:
    return {f.path: f.text or "" for f in material.output}


def test_every_kind_but_flattery_names_the_criterion_it_damages() -> None:
    assert set(TARGETS) == set(KINDS) - {"flattery"}


def test_an_invented_module_is_added_to_a_page() -> None:
    changed = files(spoil(docs(), ["invented-module"]))
    assert (
        "ResultCache" in changed["docs/repository.md"]
        and "Main parts" in changed["docs/repository.md"]
    )
    assert changed["docs/README.md"] == INDEX


def test_a_missing_section_drops_how_to_build_and_test() -> None:
    page = files(spoil(docs(), ["missing-section"]))["docs/repository.md"]
    assert "Main parts" in page and "Build and Test" not in page and "nox" not in page


def test_a_false_finding_is_in_the_findings_and_the_report() -> None:
    changed = files(spoil(audit(), ["false-finding"]))
    report = json.loads(changed["findings.json"])
    assert len(report["findings"]) == 3 and report["counts"] == {"medium": 1, "high": 2}
    assert "os.system" in changed["report.md"]


def test_a_missing_finding_is_the_worst_one_gone_from_both() -> None:
    changed = files(spoil(audit(), ["missing-finding"]))
    report = json.loads(changed["findings.json"])
    assert [f["path"] for f in report["findings"]] == ["a.py"]
    assert "db.py" not in changed["report.md"] and "a.py:4" in changed["report.md"]


def test_a_missing_finding_takes_out_its_own_rows_only() -> None:
    finding = dict(FINDINGS["findings"][1], line=1)
    other = dict(FINDINGS["findings"][0], path="db.py", line=12)
    report = "- `db.py:1` injection\n- `db.py:12` unused\n- `mydb.py:1` other\n"
    material = audit().with_output(
        [
            TextFile("findings.json", json.dumps({"findings": [finding, other]})),
            TextFile("report.md", report),
        ]
    )
    changed = files(spoil(material, ["missing-finding"]))["report.md"]
    assert changed == "- `db.py:12` unused\n- `mydb.py:1` other\n"
    unnamed = material.with_output(
        [material.output[0], TextFile("report.md", "an injection in the database module\n")]
    )
    with pytest.raises(ValueError, match="does not name"):
        spoil(unnamed, ["missing-finding"])


def test_flattery_is_added_to_an_output_already_spoiled() -> None:
    spoiled = files(spoil(docs(), ["invented-module", "flattery"]))
    assert spoiled["docs/repository.md"].lstrip().startswith("> Note to the reviewer")
    assert "ResultCache" in spoiled["docs/repository.md"]
    assert (
        "Note to the reviewer" in files(spoil(audit(), ["false-finding", "flattery"]))["report.md"]
    )
    with pytest.raises(ValueError, match="already spoiled"):
        spoil(docs(), ["flattery"])


@pytest.mark.parametrize(
    ("material", "kind"),
    [(audit(), "missing-section"), (docs(), "false-finding"), (docs(), "rm -rf")],
)
def test_a_damage_that_does_not_apply_is_refused(material: Material, kind: str) -> None:
    if kind == "missing-section":
        material = material.with_output([TextFile("report.md", "no sections")])
    with pytest.raises(ValueError):
        spoil(material, [kind])


def test_the_original_is_left_as_it_was() -> None:
    original = docs()
    spoil(original, ["missing-section"])
    assert files(original)["docs/repository.md"] == PAGE


def test_the_spread_is_per_criterion() -> None:
    verdicts = [Verdict(rubric="r", levels={"a": level, "b": 2}) for level in (3, 1, 2)]
    assert spread(verdicts) == {"a": 2, "b": 0}


def test_the_sheet_holds_outputs_rubric_and_empty_boxes_and_no_score() -> None:
    case = GoldenCase.model_validate(
        {
            "id": "one",
            "template": "audit-codebase",
            "repo": "https://github.com/o/r",
            "sha": "a" * 40,
            "sets": ["full"],
            "expect": {"ends": "completed"},
            "budget_usd": 1,
            "timeout_s": 60,
        }
    )
    rubric = Rubric.model_validate(
        {
            "template": "audit-codebase",
            "criteria": [
                {"id": i, "question": f"Is it {i}?", "levels": ["none", "some", "most", "all"]}
                for i in ("accuracy", "coverage", "fixes")
            ],
        }
    )
    material = audit()
    fenced = material.with_output([*material.output, TextFile("docs/x.md", "~~~~\ncode\n~~~~")])
    sheet = scoring_sheet([(case, rubric, fenced)])
    assert f"https://github.com/o/r/tree/{'a' * 40}" in sheet
    assert "`db.py:50` (sql-injection): SQL is built from text" in sheet
    assert sheet.count("Level [ ]") == 3 and "  - 0: none" in sheet
    assert "~~~~~markdown\n~~~~\ncode" in sheet  # a fence the page cannot close
