"""The edit-share counting rule of 14.3 against the shared cases (`schemas/fixtures/edit-share-cases.json`)."""

import json
from pathlib import Path
from typing import Any, cast

import pytest

from agentic_engine.edit_share import count_file, count_gate, sum_counts
from agentic_engine.gate import FileChange, FileEdit
from agentic_engine.provenance_lines import MAX_RANGES, FileWhy, WhyRange, WhyRef

FIXTURE = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "edit-share-cases.json"
CASES = cast(list[dict[str, Any]], json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"])


def why_of(case: dict[str, Any]) -> FileWhy | None:
    if case.get("cap"):
        ranges = [WhyRange(start=1, end=1, last=WhyRef(kind="merge")) for _ in range(MAX_RANGES)]
        return FileWhy(ranges=ranges)
    if case["why"] is None:
        return None
    return FileWhy(
        ranges=[WhyRange(start=s, end=e, last=WhyRef(kind=k)) for s, e, k in case["why"]]
    )


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_case(case: dict[str, Any]) -> None:
    got = count_file(case["before"], case["after"], why_of(case), case["approved"])
    want = case["expect"]
    assert (got.attribution, got.agent, got.kept, got.edited, got.added) == (
        want["attribution"],
        want["agent"],
        want["kept"],
        want["edited"],
        want["added"],
    )
    assert (
        got.share == pytest.approx(want["share"])
        if want["share"] is not None
        else got.share is None
    )
    assert got.kept + got.edited == got.agent
    assert got.share is None or 0 <= got.share <= 1


def change(path: str, editable: bool = True, after: str | None = "a\nB\n") -> FileChange:
    return FileChange(
        node_id="build",
        path=path,
        status="modified",
        editable=editable,
        before="a\n" if editable else None,
        after=after if editable else None,
        why=FileWhy(ranges=[WhyRange(start=2, end=2, last=WhyRef(kind="call"))]),
    )


def test_gate_counts_editable_files_and_skips_the_rest() -> None:
    counts = count_gate(
        [change("a.txt"), change("b.png", editable=False)],
        [FileEdit(node_id="build", path="a.txt", content="a\nX\nnew\n")],
    )
    assert counts is not None
    assert (counts.gates, counts.gates_unedited, counts.files, counts.files_skipped) == (1, 0, 1, 1)
    assert (counts.agent, counts.kept, counts.edited, counts.added) == (1, 0, 1, 1)
    assert counts.share == 1


def test_unedited_gate_is_counted_at_zero() -> None:
    counts = count_gate([change("a.txt")], [])
    assert counts is not None
    assert (counts.gates_unedited, counts.share) == (1, 0)


def test_only_binary_files_count_nothing() -> None:
    assert count_gate([change("b.png", editable=False)], []) is None


def test_sum_counts() -> None:
    one = count_gate([change("a.txt")], [])
    two = count_gate([change("a.txt")], [FileEdit(node_id="build", path="a.txt", content="a\n")])
    assert one is not None and two is not None
    total = sum_counts([one, two])
    assert (total.gates, total.gates_unedited, total.agent, total.edited) == (2, 1, 2, 1)
    assert total.by_file == [] and total.share == 0.5
