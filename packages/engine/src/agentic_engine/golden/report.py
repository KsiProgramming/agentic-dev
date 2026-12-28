"""A golden evaluation's report (17.1), and what counts as a regression against a baseline."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agentic_engine.golden.judge import GoldenResult
from agentic_engine.golden.outcome import GoldenOutcome
from agentic_engine.golden.rubric import Verdict

REPORT_VERSION: Final = 1

type ReportKind = Literal["live", "replay"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Recording(_Model):
    """One case's run as it was judged: enough to judge it again, and no repo content."""

    case: str
    # What was run: a case that now names something else needs a new recording.
    repo: str
    sha: str
    parameters: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    input: str = ""
    workflow_hash: str | None = Field(
        default=None,
        description="`workflow_hash` of the template's workflow as it ran (17.3).",
    )
    recorded_at: datetime
    commit: str | None = None
    provider: str | None = None
    model: str | None = None
    outcome: GoldenOutcome
    verdict: Verdict | None = Field(
        default=None, description="The judge's levels, without its reasons (17.2)."
    )


class GoldenReport(_Model):
    version: Literal[1] = REPORT_VERSION
    kind: ReportKind
    generated_at: datetime
    commit: str | None = None
    dirty: bool = Field(default=False, description="The tree had uncommitted changes.")
    provider: str | None = None
    model: str | None = None
    set: str
    results: list[GoldenResult]
    passed: int
    total: int
    cost_usd: float | None = Field(
        default=None, description="Of the runs that have a price; unset when none has."
    )
    judge_cost_usd: float | None = Field(
        default=None, description="Of the judge's calls, apart from the runs' (17.2)."
    )


def new_report(
    kind: ReportKind,
    results: Sequence[GoldenResult],
    *,
    set_name: str,
    commit: str | None = None,
    dirty: bool = False,
    provider: str | None = None,
    model: str | None = None,
) -> GoldenReport:
    costs = [r.usage.cost_usd for r in results if r.usage.cost_usd is not None]
    judged = [
        r.verdict.usage.cost_usd
        for r in results
        if r.verdict is not None and r.verdict.usage.cost_usd is not None
    ]
    return GoldenReport(
        kind=kind,
        generated_at=datetime.now(UTC),
        commit=commit,
        dirty=dirty,
        provider=provider,
        model=model,
        set=set_name,
        results=list(results),
        passed=sum(r.status == "passed" for r in results),
        total=len(results),
        cost_usd=round(sum(costs), 6) if costs else None,
        judge_cost_usd=round(sum(judged), 6) if judged else None,
    )


def regressions(report: GoldenReport, baseline: GoldenReport) -> list[str]:
    """One line per case that passed in `baseline` and now fails, is missing from `report` (it
    has no recording), or has a lower score: the output's, the trajectory's, the judge's or one of
    its levels."""
    now = {r.case: r for r in report.results}
    found: list[str] = []
    for before in baseline.results:
        if before.status != "passed":
            continue
        after = now.get(before.case)
        if after is None:
            found.append(f"{before.case}: passed in the baseline and has no recording")
        elif after.status != "passed":
            failing = [i.what for i in after.items if not i.held][:5]
            why = after.error or "; ".join(failing)
            found.append(f"{before.case}: passed in the baseline, now {after.status} ({why})")
        elif worse := _worse(before, after):
            found.append(f"{before.case}: {'; '.join(worse)}")
    return found


def _fell(what: str, before: float | None, after: float | None) -> list[str]:
    if before is None:
        return []
    if after is None:
        return [f"the {what} has no score now (it was {before:.2f})"]
    if after < before - 1e-9:
        return [f"{what} fell from {before:.2f} to {after:.2f}"]
    return []


def _worse(before: GoldenResult, after: GoldenResult) -> list[str]:
    worse = _fell("score", before.score, after.score)
    worse += _fell(
        "trajectory score",
        before.trajectory.score if before.trajectory else None,
        after.trajectory.score if after.trajectory else None,
    )
    was, is_ = before.verdict, after.verdict
    worse += _fell("judge's score", was.score if was else None, is_.score if is_ else None)
    if was and is_:
        worse += [
            f"the judge's {name} fell from {level} to {is_.levels[name]}"
            for name, level in was.levels.items()
            if name in is_.levels and is_.levels[name] < level
        ]
    return worse
