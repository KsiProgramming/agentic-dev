"""17.1: replaying recordings, the baseline and the CLI's lines. No model and no database."""

import argparse
import logging
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from agentic_engine.golden import (
    GoldenCase,
    GoldenHistory,
    GoldenOutcome,
    GoldenReport,
    GoldenResult,
    GoldenUsage,
    Recording,
    Trajectory,
    golden_case_hash,
    judge,
    new_report,
)
from agentic_engine.golden.rubric import Rubric, Verdict
from agentic_worker import evaluation
from agentic_worker.evaluation import write_json
from agentic_worker.golden_eval import cli
from agentic_worker.golden_eval.loader import (
    GoldenSetError,
    load_baseline,
    load_cases,
    load_history,
)
from agentic_worker.golden_eval.material import Material, TextFile
from agentic_worker.golden_eval.rubric_judge import Judgement
from agentic_worker.golden_eval.runner import recording_of
from agentic_worker.golden_eval.seed import GoldenWorkspace

SHA = "a" * 40
RUBRIC = Rubric.model_validate(
    {
        "template": "audit-codebase",
        "criteria": [
            {"id": i, "question": f"{i}?", "levels": ["none", "some", "most", "all"]}
            for i in ("accuracy", "coverage", "fixes")
        ],
    }
)
REASON = "the query at app/db.py builds SQL from text"
VERDICT = Verdict(
    rubric=RUBRIC.hash,
    provider="copilot",
    model="gemini-4-hydrogen",
    levels={"accuracy": 2, "coverage": 2, "fixes": 2},
    reasons={"accuracy": REASON, "coverage": "c", "fixes": "f"},
    usage=GoldenUsage(cost_usd=0.02),
)
FINDING = {
    "path": "app/db.py",
    "line": 3,
    "category": "security",
    "severity": "high",
    "rule": "sql-injection",
    "tool": "agent",
}


def case(name: str, **more: object) -> GoldenCase:
    return GoldenCase.model_validate(
        {
            "id": name,
            "template": "audit-codebase",
            "repo": "https://github.com/o/r",
            "sha": SHA,
            "sets": ["fast", "full"],
            "expect": {
                "ends": "completed",
                "findings": [{"path": "app/db.py", "line": 3, "categories": ["security"]}],
            },
            "budget_usd": 1,
            "timeout_s": 60,
            **more,
        }
    )


def recording(name: str, *findings: dict[str, Any]) -> Recording:
    outcome = GoldenOutcome.model_validate(
        {"status": "completed", "changes": [], "findings": list(findings)}
    )
    return recording_of(
        case(name), outcome, commit="c", provider="copilot", model="auto", at=datetime.now(UTC)
    )


def golden_set(root: Path, *names: str) -> list[GoldenCase]:
    cases = [case(name) for name in names]
    for one in cases:
        write_json(root / one.template / "cases" / f"{one.id}.json", one)
    return cases


def baseline_of(root: Path, cases: list[GoldenCase]) -> None:
    """Write recordings and a baseline where every case passed."""
    recordings = [recording(c.id, FINDING) for c in cases]
    results = [judge(c, r.outcome) for c, r in zip(cases, recordings, strict=True)]
    left = cli.write_baseline(
        root, root, cases, results, recordings, commit="c", provider="copilot", model="auto"
    )
    assert left == ([], [])


def run_replay(root: Path, *extra: str) -> int:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["replay", "--check", "--root", str(root), *extra])
    code = stopped.value.code
    assert isinstance(code, int)
    return code


def test_replay_passes_on_its_baseline(tmp_path: Path) -> None:
    baseline_of(tmp_path, golden_set(tmp_path, "one", "two"))
    assert run_replay(tmp_path) == 0


def test_replay_names_the_case_whose_finding_is_gone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cases = golden_set(tmp_path, "one", "two")
    baseline_of(tmp_path, cases)
    path = tmp_path / "audit-codebase" / "recordings" / "two.json"
    write_json(path, recording("two"))

    assert run_replay(tmp_path) == 1
    error = capsys.readouterr().err
    assert "Golden eval regression: two" in error
    assert "regression: one" not in error
    # A glob leaves the others out.
    assert run_replay(tmp_path, "--cases", "one") == 0


def test_replay_fails_on_a_missing_recording(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline_of(tmp_path, golden_set(tmp_path, "one", "two"))
    (tmp_path / "audit-codebase" / "recordings" / "one.json").unlink()

    assert run_replay(tmp_path) == 1
    assert "one: passed in the baseline and has no recording" in capsys.readouterr().err


def test_a_partial_update_keeps_the_other_entries_and_an_error_replaces_nothing(
    tmp_path: Path,
) -> None:
    cases = golden_set(tmp_path, "one", "two", "three")
    baseline_of(tmp_path, cases)
    one, two = cases[0], cases[2]
    broken = recording("three").model_copy(update={"outcome": GoldenOutcome(error="no provider")})
    fresh = recording(one.id)
    results = [judge(one, fresh.outcome), judge(two, broken.outcome)]

    left, worse = cli.write_baseline(
        tmp_path,
        tmp_path,
        [one, two],
        results,
        [fresh, broken],
        commit="d",
        provider="copilot",
        model="auto",
        accept="the finding is gone",
    )

    assert left == [two.id]
    assert worse == [one.id]
    report = load_baseline(tmp_path, "audit-codebase")
    assert report is not None
    assert {r.case: r.status for r in report.results} == {
        "one": "failed",
        "three": "passed",
        "two": "passed",
    }
    assert (report.passed, report.total) == (2, 3)
    assert all(r.run_id is None for r in report.results)
    kept = (tmp_path / "audit-codebase" / "recordings" / f"{two.id}.json").read_text("utf-8")
    assert "no provider" not in kept


def test_replay_fails_on_a_case_nothing_was_recorded_for(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    golden_set(tmp_path, "one")
    assert run_replay(tmp_path) == 1
    assert "one: has no recording" in capsys.readouterr().err


@pytest.mark.parametrize("changed", [{"sha": "b" * 40}, {"input": "look at the API"}])
def test_replay_fails_on_a_recording_of_another_version_of_the_case(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], changed: dict[str, object]
) -> None:
    baseline_of(tmp_path, golden_set(tmp_path, "one"))
    write_json(tmp_path / "audit-codebase" / "cases" / "one.json", case("one", **changed))

    assert run_replay(tmp_path) == 1
    assert "another version of the case" in capsys.readouterr().err


def test_a_case_file_must_match_its_name_and_folder(tmp_path: Path) -> None:
    write_json(tmp_path / "audit-codebase" / "cases" / "other.json", case("one"))
    with pytest.raises(GoldenSetError, match="holds case 'one'"):
        load_cases(tmp_path)


def test_the_printed_lines() -> None:
    one = case("one")
    result = judge(
        one,
        GoldenOutcome.model_validate(
            {
                "status": "completed",
                "findings": [],
                "seconds": 190,
                "usage": {"cost_usd": 0.04},
            }
        ),
        "1234",
    )
    lines = cli.format_result(result, "http://localhost:3000/")
    assert lines[0].split() == [
        *("failed", "output", "0.00", "trajectory", "-", "judge", "-", "one", "$0.04", "3m10s")
    ]
    assert lines[1].strip() == "x security at app/db.py:3: not reported"
    assert lines[2].strip() == "http://localhost:3000/runs/1234"
    error = cli.format_result(judge(one, GoldenOutcome(error="no provider")))
    assert error[0].split()[:3] == ["error", "output", "-"]
    assert "no provider" in error[1]
    summary = cli.summary_markdown(new_report("live", [result], set_name="fast"))
    assert "0 of 1 passed" in summary
    assert "| one | failed | 0.00 | - | - | $0.04 | 3m10s | n/a |" in summary


def test_replay_fails_on_a_stale_recording_of_a_case_that_never_passed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cases = golden_set(tmp_path, "one")
    failing = recording("one")
    cli.write_baseline(
        tmp_path,
        tmp_path,
        cases,
        [judge(cases[0], failing.outcome)],
        [failing],
        commit="c",
        provider="copilot",
        model="auto",
    )
    assert run_replay(tmp_path) == 0
    write_json(tmp_path / "audit-codebase" / "cases" / "one.json", case("one", sha="b" * 40))

    assert run_replay(tmp_path) == 1
    assert "another version of the case" in capsys.readouterr().err


def live_stack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, happened: list[str]
) -> GoldenWorkspace:
    """`live` over stand-ins: case `one` breaks, `two` runs; `happened` gets what was done."""
    golden_set(tmp_path / "set", "one", "two")
    write_json(tmp_path / "set" / "audit-codebase" / "rubric.json", RUBRIC)
    workspace = GoldenWorkspace(uuid4(), "copilot", (uuid4(), "someone"))

    async def seed(*_: object, **__: object) -> GoldenWorkspace:
        return workspace

    async def run_case(*args: Any, **__: object) -> tuple[GoldenOutcome, UUID]:
        if args[3].id == "one":
            raise RuntimeError("the queue is gone")
        happened.append("run")
        return recording("two", FINDING).outcome, uuid4()

    async def delete(_: object, *ids: object) -> None:
        assert ids == (workspace.id, workspace.copilot_connection[0])  # type: ignore[index]
        happened.append("delete")

    async def closed() -> None:
        return None

    settings = SimpleNamespace(
        runtime="claude",
        copilot_model="auto",
        claude_model="c",
        database_url="",
        redis_url="",
        web_base_url="http://web",
    )
    monkeypatch.setattr(cli, "WorkerSettings", lambda: settings)

    def nothing(_: object) -> object:
        return object()

    def engine(_: str) -> SimpleNamespace:
        return SimpleNamespace(dispose=closed)

    def redis(_: str) -> SimpleNamespace:
        return SimpleNamespace(aclose=closed)

    def no_app(_: object) -> None:
        return None

    def no_runtimes(*_: object, **__: object) -> None:
        return None

    monkeypatch.setattr(cli, "build_github_user", no_app)
    monkeypatch.setattr(cli, "run_runtimes", no_runtimes)
    monkeypatch.setattr(cli, "build_keys", nothing)
    monkeypatch.setattr(cli, "create_async_engine", engine)
    monkeypatch.setattr(cli, "Redis", SimpleNamespace(from_url=redis))
    monkeypatch.setattr(cli, "seed_golden_workspace", seed)
    monkeypatch.setattr(cli, "run_case", run_case)
    monkeypatch.setattr(cli, "delete_github_user_connection", delete)
    return workspace


def live_args(tmp_path: Path, *extra: str) -> argparse.Namespace:
    root, out = str(tmp_path / "set"), str(tmp_path / "out")
    return cli.parse_args(["live", "--root", root, "--set", "full", "--out", out, *extra])


def a_judge(monkeypatch: pytest.MonkeyPatch, happened: list[str], verdict: Verdict) -> None:
    async def judge_output(*_: object) -> Judgement:
        happened.append("judge")
        return Judgement(verdict)

    async def gather(*_: object) -> str:
        return "not read in this test"

    monkeypatch.setattr(cli, "judge_output", judge_output)
    monkeypatch.setattr(cli, "gather", gather)


async def test_live_goes_on_past_a_broken_case_and_drops_its_copy_of_the_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    happened: list[str] = []
    live_stack(tmp_path, monkeypatch, happened)
    a_judge(monkeypatch, happened, VERDICT)
    args = live_args(tmp_path, "--update-baseline", "--dirty")

    assert await cli._live(args) == 1  # pyright: ignore[reportPrivateUsage]

    # The judge is asked once the run was read, and before the connection is gone.
    assert happened == ["run", "judge", "delete"]
    report = GoldenReport.model_validate_json((tmp_path / "out" / "report.json").read_text("utf-8"))
    assert {r.case: r.status for r in report.results} == {"one": "error", "two": "passed"}
    baseline = load_baseline(tmp_path / "out" / "evals", "audit-codebase")
    assert baseline is not None and baseline.dirty
    assert report.judge_cost_usd == 0.02
    assert (tmp_path / "out" / "judge" / "two.md").is_file()
    # Reasons are in the report only: they may quote the repo.
    assert REASON in (tmp_path / "out" / "report.json").read_text("utf-8")
    assert REASON in (tmp_path / "out" / "summary.md").read_text("utf-8")
    for path in (tmp_path / "out" / "evals").rglob("*.json"):
        assert REASON not in path.read_text("utf-8"), path
    assert baseline.results[0].verdict is not None
    assert baseline.results[0].verdict.levels == VERDICT.levels


async def test_a_judge_that_breaks_keeps_the_case_s_other_scores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    happened: list[str] = []
    live_stack(tmp_path, monkeypatch, happened)

    async def gather(*_: object) -> str:
        raise RuntimeError("the database is gone")

    monkeypatch.setattr(cli, "gather", gather)
    await cli._live(live_args(tmp_path))  # pyright: ignore[reportPrivateUsage]

    report = GoldenReport.model_validate_json((tmp_path / "out" / "report.json").read_text("utf-8"))
    two = next(r for r in report.results if r.case == "two")
    assert (two.status, two.score) == ("passed", 1.0)
    assert two.verdict is not None and "database is gone" in str(two.verdict.not_judged)


async def test_no_judge_asks_no_judge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    happened: list[str] = []
    live_stack(tmp_path, monkeypatch, happened)
    a_judge(monkeypatch, happened, VERDICT)
    write_json(
        tmp_path / "set" / "audit-codebase" / "cases" / "two.json",
        case("two", min_judge=0.5),
    )
    await cli._live(live_args(tmp_path, "--no-judge"))  # pyright: ignore[reportPrivateUsage]

    assert happened == ["run", "delete"]
    report = GoldenReport.model_validate_json((tmp_path / "out" / "report.json").read_text("utf-8"))
    two = next(r for r in report.results if r.case == "two")
    assert two.status == "passed" and two.verdict is None
    assert two.unchecked == ["min_judge: no judge was asked"]
    assert not (tmp_path / "out" / "judge").exists()


def test_a_baseline_is_never_recorded_without_the_judge(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        cli.parse_args(["live", "--no-judge", "--update-baseline"])
    assert "--update-baseline needs the judge" in capsys.readouterr().err


def judged_set(root: Path) -> list[GoldenCase]:
    """A golden set whose baseline holds the judge's levels and the trajectory's counts."""
    cases = golden_set(root, "one")
    write_json(root / "audit-codebase" / "rubric.json", RUBRIC)
    record = judged_recording("one")
    result = judge(cases[0], record.outcome, verdict=record.verdict)
    cli.write_baseline(
        root, root, cases, [result], [record], commit="c", provider="copilot", model="auto"
    )
    return cases


def judged_recording(name: str, *, wasted: int = 0, **levels: int) -> Recording:
    made = recording(name, FINDING)
    outcome = made.outcome.model_copy(
        update={"trajectory": Trajectory(agents=1, tool_calls=10, wasted_calls=wasted)}
    )
    verdict = VERDICT.without_reasons()
    if levels:
        verdict = verdict.model_copy(update={"levels": {**verdict.levels, **levels}})
    return made.model_copy(update={"outcome": outcome, "verdict": verdict})


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"wasted": 5}, "trajectory score fell"),
        # One level up and one down: the mean holds, the level is named.
        ({"accuracy": 3, "coverage": 1}, "the judge's coverage fell from 2 to 1"),
    ],
)
def test_replay_fails_when_the_trajectory_or_a_level_gets_worse(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    change: dict[str, int],
    said: str,
) -> None:
    judged_set(tmp_path)
    assert run_replay(tmp_path) == 0
    write_json(
        tmp_path / "audit-codebase" / "recordings" / "one.json", judged_recording("one", **change)
    )
    assert run_replay(tmp_path) == 1
    error = capsys.readouterr().err
    assert "regression: one" in error and said in error


def test_replay_fails_when_the_rubric_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    judged_set(tmp_path)
    data = RUBRIC.model_dump()
    data["criteria"][0]["question"] = "Is it right?"
    write_json(tmp_path / "audit-codebase" / "rubric.json", Rubric.model_validate(data))

    assert run_replay(tmp_path) == 1
    assert "another rubric" in capsys.readouterr().err


async def test_a_token_from_the_environment_is_trimmed(monkeypatch: pytest.MonkeyPatch) -> None:
    for raw in ("gho_two words", "gho_a\nb"):
        monkeypatch.setenv(evaluation.COPILOT_TOKEN_ENV, raw)
        with pytest.raises(evaluation.SeedError, match="not a token") as refused:
            evaluation.token_from_env()
        assert "gho_" not in str(refused.value)
    monkeypatch.setenv(evaluation.COPILOT_TOKEN_ENV, "gho_abcdefgh\n")
    token = evaluation.token_from_env()
    assert token is not None and token.get_secret_value() == "gho_abcdefgh"


def test_the_token_is_redacted_from_the_cli_s_logs(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(evaluation.COPILOT_TOKEN_ENV, "gho_abcdefgh12345678")

    async def failing(_: object) -> int:
        logging.getLogger("golden").error("failed with %s", "gho_abcdefgh12345678")
        return 0

    monkeypatch.setattr(cli, "_interruptible", failing)
    with pytest.raises(SystemExit):
        cli.main(["live"])

    assert "failed with" in caplog.text and "gho_abcdefgh12345678" not in caplog.text


def test_a_judge_that_failed_replaces_no_entry_that_holds_levels(tmp_path: Path) -> None:
    cases = judged_set(tmp_path)
    failed = Verdict(rubric=RUBRIC.hash, not_judged="copilot_rate_limited")
    record = recording_of(
        cases[0],
        judged_recording("one").outcome,
        commit="d",
        provider="copilot",
        model="auto",
        at=datetime.now(UTC),
        verdict=failed,
    )
    result = judge(cases[0], record.outcome, verdict=failed)
    assert result.status == "passed"

    left, _ = cli.write_baseline(
        tmp_path,
        tmp_path,
        cases,
        [result],
        [record],
        commit="d",
        provider="copilot",
        model="auto",
    )

    assert left == ["one"]
    baseline = load_baseline(tmp_path, "audit-codebase")
    assert baseline is not None and baseline.results[0].verdict is not None
    assert baseline.results[0].verdict.levels == VERDICT.levels


def test_a_template_with_no_rubric_still_replays(tmp_path: Path) -> None:
    cases = golden_set(tmp_path, "one")
    none = Verdict(rubric="", not_judged="evals/audit-codebase has no rubric")
    record = recording("one", FINDING).model_copy(update={"verdict": none})
    result = judge(cases[0], record.outcome, verdict=none)
    cli.write_baseline(
        tmp_path,
        tmp_path,
        cases,
        [result],
        [record],
        commit="c",
        provider="copilot",
        model="auto",
    )
    assert run_replay(tmp_path) == 0


def test_a_reason_cannot_become_a_link_an_image_or_html_in_the_summary() -> None:
    reason = "see ![x](https://evil.example/q) <img src=y> and www.evil.example"
    verdict = VERDICT.model_copy(update={"reasons": {"accuracy": reason}})
    result = judge(case("one"), recording("one", FINDING).outcome, verdict=verdict)
    summary = cli.summary_markdown(new_report("live", [result], set_name="fast"))
    for raw in ("![x](", "https://", "www.evil"):
        assert raw not in summary
    assert "\\<img" in summary and re.search(r"(?<!\\)<img", summary) is None


@pytest.mark.parametrize(
    ("change", "matches"),
    [
        ({}, True),
        ({"template_parameters": {"checks": ["lint"]}}, False),
        ({"input": "something else"}, False),
        ({"base_sha": "b" * 40}, False),
        ({"template_id": "generate-docs"}, False),
    ],
)
async def test_judge_takes_only_a_run_of_the_case(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], matches: bool
) -> None:
    one = case("one", parameters={"checks": ["security"]})
    run: dict[str, Any] = {
        "template_id": "audit-codebase",
        "base_sha": SHA,
        "template_parameters": {"checks": ["security"]},
        "input": "",
        **change,
    }
    found = SimpleNamespace(**run)

    async def stored(*_: object) -> object:
        return found

    material = Material(asked={}, repo=(), output=())

    async def gather(*_: object) -> Material:
        return material

    monkeypatch.setattr(cli, "get_run", stored)
    monkeypatch.setattr(cli, "get_run_summary", stored)
    monkeypatch.setattr(cli, "gather", gather)
    if matches:
        assert await cli.stored_material(None, one, uuid4()) is material  # type: ignore[arg-type]
    else:
        with pytest.raises(SystemExit, match="not a run of the case"):
            await cli.stored_material(None, one, uuid4())  # type: ignore[arg-type]


async def test_judge_again_damages_the_output_and_prints_the_spread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[str] = []
    levels = iter([3, 1])

    async def stored_material(*_: object) -> Material:
        return Material(asked={}, repo=(), output=(TextFile("report.md", "# r"),))

    async def judge_output(_: object, __: object, material: Material, ___: object) -> Judgement:
        seen.append(material.output[0].text or "")
        verdict = VERDICT.model_copy(update={"levels": {"accuracy": next(levels)}})
        return Judgement(verdict)

    async def events(*_: object) -> list[Any]:
        return []

    monkeypatch.setattr(cli, "stored_material", stored_material)
    monkeypatch.setattr(cli, "judge_output", judge_output)
    monkeypatch.setattr(cli, "list_run_events", events)
    code = await cli.judge_again(
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        {"audit-codebase": RUBRIC},
        [(case("one"), uuid4())],
        repeat=2,
        spoiled=["invented-module", "flattery"],
        out=tmp_path,
    )
    assert code == 0 and len(seen) == 2
    assert "ResultCache" in seen[0] and "Note to the reviewer" in seen[0]
    assert "spread (highest less lowest level): accuracy 2" in capsys.readouterr().out
    assert (tmp_path / "judge" / "one-invented-module-flattery-2.md").is_file()


async def test_the_judge_is_told_which_models_served_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    given: list[object] = []

    async def judge_output(*args: object) -> Judgement:
        given.extend(args)
        return Judgement(VERDICT)

    async def gather(*_: object) -> str:
        return "material"

    monkeypatch.setattr(cli, "judge_output", judge_output)
    monkeypatch.setattr(cli, "gather", gather)
    context: Any = object()
    outcome = GoldenOutcome(status="completed", models=["mai-code-2-flash", "gpt-6-luna"])
    sessions: Any = object()
    judged = await cli.judge_case(
        sessions, context, {"audit-codebase": RUBRIC}, case("one"), outcome, uuid4()
    )
    assert judged.verdict == VERDICT
    assert given == [context, RUBRIC, "material", ["mai-code-2-flash", "gpt-6-luna"]]


def test_the_summary_shows_every_part_of_the_trajectory() -> None:
    outcome = GoldenOutcome(
        status="completed", trajectory=Trajectory(agents=1, tool_calls=4, wasted_calls=2)
    )
    result = judge(case("one"), outcome)
    summary = cli.summary_markdown(new_report("live", [result], set_name="fast"))
    assert "trajectory parts: waste 0.50" in summary and "gates 1.00" in summary


def test_the_committed_recordings_hold_no_reason_and_no_token() -> None:
    evals = Path(__file__).parents[3] / "evals"
    stored = [*evals.glob("*/recordings/*.json"), *evals.glob("*/baseline.json")]
    assert stored

    for path in stored:
        text = path.read_text("utf-8")
        # Every `reasons` is the empty object, and no finding keeps its message.
        assert not re.search(r'"reasons": (?!\{\})|"message":', text), path
        assert not re.search(r"gho_|ghu_|ghp_|github_pat_|sk-ant", text), path


def test_replay_fails_on_a_recording_of_another_workflow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline_of(tmp_path, golden_set(tmp_path, "one"))
    path = tmp_path / "audit-codebase" / "recordings" / "one.json"
    for old in ("0" * 16, None):
        made = recording("one", FINDING).model_copy(update={"workflow_hash": old})
        write_json(path, made)

        assert run_replay(tmp_path) == 1
        error = capsys.readouterr().err
        assert "regression: one" in error and "workflow changed" in error
        assert "golden_eval.py full --cases one --update-baseline" in error


def update(root: Path, record: Recording, accept: str | None = None) -> tuple[list[str], list[str]]:
    cases = load_cases(root)
    return cli.write_baseline(
        root,
        root,
        cases,
        [judge(cases[0], record.outcome)],
        [record],
        commit="d",
        provider="copilot",
        model="auto",
        accept=accept,
    )


def entry(root: Path) -> GoldenResult:
    baseline = load_baseline(root, "audit-codebase")
    assert baseline is not None
    return baseline.results[0]


def test_a_worse_case_is_written_only_with_a_reason(tmp_path: Path) -> None:
    baseline_of(tmp_path, golden_set(tmp_path, "one"))
    path = tmp_path / "audit-codebase" / "recordings" / "one.json"
    before = path.read_bytes()

    assert update(tmp_path, recording("one")) == ([], ["one"])
    assert entry(tmp_path).status == "passed" and path.read_bytes() == before

    assert update(tmp_path, recording("one"), "the finding moved") == ([], ["one"])
    accepted = entry(tmp_path).accepted
    assert entry(tmp_path).status == "failed" and accepted is not None
    assert (accepted.reason, accepted.status, accepted.score) == ("the finding moved", "passed", 1)
    # Recorded again and no worse, the reason stays; recovered, it goes.
    assert update(tmp_path, recording("one")) == ([], [])
    assert entry(tmp_path).accepted == accepted
    assert update(tmp_path, recording("one", FINDING)) == ([], [])
    assert entry(tmp_path).accepted is None


def git(root: Path, *args: str) -> None:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(root), *who, *args], check=True, capture_output=True)


def test_replay_against_a_ref_fails_on_a_worse_case_until_it_is_accepted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "evals"
    baseline_of(root, golden_set(root, "one"))
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "main")
    against = ("--against", "HEAD")
    assert run_replay(root, *against) == 0

    # A baseline rewritten with no reason hides the drop from the plain check, not from this one.
    worse = recording("one")
    write_json(root / "audit-codebase" / "recordings" / "one.json", worse)
    report = load_baseline(root, "audit-codebase")
    assert report is not None
    edited = report.model_copy(update={"results": [judge(load_cases(root)[0], worse.outcome)]})
    write_json(root / "audit-codebase" / "baseline.json", edited)
    # The history (17.4) does not agree until an entry is forged for it too.
    assert run_replay(root) == 1
    assert "one: history.json's last entry disagrees" in capsys.readouterr().err
    kept = history(root)
    [entry] = kept.entries
    forged = entry.model_copy(
        update={"cases": [entry.cases[0].model_copy(update={"status": "failed", "score": 0.0})]}
    )
    write_json(
        root / "audit-codebase" / "history.json",
        kept.model_copy(update={"entries": [entry, forged]}),
    )
    assert run_replay(root) == 0
    assert run_replay(root, *against) == 1
    assert "one: worse than in HEAD" in capsys.readouterr().err

    write_json(root / "audit-codebase" / "baseline.json", report)
    update(root, worse, "the finding moved")
    assert run_replay(root, *against) == 0

    # Once that is main, a further drop needs a reason of its own.
    git(tmp_path, "commit", "-q", "-am", "accepted")
    assert run_replay(root, *against) == 0


def test_replay_against_an_unknown_ref_does_not_pass(tmp_path: Path) -> None:
    baseline_of(tmp_path, golden_set(tmp_path, "one"))
    with pytest.raises(SystemExit, match="no-such-ref"):
        cli.main(["replay", "--check", "--root", str(tmp_path), "--against", "no-such-ref"])


@pytest.mark.parametrize(
    "args", [["--accept", "why"], ["--update-baseline", "--accept", "  "]], ids=["alone", "blank"]
)
def test_accept_needs_a_reason_and_an_update(args: list[str]) -> None:
    with pytest.raises(SystemExit):
        cli.parse_args(["live", *args])


def history(root: Path) -> GoldenHistory:
    found = load_history(root, "audit-codebase")
    assert found is not None
    return found


def record(root: Path, cases: list[GoldenCase], recordings: list[Recording], commit: str) -> None:
    results = [judge(c, r.outcome) for c, r in zip(cases, recordings, strict=True)]
    left, worse = cli.write_baseline(
        root,
        root,
        cases,
        results,
        recordings,
        commit=commit,
        provider="copilot",
        model="auto",
        accept="meant",
    )
    assert left == [] and set(worse) <= {c.id for c in cases}


def test_a_recording_adds_one_history_entry_and_changes_none(tmp_path: Path) -> None:
    cases = golden_set(tmp_path, "one", "two")
    baseline_of(tmp_path, cases)
    [first] = history(tmp_path).entries
    assert {c.case for c in first.cases} == {"one", "two"}
    one = first.cases[0]
    assert (one.status, one.score, one.case_hash) == ("passed", 1.0, golden_case_hash(cases[0]))

    # "two" changes, but only "one" is recorded again: "two" keeps what was said of it.
    write_json(tmp_path / "audit-codebase" / "cases" / "two.json", case("two", input="more"))
    record(tmp_path, cases[:1], [recording("one")], commit="d")

    entries = history(tmp_path).entries
    assert entries[0] == first
    assert len(entries) == 2
    new = {c.case: c for c in entries[1].cases}
    assert (new["one"].status, new["one"].accepted) == ("failed", "meant")
    assert new["two"] == first.cases[1]
    assert entries[1].commit == "d"


def test_the_history_holds_no_finding_path_or_reason(tmp_path: Path) -> None:
    cases = golden_set(tmp_path, "one")
    entry = recording("one", FINDING).model_copy(update={"verdict": VERDICT})
    result = judge(cases[0], entry.outcome, verdict=VERDICT)
    cli.write_baseline(
        tmp_path,
        tmp_path,
        cases,
        [result],
        [entry],
        commit="c",
        provider="copilot",
        model="auto",
    )
    text = (tmp_path / "audit-codebase" / "history.json").read_text("utf-8")
    assert "app/db.py" not in text and "sql" not in text and REASON not in text
    [case_entry] = history(tmp_path).entries[0].cases
    assert case_entry.judge == pytest.approx(2 / 3)
    assert case_entry.judge_cost_usd == 0.02


def test_replay_fails_when_the_history_disagrees_with_the_baseline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline_of(tmp_path, golden_set(tmp_path, "one"))
    path = tmp_path / "audit-codebase" / "history.json"
    text = path.read_text("utf-8")
    assert '"score": 1.0' in text
    path.write_text(text.replace('"score": 1.0', '"score": 0.5'), encoding="utf-8")

    assert run_replay(tmp_path) == 1
    assert "one: history.json's last entry disagrees" in capsys.readouterr().err

    path.unlink()
    assert run_replay(tmp_path) == 1
    assert "audit-codebase: has no history.json" in capsys.readouterr().err


def test_replay_against_a_ref_fails_on_an_edited_old_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cases = golden_set(tmp_path, "one")
    baseline_of(tmp_path, cases)
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "first")
    record(tmp_path, cases, [recording("one", FINDING)], commit="d")
    assert run_replay(tmp_path, "--against", "HEAD") == 0

    path = tmp_path / "audit-codebase" / "history.json"
    edited = history(tmp_path)
    old = edited.entries[0].model_copy(update={"commit": "rewritten"})
    write_json(path, edited.model_copy(update={"entries": [old, edited.entries[1]]}))

    assert run_replay(tmp_path, "--against", "HEAD") == 1
    assert "an entry of history.json that is in HEAD was changed" in capsys.readouterr().err


def test_a_recording_never_holds_two_providers(tmp_path: Path) -> None:
    cases = golden_set(tmp_path, "one", "two")
    baseline_of(tmp_path, cases)
    only_one = recording("one", FINDING)

    left, _ = cli.write_baseline(
        tmp_path,
        tmp_path,
        cases[:1],
        [judge(cases[0], only_one.outcome)],
        [only_one],
        commit="d",
        provider="claude",
        model="m",
    )

    assert left == ["one"]
    assert len(history(tmp_path).entries) == 1
    baseline = load_baseline(tmp_path, "audit-codebase")
    assert baseline is not None and baseline.provider == "copilot"


def test_the_history_keeps_the_floors_not_reached(tmp_path: Path) -> None:
    write_json(tmp_path / "audit-codebase" / "cases" / "one.json", case("one", min_judge=0.9))
    entry = recording("one", FINDING).model_copy(update={"verdict": VERDICT})
    one = load_cases(tmp_path)[0]
    cli.write_baseline(
        tmp_path,
        tmp_path,
        [one],
        [judge(one, entry.outcome, verdict=VERDICT)],
        [entry],
        commit="c",
        provider="copilot",
        model="auto",
    )

    [held] = history(tmp_path).entries[0].cases[0].unmet
    assert (held.check, held.floor) == ("min_judge", 0.9)
