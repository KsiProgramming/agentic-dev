"""When a stored workflow version is "highly rated" (9.9): a pure rule over its record.

The store counts a version's ended runs and ratings into an `Evidence`, and `is_highly_rated`
says whether the version is offered as a template. Nothing here reads a database. The web shows
the evidence the API returns and never repeats the rule; `schemas/fixtures/promotion-cases.json`
pins the edge cases for the tests of both sides of the API.

A run a person cancelled says nothing about the flow, so it is left out of the run count and of
the share completed. A run that failed, or whose gate expired, counts against the flow.
"""

from dataclasses import dataclass
from typing import Final, Literal

MIN_RUNS: Final = 3
"""Fewest ended runs (a person's cancels left out) a version needs. A placeholder: 9.10 measures
the metrics this rule feeds and calibrates it."""

MIN_COMPLETED: Final = 0.8
"""Smallest share of those runs that completed. A placeholder: 9.10 calibrates it."""

MIN_UPS: Final = 2
"""Fewest up ratings a version needs, and they must outnumber the down ratings. A placeholder:
9.10 calibrates it."""

NotRated = Literal["too_few_runs", "too_few_completed", "too_few_ups", "not_more_ups_than_downs"]
"""Why a version is not highly rated, the first rule it breaks in this order."""


@dataclass(frozen=True)
class Evidence:
    """What was recorded about one stored workflow version. `runs` is every ended run of it and
    `cancelled_by_person` the ones a person cancelled (they are in `runs`); `completed` is the
    runs that completed. `ups` and `downs` count the ratings of its runs."""

    runs: int
    completed: int
    cancelled_by_person: int
    ups: int
    downs: int

    @property
    def counted(self) -> int:
        """The runs the rule looks at: ended and not cancelled by a person."""
        return max(self.runs - self.cancelled_by_person, 0)


def is_highly_rated(evidence: Evidence) -> Literal[True] | NotRated:
    """`True` when `evidence` passes, else the first reason it does not: at least `MIN_RUNS`
    counted runs, a share completed of at least `MIN_COMPLETED`, at least `MIN_UPS` up ratings
    and more ups than downs."""
    counted = evidence.counted
    if counted < MIN_RUNS:
        return "too_few_runs"
    if evidence.completed / counted < MIN_COMPLETED:
        return "too_few_completed"
    if evidence.ups < MIN_UPS:
        return "too_few_ups"
    if evidence.ups <= evidence.downs:
        return "not_more_ups_than_downs"
    return True
