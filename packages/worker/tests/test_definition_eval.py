"""The recorded cases of definitions drafted from a file (15.5): replayed against today's checks,
and the gate that CI runs."""

from typing import Any

import pytest

from agentic_engine import definition_drafts
from agentic_tools.definitions import server
from agentic_worker.definition_eval import (
    Report,
    find_root,
    load_cases,
    main,
    regressions,
    run_replay,
)


def baseline() -> Report:
    return Report.model_validate_json((find_root() / "baseline.json").read_text("utf-8"))


async def test_every_case_is_recorded_and_passes_as_in_the_baseline() -> None:
    report = await run_replay(find_root())

    assert [c.id for c in report.cases] == [c.id for c in load_cases(find_root())]
    assert [c.failed for c in report.cases if not c.passed] == []
    assert regressions(report, baseline()) == []


async def test_a_broken_check_is_a_regression(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: Any) -> list[definition_drafts.DraftIssue]:
        return [
            definition_drafts.DraftIssue(item="skill", field="body", code="broken", message="x")
        ]

    monkeypatch.setattr(server, "check_skill", refuse)

    found = regressions(await run_replay(find_root()), baseline())

    assert [line.split(":")[0] for line in found] == ["adr-skill"]


def test_check_exits_zero_on_the_repos_set(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as done:
        main(["replay", "--check"])

    assert done.value.code == 0
    assert "cases pass" in capsys.readouterr().out
