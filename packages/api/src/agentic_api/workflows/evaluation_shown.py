"""What the API returns of cases, results and evaluations (17.3). Every response goes through
these functions, so a sealed case is cut down here and nowhere else: its name, its result and its
runs, never what it expects, which checks failed or the judge's reasons."""

from collections.abc import Iterable, Sequence
from uuid import UUID

from agentic_api.evals.models import EvalCaseOut, EvalPublicationOut, EvalRunOut
from agentic_api.workflows.evaluation_models import (
    CaseItemOut,
    CaseOut,
    CaseResultOut,
    CurrentCaseOut,
    EvaluationOut,
    GateCaseOut,
    GateRecordOut,
    ScoreOut,
    UnmetFloorOut,
)
from agentic_engine.golden import (
    CaseDecision,
    CaseFigures,
    Score,
    WorkflowCase,
    confirmed,
    is_worse,
)
from agentic_store import (
    FINISHED_STATUSES,
    GateRecord,
    StoredCase,
    StoredEvaluation,
    StoredResult,
)

# A sealed case's `sealed` flag may be set after an evaluation froze it, so the current flag and
# the frozen one are both looked at.


def sealed_ids(*case_lists: Iterable[WorkflowCase]) -> set[str]:
    return {c.id for cases in case_lists for c in cases if c.sealed}


def score_out(score: Score | None, sealed: bool) -> ScoreOut | None:
    if score is None:
        return None
    return ScoreOut(
        status=score.status,
        score=score.score,
        run_id=UUID(score.run_id) if score.run_id else None,
        unmet=[]
        if sealed
        else [UnmetFloorOut(check=u.check, floor=u.floor, score=u.score) for u in score.unmet],
    )


def result_out(stored: StoredResult, version: int, sealed: bool) -> CaseResultOut:
    result = stored.result
    shown = CaseResultOut(
        case=stored.case_id,
        version=version,
        side="previous" if stored.side == "previous" else "new",
        attempt=stored.attempt,
        status=result.status,
        score=result.score,
        run_id=stored.run_id,
    )
    if sealed:
        return shown
    verdict = result.verdict
    return shown.model_copy(
        update={
            "items": [CaseItemOut(what=i.what, held=i.held, reason=i.reason) for i in result.items],
            "error": result.error,
            "judge_score": verdict.score if verdict else None,
            "judge_reasons": (verdict.reasons or None) if verdict else None,
            "cost_usd": result.usage.cost_usd,
        }
    )


def eval_case_out(figures: CaseFigures, accepted: str | None = None) -> EvalCaseOut:
    """A case's row on the Evals page (17.4)."""
    shown = EvalCaseOut(
        case=figures.case,
        sealed=figures.sealed,
        status=figures.status,
        score=figures.score,
        runs=[EvalRunOut(status=r.status, score=r.score, run_id=r.run_id) for r in figures.runs],
    )
    if figures.sealed:
        return shown
    return shown.model_copy(
        update={
            "judge": figures.judge,
            "trajectory": figures.trajectory,
            "cost_usd": figures.cost_usd,
            "cost_partial": figures.cost_partial,
            "unmet": [
                UnmetFloorOut(check=u.check, floor=u.floor, score=u.score) for u in figures.unmet
            ],
            "accepted": accepted,
        }
    )


def eval_publication_out(record: GateRecord) -> EvalPublicationOut | None:
    gate = gate_record_out(record.gate)
    if gate is None:
        return None
    return EvalPublicationOut(
        target="composite" if record.target == "composite" else "template",
        state=gate.state,
        cases=gate.cases,
        passed=gate.passed,
        override_reason=gate.override_reason,
        at=record.at,
    )


def case_out(stored: StoredCase, last: tuple[int, StoredResult] | None = None) -> CaseOut:
    case = stored.case
    return CaseOut(
        id=case.id,
        sealed=case.sealed,
        definition=None if case.sealed else case.model_dump(mode="json"),
        last_result=result_out(last[1], last[0], case.sealed) if last else None,
        created_at=stored.created_at,
        updated_at=stored.updated_at,
    )


def decisions_out(cases: Sequence[CaseDecision], sealed: set[str]) -> list[GateCaseOut]:
    return [
        GateCaseOut(
            case=c.case,
            sealed=c.case in sealed,
            verdict=c.verdict,
            before=score_out(c.before, c.case in sealed),
            after=score_out(c.after, c.case in sealed),
        )
        for c in cases
    ]


def evaluation_out(
    evaluation: StoredEvaluation, results: Sequence[StoredResult], sealed: set[str]
) -> EvaluationOut:
    sealed = sealed | sealed_ids(evaluation.cases)
    comparing = (
        evaluation.previous_version is not None
        and evaluation.previous_version != evaluation.version
    )
    missing = sum(c.id not in evaluation.before for c in evaluation.cases) if comparing else 0
    ran_previous = sum(r.side == "previous" for r in results)
    extra = 0
    new: dict[str, list[StoredResult]] = {}
    for r in results:
        if r.side == "new":
            new.setdefault(r.case_id, []).append(r)
    for case_id, attempts in new.items():
        before = evaluation.before.get(case_id)
        if comparing and before is not None and is_worse(before, attempts[0].result):
            still = confirmed(before, [a.result for a in attempts]) == "pending"
            extra += len(attempts) - 1 + (1 if still else 0)
    planned = len(evaluation.cases) + missing + ran_previous + extra
    current = evaluation.current
    return EvaluationOut(
        id=evaluation.id,
        version=evaluation.version,
        previous_version=evaluation.previous_version,
        target=evaluation.target,
        provider=evaluation.provider,
        status=evaluation.status,  # pyright: ignore[reportArgumentType]
        failure=evaluation.failure,
        cancel_requested=evaluation.cancel_requested_at is not None,
        cases=len(evaluation.cases),
        done=len(results),
        planned=max(planned, len(results)),
        current=CurrentCaseOut(
            case=current.case,
            side="previous" if current.side == "previous" else "new",
            run_id=current.run_id,
        )
        if current and not current.stored and evaluation.status not in FINISHED_STATUSES
        else None,
        results=[
            result_out(
                r,
                evaluation.version
                if r.side == "new"
                else (evaluation.previous_version or evaluation.version),
                r.case_id in sealed,
            )
            for r in results
        ],
        created_at=evaluation.created_at,
        finished_at=evaluation.finished_at,
    )


def gate_record_out(record: object) -> GateRecordOut | None:
    if not isinstance(record, dict):
        return None
    return GateRecordOut.model_validate(
        {k: v for k, v in record.items() if k in GateRecordOut.model_fields}  # pyright: ignore
    )
