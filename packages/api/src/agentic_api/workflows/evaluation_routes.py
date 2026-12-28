"""The golden cases, rubric, evaluations and publishing gate of a stored workflow (17.3)."""

from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.runs.routes import existing_workspace
from agentic_api.workflows.case_from_run import RunNotUsableError, propose_case
from agentic_api.workflows.evaluation_models import (
    CaseChangeOut,
    CaseFromRunRequest,
    CaseOut,
    CaseProblemDetail,
    CaseProposalOut,
    CaseRequest,
    CasesResponse,
    EvaluationOut,
    GateOut,
    GateRefusedDetail,
    PlannedRunsOut,
    PublishTarget,
    RubricOut,
    RubricRequest,
    StartEvaluationRequest,
)
from agentic_api.workflows.evaluation_shown import (
    case_out,
    decisions_out,
    evaluation_out,
    sealed_ids,
)
from agentic_engine.golden import WorkflowCase, check_case
from agentic_engine.golden.rubric import Rubric
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_runtime import Provider
from agentic_store import (
    MAX_CASES,
    CaseExistsError,
    CaseLimitError,
    CaseNotFoundError,
    CaseSealedError,
    EvaluationEndedError,
    EvaluationNotFoundError,
    EvaluationRunningError,
    GateRefusedError,
    GateReport,
    RubricNeededError,
    StoredEvaluation,
    WorkflowGoneError,
    WorkflowNotFoundError,
    add_case,
    case_changes,
    create_evaluation,
    delete_case,
    delete_rubric,
    enqueue_evaluation,
    gate_for,
    get_case,
    get_evaluation,
    get_provider_settings,
    get_rubric,
    get_workflow_version,
    latest_evaluation,
    latest_results,
    list_cases,
    list_github_user_connections,
    planned_runs,
    replace_case,
    request_evaluation_cancel,
    resolve_workflow,
    results_of,
    set_rubric,
)

router = APIRouter(prefix="/workflows", tags=["evaluations"])

Workspace = Annotated[UUID, Depends(existing_workspace)]

_REFUSALS = {
    "not_evaluated": "this version has not been evaluated on the workflow's golden cases",
    "evaluation_incomplete": "a golden case could not be judged",
    "scored_worse": "this version does worse on the golden cases than the published one",
}


def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.app.state.sessions


def _refused(code: str, message: str, status_code: int, problems: Sequence[str] = ()):
    detail = CaseProblemDetail(code=code, message=message, problems=list(problems))  # pyright: ignore
    return HTTPException(status_code, detail.model_dump())


def _not_found(what: Exception) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, str(what))


async def gate_refusal(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, report: GateReport
) -> HTTPException:
    """The `409` of a publication the gate refuses, naming each case."""
    cases = [c.case for c in await list_cases(session, workspace_id, workflow_id)]
    detail = GateRefusedDetail(
        code=report.code,  # pyright: ignore[reportArgumentType]
        message=_REFUSALS[report.code],
        cases=decisions_out(report.decision.cases, sealed_ids(cases)),
        overridable=report.overridable,
    )
    return HTTPException(status.HTTP_409_CONFLICT, detail.model_dump(mode="json"))


async def refused_publication(
    request: Request, workspace_id: UUID, workflow_id: str, error: GateRefusedError
) -> HTTPException:
    async with _sessions(request)() as session:
        return await gate_refusal(session, workspace_id, workflow_id, error.report)


async def _spec(
    request: Request, workspace_id: UUID, workflow_id: str, version: int | None
) -> tuple[WorkflowSpec, int]:
    """The version's spec with what it calls expanded."""
    sessions = _sessions(request)
    try:
        stored = await get_workflow_version(sessions, workspace_id, workflow_id, version)
    except WorkflowNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"workflow {e} not found") from e
    resolved = await resolve_workflow(sessions, workspace_id, parse_spec(stored.spec))
    return resolved.spec, stored.version


async def _parsed(
    request: Request,
    workspace_id: UUID,
    workflow_id: str,
    body: CaseRequest,
    case_id: str | None = None,
) -> WorkflowCase:
    """The case of the request, checked against the workflow's latest version."""
    raw = dict(body.case)
    if body.sealed is not None:
        raw["sealed"] = body.sealed
    try:
        case = WorkflowCase.model_validate(raw)
    except ValidationError as e:
        # The place and the reason, never the value: a sealed case's stay hidden.
        problems = [
            f"{'.'.join(str(p) for p in error['loc']) or 'case'}: {error['msg']}"
            for error in e.errors(include_input=False, include_url=False)
        ]
        raise _refused(
            "invalid_case",
            "this is not a golden case",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            problems,
        ) from None
    if case_id is not None and case.id != case_id:
        raise _refused(
            "invalid_case",
            f"the case's id is not {case_id!r}",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    spec, _ = await _spec(request, workspace_id, workflow_id, None)
    async with _sessions(request)() as session:
        rubric = await get_rubric(session, workspace_id, workflow_id)
    if problems := check_case(case, spec, has_rubric=rubric is not None):
        raise _refused(
            "case_does_not_fit",
            "the case cannot be run on the workflow's latest version",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            problems,
        )
    return case


@router.get(
    "/{workflow_id}/cases",
    operation_id="listWorkflowCases",
    responses={404: {"description": "No such workspace or workflow"}},
)
async def cases(workflow_id: str, request: Request, workspace_id: Workspace) -> CasesResponse:
    """The workflow's golden cases with their last result. A sealed case has its name, result and
    run only."""
    await _spec(request, workspace_id, workflow_id, None)
    async with _sessions(request)() as session:
        stored = await list_cases(session, workspace_id, workflow_id)
        last = await latest_results(session, workspace_id, workflow_id, [c.case for c in stored])
    return CasesResponse(
        items=[case_out(c, last.get(c.case.id)) for c in stored], max_cases=MAX_CASES
    )


@router.post(
    "/{workflow_id}/cases/from-run",
    operation_id="proposeWorkflowCase",
    responses={
        404: {"description": "No such workflow, or no such run of it"},
        409: {"description": "`run_not_usable`"},
    },
)
async def case_from_run(
    workflow_id: str, body: CaseFromRunRequest, request: Request, workspace_id: Workspace
) -> CaseProposalOut:
    """A golden case proposed from a stopped run of the workflow. Nothing is stored: the person
    saves it with `POST /cases`."""
    try:
        proposal = await propose_case(_sessions(request), workspace_id, workflow_id, body.run_id)
    except RunNotUsableError as e:
        raise _refused("run_not_usable", str(e), status.HTTP_409_CONFLICT) from None
    if proposal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such run of this workflow")
    return proposal


@router.post(
    "/{workflow_id}/cases",
    operation_id="addWorkflowCase",
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"description": "No such workspace or workflow"},
        409: {"model": CaseProblemDetail, "description": "`case_exists` or `case_limit`"},
        422: {"model": CaseProblemDetail, "description": "`invalid_case` or `case_does_not_fit`"},
    },
)
async def add(
    workflow_id: str, body: CaseRequest, request: Request, workspace_id: Workspace
) -> CaseOut:
    """Add a golden case. Audited with its id and hash only."""
    case = await _parsed(request, workspace_id, workflow_id, body)
    try:
        async with _sessions(request).begin() as session:
            stored = await add_case(session, workspace_id, workflow_id, case)
    except WorkflowGoneError as e:
        raise _not_found(e) from e
    except CaseExistsError as e:
        raise _refused("case_exists", str(e), status.HTTP_409_CONFLICT) from e
    except CaseLimitError as e:
        raise _refused("case_limit", str(e), status.HTTP_409_CONFLICT) from e
    return case_out(stored)


@router.put(
    "/{workflow_id}/cases/{case_id}",
    operation_id="replaceWorkflowCase",
    responses={
        404: {"description": "No such workspace, workflow or case"},
        409: {"model": CaseProblemDetail, "description": "`case_sealed`"},
        422: {"model": CaseProblemDetail, "description": "`invalid_case` or `case_does_not_fit`"},
    },
)
async def replace(
    workflow_id: str,
    case_id: str,
    body: CaseRequest,
    request: Request,
    workspace_id: Workspace,
) -> CaseOut:
    """Replace a golden case. A sealed one stays sealed, and a `sealed` left unset keeps what the
    case was. Audited."""
    async with _sessions(request)() as session:
        try:
            before = await get_case(session, workspace_id, workflow_id, case_id)
        except CaseNotFoundError as e:
            raise _not_found(e) from e
    if body.sealed is None and "sealed" not in body.case:
        body = body.model_copy(update={"sealed": before.case.sealed})
    case = await _parsed(request, workspace_id, workflow_id, body, case_id)
    try:
        async with _sessions(request).begin() as session:
            stored = await replace_case(session, workspace_id, workflow_id, case)
    except (CaseNotFoundError, WorkflowGoneError) as e:
        raise _not_found(e) from e
    except CaseSealedError as e:
        raise _refused("case_sealed", str(e), status.HTTP_409_CONFLICT) from e
    return case_out(stored)


@router.delete(
    "/{workflow_id}/cases/{case_id}",
    operation_id="deleteWorkflowCase",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={404: {"description": "No such workspace, workflow or case"}},
)
async def delete(workflow_id: str, case_id: str, request: Request, workspace_id: Workspace) -> None:
    """Delete a golden case. The way around the gate, and audited as such: the publish dialog
    lists the changes since the last publication."""
    try:
        async with _sessions(request).begin() as session:
            await delete_case(session, workspace_id, workflow_id, case_id)
    except (CaseNotFoundError, WorkflowGoneError) as e:
        raise _not_found(e) from e


@router.get(
    "/{workflow_id}/rubric",
    operation_id="getWorkflowRubric",
    responses={404: {"description": "No such workspace or workflow"}},
)
async def rubric(workflow_id: str, request: Request, workspace_id: Workspace) -> RubricOut:
    await _spec(request, workspace_id, workflow_id, None)
    async with _sessions(request)() as session:
        stored = await get_rubric(session, workspace_id, workflow_id)
    if stored is None:
        return RubricOut(rubric=None)
    return RubricOut(rubric=stored.rubric.model_dump(mode="json"), updated_at=stored.updated_at)


@router.put(
    "/{workflow_id}/rubric",
    operation_id="setWorkflowRubric",
    responses={
        404: {"description": "No such workspace or workflow"},
        422: {"model": CaseProblemDetail, "description": "`invalid_case`: not a rubric"},
    },
)
async def put_rubric(
    workflow_id: str, body: RubricRequest, request: Request, workspace_id: Workspace
) -> RubricOut:
    """Set the rubric the judge scores the workflow's cases against (17.2's format)."""
    try:
        parsed = Rubric.model_validate(body.rubric)
    except ValidationError as e:
        problems = [
            f"{'.'.join(str(p) for p in error['loc']) or 'rubric'}: {error['msg']}"
            for error in e.errors(include_input=False, include_url=False)
        ]
        raise _refused(
            "invalid_case",
            "this is not a rubric",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            problems,
        ) from None
    try:
        async with _sessions(request).begin() as session:
            stored = await set_rubric(session, workspace_id, workflow_id, parsed)
    except WorkflowGoneError as e:
        raise _not_found(e) from e
    return RubricOut(rubric=stored.rubric.model_dump(mode="json"), updated_at=stored.updated_at)


@router.delete(
    "/{workflow_id}/rubric",
    operation_id="deleteWorkflowRubric",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        404: {"description": "No such workspace or workflow"},
        409: {"model": CaseProblemDetail, "description": "`case_does_not_fit`: a case needs it"},
    },
)
async def remove_rubric(workflow_id: str, request: Request, workspace_id: Workspace) -> None:
    try:
        async with _sessions(request).begin() as session:
            await delete_rubric(session, workspace_id, workflow_id)
    except WorkflowGoneError as e:
        raise _not_found(e) from e
    except RubricNeededError as e:
        raise _refused("case_does_not_fit", str(e), status.HTTP_409_CONFLICT) from e


async def _provider(
    request: Request, workspace_id: UUID, body: StartEvaluationRequest
) -> tuple[Provider, tuple[UUID, str] | None]:
    sessions = _sessions(request)
    settings = await get_provider_settings(sessions, workspace_id)
    provider: Provider = body.provider or settings.default_provider or "claude"
    if provider != "copilot":
        return provider, None
    people = [
        p
        for p in await list_github_user_connections(sessions, workspace_id)
        if p.needs_attention is None
    ]
    if body.copilot_connection_id is not None:
        people = [p for p in people if p.id == body.copilot_connection_id]
    if len(people) != 1:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "code": "copilot_connection_required",
                "message": "choose a usable personal GitHub connection (`copilot_connection_id`)",
            },
        )
    return provider, (people[0].id, people[0].login)


async def _evaluation(
    session: AsyncSession, workspace_id: UUID, workflow_id: str, evaluation: StoredEvaluation
) -> EvaluationOut:
    current = [c.case for c in await list_cases(session, workspace_id, workflow_id)]
    results = await results_of(session, evaluation.id)
    return evaluation_out(evaluation, results, sealed_ids(current))


@router.post(
    "/{workflow_id}/evaluations",
    operation_id="startWorkflowEvaluation",
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"description": "No such workspace, workflow or version"},
        409: {
            "description": "`evaluation_running`, `no_cases` or `copilot_connection_required`",
        },
        422: {"model": CaseProblemDetail, "description": "`case_does_not_fit` this version"},
    },
)
async def start(
    workflow_id: str, body: StartEvaluationRequest, request: Request, workspace_id: Workspace
) -> EvaluationOut:
    """Run the workflow's golden cases on a version, one by one, and the previous published
    version on any case it has no usable result for. A case that writes stops at its first write
    gate and its run is cancelled: nothing is approved."""
    spec, _ = await _spec(request, workspace_id, workflow_id, body.version)
    async with _sessions(request)() as session:
        stored = await list_cases(session, workspace_id, workflow_id)
        rubric_stored = await get_rubric(session, workspace_id, workflow_id)
    problems: list[str] = []
    for c in stored:
        found = check_case(c.case, spec, has_rubric=rubric_stored is not None)
        if found and c.case.sealed:
            problems.append(f"{c.case.id}: this sealed case does not fit the version")
        else:
            problems += [f"{c.case.id}: {p}" for p in found]
    if problems:
        raise _refused(
            "case_does_not_fit",
            f"some cases cannot be run on version {body.version}",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            problems,
        )
    provider, connection = await _provider(request, workspace_id, body)
    try:
        async with _sessions(request).begin() as session:
            created = await create_evaluation(
                session,
                workspace_id,
                workflow_id,
                version=body.version,
                target=body.target,
                provider=provider,
                copilot_connection=connection,
            )
    except WorkflowGoneError as e:
        raise _not_found(e) from e
    except CaseNotFoundError as e:
        raise HTTPException(
            status.HTTP_409_CONFLICT, {"code": "no_cases", "message": str(e)}
        ) from e
    except EvaluationRunningError as e:
        raise HTTPException(
            status.HTTP_409_CONFLICT, {"code": "evaluation_running", "message": str(e)}
        ) from e
    await enqueue_evaluation(request.app.state.redis, created.id)
    async with _sessions(request)() as session:
        return await _evaluation(session, workspace_id, workflow_id, created)


@router.get(
    "/{workflow_id}/evaluations/{evaluation_id}",
    operation_id="getWorkflowEvaluation",
    responses={404: {"description": "No such workspace, workflow or evaluation"}},
)
async def evaluation(
    workflow_id: str, evaluation_id: UUID, request: Request, workspace_id: Workspace
) -> EvaluationOut:
    async with _sessions(request)() as session:
        try:
            stored = await get_evaluation(session, workspace_id, workflow_id, evaluation_id)
        except EvaluationNotFoundError as e:
            raise _not_found(e) from e
        return await _evaluation(session, workspace_id, workflow_id, stored)


@router.post(
    "/{workflow_id}/evaluations/{evaluation_id}/cancel",
    operation_id="cancelWorkflowEvaluation",
    responses={
        404: {"description": "No such workspace, workflow or evaluation"},
        409: {"description": "`evaluation_ended`"},
    },
)
async def cancel(
    workflow_id: str, evaluation_id: UUID, request: Request, workspace_id: Workspace
) -> EvaluationOut:
    """Stop an evaluation; its current run is cancelled."""
    try:
        async with _sessions(request).begin() as session:
            stored = await request_evaluation_cancel(
                session, workspace_id, workflow_id, evaluation_id
            )
    except EvaluationNotFoundError as e:
        raise _not_found(e) from e
    except EvaluationEndedError as e:
        raise HTTPException(
            status.HTTP_409_CONFLICT, {"code": "evaluation_ended", "message": str(e)}
        ) from e
    await enqueue_evaluation(request.app.state.redis, evaluation_id)
    async with _sessions(request)() as session:
        return await _evaluation(session, workspace_id, workflow_id, stored)


@router.get(
    "/{workflow_id}/gate",
    operation_id="getWorkflowGate",
    responses={404: {"description": "No such workspace, workflow or version"}},
)
async def gate(
    workflow_id: str,
    request: Request,
    workspace_id: Workspace,
    version: Annotated[int, Query(ge=1)],
    target: PublishTarget,
    provider: Annotated[
        Provider | None, Query(description="For `planned`; default: the workspace's.")
    ] = None,
) -> GateOut:
    """Whether the version may be published, what each golden case says, what would be run and
    what changed in the cases since the last publication."""
    await _spec(request, workspace_id, workflow_id, version)
    sessions = _sessions(request)
    settings = await get_provider_settings(sessions, workspace_id)
    chosen: Provider = provider or settings.default_provider or "claude"
    async with sessions() as session:
        report = await gate_for(session, workspace_id, workflow_id, version, target)
        current = [c.case for c in await list_cases(session, workspace_id, workflow_id)]
        latest = await latest_evaluation(session, workspace_id, workflow_id, version)
        shown = await _evaluation(session, workspace_id, workflow_id, latest) if latest else None
        changes = await case_changes(session, workspace_id, workflow_id, target)
        plan = await planned_runs(session, workspace_id, workflow_id, version, target, chosen)
    return GateOut(
        version=version,
        target=target,
        previous_version=report.previous_version,
        cases=report.cases,
        allowed=report.allowed,
        code=None if report.allowed else report.code,  # pyright: ignore[reportArgumentType]
        overridable=report.overridable,
        state=report.state if report.allowed else None,  # pyright: ignore[reportArgumentType]
        results=decisions_out(report.decision.cases, sealed_ids(current)),
        evaluation=shown,
        changes=[
            CaseChangeOut(action=c.action, case=c.case, at=c.at)  # pyright: ignore
            for c in changes
        ],
        planned=PlannedRunsOut(
            runs=plan.runs, cost_limit_usd=plan.cost_limit_usd, reused=plan.reused
        ),
    )
