"""A goal file's outline and the citation check of a draft (9.11), over the shared fixture
`schemas/fixtures/goal-file-outline.json` (the web runs the same cases)."""

import json
from pathlib import Path
from typing import Any, cast

import pytest

from agentic_engine.architect_goal_file import (
    MAX_TITLE,
    citation_issues,
    citations,
    outline,
    outline_hint,
)

FIXTURE = cast(
    dict[str, Any],
    json.loads(
        (
            Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "goal-file-outline.json"
        ).read_text(encoding="utf-8")
    ),
)


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda c: c["name"])
def test_the_outline_matches_the_fixture(case: dict[str, Any]) -> None:
    assert [s.as_dict() for s in outline(case["text"], case["file"])] == case["outline"]


@pytest.mark.parametrize("case", FIXTURE["citations"], ids=lambda c: c["rationale"][:20])
def test_the_citations_of_a_rationale(case: dict[str, Any]) -> None:
    assert citations(case["rationale"]) == case["cited"]


def test_a_title_is_cut_and_a_file_without_headings_is_one_section() -> None:
    assert len(outline("# " + "x" * 500)[0].title) == MAX_TITLE
    only = outline("no heading here", "spec.md")
    assert [(s.id, s.title) for s in only] == [("§1", "spec.md")]


def _spec() -> dict[str, object]:
    return {
        "root": {
            "type": "sequence",
            "id": "main",
            "rationale": "§1: the whole flow",
            "steps": [
                {"type": "agent", "id": "a", "rationale": "Reads the repo."},
                {"type": "agent", "id": "b", "rationale": "§9: not in the file"},
                {"type": "agent", "id": "c"},
                {"type": "agent", "id": "d", "rationale": "§1.1 and §2"},
            ],
        }
    }


def test_citation_issues_name_the_node_and_the_outline() -> None:
    sections = outline("# One\n\n## Two\n\n# Three\n")
    issues = citation_issues(_spec(), {"main", "a", "b", "c", "d"}, sections)
    assert [(i.code, i.node_id) for i in issues] == [
        ("missing_citation", "a"),
        ("unknown_section", "b"),
    ]
    # `c` has no rationale at all: that is `missing_rationale`'s, not this check's.
    assert "§1.1 Two" in issues[0].message and "\n" not in issues[0].message
    assert "§2 Three" in issues[1].message
    assert "§2.1, §3:" in issues[0].message  # the format, with an example


def test_only_the_nodes_asked_for_are_checked() -> None:
    sections = outline("# One\n\n## Two\n\n# Three\n")
    assert citation_issues(_spec(), {"d"}, sections) == []
    assert citation_issues(_spec(), set(), sections) == []


def test_the_outline_hint_is_cut() -> None:
    sections = outline("\n".join(f"# Section {i} " + "t" * 80 for i in range(30)))
    hint = outline_hint(sections)
    assert "and 18 more" in hint and len(hint) < 900 and "\n" not in hint


# --- the evaluation's `cites` check and `goal_file` (9.11, over 9.10's cases) ---------------------


def _case(**more: Any) -> dict[str, Any]:
    return {
        "id": "file-case",
        "goal": "Plan it.",
        "repo": "acme/api",
        "profile": "api",
        "base": {"name": "Flow"},
        **more,
    }


def test_a_case_names_a_goal_file_and_cites_needs_one() -> None:
    from agentic_engine.architect_eval import ArchitectEvalCase

    case = ArchitectEvalCase.model_validate(
        _case(goal_file="spec.md", expect={"cites": True, "valid": True})
    )
    assert case.goal_file == "spec.md" and case.expect.cites is True
    with pytest.raises(ValueError, match="goal_file"):
        ArchitectEvalCase.model_validate(_case(expect={"cites": True}))
    with pytest.raises(ValueError):
        ArchitectEvalCase.model_validate(_case(goal_file="../spec.md"))


def test_cites_holds_when_every_explained_node_cites_a_real_section() -> None:
    from agentic_engine.architect_eval import Expect, check_expectations

    sections = outline("# One\n\n## Two\n")
    good = {"spec_version": "0", "id": "f", "name": "F", "root": _root("§1.1: why", "§1: why")}
    bad = {"spec_version": "0", "id": "f", "name": "F", "root": _root("why", "§1: why")}
    unknown = {"spec_version": "0", "id": "f", "name": "F", "root": _root("§9: why", "§1: why")}

    def cites(spec: dict[str, Any] | None, outline_: Any = sections) -> bool:
        return check_expectations(
            Expect(cites=True),
            status="valid",
            rounds=1,
            spec=spec,
            template=None,
            goal_outline=outline_,
        )["cites"]

    assert cites(good) is True
    assert cites(bad) is False and cites(unknown) is False
    assert cites(None) is False and cites(good, None) is False


def _root(first: str, second: str) -> dict[str, Any]:
    return {
        "type": "sequence",
        "id": "main",
        "steps": [
            {"type": "agent", "id": "a", "role": "A", "instructions": "Do.", "rationale": first},
            {"type": "agent", "id": "b", "role": "B", "instructions": "Do.", "rationale": second},
        ],
    }
