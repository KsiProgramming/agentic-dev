"""17.1: the golden set in `evals/`: every case loads and its spec builds, ids are unique and
each template with cases has a fast one."""

import json
import re
from pathlib import Path
from typing import cast

import pytest

from agentic_engine.golden import GoldenCase
from agentic_engine.templates import get_template

EVALS = Path(__file__).resolve().parents[3] / "evals"
FILES = [
    f
    for f in sorted(EVALS.glob("*/cases/*.json"))
    if get_template(f.parent.parent.name) is not None
]
CASES = [GoldenCase.model_validate_json(f.read_text(encoding="utf-8")) for f in FILES]


def test_the_set_holds_the_six_cases() -> None:
    assert sorted(c.id for c in CASES) == [
        "audit-planted-all",
        "audit-planted-scanners",
        "audit-planted-security",
        "audit-sampleproject",
        "docs-gildedrose",
        "docs-sampleproject",
    ]
    assert sorted(c.id for c in CASES if "fast" in c.sets) == [
        "audit-planted-scanners",
        "audit-planted-security",
        "docs-sampleproject",
    ]


@pytest.mark.parametrize("file", FILES, ids=lambda f: f.stem)
def test_a_case_is_named_after_its_file_and_folder(file: Path) -> None:
    case = GoldenCase.model_validate_json(file.read_text(encoding="utf-8"))
    assert (case.id, case.template) == (file.stem, file.parent.parent.name)
    template = get_template(case.template)
    assert template is not None
    template.build_spec(case.parameters)


def test_each_template_with_cases_has_a_fast_one() -> None:
    assert {c.template for c in CASES if "fast" in c.sets} == {c.template for c in CASES}


def test_no_case_or_recording_holds_a_token() -> None:
    token = re.compile(r"gho_|ghu_|github_pat_|sk-ant")
    for path in EVALS.glob("*/*/*.json"):
        assert not token.search(path.read_text(encoding="utf-8")), path


def test_no_recording_holds_a_message() -> None:
    for path in EVALS.glob("*/recordings/*.json"):
        if get_template(path.parent.parent.name) is None:
            continue
        outcome = json.loads(path.read_text(encoding="utf-8"))["outcome"]
        for finding in cast("list[dict[str, object]]", outcome.get("findings") or []):
            assert "message" not in finding, path
