"""The Architect command line (9.3): its arguments, the connection it picks and what it prints."""

from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_store import create_workspace
from agentic_worker.architect import ArchitectBase, ArchitectDraft, ArchitectRound
from agentic_worker.architect_draft import (
    parse_args,
    pick_connection,
    read_goal_file,
    summary_lines,
)

BASE = ["--workspace", str(uuid4()), "--repo", "a/b", "--out", "x.jsonl"]


def test_the_cli_takes_the_goal_inline_or_from_a_file_and_a_base() -> None:
    args = parse_args([*BASE, "--goal", "G", "--name", "Docs"])

    assert (args.provider, args.goal, args.goal_file, args.name) == ("copilot", "G", None, "Docs")
    args = parse_args([*BASE, "--goal-file", "g.md", "--workflow", "w", "--base-version", "2"])
    assert (args.workflow, args.base_version) == ("w", 2)


def test_the_cli_needs_a_goal_and_exactly_one_base() -> None:
    for argv in (
        [*BASE, "--name", "Docs"],  # no goal
        [*BASE, "--goal", "G"],  # no base
        [*BASE, "--goal", "G", "--name", "A", "--workflow", "w"],  # two bases
        [*BASE, "--goal", "G", "--name", "A", "--base-version", "1"],  # version without workflow
    ):
        with pytest.raises(SystemExit):
            parse_args(argv)


def test_a_markdown_goal_file_stands_for_the_goal(tmp_path: Path) -> None:
    args = parse_args([*BASE, "--goal-file-md", "spec.md", "--name", "Docs"])
    assert (args.goal, args.goal_file, str(args.goal_file_md)) == (None, None, "spec.md")
    both = parse_args([*BASE, "--goal-file-md", "spec.md", "--goal", "Build it", "--name", "Docs"])
    assert both.goal == "Build it"

    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    file = read_goal_file(spec)
    assert (file.name, file.source, file.text) == ("spec.md", "upload", "# Spec\n")


def test_a_goal_file_that_the_api_would_refuse_is_refused_here(tmp_path: Path) -> None:
    for name, content in (
        ("notes.txt", "x"),
        ("empty.md", "  \n"),
        ("big.md", "x" * (64 * 1024 + 1)),
    ):
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        with pytest.raises(SystemExit):
            read_goal_file(path)


def test_the_summary_prints_each_round_then_the_status() -> None:
    draft = ArchitectDraft(
        status="invalid",
        base=ArchitectBase(name="Docs"),
        rounds=[
            ArchitectRound(round=1, op_count=4, valid=False, issue_codes=["unknown_tool"]),
            ArchitectRound(
                round=2, op_count=4, valid=False, issue_codes=[], op_error_code="unknown_node"
            ),
        ],
    )

    lines = summary_lines(draft)

    assert lines[0] == "round 1: 4 ops, not valid, issues: unknown_tool"
    assert lines[1] == "round 2: 4 ops, not valid, op error: unknown_node"
    assert "status: invalid" in lines


def test_the_summary_prints_what_the_draft_is_based_on_and_the_estimate() -> None:
    estimate: dict[str, object] = {
        "agents": {"min": 2, "max": 5},
        "cost_usd": {"low": 0.4, "high": 0.9},
        "active_ms": {"low": 60_000, "high": 180_000},
        "basis": "past_runs",
        "runs_used": 7,
        "unpriced_nodes": [],
    }
    draft = ArchitectDraft(
        status="valid",
        base=ArchitectBase(name="Docs"),
        based_on={"template_id": "generate-docs", "parameters": {}},
        estimate=cast(Any, estimate),
    )

    lines = summary_lines(draft)

    assert "based on: generate-docs" in lines
    assert (
        "estimate: 2-5 agents, $0.40-$0.90 per run, 60s-180s active (basis: past_runs, 7 past runs)"
        in lines
    )
    unpriced = draft.model_copy(
        update={"estimate": {**estimate, "unpriced_nodes": ["a"]}, "based_on": None}
    )
    assert "based on: built from primitives" in summary_lines(unpriced)
    assert any("at least $0.40" in line for line in summary_lines(unpriced))
    failed = ArchitectDraft(
        status="valid", base=ArchitectBase(name="Docs"), estimate_error="estimate_failed"
    )
    assert "estimate: unavailable (estimate_failed)" in summary_lines(failed)


def test_the_summary_prints_each_nodes_rationale_under_the_rounds() -> None:
    inner = {"type": "agent", "id": "scan", "rationale": "Reads the repo first."}
    draft = ArchitectDraft(
        status="valid",
        base=ArchitectBase(name="Docs"),
        spec={  # pyright: ignore[reportArgumentType]
            "root": {
                "type": "sequence",
                "id": "main",
                "steps": [inner, {"type": "agent", "id": "old"}],
            }
        },
        rounds=[ArchitectRound(round=1, op_count=2, valid=True, issue_codes=[])],
    )

    lines = summary_lines(draft)

    assert lines[1:3] == ["why each node is there:", "  scan (agent): Reads the repo first."]
    assert not any("old" in line for line in lines)


@pytest.mark.integration
async def test_the_connection_is_the_only_usable_one_or_a_fixed_exit(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = (await create_workspace(sessions, f"cli-{uuid4().hex[:8]}")).id

    with pytest.raises(SystemExit, match="personal GitHub connection"):
        await pick_connection(sessions, workspace_id, None)
