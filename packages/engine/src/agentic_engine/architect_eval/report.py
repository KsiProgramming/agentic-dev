"""The report of an Architect evaluation (9.10): per-case results and the metrics.

`kind` says where the numbers come from: `live` (a real provider drafted every case), `replay`
(recorded batches fed to today's code, no model) or `stored` (a workspace's own drafts and runs,
`report --workspace`). `evals/architect/baseline.json` is the committed report of the last live run.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agentic_engine.architect_eval.cases import ArchitectEvalCase, check_expectations
from agentic_engine.architect_eval.metrics import (
    CaseChecks,
    DraftRecord,
    EditDistance,
    Metric,
    RoundsToValid,
    RunOutcome,
    TurnDecision,
    changes_accepted_share,
    cost_vs_template,
    draft_cost,
    draft_seconds,
    edit_distance,
    expectation_pass_rate,
    first_time_valid,
    rounds_to_valid,
    status_shares,
    success_rate,
    template_hit_rate,
)
from agentic_engine.architect_goal_file import Section

REPORT_VERSION: Final = 1


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaseResult(_Model):
    """How one case went."""

    id: str
    status: str
    rounds: int
    first_time_valid: bool
    expect: dict[str, bool] = Field(default_factory=dict[str, bool])
    """Each expectation the case names, and whether it held."""
    based_on: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0

    @property
    def passed(self) -> bool:
        return all(self.expect.values())


class ReportMetrics(_Model):
    """Every figure has its `n`; one with no data is `null`. The last four come from stored runs
    (`kind` `stored`) and are absent from the report of a set."""

    first_time_valid: Metric = Metric()
    rounds_to_valid: RoundsToValid = RoundsToValid()
    status_shares: dict[str, Metric] = Field(default_factory=dict[str, Metric])
    expectation_pass_rate: Metric | None = None
    template_hit_rate: Metric | None = None
    draft_cost_usd: Metric = Metric()
    draft_seconds: Metric = Metric()
    changes_accepted_share: Metric | None = None
    edit_distance: EditDistance | None = None
    success_rate: Metric | None = None
    cost_vs_template: Metric | None = None


class ArchitectEvalReport(_Model):
    """The report of one evaluation."""

    version: Literal[1] = 1
    kind: Literal["live", "replay", "stored"]
    generated_at: datetime
    commit: str | None = None
    provider: str | None = None
    model: str | None = None
    cases: list[CaseResult] = Field(default_factory=list[CaseResult])
    metrics: ReportMetrics = ReportMetrics()


def case_result(
    case: ArchitectEvalCase,
    *,
    status: str,
    rounds: int,
    valid_round: int | None,
    spec: Mapping[str, JsonValue] | None,
    template: str | None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
    seconds: float = 0.0,
    goal_outline: list[Section] | None = None,
) -> CaseResult:
    """The result of `case` for a draft that ended `status` (`valid_round` is the round that was
    valid, if any), with its final `spec`; `goal_outline` is its goal file's outline (9.11)."""
    return CaseResult(
        id=case.id,
        status=status,
        rounds=rounds,
        first_time_valid=status == "valid" and valid_round == 1,
        expect=check_expectations(
            case.expect,
            status=status,
            rounds=rounds,
            spec=spec,
            template=template,
            goal_outline=goal_outline,
        ),
        based_on=template,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
        seconds=seconds,
    )


def set_metrics(results: Sequence[CaseResult]) -> ReportMetrics:
    """The metrics of a set's results. A case's `template` check counts for the hit rate only when
    the case names a template (it is then in the result's `expect`)."""
    drafts = [
        DraftRecord(
            status=r.status,
            rounds=r.rounds,
            template=r.based_on,
            cost_usd=r.cost_usd,
            seconds=r.seconds,
        )
        for r in results
    ]
    checks = [CaseChecks(r.expect) for r in results]
    return ReportMetrics(
        first_time_valid=first_time_valid(drafts),
        rounds_to_valid=rounds_to_valid(drafts),
        status_shares=status_shares(drafts),
        expectation_pass_rate=expectation_pass_rate(checks),
        template_hit_rate=template_hit_rate(checks),
        draft_cost_usd=draft_cost(drafts),
        draft_seconds=draft_seconds(drafts),
    )


def stored_metrics(
    drafts: Sequence[DraftRecord],
    decisions: Sequence[TurnDecision],
    outcomes: Sequence[RunOutcome],
) -> ReportMetrics:
    """The metrics of a workspace's stored drafts, chat decisions and runs from drafts."""
    return ReportMetrics(
        first_time_valid=first_time_valid(drafts),
        rounds_to_valid=rounds_to_valid(drafts),
        status_shares=status_shares(drafts),
        draft_cost_usd=draft_cost(drafts),
        draft_seconds=draft_seconds(drafts),
        changes_accepted_share=changes_accepted_share(decisions),
        edit_distance=edit_distance(outcomes),
        success_rate=success_rate(outcomes),
        cost_vs_template=cost_vs_template(outcomes),
    )


def new_report(
    kind: Literal["live", "replay", "stored"],
    metrics: ReportMetrics,
    *,
    cases: Sequence[CaseResult] = (),
    commit: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    now: datetime | None = None,
) -> ArchitectEvalReport:
    return ArchitectEvalReport(
        kind=kind,
        generated_at=now or datetime.now(UTC),
        commit=commit,
        provider=provider,
        model=model,
        cases=list(cases),
        metrics=metrics,
    )
