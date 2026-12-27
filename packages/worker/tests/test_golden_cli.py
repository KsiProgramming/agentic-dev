"""17.1: replaying recordings, the baseline and the CLI's lines. No model and no database."""

import logging
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from agentic_engine.golden import (
    GoldenCase,
    GoldenOutcome,
    GoldenReport,
    Recording,
    judge,
    new_report,
)
from agentic_worker import evaluation
from agentic_worker.evaluation import write_json
from agentic_worker.golden_eval import cli
from agentic_worker.golden_eval.loader import GoldenSetError, load_baseline, load_cases
from agentic_worker.golden_eval.runner import recording_of
from agentic_worker.golden_eval.seed import GoldenWorkspace

SHA = "a" * 40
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
    assert lines[0].split() == ["failed", "0.00", "one", "$0.04", "3m10s"]
    assert lines[1].strip() == "x security at app/db.py:3: not reported"
    assert lines[2].strip() == "http://localhost:3000/runs/1234"
    error = cli.format_result(judge(one, GoldenOutcome(error="no provider")))
    assert error[0].split()[:3] == ["error", "-", "one"]
    assert "no provider" in error[1]
    summary = cli.summary_markdown(new_report("live", [result], set_name="fast"))
    assert "0 of 1 passed" in summary and "| one | failed | 0.00 | $0.04 | 3m10s |" in summary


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


async def test_live_goes_on_past_a_broken_case_and_drops_its_copy_of_the_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    golden_set(tmp_path / "set", "one", "two")
    workspace = GoldenWorkspace(uuid4(), "copilot", (uuid4(), "someone"))
    deleted: list[tuple[object, ...]] = []

    async def seed(*_: object, **__: object) -> GoldenWorkspace:
        return workspace

    async def run_case(*args: Any, **__: object) -> tuple[GoldenOutcome, UUID]:
        if args[3].id == "one":
            raise RuntimeError("the queue is gone")
        return recording("two", FINDING).outcome, uuid4()

    async def delete(_: object, *ids: object) -> None:
        deleted.append(ids)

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

    monkeypatch.setattr(cli, "build_keys", nothing)
    monkeypatch.setattr(cli, "create_async_engine", engine)
    monkeypatch.setattr(cli, "Redis", SimpleNamespace(from_url=redis))
    monkeypatch.setattr(cli, "seed_golden_workspace", seed)
    monkeypatch.setattr(cli, "run_case", run_case)
    monkeypatch.setattr(cli, "delete_github_user_connection", delete)
    root, out = str(tmp_path / "set"), str(tmp_path / "out")
    args = cli.parse_args(
        ["live", "--root", root, "--set", "full", "--out", out, "--update-baseline", "--dirty"]
    )

    assert await cli._live(args) == 1  # pyright: ignore[reportPrivateUsage]

    assert deleted == [(workspace.id, workspace.copilot_connection[0])]  # type: ignore[index]
    report = GoldenReport.model_validate_json((tmp_path / "out" / "report.json").read_text("utf-8"))
    assert {r.case: r.status for r in report.results} == {"one": "error", "two": "passed"}
    baseline = load_baseline(tmp_path / "out" / "evals", "audit-codebase")
    assert baseline is not None and baseline.dirty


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
