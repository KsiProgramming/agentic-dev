"""A golden evaluation's report (17.1), and what counts as a regression against a baseline."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agentic_engine.golden.judge import GoldenResult
from agentic_engine.golden.outcome import GoldenOutcome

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
    recorded_at: datetime
    commit: str | None = None
    provider: str | None = None
    model: str | None = None
    outcome: GoldenOutcome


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
    )


def regressions(report: GoldenReport, baseline: GoldenReport) -> list[str]:
    """One line per case that passed in `baseline` and now fails, scores lower, or is missing
    from `report` (it has no recording)."""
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
        elif (
            before.score is not None
            and after.score is not None
            and after.score < before.score - 1e-9
        ):
            found.append(f"{before.case}: score fell from {before.score:.2f} to {after.score:.2f}")
    return found
