"""The data behind the placeholder constants 9.6, 9.8 and 9.9 left for 9.10, and the floor each
needs before a constant may change.

`calibrate` prints this; nothing here changes a constant. A constant moves only when its sample
reaches its floor (a fit to three runs would be noise); below it the constant stays and the
findings say what the sample was. Pure: the store builds the samples.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import mean, median
from typing import Final

from pydantic import BaseModel, ConfigDict

from agentic_engine.learning import Evidence

MIN_ESTIMATES: Final = 20
"""Runs with an estimate and an actual, before a spread of the estimate may change."""
MIN_PLAN_WORKFLOWS: Final = 5
"""Workflows with `MIN_PLAN_RUNS_EACH` orchestrator runs, before `PLAN_FACTOR` may change."""
MIN_PLAN_RUNS_EACH: Final = 5
MIN_RATED_VERSIONS: Final = 5
"""Versions with `MIN_RATED_RUNS_EACH` rated runs, before the promotion constants may change."""
MIN_RATED_RUNS_EACH: Final = 3
TARGET_INSIDE: Final = 0.8
"""A spread is meant to hold about this share of actuals (lessons 19: honest, not tight)."""


@dataclass(frozen=True)
class EstimateSample:
    """A draft's estimate (as the draft stored it) against what its first run did."""

    draft_id: str
    basis: str
    runs_used: int
    cost_low: float
    cost_high: float
    active_low_ms: float
    active_high_ms: float
    cost_usd: float
    active_ms: float
    unpriced: bool = False
    """The estimate was a lower bound (a node had no price): its cost is not compared."""


@dataclass(frozen=True)
class PlanSample:
    """The task count of an orchestrator's first plan in one completed run."""

    workflow_key: str
    run_id: str
    node_id: str
    tasks: int


@dataclass(frozen=True)
class VersionSample:
    """The evidence of one stored workflow version."""

    workflow_id: str
    version: int
    evidence: Evidence


class Floor(BaseModel):
    """A sample against its floor."""

    model_config = ConfigDict(extra="forbid")

    sample: int
    floor: int
    reached: bool


class RangeFit(BaseModel):
    """How a range of the estimate held: the share of actuals inside it, below its low end and
    above its high end, and the median of actual over the range's geometric middle."""

    model_config = ConfigDict(extra="forbid")

    n: int
    inside: float | None = None
    below: float | None = None
    above: float | None = None
    median_ratio: float | None = None


class EstimateCalibration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    floor: Floor
    target_inside: float = TARGET_INSIDE
    cost: RangeFit
    active_time: RangeFit
    by_basis: dict[str, int]
    """How many samples rest on each basis (`past_runs`, `list_prices`, `mixed`)."""


class PlanCalibration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    floor: Floor
    workflows: dict[str, int]
    """Orchestrator first-plan runs, by workflow (or template) key."""
    max_over_mean: float | None = None
    """The largest first-plan task count over its workflow's mean, among the qualifying
    workflows: what `PLAN_FACTOR` is compared with."""


class PromotionCalibration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    floor: Floor
    versions: int
    runs_per_version: list[int]


class Calibration(BaseModel):
    """The data behind each placeholder, with whether its sample reached the floor."""

    model_config = ConfigDict(extra="forbid")

    estimate: EstimateCalibration
    plan: PlanCalibration
    promotion: PromotionCalibration


def _fit(actuals: Sequence[float], lows: Sequence[float], highs: Sequence[float]) -> RangeFit:
    n = len(actuals)
    if n == 0:
        return RangeFit(n=0)
    inside = sum(1 for a, lo, hi in zip(actuals, lows, highs, strict=True) if lo <= a <= hi)
    below = sum(1 for a, lo in zip(actuals, lows, strict=True) if a < lo)
    above = sum(1 for a, hi in zip(actuals, highs, strict=True) if a > hi)
    ratios = [
        a / (lo * hi) ** 0.5
        for a, lo, hi in zip(actuals, lows, highs, strict=True)
        if lo > 0 and hi > 0
    ]
    return RangeFit(
        n=n,
        inside=round(inside / n, 4),
        below=round(below / n, 4),
        above=round(above / n, 4),
        median_ratio=round(median(ratios), 4) if ratios else None,
    )


def calibrate_estimate(samples: Sequence[EstimateSample]) -> EstimateCalibration:
    """How the estimate's cost and time ranges held against the first runs of their drafts. A
    lower-bound cost (`unpriced`) is left out of the cost fit."""
    priced = [s for s in samples if not s.unpriced]
    by_basis: dict[str, int] = {}
    for s in samples:
        by_basis[s.basis] = by_basis.get(s.basis, 0) + 1
    return EstimateCalibration(
        floor=Floor(
            sample=len(samples), floor=MIN_ESTIMATES, reached=len(samples) >= MIN_ESTIMATES
        ),
        cost=_fit(
            [s.cost_usd for s in priced],
            [s.cost_low for s in priced],
            [s.cost_high for s in priced],
        ),
        active_time=_fit(
            [s.active_ms for s in samples],
            [s.active_low_ms for s in samples],
            [s.active_high_ms for s in samples],
        ),
        by_basis=dict(sorted(by_basis.items())),
    )


def calibrate_plans(samples: Sequence[PlanSample]) -> PlanCalibration:
    """How far a first plan strays from its workflow's mean, over the workflows that have
    `MIN_PLAN_RUNS_EACH` runs."""
    by_workflow: dict[str, list[int]] = {}
    for s in samples:
        by_workflow.setdefault(s.workflow_key, []).append(s.tasks)
    qualifying = {k: v for k, v in by_workflow.items() if len(v) >= MIN_PLAN_RUNS_EACH}
    ratios = [max(v) / mean(v) for v in qualifying.values() if mean(v) > 0]
    return PlanCalibration(
        floor=Floor(
            sample=len(qualifying),
            floor=MIN_PLAN_WORKFLOWS,
            reached=len(qualifying) >= MIN_PLAN_WORKFLOWS,
        ),
        workflows={k: len(v) for k, v in sorted(by_workflow.items())},
        max_over_mean=round(max(ratios), 2) if ratios else None,
    )


def calibrate_promotion(samples: Sequence[VersionSample]) -> PromotionCalibration:
    """The versions with enough rated runs to say whether the promotion rule fits."""

    def rated(e: Evidence) -> int:
        return e.ups + e.downs

    qualifying = [s for s in samples if rated(s.evidence) >= MIN_RATED_RUNS_EACH]
    return PromotionCalibration(
        floor=Floor(
            sample=len(qualifying),
            floor=MIN_RATED_VERSIONS,
            reached=len(qualifying) >= MIN_RATED_VERSIONS,
        ),
        versions=len(samples),
        runs_per_version=sorted(s.evidence.counted for s in samples),
    )


def calibrate(
    estimates: Sequence[EstimateSample],
    plans: Sequence[PlanSample],
    versions: Sequence[VersionSample],
) -> Calibration:
    return Calibration(
        estimate=calibrate_estimate(estimates),
        plan=calibrate_plans(plans),
        promotion=calibrate_promotion(versions),
    )
