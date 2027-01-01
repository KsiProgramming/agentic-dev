"""The history of a built-in template's recordings (17.4): `evals/<template>/history.json` holds
one entry per recording, each the figures of every case of the baseline at that time. It never
holds a finding, a path of the repo or a judge's reason."""

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from agentic_engine.golden.cases import GoldenCase
from agentic_engine.golden.figures import CaseRun, CaseRuns
from agentic_engine.golden.gate import UnmetFloor, unmet_floors
from agentic_engine.golden.judge import CaseStatus, GoldenResult
from agentic_engine.golden.report import GoldenReport

HISTORY_VERSION: Final = 1


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class HistoryCase(_Model):
    case: str
    case_hash: str = Field(description="Of the case as it was recorded (`golden_case_hash`).")
    workflow_hash: str | None = Field(
        default=None, description="Unset: not known, so never taken as the same workflow."
    )
    rubric_hash: str = Field(default="", description="Empty: not judged against a rubric.")
    recorded_at: datetime
    status: CaseStatus
    score: float | None = None
    judge: float | None = None
    trajectory: float | None = None
    cost_usd: float | None = None
    judge_cost_usd: float | None = None
    unmet: list[UnmetFloor] = Field(
        default_factory=list[UnmetFloor], description="The floors the run did not reach."
    )
    accepted: str | None = Field(
        default=None, description="Why a person accepted that the case got worse."
    )


class HistoryEntry(_Model):
    """One recording."""

    recorded_at: datetime
    commit: str | None = None
    provider: str | None = None
    model: str | None = None
    cases: list[HistoryCase]


class GoldenHistory(_Model):
    version: Literal[1] = HISTORY_VERSION
    template: str
    entries: list[HistoryEntry] = Field(
        default_factory=list[HistoryEntry], description="The oldest first."
    )


def golden_case_hash(case: GoldenCase) -> str:
    """Changes with anything that changes how a run of the case goes or is judged. A default
    written out does not count, so a new optional field leaves every entry comparable."""
    kept = case.model_dump(mode="json", exclude={"sets", "tags"}, exclude_defaults=True)
    text = json.dumps(kept, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def history_case(
    result: GoldenResult, *, case_hash: str, workflow_hash: str | None, recorded_at: datetime
) -> HistoryCase:
    verdict = result.verdict
    judge = verdict.score if verdict else None
    trajectory = result.trajectory.score if result.trajectory else None
    return HistoryCase(
        case=result.case,
        case_hash=case_hash,
        workflow_hash=workflow_hash,
        rubric_hash=verdict.rubric if verdict else "",
        recorded_at=recorded_at,
        status=result.status,
        score=result.score,
        judge=judge,
        trajectory=trajectory,
        unmet=unmet_floors(result.items, judge=judge, trajectory=trajectory),
        cost_usd=result.usage.cost_usd,
        judge_cost_usd=verdict.usage.cost_usd if verdict else None,
        accepted=result.accepted.reason if result.accepted else None,
    )


def case_runs(entry: HistoryEntry) -> list[CaseRuns]:
    """The entry as `version_figures` takes it: each case with its one recorded run."""
    return [
        CaseRuns(
            case=c.case,
            case_hash=c.case_hash,
            rubric_hash=c.rubric_hash,
            runs=[
                CaseRun(
                    status=c.status,
                    score=c.score,
                    judge=c.judge,
                    trajectory=c.trajectory,
                    cost_usd=c.cost_usd,
                    judge_cost_usd=c.judge_cost_usd,
                    unmet=c.unmet,
                )
            ],
        )
        for c in entry.cases
    ]


def same_workflow(before: HistoryEntry, after: HistoryEntry) -> bool:
    """Whether the cases the two entries share ran the same workflow. An unknown hash, or no
    shared case, says nothing."""
    earlier = {c.case: c.workflow_hash for c in before.cases}
    shared = [(earlier[c.case], c.workflow_hash) for c in after.cases if c.case in earlier]
    return bool(shared) and all(a is not None and a == b for a, b in shared)


def history_problems(history: GoldenHistory, baseline: GoldenReport) -> list[str]:
    """Where the last entry of `history` does not agree with `baseline`, one line each."""
    name = history.template
    if not history.entries:
        return [f"{name}: history.json has no entry"]
    last = history.entries[-1]
    problems: list[str] = []
    said = (last.recorded_at, last.commit, last.provider, last.model)
    if said != (baseline.generated_at, baseline.commit, baseline.provider, baseline.model):
        problems.append(f"{name}: history.json's last entry is not of the baseline's recording")
    here = {c.case: c for c in last.cases}
    results = {r.case: r for r in baseline.results}
    for case in sorted(set(here) ^ set(results)):
        problems.append(f"{case}: is in only one of history.json's last entry and baseline.json")
    for case in sorted(set(here) & set(results)):
        entry = here[case]
        expected = history_case(
            results[case],
            case_hash=entry.case_hash,
            workflow_hash=entry.workflow_hash,
            recorded_at=entry.recorded_at,
        )
        if differing := [f for f in _figures(entry) if _figures(entry)[f] != _figures(expected)[f]]:
            problems.append(
                f"{case}: history.json's last entry disagrees with baseline.json on "
                f"{', '.join(differing)}"
            )
    return problems


def _figures(case: HistoryCase) -> dict[str, object]:
    return case.model_dump(exclude={"case", "case_hash", "workflow_hash", "recorded_at"})


def changed_entries(earlier: Sequence[HistoryEntry], now: Sequence[HistoryEntry]) -> bool:
    """Whether an entry of `earlier` is gone or changed in `now`: history is only added to."""
    return list(now[: len(earlier)]) != list(earlier)
