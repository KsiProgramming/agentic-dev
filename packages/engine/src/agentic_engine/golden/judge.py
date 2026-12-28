"""Judging an outcome against its case (17.1), pure and deterministic.

A case is `passed` when every required check holds and its score (the share of scored items that
hold; 1 when it has only required checks) is at least `min_score`, `failed` otherwise, and
`error` (with no score) when the run could not be judged.

A case may set floors on the trajectory score and the judge's (17.2), each one more required
check. A floor whose score could not be made makes the case `error`, keeping its other scores,
unless the case fails anyway: it then stays `failed`."""

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agentic_engine.golden.cases import (
    COMPLETED,
    CaseBase,
    ExpectedFinding,
    GoldenCase,
    Trap,
)
from agentic_engine.golden.outcome import GoldenOutcome, GoldenUsage, OutcomeFinding, Part
from agentic_engine.golden.rubric import Verdict
from agentic_engine.golden.trajectory import TrajectoryScore, score_trajectory
from agentic_runtime.findings import SEVERITIES, Severity
from agentic_runtime.paths import first_match, normalise

type ItemKind = Literal["required", "scored"]
type CaseStatus = Literal["passed", "failed", "error"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JudgedItem(_Model):
    check: str
    what: str
    kind: ItemKind
    held: bool
    reason: str = ""


class Accepted(_Model):
    """A drop a person accepted when the baseline was written (17.3): why, and the entry it was
    worse than."""

    reason: str = Field(min_length=1)
    status: CaseStatus
    score: float | None = None


class GoldenResult(_Model):
    """How one case went."""

    case: str
    template: str
    status: CaseStatus
    score: float | None
    items: list[JudgedItem] = Field(default_factory=list[JudgedItem])
    error: str | None = None
    usage: GoldenUsage = Field(default_factory=GoldenUsage)
    seconds: float = 0.0
    run_id: str | None = None
    trajectory: TrajectoryScore | None = None
    verdict: Verdict | None = None
    unchecked: list[str] = Field(
        default_factory=list[str], description="The floors that were not looked at, and why."
    )
    accepted: Accepted | None = Field(
        default=None, description="In a baseline: why this case is allowed to be worse (17.3)."
    )


def judge(
    case: CaseBase,
    outcome: GoldenOutcome,
    run_id: str | None = None,
    verdict: Verdict | None = None,
    *,
    subject: str = "",
) -> GoldenResult:
    """`verdict` is the rubric judge's, or `None` when none was asked (`--no-judge`): its floor
    is then not looked at, which the result says."""
    base = {
        "case": case.id,
        "template": case.template if isinstance(case, GoldenCase) else subject,
        "usage": outcome.usage,
        "seconds": outcome.seconds,
        "run_id": run_id,
    }
    if outcome.error is not None or outcome.status is None:
        return GoldenResult(
            status="error",
            score=None,
            error=outcome.error or "the run has no status",
            **base,  # pyright: ignore[reportArgumentType]
        )
    items = [_ends(case, outcome)]
    expect = case.expect
    if expect.only_changes is not None:
        items.append(_only_changes(expect.only_changes, outcome))
    if expect.unchanged:
        items.append(_unchanged(expect.unchanged, outcome))
    if expect.tests_pass:
        items.append(_tests_pass(outcome))
    items += _findings(expect.findings, outcome)
    items += [_trap(trap, outcome) for trap in expect.no_findings]
    items += [_file(path, outcome) for path in expect.files]
    if expect.docs:
        items += _docs(outcome)
    scored = [i for i in items if i.kind == "scored"]
    score = sum(i.held for i in scored) / len(scored) if scored else 1.0
    trajectory = (
        None
        if outcome.trajectory is None
        else score_trajectory(outcome.trajectory, case.usual, outcome.usage, outcome.seconds)
    )
    floors: list[tuple[str, float, float | None, str]] = []
    unchecked: list[str] = []
    if case.min_trajectory is not None:
        floors.append(
            (
                "min_trajectory",
                case.min_trajectory,
                None if trajectory is None else trajectory.score,
                "the run's events were not counted",
            )
        )
    if case.min_judge is not None:
        if verdict is None:
            unchecked.append("min_judge: no judge was asked")
        else:
            why = verdict.not_judged or "the verdict has no level"
            floors.append(("min_judge", case.min_judge, verdict.score, why))
    missing: list[str] = []
    for check, floor, value, why in floors:
        if value is None:
            missing.append(f"{check} {floor:g} has no score: {why}")
            continue
        what = f"{check}: {floor:g}"
        held = value >= floor - 1e-9
        items.append(_item(check, what, "required", held, f"the score is {value:.2f}"))
    required = all(i.held for i in items if i.kind == "required")
    # A float share: a score exactly on the boundary counts.
    passed = required and score >= case.min_score - 1e-9
    status: CaseStatus = "passed" if passed else "failed"
    # A case that failed anyway stays failed: `error` says nothing is known against the run.
    if missing and not passed:
        unchecked += missing
        missing = []
    return GoldenResult(
        status="error" if missing else status,
        error="; ".join(missing) or None,
        score=score,
        items=items,
        trajectory=trajectory,
        verdict=verdict,
        unchecked=unchecked,
        **base,  # pyright: ignore[reportArgumentType]
    )


def _item(check: str, what: str, kind: ItemKind, held: bool, reason: str = "") -> JudgedItem:
    return JudgedItem(check=check, what=what, kind=kind, held=held, reason="" if held else reason)


def _unread(
    check: str, what: str, kind: ItemKind, outcome: GoldenOutcome, part: Part
) -> JudgedItem:
    why = outcome.unread.get(part, "not read")
    return _item(check, what, kind, False, f"the run's {part} could not be read: {why}")


def _ends(case: CaseBase, outcome: GoldenOutcome) -> JudgedItem:
    ends = case.expect.ends
    if ends == COMPLETED:
        held = outcome.status == "completed"
    else:
        held = outcome.status == "waiting" and outcome.stopped_at == ends
    what = f"ends: {ends}"
    where = f" at {outcome.stopped_at}" if outcome.stopped_at else ""
    why = f": {outcome.reason}" if outcome.reason else ""
    return _item("ends", what, "required", held, f"the run is {outcome.status}{where}{why}")


def _paths_of(outcome: GoldenOutcome) -> list[str]:
    assert outcome.changes is not None
    return [p for c in outcome.changes for p in (c.path, c.old_path) if p is not None]


def _only_changes(globs: list[str], outcome: GoldenOutcome) -> JudgedItem:
    what = f"only_changes: {', '.join(globs)}"
    if outcome.changes is None:
        return _unread("only_changes", what, "required", outcome, "changes")
    outside = [p for p in _paths_of(outcome) if first_match(globs, p) is None]
    return _item(
        "only_changes", what, "required", not outside, f"also changed {', '.join(outside[:5])}"
    )


def _unchanged(globs: list[str], outcome: GoldenOutcome) -> JudgedItem:
    what = f"unchanged: {', '.join(globs)}"
    if outcome.changes is None:
        return _unread("unchanged", what, "required", outcome, "changes")
    hit = [p for p in _paths_of(outcome) if first_match(globs, p) is not None]
    return _item("unchanged", what, "required", not hit, f"changed {', '.join(hit[:5])}")


def _tests_pass(outcome: GoldenOutcome) -> JudgedItem:
    what = "tests_pass"
    if outcome.tests is None:
        return _unread("tests_pass", what, "required", outcome, "tests")
    return _item(
        "tests_pass",
        what,
        "required",
        outcome.tests == "passed",
        f"the evidence pack's tests are {outcome.tests}",
    )


def _at_least(severity: Severity, lowest: Severity) -> bool:
    return SEVERITIES.index(severity) <= SEVERITIES.index(lowest)


def _describe(expected: ExpectedFinding) -> str:
    line = "" if expected.line is None else f":{expected.line}"
    extra = " ".join(x for x in (expected.rule, expected.package) if x)
    return f"{'/'.join(expected.categories)} at {expected.path}{line}" + (
        f" ({extra})" if extra else ""
    )


def _matches(expected: ExpectedFinding, found: OutcomeFinding) -> bool:
    return (
        normalise(found.path) == normalise(expected.path)
        and found.category in expected.categories
        and _at_least(found.severity, expected.min_severity)
        and (expected.rule is None or found.rule == expected.rule)
        and (expected.package is None or (found.package or "").lower() == expected.package.lower())
        and (
            expected.line is None
            or (found.line is not None and abs(found.line - expected.line) <= expected.tolerance)
        )
    )


def _findings(expected: Sequence[ExpectedFinding], outcome: GoldenOutcome) -> list[JudgedItem]:
    """One item per expected finding; each reported finding satisfies at most one, the nearest
    line first, so one report of two neighbouring defects counts once."""
    items: list[JudgedItem] = []
    taken: set[int] = set()
    for wanted in expected:
        what = _describe(wanted)
        if outcome.findings is None:
            items.append(_unread("findings", what, "scored", outcome, "findings"))
            continue
        matches = [
            (abs((f.line or 0) - (wanted.line or 0)), i)
            for i, f in enumerate(outcome.findings)
            if i not in taken and _matches(wanted, f)
        ]
        if matches:
            taken.add(min(matches)[1])
        items.append(_item("findings", what, "scored", bool(matches), "not reported"))
    return items


def _looked(category: str, ran: Sequence[str]) -> bool:
    """Whether a check that finds `category` ran: with none, nothing found proves nothing."""
    if category == "secret":
        return "gitleaks" in ran
    if category == "dependency":
        return "osv-scanner" in ran or "dotnet" in ran
    if category == "lint":
        return any(tool not in ("gitleaks", "osv-scanner", "agent") for tool in ran)
    return "agent" in ran


def _trap(trap: Trap, outcome: GoldenOutcome) -> JudgedItem:
    what = f"no {trap.category} at {trap.path} (at least {trap.min_severity})"
    if outcome.findings is None:
        return _unread("no_findings", what, "scored", outcome, "findings")
    if outcome.checks_failed:
        failed = ", ".join(outcome.checks_failed[:3])
        return _item("no_findings", what, "scored", False, f"a check did not run: {failed}")
    if not _looked(trap.category, outcome.checks_ran):
        return _item("no_findings", what, "scored", False, f"no {trap.category} check ran")
    hits = [
        f"{f.path}:{f.line or '?'} {f.rule}"
        for f in outcome.findings
        if f.category == trap.category
        and _at_least(f.severity, trap.min_severity)
        and first_match((trap.path,), f.path) is not None
    ]
    return _item("no_findings", what, "scored", not hits, f"reported {', '.join(hits[:5])}")


def _file(path: str, outcome: GoldenOutcome) -> JudgedItem:
    what = f"file {path}"
    if outcome.changes is None:
        return _unread("files", what, "scored", outcome, "changes")
    held = any(c.path == path and c.status != "deleted" for c in outcome.changes)
    return _item("files", what, "scored", held, "not on the writer's branch")


def _docs(outcome: GoldenOutcome) -> list[JudgedItem]:
    if outcome.pages is None:
        return [_unread("docs", "links and cited paths", "scored", outcome, "pages")]
    if not outcome.pages:
        return [_item("docs", "links and cited paths", "scored", False, "no page was generated")]
    items: list[JudgedItem] = []
    for page in outcome.pages:
        items += [
            _item(
                "docs",
                f"{page.path}: link {link.target}",
                "scored",
                link.resolves,
                "does not resolve",
            )
            for link in page.links
        ]
        items += [
            _item(
                "docs",
                f"{page.path}: cites {cited.path}",
                "scored",
                cited.exists,
                "not in the repo at the pinned commit",
            )
            for cited in page.cited
        ]
    nothing = "the pages link to nothing and cite no path"
    return items or [_item("docs", "links and cited paths", "scored", False, nothing)]


__all__ = ["GoldenResult", "JudgedItem", "judge"]
