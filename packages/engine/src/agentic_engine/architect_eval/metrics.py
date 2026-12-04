"""The Architect's measures (9.10), as pure functions over plain records.

The four measures of the mission ("How we measure success") are here: the share of drafts that
are valid on the first try (`first_time_valid`), the edits people make before Run
(`edit_distance`), the success rate of runs from drafts (`success_rate`) and the cost compared
with the best known template (`cost_vs_template`). The others say how a draft went: rounds,
statuses, the share of proposed chat changes accepted, whether the expectations of an evaluation
case held.

Nothing here reads a database or calls a model. `agentic_store.architect_metrics` builds the
records from stored rows, and the evaluation runner builds them from its cases. Every figure is a
`Metric {value, n}`: with no data `value` is `None`, never 0 (a rate of 0 from nothing would be a
false number).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from statistics import mean, median
from typing import Final

from pydantic import BaseModel, ConfigDict

from agentic_engine.learning import Evidence

DRAFT_STATUSES: Final = ("valid", "invalid", "no_proposal", "answered", "failed")
"""Every status a finished draft can end with, in the order `status_shares` reports them."""

PROPOSED_STATUSES: Final = frozenset({"valid", "invalid", "no_proposal"})
"""The drafts that count for first-time-valid: the Architect was asked for a draft and handed one
in (or never did). A `failed` draft never got a model answer, and an `answered` turn proposed
nothing to be valid."""


class Metric(BaseModel):
    """One figure and the number of records it rests on. `value` is `None` when `n` is 0."""

    model_config = ConfigDict(extra="forbid")

    value: float | None = None
    n: int = 0


def _metric(values: Sequence[float], *, rounded: int = 4) -> Metric:
    return Metric(value=round(mean(values), rounded), n=len(values)) if values else Metric()


def _share(hits: float, n: int) -> Metric:
    return Metric(value=round(hits / n, 4), n=n) if n else Metric()


@dataclass(frozen=True)
class DraftRecord:
    """One finished draft: how it ended, in how many rounds, and what it was based on."""

    status: str
    rounds: int = 0
    template: str | None = None
    """The template id the last round started from (`based_on`), or `None`."""
    cost_usd: float = 0.0
    seconds: float = 0.0


@dataclass(frozen=True)
class TurnDecision:
    """What a person decided about one chat proposal. `outcome` is `None` when nobody decided
    yet. `changes` and `accepted` count the proposal's changes and those taken. `valid` is whether
    the proposal was valid: closing an invalid one says nothing about its changes."""

    valid: bool
    outcome: str | None
    changes: int = 0
    accepted: int = 0


@dataclass(frozen=True)
class RunOutcome:
    """One ended run of a workflow a draft made. `person_ops` is the ops people made after the
    draft's version and before this run, by kind; `draft_ops_accepted` how many of the draft's ops
    were taken. `template_mean_cost` is the mean cost of the completed runs of the draft's
    template, when it has one."""

    draft_id: str
    status: str
    finished_at: float
    """Any increasing number (a timestamp): the first run of a draft is the smallest."""
    person_ops: Mapping[str, int]
    draft_ops_accepted: int
    cost_usd: float
    template_mean_cost: float | None = None
    cancelled_by_person: bool = False


def first_time_valid(drafts: Sequence[DraftRecord]) -> Metric:
    """The share of proposed drafts that were valid in round 1."""
    proposed = [d for d in drafts if d.status in PROPOSED_STATUSES]
    return _share(sum(1 for d in proposed if d.status == "valid" and d.rounds == 1), len(proposed))


class RoundsToValid(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mean: Metric = Metric()
    median: Metric = Metric()


def rounds_to_valid(drafts: Sequence[DraftRecord]) -> RoundsToValid:
    """Mean and median of the round a valid draft became valid in (invalid drafts are left out)."""
    rounds = [float(d.rounds) for d in drafts if d.status == "valid" and d.rounds > 0]
    if not rounds:
        return RoundsToValid()
    return RoundsToValid(
        mean=Metric(value=round(mean(rounds), 4), n=len(rounds)),
        median=Metric(value=float(median(rounds)), n=len(rounds)),
    )


def status_shares(drafts: Sequence[DraftRecord]) -> dict[str, Metric]:
    """The share of all drafts that ended with each status."""
    return {s: _share(sum(1 for d in drafts if d.status == s), len(drafts)) for s in DRAFT_STATUSES}


def changes_accepted_share(decisions: Sequence[TurnDecision]) -> Metric:
    """Of the changes in decided, valid chat proposals, the share a person accepted. A proposal
    nobody decided on, one that was not valid and one with no change are left out."""
    counted = [d for d in decisions if d.valid and d.outcome is not None and d.changes > 0]
    return _share(sum(d.accepted for d in counted), sum(d.changes for d in counted))


class EditDistance(BaseModel):
    """What people changed before the first run of a draft's workflow. `absolute` is the mean
    count of their ops per draft; `ratio` the mean of `person / (person + draft_ops_accepted)`,
    over the drafts where either is above 0; `unedited` the share of drafts run with no edit."""

    model_config = ConfigDict(extra="forbid")

    absolute: Metric = Metric()
    ratio: Metric = Metric()
    unedited: Metric = Metric()


def first_runs(outcomes: Sequence[RunOutcome]) -> list[RunOutcome]:
    """The first ended run of each draft. Later runs of the same version would count the same
    edits twice."""
    first: dict[str, RunOutcome] = {}
    for o in outcomes:
        if o.draft_id not in first or o.finished_at < first[o.draft_id].finished_at:
            first[o.draft_id] = o
    return list(first.values())


def edit_distance(outcomes: Sequence[RunOutcome]) -> EditDistance:
    """The edit distance before Run, from the first run of each draft."""
    firsts = first_runs(outcomes)
    if not firsts:
        return EditDistance()
    person = [sum(o.person_ops.values()) for o in firsts]
    ratios = [
        p / (p + o.draft_ops_accepted)
        for p, o in zip(person, firsts, strict=True)
        if p + o.draft_ops_accepted > 0
    ]
    return EditDistance(
        absolute=_metric([float(p) for p in person]),
        ratio=_metric(ratios),
        unedited=_share(sum(1 for p in person if p == 0), len(person)),
    )


def evidence_of(outcomes: Sequence[RunOutcome]) -> Evidence:
    """The runs counted as the promotion rule counts them (9.9); ratings are not read here."""
    return Evidence(
        runs=len(outcomes),
        completed=sum(1 for o in outcomes if o.status == "completed"),
        cancelled_by_person=sum(1 for o in outcomes if o.cancelled_by_person),
        ups=0,
        downs=0,
    )


def success_rate(outcomes: Sequence[RunOutcome]) -> Metric:
    """The share of runs from drafts that completed. A run a person cancelled is left out; one
    that failed or expired counts against."""
    evidence = evidence_of(outcomes)
    return _share(evidence.completed, evidence.counted)


def cost_vs_template(outcomes: Sequence[RunOutcome]) -> Metric:
    """The mean of a completed run's cost over the mean cost of its template's completed runs.
    A run with no template, or whose template has no priced run, is left out; with none left the
    answer is `None`, not 1."""
    ratios = [
        o.cost_usd / o.template_mean_cost
        for o in outcomes
        if o.status == "completed" and o.template_mean_cost is not None and o.template_mean_cost > 0
    ]
    return _metric(ratios)


def draft_cost(drafts: Sequence[DraftRecord]) -> Metric:
    """The mean cost of a draft, in USD (a failed draft is left out)."""
    return _metric([d.cost_usd for d in drafts if d.status != "failed"], rounded=6)


def draft_seconds(drafts: Sequence[DraftRecord]) -> Metric:
    """The mean time a draft took, in seconds (a failed draft is left out)."""
    return _metric([d.seconds for d in drafts if d.status != "failed"], rounded=2)


@dataclass(frozen=True)
class CaseChecks:
    """The expectations of one evaluation case, by check name, and whether each held. A check the
    case does not name is not in `checks`."""

    checks: Mapping[str, bool]


def expectation_pass_rate(cases: Sequence[CaseChecks]) -> Metric:
    """The share of cases whose every expectation held."""
    return _share(sum(1 for c in cases if all(c.checks.values())), len(cases))


def template_hit_rate(cases: Sequence[CaseChecks]) -> Metric:
    """Of the cases that name the template they should be based on (or `null`: no template), the
    share that were."""
    named = [c for c in cases if "template" in c.checks]
    return _share(sum(1 for c in named if c.checks["template"]), len(named))
