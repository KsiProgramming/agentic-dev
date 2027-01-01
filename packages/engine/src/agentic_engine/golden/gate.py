"""The publishing gate's rule (17.3), pure: whether a version got worse on its cases than the one
published before it, and what an evaluation runs next to find out. No model and no database.

A case is *worse* when it passed before and fails now, or its output score is lower; the other two
scores count only through the case's floors. A drop is *confirmed* when at least two of three runs
of the new version are worse."""

from collections.abc import Mapping, Sequence
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from agentic_engine.golden.judge import CaseStatus, GoldenResult, JudgedItem

RUNS_TO_CONFIRM: Final = 3
"""The runs of the new version on a case that was worse once."""
_CONFIRMS: Final = 2

type Confirmed = Literal["yes", "no", "pending", "unknown"]
type CaseVerdict = Literal["ok", "worse", "not_judged", "not_run"]
type GateStatus = Literal["allowed", "not_evaluated", "incomplete", "worse"]
type Side = Literal["previous", "new"]


class Scored(Protocol):
    """A result of one run of a case: a `Score`, or a golden report's `GoldenResult`."""

    @property
    def status(self) -> CaseStatus: ...
    @property
    def score(self) -> float | None: ...


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class UnmetFloor(_Model):
    """A floor of the case the run did not reach: the floor and the score it got."""

    check: Literal["min_judge", "min_trajectory"]
    floor: float
    score: float


class Score(_Model):
    status: CaseStatus
    score: float | None = None
    run_id: str | None = None
    unmet: list[UnmetFloor] = []
    """Why a run can fail with every output check holding. Never shown for a sealed case."""

    @classmethod
    def of(cls, result: GoldenResult, run_id: str | None) -> "Score":
        unmet = unmet_floors(
            result.items,
            judge=result.verdict.score if result.verdict else None,
            trajectory=result.trajectory.score if result.trajectory else None,
        )
        return cls(status=result.status, score=result.score, run_id=run_id, unmet=unmet)


def unmet_floors(
    items: Sequence[JudgedItem], *, judge: float | None, trajectory: float | None
) -> list[UnmetFloor]:
    """The floors of a run's case that it did not reach, with the score it got on each."""
    scores = {"min_judge": judge, "min_trajectory": trajectory}
    unmet: list[UnmetFloor] = []
    for item in items:
        if item.held or (item.check != "min_judge" and item.check != "min_trajectory"):
            continue
        score = scores[item.check]
        if score is not None:
            # `what` is `"<check>: <floor>"`, as `judge` writes it.
            floor = float(item.what.partition(": ")[2])
            unmet.append(UnmetFloor(check=item.check, floor=floor, score=score))
    return unmet


class CaseDecision(_Model):
    case: str
    verdict: CaseVerdict
    before: Score | None = None
    after: Score | None = None


class GateDecision(_Model):
    status: GateStatus
    cases: list[CaseDecision] = []

    def named(self, verdict: CaseVerdict) -> list[CaseDecision]:
        return [c for c in self.cases if c.verdict == verdict]


class Step(_Model):
    """The next run an evaluation makes."""

    case: str
    side: Side
    attempt: int


def is_worse(before: Scored, after: Scored) -> bool:
    """Whether `after` is worse than `before`. A run that could not be judged, on either side, is
    not worse: nothing is known."""
    if "error" in (before.status, after.status):
        return False
    if before.status == "passed" and after.status == "failed":
        return True
    if before.score is None or after.score is None:
        return False
    return after.score < before.score - 1e-9


def confirmed(before: Scored, attempts: Sequence[Scored]) -> Confirmed:
    """Whether the new version's runs of a case show it got worse. `pending` asks for another
    run; `unknown` means too many runs could not be judged to tell."""
    if not attempts:
        return "pending"
    first = attempts[0]
    if first.status == "error":
        return "unknown"
    if not is_worse(before, first):
        return "no"
    worse = sum(is_worse(before, a) for a in attempts)
    fine = sum(a.status != "error" and not is_worse(before, a) for a in attempts)
    if worse >= _CONFIRMS:
        return "yes"
    if fine >= _CONFIRMS:
        return "no"
    return "pending" if len(attempts) < RUNS_TO_CONFIRM else "unknown"


def typical(scores: Sequence[Score]) -> Score | None:
    """The middle one of several runs of a case (the lower of the two middle ones), so that one
    odd run does not set the bar. Runs that could not be judged are left out when any could."""
    judged = [s for s in scores if s.status != "error"] or list(scores)
    if not judged:
        return None
    ordered = sorted(judged, key=lambda s: (s.status == "passed", s.score or 0.0))
    return ordered[(len(ordered) - 1) // 2]


def decide(
    cases: Sequence[str],
    before: Mapping[str, Score | None],
    after: Mapping[str, Sequence[Score]],
    *,
    comparing: bool = True,
) -> GateDecision:
    """What the gate says of the new version. `before` holds the previous version's result of each
    case, `None` for a case that cannot be run on it (nothing to be worse than); a case missing
    from it was not run yet. `comparing` is false when nothing was published before."""
    if not comparing:
        return GateDecision(status="allowed")
    found: list[CaseDecision] = []
    for case in cases:
        attempts = after.get(case, ())
        if not attempts or case not in before:
            found.append(CaseDecision(case=case, verdict="not_run", after=typical(attempts)))
            continue
        earlier = before[case]
        verdict: CaseVerdict
        shown = typical(attempts)
        if attempts[0].status == "error" or (earlier is not None and earlier.status == "error"):
            verdict = "not_judged"
        elif earlier is None:
            verdict = "ok"
        else:
            sure = confirmed(earlier, attempts)
            if sure == "yes":
                verdict = "worse"
                shown = typical([a for a in attempts if is_worse(earlier, a)])
            elif sure == "no":
                verdict = "ok"
            else:
                verdict = "not_run" if sure == "pending" else "not_judged"
        found.append(CaseDecision(case=case, verdict=verdict, before=earlier, after=shown))
    verdicts = {c.verdict for c in found}
    status: GateStatus = (
        "not_evaluated"
        if "not_run" in verdicts
        else "worse"
        if "worse" in verdicts
        else "incomplete"
        if "not_judged" in verdicts
        else "allowed"
    )
    return GateDecision(status=status, cases=found)


def next_step(
    cases: Sequence[str],
    before: Mapping[str, Score | None],
    after: Mapping[str, Sequence[Score]],
    *,
    comparing: bool,
) -> Step | None:
    """What an evaluation runs next: the previous version's missing results, then the new
    version's, then two more runs of each case that was worse. `None`: it is done."""
    if comparing:
        for case in cases:
            if case not in before:
                return Step(case=case, side="previous", attempt=1)
    for case in cases:
        if not after.get(case):
            return Step(case=case, side="new", attempt=1)
    if comparing:
        for case in cases:
            earlier = before[case]
            if earlier is None or earlier.status == "error":
                continue
            if confirmed(earlier, after[case]) == "pending":
                return Step(case=case, side="new", attempt=len(after[case]) + 1)
    return None
