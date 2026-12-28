"""A workflow's golden cases, its evaluations and the publishing gate (17.3).

Cases and the rubric are changed under the workflow's row lock, the one a publish takes, so a case
cannot change between the gate's check and the publication. An evaluation is a queued job that a
worker takes one step at a time: `queued`, `running` while the lease is held, `waiting` while a case
run goes, then `completed`, `failed` or `cancelled`. Its results are append only.

`gate_for` is the one place that says whether a version may be published: it reads the latest
completed evaluation of the version against the current cases and hands both versions' results to
`agentic_engine.golden.decide`."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final, Literal
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import Update, func, or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.golden import (
    GateDecision,
    GoldenResult,
    Score,
    WorkflowCase,
    decide,
    typical,
)
from agentic_engine.golden.rubric import Rubric
from agentic_runtime import Provider
from agentic_secrets import redact_patterns
from agentic_store.audit import audit
from agentic_store.models import (
    AuditEvent,
    EvaluationResultRow,
    Run,
    Workflow,
    WorkflowCaseRow,
    WorkflowEvaluationRow,
    WorkflowPublication,
    WorkflowRubricRow,
    WorkspaceTemplate,
)

MAX_CASES: Final = 20
REUSE_DAYS: Final = 7
"""A previous version's result stands this long: a model changes over time, and the new version
must not be blamed for it."""
MAX_STEP_ATTEMPTS: Final = 3
"""Claims of one step before the evaluation ends `worker_lost`."""
MAX_REASON: Final = 500

type Target = Literal["composite", "template"]

LIVE_STATUSES: Final = ("queued", "running", "waiting")
FINISHED_STATUSES: Final = ("completed", "failed", "cancelled")
STOPPED_RUN_STATUSES: Final = ("waiting", "completed", "failed", "cancelled")


class EvaluationError(Exception):
    """Base of what this store refuses."""


class WorkflowGoneError(EvaluationError, LookupError):
    """No such workflow in the workspace."""


class CaseNotFoundError(EvaluationError, LookupError):
    pass


class CaseExistsError(EvaluationError):
    pass


class CaseLimitError(EvaluationError):
    pass


class CaseSealedError(EvaluationError):
    """A sealed case stays sealed."""


class RubricNeededError(EvaluationError):
    """A case still sets `min_judge`."""


class EvaluationRunningError(EvaluationError):
    """The workflow has an evaluation going already."""


class EvaluationNotFoundError(EvaluationError, LookupError):
    pass


class EvaluationEndedError(EvaluationError):
    pass


class GateRefusedError(EvaluationError):
    """The gate does not let the version be published."""

    def __init__(self, report: "GateReport") -> None:
        super().__init__(report.code)
        self.report = report


@dataclass(frozen=True)
class StoredCase:
    case: WorkflowCase
    hash: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class StoredRubric:
    rubric: Rubric
    hash: str
    updated_at: datetime


@dataclass(frozen=True)
class CurrentRun:
    """The case run an evaluation waits for. `stored` is set once its result is kept and the run
    only has to be cancelled; `overran` once the sweep stops it for passing its time limit."""

    case: str
    side: str
    attempt: int
    run_id: UUID
    stored: bool = False
    overran: bool = False


@dataclass(frozen=True)
class StoredEvaluation:
    id: UUID
    workspace_id: UUID
    workflow_id: str
    version: int
    previous_version: int | None
    target: Target
    cases: list[WorkflowCase]
    rubric: Rubric | None
    provider: Provider
    copilot_connection: tuple[UUID, str] | None
    status: str
    failure: str | None
    before: dict[str, Score | None]
    current: CurrentRun | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    attempt: int
    cancel_requested_at: datetime | None

    @property
    def rubric_hash(self) -> str:
        return self.rubric.hash if self.rubric else ""


@dataclass(frozen=True)
class StoredResult:
    side: str
    case_id: str
    case_hash: str
    rubric_hash: str
    attempt: int
    result: GoldenResult
    run_id: UUID | None
    created_at: datetime

    @property
    def score(self) -> Score:
        return Score(
            status=self.result.status,
            score=self.result.score,
            run_id=str(self.run_id) if self.run_id else None,
        )


@dataclass(frozen=True)
class GateReport:
    """What the gate says of publishing `version` to `target` now."""

    version: int
    target: Target
    previous_version: int | None
    cases: int
    decision: GateDecision
    evaluation_id: UUID | None
    passed: int = 0
    """The cases of the version's latest result that passed."""
    judged: int = 0
    """The cases with a result of this version."""

    @property
    def comparing(self) -> bool:
        return (
            self.cases > 0
            and self.previous_version is not None
            and self.previous_version != self.version
        )

    @property
    def allowed(self) -> bool:
        return self.decision.status == "allowed"

    @property
    def code(self) -> str:
        return {
            "not_evaluated": "not_evaluated",
            "incomplete": "evaluation_incomplete",
            "worse": "scored_worse",
            "allowed": "allowed",
        }[self.decision.status]

    @property
    def overridable(self) -> bool:
        return self.decision.status in ("worse", "incomplete")

    @property
    def state(self) -> str:
        """`not_evaluated`, `passed` (every case passed) or `no_worse` (some fail, none worse)."""
        if self.judged == 0 or self.judged < self.cases:
            return "not_evaluated"
        return "passed" if self.passed == self.cases else "no_worse"


# --- the workflow, its cases and rubric -------------------------------------------------------


async def lock_workflow(session: AsyncSession, workspace_id: UUID, workflow_id: str) -> None:
    """Lock the workflow's row until the transaction ends, as a publish does."""
    found = await session.scalar(
        select(Workflow.id)
        .where(Workflow.workspace_id == workspace_id, Workflow.id == workflow_id)
        .with_for_update()
    )
    if found is None:
        raise WorkflowGoneError(f"workflow {workflow_id} not found")


def _case(row: WorkflowCaseRow) -> StoredCase:
    return StoredCase(
        WorkflowCase.model_validate(row.definition), row.hash, row.created_at, row.updated_at
    )


async def list_cases(
    session: AsyncSession, workspace_id: UUID, workflow_id: str
) -> list[StoredCase]:
    """The workflow's cases, by id."""
    rows = await session.scalars(
        select(WorkflowCaseRow)
        .where(
            WorkflowCaseRow.workspace_id == workspace_id,
            WorkflowCaseRow.workflow_id == workflow_id,
        )
        .order_by(WorkflowCaseRow.case_id)
    )
    return [_case(r) for r in rows]


def _case_details(workflow_id: str, case: WorkflowCase) -> dict[str, JsonValue]:
    """Ids and hashes only: an audit entry never holds what a case expects."""
    return {"workflow_id": workflow_id, "case": case.id, "hash": case.hash, "sealed": case.sealed}


async def add_case(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, case: WorkflowCase
) -> StoredCase:
    await lock_workflow(session, workspace_id, workflow_id)
    cases = await list_cases(session, workspace_id, workflow_id)
    if any(c.case.id == case.id for c in cases):
        raise CaseExistsError(f"the workflow has a case {case.id!r} already")
    if len(cases) >= MAX_CASES:
        raise CaseLimitError(f"a workflow has at most {MAX_CASES} golden cases")
    row = WorkflowCaseRow(
        workspace_id=workspace_id,
        workflow_id=workflow_id,
        case_id=case.id,
        definition=case.model_dump(mode="json"),
        hash=case.hash,
    )
    session.add(row)
    audit(session, workspace_id, "workflow.case_added", details=_case_details(workflow_id, case))
    await session.flush()
    await session.refresh(row)
    return _case(row)


async def _case_row(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, case_id: str
) -> WorkflowCaseRow:
    row = await session.get(WorkflowCaseRow, (workspace_id, workflow_id, case_id))
    if row is None:
        raise CaseNotFoundError(f"the workflow has no case {case_id!r}")
    return row


async def get_case(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, case_id: str
) -> StoredCase:
    return _case(await _case_row(session, workspace_id, workflow_id, case_id))


async def replace_case(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, case: WorkflowCase
) -> StoredCase:
    await lock_workflow(session, workspace_id, workflow_id)
    row = await _case_row(session, workspace_id, workflow_id, case.id)
    if _case(row).case.sealed and not case.sealed:
        raise CaseSealedError(f"the case {case.id!r} is sealed, and stays sealed")
    row.definition = case.model_dump(mode="json")
    row.hash = case.hash
    row.updated_at = func.now()
    audit(session, workspace_id, "workflow.case_replaced", details=_case_details(workflow_id, case))
    await session.flush()
    await session.refresh(row)
    return _case(row)


async def delete_case(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, case_id: str
) -> None:
    await lock_workflow(session, workspace_id, workflow_id)
    row = await _case_row(session, workspace_id, workflow_id, case_id)
    audit(
        session,
        workspace_id,
        "workflow.case_deleted",
        details=_case_details(workflow_id, _case(row).case),
    )
    await session.delete(row)
    await session.flush()


async def get_rubric(
    session: AsyncSession, workspace_id: UUID, workflow_id: str
) -> StoredRubric | None:
    row = await session.get(WorkflowRubricRow, (workspace_id, workflow_id))
    if row is None:
        return None
    return StoredRubric(Rubric.model_validate(row.rubric), row.hash, row.updated_at)


async def set_rubric(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, rubric: Rubric
) -> StoredRubric:
    await lock_workflow(session, workspace_id, workflow_id)
    row = await session.get(WorkflowRubricRow, (workspace_id, workflow_id))
    if row is None:
        row = WorkflowRubricRow(workspace_id=workspace_id, workflow_id=workflow_id)
        session.add(row)
    row.rubric = rubric.model_dump(mode="json")
    row.hash = rubric.hash
    row.updated_at = func.now()
    audit(
        session,
        workspace_id,
        "workflow.rubric_changed",
        details={"workflow_id": workflow_id, "hash": rubric.hash},
    )
    await session.flush()
    await session.refresh(row)
    return StoredRubric(rubric, row.hash, row.updated_at)


async def delete_rubric(session: AsyncSession, workspace_id: UUID, workflow_id: str) -> None:
    await lock_workflow(session, workspace_id, workflow_id)
    row = await session.get(WorkflowRubricRow, (workspace_id, workflow_id))
    if row is None:
        return
    needing = [
        c.case
        for c in await list_cases(session, workspace_id, workflow_id)
        if c.case.min_judge is not None
    ]
    if needing:
        # A sealed case is not named: that would say it sets a floor.
        named = [c.id for c in needing if not c.sealed]
        which = f": {', '.join(named)}" if named else ""
        raise RubricNeededError(f"cases with `min_judge` need the rubric{which}")
    await session.delete(row)
    audit(
        session,
        workspace_id,
        "workflow.rubric_changed",
        details={"workflow_id": workflow_id, "hash": None},
    )
    await session.flush()


# --- the gate ---------------------------------------------------------------------------------


async def previous_version(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, target: Target
) -> int | None:
    """What a new publish of `target` is measured against: the latest published composite version,
    or the last one offered as a template, even if it has since been withdrawn."""
    if target == "composite":
        return await session.scalar(
            select(func.max(WorkflowPublication.version)).where(
                WorkflowPublication.workspace_id == workspace_id,
                WorkflowPublication.workflow_id == workflow_id,
            )
        )
    return await session.scalar(
        select(WorkspaceTemplate.version)
        .where(
            WorkspaceTemplate.workspace_id == workspace_id,
            WorkspaceTemplate.workflow_id == workflow_id,
        )
        .order_by(WorkspaceTemplate.id.desc())
        .limit(1)
    )


def _result(row: EvaluationResultRow) -> StoredResult:
    return StoredResult(
        side=row.side,
        case_id=row.case_id,
        case_hash=row.case_hash,
        rubric_hash=row.rubric_hash,
        attempt=row.attempt,
        result=GoldenResult.model_validate(row.result),
        run_id=row.run_id,
        created_at=row.created_at,
    )


async def results_of(session: AsyncSession, evaluation_id: UUID) -> list[StoredResult]:
    rows = await session.scalars(
        select(EvaluationResultRow)
        .where(EvaluationResultRow.evaluation_id == evaluation_id)
        .order_by(EvaluationResultRow.case_id, EvaluationResultRow.attempt, EvaluationResultRow.id)
    )
    return [_result(r) for r in rows]


def new_attempts(
    results: Sequence[StoredResult], cases: Sequence[WorkflowCase], rubric_hash: str
) -> dict[str, list[Score]]:
    """The new version's runs of each case, of results that still say something about it."""
    wanted = {c.id: c.hash for c in cases}
    found: dict[str, list[Score]] = {}
    for r in results:
        if (
            r.side == "new"
            and wanted.get(r.case_id) == r.case_hash
            and r.rubric_hash == rubric_hash
        ):
            found.setdefault(r.case_id, []).append(r.score)
    return found


async def reusable_results(
    session: AsyncSession,
    workspace_id: UUID,
    workflow_id: str,
    version: int,
    cases: Sequence[WorkflowCase],
    rubric_hash: str,
    provider: str,
) -> dict[str, Score]:
    """The result of each case that `version` already has: the same case, rubric and provider, no
    older than `REUSE_DAYS`, and judged. The newest evaluation's runs of a case count. Only a
    completed evaluation's: one that was cancelled or failed is no bar."""
    hashes = [c.hash for c in cases]
    rows = await session.scalars(
        select(EvaluationResultRow)
        .join(WorkflowEvaluationRow, WorkflowEvaluationRow.id == EvaluationResultRow.evaluation_id)
        .where(
            WorkflowEvaluationRow.status == "completed",
            EvaluationResultRow.workspace_id == workspace_id,
            EvaluationResultRow.workflow_id == workflow_id,
            EvaluationResultRow.version == version,
            EvaluationResultRow.case_hash.in_(hashes),
            EvaluationResultRow.rubric_hash == rubric_hash,
            EvaluationResultRow.provider == provider,
            EvaluationResultRow.status != "error",
            EvaluationResultRow.created_at > func.now() - timedelta(days=REUSE_DAYS),
        )
        .order_by(EvaluationResultRow.id.desc())
    )
    wanted = {c.hash: c.id for c in cases}
    newest: dict[str, tuple[UUID, list[Score]]] = {}
    for row in rows:
        case_id = wanted[row.case_hash]
        evaluation, scores = newest.setdefault(case_id, (row.evaluation_id, []))
        if evaluation == row.evaluation_id:
            scores.append(_result(row).score)
    found: dict[str, Score] = {}
    for case_id, (_, scores) in newest.items():
        if (middle := typical(scores)) is not None:
            found[case_id] = middle
    return found


async def _latest_completed(
    session: AsyncSession,
    workspace_id: UUID,
    workflow_id: str,
    version: int,
    previous: int | None,
    comparing: bool,
) -> WorkflowEvaluationRow | None:
    query = select(WorkflowEvaluationRow).where(
        WorkflowEvaluationRow.workspace_id == workspace_id,
        WorkflowEvaluationRow.workflow_id == workflow_id,
        WorkflowEvaluationRow.version == version,
        WorkflowEvaluationRow.status == "completed",
    )
    if comparing:
        query = query.where(WorkflowEvaluationRow.previous_version == previous)
    return await session.scalar(query.order_by(WorkflowEvaluationRow.created_at.desc()).limit(1))


async def gate_for(
    session: AsyncSession,
    workspace_id: UUID,
    workflow_id: str,
    version: int,
    target: Target,
) -> GateReport:
    """What the gate says of publishing `version` to `target`, from the current cases and rubric
    and the latest completed evaluation of the version."""
    cases = [c.case for c in await list_cases(session, workspace_id, workflow_id)]
    previous = await previous_version(session, workspace_id, workflow_id, target)
    comparing = bool(cases) and previous is not None and previous != version
    empty = GateReport(
        version=version,
        target=target,
        previous_version=previous,
        cases=len(cases),
        decision=decide([c.id for c in cases], {}, {}, comparing=comparing),
        evaluation_id=None,
    )
    if not cases:
        return empty
    row = await _latest_completed(session, workspace_id, workflow_id, version, previous, comparing)
    if row is None:
        return empty
    stored = await get_rubric(session, workspace_id, workflow_id)
    rubric_hash = stored.hash if stored else ""
    after = new_attempts(await results_of(session, row.id), cases, rubric_hash)
    frozen = {c.id: c.hash for c in _evaluation(row).cases}
    current = {c.id: c.hash for c in cases}
    before = {
        case_id: score
        for case_id, score in _evaluation(row).before.items()
        if frozen.get(case_id) == current.get(case_id)
        and (_evaluation(row).rubric_hash == rubric_hash)
    }
    ids = [c.id for c in cases]
    latest = [t for case_id in ids if (t := typical(after.get(case_id, []))) is not None]
    return GateReport(
        version=version,
        target=target,
        previous_version=previous,
        cases=len(cases),
        decision=decide(ids, before, after, comparing=comparing),
        evaluation_id=row.id,
        passed=sum(s.status == "passed" for s in latest),
        judged=len(latest),
    )


async def check_publish(
    session: AsyncSession,
    workspace_id: UUID,
    workflow_id: str,
    version: int,
    target: Target,
    override: str | None,
) -> dict[str, JsonValue] | None:
    """The record a publication keeps of the gate, inside the publish's transaction with the
    workflow locked. Raises `GateRefusedError` unless the gate allows it or `override` says why a
    person publishes it all the same. `None` for a workflow with no cases."""
    await lock_workflow(session, workspace_id, workflow_id)
    report = await gate_for(session, workspace_id, workflow_id, version, target)
    if report.cases == 0:
        return None
    reason = override.strip() if override else ""
    if not report.allowed and not (reason and report.overridable):
        raise GateRefusedError(report)
    record = gate_record(report)
    if not report.allowed:
        record["state"] = "override"
        record["override_reason"] = redact_patterns(reason[:MAX_REASON])
        record["refused"] = report.code
        record["worse"] = [c.case for c in report.decision.named("worse")]
        record["not_judged"] = [c.case for c in report.decision.named("not_judged")]
    return record


def gate_details(gate: dict[str, JsonValue] | None) -> dict[str, JsonValue]:
    """What a publication's audit entry says of its gate."""
    if gate is None:
        return {}
    kept = ("state", "evaluation_id", "override_reason", "refused", "worse", "not_judged")
    return {"gate": {k: gate[k] for k in kept if k in gate}}


def gate_record(report: GateReport) -> dict[str, JsonValue]:
    """The record of a gate that allowed."""
    return {
        "state": report.state,
        "previous_version": report.previous_version,
        "evaluation_id": str(report.evaluation_id) if report.evaluation_id else None,
        "cases": report.cases,
        "passed": report.passed,
    }


async def run_evaluation_of(session: AsyncSession, run_id: UUID) -> dict[str, JsonValue] | None:
    """The golden case an evaluation's run runs; `None` for any other run."""
    return await session.scalar(select(Run.evaluation).where(Run.id == run_id))


# --- evaluations ------------------------------------------------------------------------------


def _current(raw: dict[str, JsonValue] | None) -> CurrentRun | None:
    if raw is None:
        return None
    return CurrentRun(
        case=str(raw["case"]),
        side=str(raw["side"]),
        attempt=int(str(raw["attempt"])),
        run_id=UUID(str(raw["run_id"])),
        stored=bool(raw.get("stored")),
        overran=bool(raw.get("overran")),
    )


def current_json(current: CurrentRun | None) -> dict[str, JsonValue] | None:
    if current is None:
        return None
    return {
        "case": current.case,
        "side": current.side,
        "attempt": current.attempt,
        "run_id": str(current.run_id),
        "stored": current.stored,
        "overran": current.overran,
    }


def _evaluation(row: WorkflowEvaluationRow) -> StoredEvaluation:
    connection = (
        (row.copilot_connection_id, row.copilot_login or "")
        if row.copilot_connection_id is not None
        else None
    )
    return StoredEvaluation(
        id=row.id,
        workspace_id=row.workspace_id,
        workflow_id=row.workflow_id,
        version=row.version,
        previous_version=row.previous_version,
        target="composite" if row.target == "composite" else "template",
        cases=[WorkflowCase.model_validate(c) for c in row.cases],
        rubric=Rubric.model_validate(row.rubric) if row.rubric else None,
        provider="copilot" if row.provider == "copilot" else "claude",
        copilot_connection=connection,
        status=row.status,
        failure=row.failure,
        before={k: (None if v is None else Score.model_validate(v)) for k, v in row.before.items()},
        current=_current(row.current),
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        attempt=row.attempt,
        cancel_requested_at=row.cancel_requested_at,
    )


async def create_evaluation(
    session: AsyncSession,
    workspace_id: UUID,
    workflow_id: str,
    *,
    version: int,
    target: Target,
    provider: Provider,
    copilot_connection: tuple[UUID, str] | None,
) -> StoredEvaluation:
    """A queued evaluation of `version` on the workflow's current cases and rubric, with the
    previous version's reusable results already in it, audited. Raises `CaseNotFoundError` when
    there are no cases and `EvaluationRunningError` when one is going."""
    await lock_workflow(session, workspace_id, workflow_id)
    cases = [c.case for c in await list_cases(session, workspace_id, workflow_id)]
    if not cases:
        raise CaseNotFoundError("the workflow has no golden cases")
    live = await session.scalar(
        select(WorkflowEvaluationRow.id).where(
            WorkflowEvaluationRow.workspace_id == workspace_id,
            WorkflowEvaluationRow.workflow_id == workflow_id,
            WorkflowEvaluationRow.status.in_(LIVE_STATUSES),
        )
    )
    if live is not None:
        raise EvaluationRunningError("this workflow has an evaluation going already")
    stored = await get_rubric(session, workspace_id, workflow_id)
    previous = await previous_version(session, workspace_id, workflow_id, target)
    before: dict[str, Score] = {}
    if previous is not None and previous != version:
        before = await reusable_results(
            session,
            workspace_id,
            workflow_id,
            previous,
            cases,
            stored.hash if stored else "",
            provider,
        )
    row = WorkflowEvaluationRow(
        id=uuid4(),
        workspace_id=workspace_id,
        workflow_id=workflow_id,
        version=version,
        previous_version=previous,
        target=target,
        cases=[c.model_dump(mode="json") for c in cases],
        rubric=stored.rubric.model_dump(mode="json") if stored else None,
        provider=provider,
        copilot_connection_id=copilot_connection[0] if copilot_connection else None,
        copilot_login=copilot_connection[1] if copilot_connection else None,
        status="queued",
        before={k: v.model_dump(mode="json") for k, v in before.items()},
    )
    session.add(row)
    audit(
        session,
        workspace_id,
        "workflow.evaluation_started",
        details={
            "workflow_id": workflow_id,
            "evaluation_id": str(row.id),
            "version": version,
            "previous_version": previous,
            "target": target,
            "provider": provider,
            "cases": [{"case": c.id, "hash": c.hash} for c in cases],
        },
    )
    await session.flush()
    await session.refresh(row)
    return _evaluation(row)


async def get_evaluation(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, evaluation_id: UUID
) -> StoredEvaluation:
    row = await session.get(WorkflowEvaluationRow, evaluation_id, populate_existing=True)
    if row is None or row.workspace_id != workspace_id or row.workflow_id != workflow_id:
        raise EvaluationNotFoundError(f"no evaluation {evaluation_id}")
    return _evaluation(row)


async def latest_evaluation(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, version: int | None = None
) -> StoredEvaluation | None:
    query = select(WorkflowEvaluationRow).where(
        WorkflowEvaluationRow.workspace_id == workspace_id,
        WorkflowEvaluationRow.workflow_id == workflow_id,
    )
    if version is not None:
        query = query.where(WorkflowEvaluationRow.version == version)
    row = await session.scalar(query.order_by(WorkflowEvaluationRow.created_at.desc()).limit(1))
    return _evaluation(row) if row else None


async def latest_results(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, cases: Sequence[WorkflowCase]
) -> dict[str, tuple[int, StoredResult]]:
    """The newest result of each case on any version: `(version, result)`. Only of the case as it
    is now: an earlier case of the same id may have been sealed."""
    rows = await session.scalars(
        select(EvaluationResultRow)
        .where(
            EvaluationResultRow.workspace_id == workspace_id,
            EvaluationResultRow.workflow_id == workflow_id,
            EvaluationResultRow.side == "new",
            EvaluationResultRow.case_hash.in_([c.hash for c in cases]),
        )
        .ext(distinct_on(EvaluationResultRow.case_id))
        .order_by(EvaluationResultRow.case_id, EvaluationResultRow.id.desc())
    )
    now = {(c.id, c.hash) for c in cases}
    return {r.case_id: (r.version, _result(r)) for r in rows if (r.case_id, r.case_hash) in now}


async def request_evaluation_cancel(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, evaluation_id: UUID
) -> StoredEvaluation:
    """Ask for the evaluation to stop. One that waits for a run or for a worker is queued again,
    so a worker takes it and cancels its run."""
    await get_evaluation(session, workspace_id, workflow_id, evaluation_id)
    row = await session.get(WorkflowEvaluationRow, evaluation_id, with_for_update=True)
    assert row is not None
    if row.status in FINISHED_STATUSES:
        raise EvaluationEndedError("the evaluation has ended already")
    if row.cancel_requested_at is None:
        row.cancel_requested_at = func.now()
    if row.status == "waiting":
        row.status = "queued"
    await session.flush()
    await session.refresh(row)
    return _evaluation(row)


# --- the worker's side ------------------------------------------------------------------------


def _claimable(evaluation_id: UUID) -> Update:
    return update(WorkflowEvaluationRow).where(
        WorkflowEvaluationRow.id == evaluation_id,
        WorkflowEvaluationRow.status == "queued",
    )


async def claim_evaluation(
    sessions: async_sessionmaker[AsyncSession], evaluation_id: UUID, worker_id: str, ttl_s: float
) -> StoredEvaluation | None:
    async with sessions.begin() as session:
        row = await session.scalar(
            _claimable(evaluation_id)
            .values(
                status="running",
                worker_id=worker_id,
                lease_expires_at=func.now() + timedelta(seconds=ttl_s),
                attempt=WorkflowEvaluationRow.attempt + 1,
                started_at=func.coalesce(WorkflowEvaluationRow.started_at, func.now()),
            )
            .returning(WorkflowEvaluationRow)
        )
        return _evaluation(row) if row else None


async def renew_evaluation_lease(
    sessions: async_sessionmaker[AsyncSession], evaluation_id: UUID, worker_id: str, ttl_s: float
) -> bool:
    async with sessions.begin() as session:
        found = await session.scalar(
            update(WorkflowEvaluationRow)
            .where(
                WorkflowEvaluationRow.id == evaluation_id,
                WorkflowEvaluationRow.worker_id == worker_id,
                WorkflowEvaluationRow.status == "running",
            )
            .values(lease_expires_at=func.now() + timedelta(seconds=ttl_s))
            .returning(WorkflowEvaluationRow.id)
        )
        return found is not None


async def release_evaluation(
    sessions: async_sessionmaker[AsyncSession], evaluation_id: UUID, worker_id: str
) -> None:
    """Give an unfinished step back, for a worker to take again."""
    async with sessions.begin() as session:
        await session.execute(
            update(WorkflowEvaluationRow)
            .where(
                WorkflowEvaluationRow.id == evaluation_id,
                WorkflowEvaluationRow.worker_id == worker_id,
                WorkflowEvaluationRow.status == "running",
            )
            .values(status="queued", worker_id=None, lease_expires_at=None, enqueued_at=None)
        )


async def held_evaluation(
    session: AsyncSession, evaluation_id: UUID, worker_id: str
) -> WorkflowEvaluationRow | None:
    """The row, locked, while `worker_id` still holds it."""
    row = await session.get(
        WorkflowEvaluationRow, evaluation_id, with_for_update=True, populate_existing=True
    )
    if row is None or row.worker_id != worker_id or row.status != "running":
        return None
    return row


def add_result(
    session: AsyncSession,
    evaluation: StoredEvaluation,
    *,
    side: str,
    case: WorkflowCase,
    attempt: int,
    result: GoldenResult,
    run_id: UUID | None,
) -> None:
    session.add(
        EvaluationResultRow(
            evaluation_id=evaluation.id,
            workspace_id=evaluation.workspace_id,
            workflow_id=evaluation.workflow_id,
            version=evaluation.version
            if side == "new"
            else (evaluation.previous_version or evaluation.version),
            side=side,
            case_id=case.id,
            case_hash=case.hash,
            rubric_hash=evaluation.rubric_hash,
            provider=evaluation.provider,
            attempt=attempt,
            status=result.status,
            score=result.score,
            result=result.model_dump(mode="json"),
            run_id=run_id,
        )
    )


def step_done(row: WorkflowEvaluationRow, *, status: str) -> None:
    """Leave the claim: `queued` for the next step, or `waiting` for the current run. A cancel
    asked for meanwhile does not wait for the run."""
    if status == "waiting" and row.cancel_requested_at is not None:
        status = "queued"
    row.status = status
    row.worker_id = None
    row.lease_expires_at = None
    row.enqueued_at = None
    row.attempt = 0


def finish_evaluation(
    session: AsyncSession, row: WorkflowEvaluationRow, status: str, failure: str | None = None
) -> None:
    step_done(row, status=status)
    row.failure = failure
    row.finished_at = func.now()
    audit(
        session,
        row.workspace_id,
        "workflow.evaluation_ended",
        actor_type="system",
        details={
            "workflow_id": row.workflow_id,
            "evaluation_id": str(row.id),
            "version": row.version,
            "status": status,
            "failure": failure,
        },
    )


@dataclass(frozen=True)
class Due:
    """What the sweep has to do: evaluations to announce on the queue, case runs past their time
    to stop, and `(evaluation, run)` of ended evaluations whose run may still be alive."""

    evaluations: list[UUID]
    overrun: list[UUID]
    orphaned: list[tuple[UUID, UUID]]


async def forget_case_run(sessions: async_sessionmaker[AsyncSession], evaluation_id: UUID) -> None:
    """Drop the current run of an ended evaluation, once it has been stopped."""
    async with sessions.begin() as session:
        await session.execute(
            update(WorkflowEvaluationRow)
            .where(
                WorkflowEvaluationRow.id == evaluation_id,
                WorkflowEvaluationRow.status.in_(FINISHED_STATUSES),
            )
            .values(current=None)
        )


async def due_evaluations(sessions: async_sessionmaker[AsyncSession], stale_s: float) -> Due:
    """Queue a waiting evaluation whose run has stopped or passed its time limit, a running one
    whose lease lapsed, and a queued one not announced for `stale_s`. A step claimed
    `MAX_STEP_ATTEMPTS` times ends the evaluation. A case run past its limit is stopped by the
    caller: the worker that would read the evaluation may be the one running it."""
    ids: list[UUID] = []
    overrun: list[UUID] = []
    orphaned: list[tuple[UUID, UUID]] = []
    async with sessions.begin() as session:
        lapsed = await session.scalars(
            select(WorkflowEvaluationRow)
            .where(
                WorkflowEvaluationRow.status == "running",
                WorkflowEvaluationRow.lease_expires_at < func.now(),
            )
            .with_for_update(skip_locked=True)
        )
        for row in lapsed:
            if row.attempt >= MAX_STEP_ATTEMPTS:
                finish_evaluation(session, row, "failed", "worker_lost")
            else:
                row.status = "queued"
                row.worker_id = None
                row.lease_expires_at = None
                row.enqueued_at = None
        await session.flush()
        waiting = await session.scalars(
            select(WorkflowEvaluationRow)
            .where(WorkflowEvaluationRow.status == "waiting")
            .with_for_update(skip_locked=True)
        )
        for row in waiting:
            current = _current(row.current)
            if current is None or await case_run_due(
                session, current.run_id, timeout_of(row, current.case)
            ):
                row.status = "queued"
                row.enqueued_at = None
                if current is not None:
                    status = await session.scalar(
                        select(Run.status).where(Run.id == current.run_id)
                    )
                    if status not in (None, *STOPPED_RUN_STATUSES):
                        overrun.append(current.run_id)
                        row.current = current_json(replace(current, overran=True))
        await session.flush()
        queued = await session.scalars(
            select(WorkflowEvaluationRow)
            .where(
                WorkflowEvaluationRow.status == "queued",
                or_(
                    WorkflowEvaluationRow.enqueued_at.is_(None),
                    WorkflowEvaluationRow.enqueued_at < func.now() - timedelta(seconds=stale_s),
                ),
            )
            .with_for_update(skip_locked=True)
        )
        for row in queued:
            row.enqueued_at = func.now()
            ids.append(row.id)
        ended = await session.scalars(
            select(WorkflowEvaluationRow).where(
                WorkflowEvaluationRow.status.in_(FINISHED_STATUSES),
                WorkflowEvaluationRow.current.is_not(None),
            )
        )
        for row in ended:
            if current := _current(row.current):
                orphaned.append((row.id, current.run_id))
    return Due(ids, overrun, orphaned)


def timeout_of(row: WorkflowEvaluationRow, case_id: str) -> int:
    return next(
        (int(str(c["timeout_s"])) for c in row.cases if isinstance(c, dict) and c["id"] == case_id),
        0,
    )


async def case_run_due(session: AsyncSession, run_id: UUID, timeout_s: int) -> bool:
    """Whether a case run has stopped, or has had its time: `timeout_s` from when it started, or
    from when it was created while it is still queued."""
    run = await session.get(Run, run_id, populate_existing=True)
    if run is None or run.status in STOPPED_RUN_STATUSES:
        return True
    since = run.started_at or run.created_at
    now = await session.scalar(select(func.now()))
    assert now is not None
    return now >= since + timedelta(seconds=timeout_s)


# --- what a publish dialog shows --------------------------------------------------------------


@dataclass(frozen=True)
class CaseChange:
    """A change to the cases or the rubric since the last publication."""

    action: str
    case: str | None
    at: datetime


async def published_since(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, target: Target
) -> datetime | None:
    """When `target` was last published or offered."""
    if target == "composite":
        return await session.scalar(
            select(func.max(WorkflowPublication.published_at)).where(
                WorkflowPublication.workspace_id == workspace_id,
                WorkflowPublication.workflow_id == workflow_id,
            )
        )
    row = await session.scalar(
        select(WorkspaceTemplate)
        .where(
            WorkspaceTemplate.workspace_id == workspace_id,
            WorkspaceTemplate.workflow_id == workflow_id,
        )
        .order_by(WorkspaceTemplate.id.desc())
        .limit(1)
    )
    return (row.published_at or row.promoted_at) if row else None


async def case_changes(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, target: Target
) -> list[CaseChange]:
    """Every case and rubric change since the last publication of `target`, oldest first: the
    audited way around the gate."""
    since = await published_since(session, workspace_id, workflow_id, target)
    if since is None:
        return []
    rows = await session.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.workspace_id == workspace_id,
            AuditEvent.action.in_(
                (
                    "workflow.case_added",
                    "workflow.case_replaced",
                    "workflow.case_deleted",
                    "workflow.rubric_changed",
                )
            ),
            AuditEvent.details["workflow_id"].astext == workflow_id,
            AuditEvent.at > since,
        )
        .order_by(AuditEvent.id)
    )
    return [
        CaseChange(r.action, str(r.details["case"]) if "case" in r.details else None, r.at)
        for r in rows
    ]


@dataclass(frozen=True)
class PlannedRuns:
    """What an evaluation would run before any case is found worse."""

    runs: int
    cost_limit_usd: float
    reused: int
    """The cases whose previous result is reused."""


async def planned_runs(
    session: AsyncSession,
    workspace_id: UUID,
    workflow_id: str,
    version: int,
    target: Target,
    provider: str,
) -> PlannedRuns:
    cases = [c.case for c in await list_cases(session, workspace_id, workflow_id)]
    previous = await previous_version(session, workspace_id, workflow_id, target)
    missing: list[WorkflowCase] = []
    reused = 0
    if previous is not None and previous != version:
        stored = await get_rubric(session, workspace_id, workflow_id)
        held = await reusable_results(
            session,
            workspace_id,
            workflow_id,
            previous,
            cases,
            stored.hash if stored else "",
            provider,
        )
        reused = len(held)
        missing = [c for c in cases if c.id not in held]
    cost = sum(c.budget_usd for c in [*cases, *missing])
    return PlannedRuns(runs=len(cases) + len(missing), cost_limit_usd=round(cost, 4), reused=reused)
