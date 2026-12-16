"""The Flow Architect's drafts (9.4): a goal is drafted as a queued worker job, read back while it
runs, and accepted by a person as a workflow. Nothing here runs a draft or saves a workflow on its
own: `POST` stores and queues, `accept` is the only route that creates a workflow.

Threads (9.5): a conversation about a workflow is a thread, and each chat turn is a draft in it
(`POST /architect/drafts/{id}/messages`, `POST /architect/threads`). A turn's proposal is accepted
on the canvas, never here: the person's decision is only recorded (`.../decision`)."""

import logging
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import JsonValue, TypeAdapter, ValidationError
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.architect.models import (
    MAX_GOAL_CHARS,
    MAX_GOAL_FILE_BYTES,
    MAX_MESSAGE_CHARS,
    DecisionIn,
    DecisionView,
    DraftAccept,
    DraftAccepted,
    DraftBasedOn,
    DraftBasedWorkflow,
    DraftBaseOut,
    DraftCancelled,
    DraftCreate,
    DraftErrorCode,
    DraftErrorDetail,
    DraftEventOut,
    DraftEvents,
    DraftLaunch,
    DraftPage,
    DraftRound,
    DraftRow,
    DraftRunRef,
    DraftUsage,
    DraftView,
    GoalFileText,
    GoalSection,
    MessageIn,
    ThreadIn,
    ThreadList,
    ThreadRow,
    ThreadView,
)
from agentic_api.runs.routes import existing_workspace
from agentic_api.spec_files import (
    NO_GITHUB_FOR_FILE,
    RunSpecFile,
    SpecFileError,
    SpecFileSource,
    load_spec_file,
)
from agentic_api.workspaces.models import to_usd
from agentic_engine.architect_goal_file import outline
from agentic_engine.estimate import Estimate
from agentic_engine.nodes import blank_spec
from agentic_engine.spec import GraphOp, OpError, ValidationIssue, apply_graph_ops
from agentic_engine.templates import get_template
from agentic_github import GithubApiError, InstallationNotFoundError
from agentic_runtime import Provider
from agentic_store import (
    DecisionRecordedError,
    DraftAlreadyAcceptedError,
    DraftEndedError,
    DraftNotFoundError,
    DraftNotValidError,
    InvalidDraftCursorError,
    NoProposalError,
    StoredDraft,
    TemplateGoneError,
    ThreadNotFoundError,
    ThreadOtherWorkflowError,
    TurnInProgressError,
    VersionConflictError,
    WorkflowExistsError,
    WorkflowNotFoundError,
    accept_draft,
    create_draft,
    create_thread,
    create_turn,
    enqueue_draft,
    get_draft,
    get_github_installation,
    get_github_user_connection,
    get_policy_overrides,
    get_provider_settings,
    get_thread,
    get_workflow_version,
    goal_file_in_effect,
    list_draft_events,
    list_drafts,
    list_threads,
    record_decision,
    request_draft_cancel,
    template_start_in,
)
from agentic_tools.architect import check_ops

log = logging.getLogger(__name__)

router = APIRouter(prefix="/architect/drafts", tags=["architect"])
threads_router = APIRouter(prefix="/architect/threads", tags=["architect"])

Workspace = Annotated[UUID, Depends(existing_workspace)]

_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_OPS = TypeAdapter[list[GraphOp]](list[GraphOp])


def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.app.state.sessions


def _refused(http_status: int, code: DraftErrorCode, message: str, **more: Any) -> HTTPException:
    detail = DraftErrorDetail(code=code, message=message, **more)
    return HTTPException(http_status, detail.model_dump(mode="json", exclude_none=True))


def _unprocessable(code: DraftErrorCode, message: str) -> HTTPException:
    return _refused(status.HTTP_422_UNPROCESSABLE_CONTENT, code, message)


def _conflict(code: DraftErrorCode, message: str, **more: Any) -> HTTPException:
    return _refused(status.HTTP_409_CONFLICT, code, message, **more)


def _not_found(draft_id: UUID) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"draft {draft_id} not found")


# --- what the page reads -----------------------------------------------------------------------


def _result(draft: StoredDraft) -> dict[str, Any]:
    return cast(dict[str, Any], draft.result or {})


def _usage(result: dict[str, Any]) -> DraftUsage | None:
    usage = result.get("usage")
    return DraftUsage.model_validate(usage) if isinstance(usage, dict) else None


def _active_ms(draft: StoredDraft) -> int | None:
    if draft.started_at is None:
        return None
    end = draft.finished_at or datetime.now(UTC)
    return max(0, round((end - draft.started_at).total_seconds() * 1000))


def _file_view(raw: dict[str, JsonValue] | None) -> RunSpecFile | None:
    """A stored goal file without its text."""
    if raw is None:
        return None
    return RunSpecFile.model_validate({k: v for k, v in raw.items() if k != "text"})


def _outline(raw: dict[str, JsonValue] | None) -> list[GoalSection]:
    if raw is None:
        return []
    return [
        GoalSection.model_validate(s.as_dict())
        for s in outline(str(raw.get("text") or ""), str(raw.get("name") or ""))
    ]


def _row(draft: StoredDraft) -> DraftRow:
    result = _result(draft)
    usage = _usage(result)
    return DraftRow(
        id=draft.id,
        goal=draft.goal,
        repo=draft.repo,
        status=cast(Any, draft.status),
        failure=draft.failure,
        rounds=len(result.get("rounds") or []),
        cost_usd=usage.cost_usd if usage else None,
        created_at=draft.created_at,
        finished_at=draft.finished_at,
        accepted_workflow_id=draft.accepted_workflow_id,
        accepted_version=draft.accepted_version,
        thread_id=draft.thread_id,
        kind=cast(Any, draft.kind),
        goal_file=_file_view(draft.goal_file),
    )


def _decision(draft: StoredDraft) -> DecisionView | None:
    if draft.decision is None:
        return None
    return DecisionView.model_validate({**draft.decision, "decided_at": draft.decided_at})


def _based_on(result: dict[str, Any]) -> DraftBasedOn | None:
    raw = result.get("based_on")
    if not isinstance(raw, dict):
        return None
    based = cast(dict[str, Any], raw)
    template = get_template(str(based.get("template_id")))
    recorded = based.get("workflow")
    workflow: DraftBasedWorkflow | None = None
    if isinstance(recorded, dict):
        found = cast(dict[str, Any], recorded)
        version = found.get("version")
        workflow = DraftBasedWorkflow(
            id=str(found.get("id")), version=version if isinstance(version, int) else 0
        )
    name = based.get("template_name")
    return DraftBasedOn(
        template_id=str(based.get("template_id")),
        template_name=template.name if template else (name if isinstance(name, str) else None),
        parameters=based.get("parameters") or {},
        workflow=workflow,
    )


def _estimate(raw: object) -> Estimate | None:
    """A stored estimate, or `None` when it is absent or no longer the shape `Estimate` has."""
    if not isinstance(raw, dict):
        return None
    try:
        return Estimate.model_validate(raw)
    except ValidationError:
        return None


def _view(draft: StoredDraft) -> DraftView:
    result = _result(draft)
    return DraftView(
        id=draft.id,
        goal=draft.goal,
        repo=draft.repo,
        base=DraftBaseOut(
            name=draft.base_name,
            workflow_id=draft.base_workflow_id,
            base_version=draft.base_version,
        ),
        mode=cast(Any, draft.mode),
        budget_usd=float(draft.budget_usd) if draft.budget_usd is not None else None,
        launch=DraftLaunch.model_validate(draft.launch) if draft.launch is not None else None,
        run=DraftRunRef(id=draft.run_id) if draft.run_id is not None else None,
        provider=cast(Provider, draft.provider),
        model=draft.model,
        copilot_connection_id=draft.copilot_connection_id,
        status=cast(Any, draft.status),
        failure=draft.failure,
        rounds=[DraftRound.model_validate(r) for r in cast(list[Any], result.get("rounds") or [])],
        ops=result.get("ops") or [],
        spec=result.get("spec"),
        issues=result.get("issues") or [],
        op_error=result.get("op_error"),
        usage=_usage(result),
        final_text=result.get("final_text") or "",
        attempt=draft.attempt,
        created_at=draft.created_at,
        started_at=draft.started_at,
        finished_at=draft.finished_at,
        active_ms=_active_ms(draft),
        cancel_requested=draft.cancel_requested_at is not None,
        accepted_workflow_id=draft.accepted_workflow_id,
        accepted_version=draft.accepted_version,
        accepted_at=draft.accepted_at,
        thread_id=draft.thread_id,
        kind=cast(Any, draft.kind),
        pending_ops=cast(list[dict[str, JsonValue]] | None, draft.pending_ops),
        decision=_decision(draft),
        based_on=_based_on(result),
        estimate=_estimate(result.get("estimate")),
        estimate_before=_estimate(result.get("estimate_before")),
        estimate_error=result.get("estimate_error"),
        goal_file=_file_view(draft.goal_file),
        outline=_outline(draft.goal_file),
    )


async def _draft(request: Request, workspace_id: UUID, draft_id: UUID) -> StoredDraft:
    draft = await get_draft(_sessions(request), workspace_id, draft_id)
    if draft is None:
        raise _not_found(draft_id)
    return draft


# --- create ------------------------------------------------------------------------------------


async def _check_repo(request: Request, workspace_id: UUID, repo: str) -> None:
    """The repo is `owner/name`, and, when the workspace has a GitHub App installation, one it
    reaches. Without a connection only the form is checked: the Architect reads a stored profile
    and clones nothing, and a public repo needs no connection."""
    if not _REPO.fullmatch(repo):
        raise _unprocessable("repo_invalid", "the repo must be `owner/name`")
    github = request.app.state.github
    installation_id = await get_github_installation(_sessions(request), workspace_id)
    if github is None or installation_id is None:
        return
    try:
        found = await github.list_repos(installation_id)
    except InstallationNotFoundError:
        raise _unprocessable(
            "repo_not_reachable",
            "the workspace's GitHub App installation no longer exists; install it again",
        ) from None
    except GithubApiError:
        log.warning("could not list the repos the workspace reaches", exc_info=True)
        return
    if repo.lower() not in {r.full_name.lower() for r in found}:
        raise _unprocessable(
            "repo_not_reachable", f"the workspace's GitHub App installation cannot reach {repo}"
        )


def _check_pending(spec: dict[str, object], pending: list[dict[str, JsonValue]] | None) -> None:
    """The unsaved edits apply to the stored version, or the request is refused."""
    if not pending:
        return
    try:
        apply_graph_ops(spec, _OPS.validate_python(pending))
    except ValidationError:
        raise _unprocessable(
            "pending_ops_invalid", "the unsaved edits are not graph operations"
        ) from None
    except OpError as e:
        raise _unprocessable(
            "pending_ops_invalid", f"the unsaved edits do not apply: {e.message}"
        ) from e


async def _goal_file(
    request: Request, workspace_id: UUID, repo: str, given: SpecFileSource | None
) -> dict[str, JsonValue] | None:
    """The checked goal file of a draft or a chat turn (9.11), or `None` without one: uploaded,
    or read from `repo` at its default branch through the GitHub App, at most
    `MAX_GOAL_FILE_BYTES`. The refusals are 7.7's codes, plus `goal_file_too_large`, `409`
    `github_not_connected` and `502` when GitHub cannot be asked."""
    if given is None:
        return None
    try:
        return await load_spec_file(
            given,
            sessions=_sessions(request),
            workspace_id=workspace_id,
            github=request.app.state.github,
            full_name=repo,
            ref=None,
            max_bytes=MAX_GOAL_FILE_BYTES,
            too_large_code="goal_file_too_large",
            no_github=NO_GITHUB_FOR_FILE,
        )
    except SpecFileError as e:
        if e.status == status.HTTP_422_UNPROCESSABLE_CONTENT:
            raise _unprocessable(cast(Any, e.code), e.message) from None
        if e.status == status.HTTP_409_CONFLICT:
            raise _conflict("github_not_connected", e.message) from None
        raise HTTPException(e.status, e.message) from None


async def _autonomous_budget(
    request: Request, workspace_id: UUID, body: DraftCreate
) -> Decimal | None:
    """The budget of an Autonomous draft's run (the request's, else the workspace's), after the
    checks that decide whether the draft may be Autonomous at all. Raises the `422`s
    `autonomous_disabled`, `autonomous_needs_new_base` and `autonomous_needs_budget`; the
    workspace's switch is read here and never taken from the request."""
    overrides = await get_policy_overrides(_sessions(request), workspace_id)
    if not overrides.allow_autonomous:
        raise _unprocessable(
            "autonomous_disabled",
            "this workspace has not allowed the Architect to start runs on its own; turn it on "
            "in Settings, or draft for review",
        )
    if body.base.workflow_id is not None:
        raise _unprocessable(
            "autonomous_needs_new_base",
            "the Architect starts runs only for a new workflow; it never edits one a person "
            "approved",
        )
    budget = to_usd(body.budget_usd)
    if budget is None:
        budget = overrides.budget_usd
    if budget is None:
        raise _unprocessable(
            "autonomous_needs_budget",
            "an Autonomous run needs a budget, as its hard stop: give `budget_usd` or set the "
            "workspace's budget",
        )
    return budget


async def _provider(
    request: Request, workspace_id: UUID, body: DraftCreate | ThreadIn
) -> tuple[Provider, UUID | None]:
    """The provider the draft runs on (the request's, else the workspace's default, else Claude)
    and, for Copilot, the personal connection whose subscription it uses. Checked as `POST
    /runs` checks one."""
    sessions = _sessions(request)
    provider = (
        body.provider or (await get_provider_settings(sessions, workspace_id)).default_provider
    )
    provider = provider or "claude"
    if provider != "copilot":
        return provider, None
    if body.copilot_connection_id is None:
        raise _unprocessable(
            "copilot_connection_required",
            "a draft on Copilot needs a personal GitHub connection with a Copilot subscription; "
            "pass `copilot_connection_id`, or draft on Claude",
        )
    info = await get_github_user_connection(sessions, workspace_id, body.copilot_connection_id)
    if info is None:
        raise _unprocessable(
            "copilot_connection_not_found",
            f"the workspace has no personal GitHub connection {body.copilot_connection_id}",
        )
    if info.needs_attention is not None:
        raise _conflict(
            "copilot_needs_attention",
            f"{info.login}'s GitHub connection needs attention ({info.needs_attention}); connect "
            "it again in Settings > Integrations",
        )
    return provider, info.id


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="createArchitectDraft",
    responses={
        404: {"description": "No workspace with this id"},
        409: {
            "model": DraftErrorDetail,
            "description": "`copilot_needs_attention`, `github_not_connected` (a goal file from "
            "the repo with no GitHub App)",
        },
        502: {"description": "GitHub could not be asked for the goal file"},
        422: {
            "model": DraftErrorDetail,
            "description": "`goal_empty` (no goal and no goal file), `goal_too_long`, "
            "`repo_invalid`, `repo_not_reachable`, `workflow_not_found` (the base workflow or "
            "version), `pending_ops_invalid`, `spec_file_invalid`, `goal_file_too_large`, "
            "`path_invalid`, `path_not_found` and `not_a_file` (the goal file), "
            "`copilot_connection_required` / `copilot_connection_not_found` or, for `autonomous`, "
            "`autonomous_disabled`, `autonomous_needs_new_base` and `autonomous_needs_budget`",
        },
    },
)
async def create(body: DraftCreate, request: Request, workspace_id: Workspace) -> DraftView:
    """Ask the Flow Architect to draft a workflow for a goal, as a background job. The draft is
    `queued` and read back with `GET /architect/drafts/{id}` (poll it, or read its `events`).
    Nothing runs and no workflow changes until a person accepts a valid draft with `POST
    /architect/drafts/{id}/accept`. The provider is the request's, else the workspace's default;
    for Copilot it needs a personal connection (`copilot_connection_id`). A base that is a stored
    workflow is fixed at its version now (`base.base_version`, the latest when unset)."""
    goal = body.goal.strip()
    if not goal and body.goal_file is None:
        raise _unprocessable("goal_empty", "describe what the workflow should do")
    if len(goal) > MAX_GOAL_CHARS:
        raise _unprocessable(
            "goal_too_long", f"the goal is {len(goal)} characters; at most {MAX_GOAL_CHARS}"
        )
    budget = (
        await _autonomous_budget(request, workspace_id, body) if body.mode == "autonomous" else None
    )
    await _check_repo(request, workspace_id, body.repo)
    sessions = _sessions(request)
    base_version: int | None = None
    if body.base.workflow_id is not None:
        try:
            stored = await get_workflow_version(
                sessions, workspace_id, body.base.workflow_id, body.base.base_version
            )
        except WorkflowNotFoundError:
            which = (
                f"workflow {body.base.workflow_id!r}"
                if body.base.base_version is None
                else f"workflow {body.base.workflow_id!r} version {body.base.base_version}"
            )
            raise _unprocessable("workflow_not_found", f"no {which} in this workspace") from None
        base_version = stored.version
        _check_pending(dict(stored.spec), body.base.pending_ops)
    provider, connection_id = await _provider(request, workspace_id, body)
    goal_file = await _goal_file(request, workspace_id, body.repo, body.goal_file)
    draft = await create_draft(
        sessions,
        workspace_id,
        goal=goal,
        repo=body.repo,
        base_name=body.base.name,
        base_workflow_id=body.base.workflow_id,
        base_version=base_version,
        provider=provider,
        model=body.model,
        copilot_connection_id=connection_id,
        mode=body.mode,
        pending_ops=body.base.pending_ops,
        budget_usd=budget,
        goal_file=goal_file,
    )
    redis: Redis = request.app.state.redis
    await enqueue_draft(redis, draft.id)
    return _view(draft)


# --- read --------------------------------------------------------------------------------------


@router.get(
    "",
    operation_id="listArchitectDrafts",
    responses={
        404: {"description": "No workspace with this id"},
        422: {"description": "Invalid `limit` or `cursor`"},
    },
)
async def list_all(
    request: Request,
    workspace_id: Workspace,
    cursor: Annotated[str | None, Query(description="`next_cursor` of the previous page.")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> DraftPage:
    """The workspace's drafts, newest first, one page at a time."""
    try:
        drafts, next_cursor = await list_drafts(
            _sessions(request), workspace_id, cursor=cursor, limit=limit
        )
    except InvalidDraftCursorError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    return DraftPage(items=[_row(d) for d in drafts], next_cursor=next_cursor)


@router.get(
    "/{draft_id}",
    operation_id="getArchitectDraft",
    responses={404: {"description": "No such workspace or draft"}},
)
async def get(draft_id: UUID, request: Request, workspace_id: Workspace) -> DraftView:
    """One draft: its status, rounds, ops, the workflow they make (`spec`, each node with its
    `rationale`), the issues of the last round, what it cost, and what it became once accepted.
    While it runs, `rounds` grows as each proposal is checked."""
    return _view(await _draft(request, workspace_id, draft_id))


@router.get(
    "/{draft_id}/goal-file",
    operation_id="getArchitectDraftGoalFile",
    responses={
        404: {
            "model": DraftErrorDetail,
            "description": "No such workspace or draft, or `no_goal_file`",
        }
    },
)
async def get_goal_file(draft_id: UUID, request: Request, workspace_id: Workspace) -> GoalFileText:
    """The goal file the draft works from (9.11) with its text: the draft's own, or for a chat
    turn the latest one attached before it. The text is a person's file: show it as text or
    sanitised Markdown, never as HTML."""
    draft = await _draft(request, workspace_id, draft_id)
    found = await goal_file_in_effect(_sessions(request), draft)
    file = _file_view(found)
    if found is None or file is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            DraftErrorDetail(code="no_goal_file", message="the draft has no goal file").model_dump(
                mode="json", exclude_none=True
            ),
        )
    return GoalFileText(file=file, text=str(found.get("text") or ""))


@router.get(
    "/{draft_id}/events",
    operation_id="listArchitectDraftEvents",
    responses={404: {"description": "No such workspace or draft"}},
)
async def events(
    draft_id: UUID,
    request: Request,
    workspace_id: Workspace,
    after_seq: Annotated[
        int, Query(ge=0, description="Only events after this `seq` (default: all).")
    ] = 0,
) -> DraftEvents:
    """The agent's events for the draft, in order from `seq` 1 with no gaps: its tool calls and
    their results, its messages and its usage. Content comes from the repo and a model: show
    it as text."""
    await _draft(request, workspace_id, draft_id)
    rows = await list_draft_events(_sessions(request), workspace_id, draft_id, after_seq=after_seq)
    return DraftEvents(
        items=[
            DraftEventOut(seq=e.seq, type=e.type, payload=e.payload, created_at=e.created_at)
            for e in rows
        ]
    )


# --- cancel and accept -------------------------------------------------------------------------


@router.post(
    "/{draft_id}/cancel",
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="cancelArchitectDraft",
    responses={
        404: {"description": "No such workspace or draft"},
        409: {"model": DraftErrorDetail, "description": "`draft_finished`"},
    },
)
async def cancel(draft_id: UUID, request: Request, workspace_id: Workspace) -> DraftCancelled:
    """Ask for the draft to be cancelled. Its worker stops it within a few seconds and ends it
    `failed` with `cancelled`, keeping what it cost so far; a queued draft is ended by the worker
    that picks it up. Asking again before it has ended is accepted."""
    try:
        before = await request_draft_cancel(_sessions(request), workspace_id, draft_id)
    except DraftNotFoundError as e:
        raise _not_found(draft_id) from e
    except DraftEndedError as e:
        raise _conflict("draft_finished", str(e)) from e
    return DraftCancelled(draft_id=draft_id, status=cast(Any, before))


# --- chat turns (9.5) --------------------------------------------------------------------------


async def _start_turn(
    request: Request, workspace_id: UUID, thread_id: UUID, body: MessageIn, repo: str
) -> DraftView:
    """Validate the message and its base, add the turn to the thread and queue it."""
    message = body.message.strip()
    if not message:
        raise _unprocessable("message_empty", "write what you want the Architect to do or explain")
    if len(message) > MAX_MESSAGE_CHARS:
        raise _unprocessable(
            "message_too_long",
            f"the message is {len(message)} characters; at most {MAX_MESSAGE_CHARS}",
        )
    sessions = _sessions(request)
    try:
        stored = await get_workflow_version(
            sessions, workspace_id, body.base.workflow_id, body.base.base_version
        )
    except WorkflowNotFoundError:
        raise _unprocessable(
            "workflow_not_found",
            f"no workflow {body.base.workflow_id!r} at version {body.base.base_version} in this "
            "workspace",
        ) from None
    _check_pending(dict(stored.spec), body.base.pending_ops)
    goal_file = await _goal_file(request, workspace_id, repo, body.goal_file)
    try:
        turn = await create_turn(
            sessions,
            workspace_id,
            thread_id,
            message=message,
            base_workflow_id=body.base.workflow_id,
            base_version=stored.version,
            pending_ops=body.base.pending_ops,
            goal_file=goal_file,
        )
    except ThreadNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"thread {thread_id} not found") from e
    except TurnInProgressError:
        raise _conflict(
            "turn_in_progress", "the Architect is still working on the last message"
        ) from None
    except ThreadOtherWorkflowError as e:
        raise _conflict(
            "thread_other_workflow",
            f"the conversation is about workflow {e.workflow_id!r}; start a new one",
        ) from e
    redis: Redis = request.app.state.redis
    await enqueue_draft(redis, turn.id)
    return _view(turn)


@router.post(
    "/{draft_id}/messages",
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="sendArchitectMessage",
    responses={
        404: {"description": "No such workspace or draft"},
        409: {
            "model": DraftErrorDetail,
            "description": "`turn_in_progress`, `thread_other_workflow`",
        },
        422: {
            "model": DraftErrorDetail,
            "description": "`message_empty`, `message_too_long`, `workflow_not_found` or "
            "`pending_ops_invalid`",
        },
    },
)
async def send_message(
    draft_id: UUID, body: MessageIn, request: Request, workspace_id: Workspace
) -> DraftView:
    """Add a chat turn to the draft's thread, as a background job on the thread's provider. Its
    base is the stored version the canvas shows plus the unsaved edits (`base.pending_ops`). It
    may answer only (status `answered`) or propose ops; nothing changes until a person accepts
    them on the canvas. One turn runs at a time (`turn_in_progress`)."""
    draft = await _draft(request, workspace_id, draft_id)
    return await _start_turn(request, workspace_id, draft.thread_id, body, draft.repo)


@router.post(
    "/{draft_id}/decision",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="decideArchitectProposal",
    responses={
        404: {"description": "No such workspace or draft"},
        409: {"model": DraftErrorDetail, "description": "`decision_recorded`, `no_proposal`"},
    },
)
async def decide(
    draft_id: UUID, body: DecisionIn, request: Request, workspace_id: Workspace
) -> None:
    """Record what the person did with a finished turn's proposal: which changes (their ids) were
    taken and which refused. It is told to the Architect on the next turn, and kept. Once only."""
    try:
        await record_decision(
            _sessions(request),
            workspace_id,
            draft_id,
            {
                "outcome": body.outcome,
                "changes": [c.model_dump() for c in body.changes],
            },
        )
    except DraftNotFoundError as e:
        raise _not_found(draft_id) from e
    except NoProposalError:
        raise _conflict("no_proposal", "the turn has no proposal to decide on") from None
    except DecisionRecordedError:
        raise _conflict("decision_recorded", "this proposal already has a decision") from None


# --- threads -----------------------------------------------------------------------------------


@threads_router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="startArchitectThread",
    responses={
        404: {"description": "No workspace with this id"},
        409: {"model": DraftErrorDetail, "description": "`copilot_needs_attention`"},
        422: {
            "model": DraftErrorDetail,
            "description": "`message_empty`, `message_too_long`, `repo_invalid`, "
            "`repo_not_reachable`, `workflow_not_found`, `pending_ops_invalid` or "
            "`copilot_connection_required` / `copilot_connection_not_found`",
        },
    },
)
async def start_thread(body: ThreadIn, request: Request, workspace_id: Workspace) -> DraftView:
    """Start a conversation about a workflow with its first message (a new thread, on the
    provider chosen as `POST /architect/drafts` chooses it). Returns the first turn, queued."""
    if body.mode == "autonomous":
        raise _unprocessable(
            "autonomous_disabled",
            "a conversation edits a workflow a person approved, so it is never Autonomous; "
            "use `assisted` or `manual`",
        )
    await _check_repo(request, workspace_id, body.repo)
    provider, connection_id = await _provider(request, workspace_id, body)
    thread = await create_thread(
        _sessions(request),
        workspace_id,
        repo=body.repo,
        provider=provider,
        model=body.model,
        copilot_connection_id=connection_id,
        mode="manual" if body.mode == "manual" else "assisted",
    )
    return await _start_turn(request, workspace_id, thread.id, body, body.repo)


@threads_router.get(
    "",
    operation_id="listArchitectThreads",
    responses={404: {"description": "No workspace with this id"}},
)
async def list_workflow_threads(
    request: Request,
    workspace_id: Workspace,
    workflow_id: Annotated[str, Query(min_length=1, max_length=64)],
) -> ThreadList:
    """The conversations about a workflow, newest first."""
    rows = await list_threads(_sessions(request), workspace_id, workflow_id=workflow_id)
    return ThreadList(
        items=[
            ThreadRow(
                id=r.thread.id,
                workflow_id=r.thread.workflow_id,
                repo=r.thread.repo,
                provider=cast(Provider, r.thread.provider),
                mode=cast(Any, r.thread.mode),
                first_message=r.first_message,
                turns=r.turns,
                last_status=cast(Any, r.last_status),
                created_at=r.thread.created_at,
            )
            for r in rows
        ]
    )


@threads_router.get(
    "/{thread_id}",
    operation_id="getArchitectThread",
    responses={404: {"description": "No such workspace or thread"}},
)
async def get_one_thread(thread_id: UUID, request: Request, workspace_id: Workspace) -> ThreadView:
    """A conversation and its turns, oldest first, each with its proposal and decision."""
    found = await get_thread(_sessions(request), workspace_id, thread_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"thread {thread_id} not found")
    thread, turns = found
    return ThreadView(
        id=thread.id,
        workflow_id=thread.workflow_id,
        repo=thread.repo,
        provider=cast(Provider, thread.provider),
        mode=cast(Any, thread.mode),
        model=thread.model,
        copilot_connection_id=thread.copilot_connection_id,
        created_at=thread.created_at,
        turns=[_view(t) for t in turns],
        goal_file=next(
            (_file_view(t.goal_file) for t in reversed(turns) if t.goal_file is not None), None
        ),
    )


def _no_longer_valid(check: dict[str, Any], what: str) -> HTTPException:
    found = cast(list[Any], check.get("issues") or [])
    issues = [ValidationIssue.model_validate(i) for i in found]
    return _conflict(
        "draft_no_longer_valid",
        f"the draft's ops {what}: change the workflow or ask for a new draft",
        issues=issues or None,
        op_error=check.get("op_error"),
    )


@router.post(
    "/{draft_id}/accept",
    status_code=status.HTTP_201_CREATED,
    operation_id="acceptArchitectDraft",
    responses={
        404: {"description": "No such workspace or draft"},
        409: {
            "model": DraftErrorDetail,
            "description": "`draft_not_valid`, `draft_already_accepted`, `draft_no_longer_valid` "
            "(with its `issues`), `version_conflict` (the workflow moved on since the draft's "
            "base; ask for a new draft) or `workflow_exists` (a new workflow's id is taken; "
            "accept with another `name`)",
        },
    },
)
async def accept(
    draft_id: UUID, body: DraftAccept, request: Request, workspace_id: Workspace
) -> DraftAccepted:
    """Make a valid draft a workflow: a new workflow for a draft that started from a blank one
    (called `name`, else the draft's name), or the next version of the workflow it edits. The
    version stores the draft's ops and their base, as a `PATCH` does, and the audit entries name
    the draft. The ops are checked again first, so a draft that has stopped being valid (a
    Copilot connection removed since) is refused, and one whose base is not the workflow's latest
    version any more is a `version_conflict`. A draft is accepted once."""
    sessions = _sessions(request)
    draft = await _draft(request, workspace_id, draft_id)
    if draft.kind == "message":
        raise _conflict(
            "draft_not_valid",
            "a chat turn is accepted on the canvas, which saves it as a version with Save",
        )
    if draft.accepted_workflow_id is not None:
        raise _conflict(
            "draft_already_accepted",
            f"the draft became {draft.accepted_workflow_id} version {draft.accepted_version}",
            workflow_id=draft.accepted_workflow_id,
            version=draft.accepted_version,
        )
    if draft.status != "valid":
        raise _conflict("draft_not_valid", f"the draft is {draft.status}, not valid")
    # The draft's ops were made on its base with the person's unsaved edits applied, so those
    # edits go first when it is accepted.
    raw_ops = [
        *cast(list[dict[str, JsonValue]], draft.pending_ops or []),
        *cast(list[dict[str, JsonValue]], _result(draft).get("ops") or []),
    ]
    try:
        ops = _OPS.validate_python(raw_ops)
    except ValidationError:
        raise _conflict(
            "draft_no_longer_valid", "the draft's ops are not graph operations any more"
        ) from None
    based_on = cast(dict[str, JsonValue] | None, _result(draft).get("based_on"))
    try:
        before = await _base_spec(sessions, workspace_id, draft, body.name, based_on)
    except TemplateGoneError as e:
        raise _conflict("draft_no_longer_valid", str(e)) from e
    if before is None:
        raise _conflict(
            "draft_no_longer_valid",
            f"the workflow {draft.base_workflow_id!r} the draft edits is gone",
        )
    check = await check_ops(
        sessions,
        workspace_id,
        before,
        raw_ops,
        require_rationale=True,
        require_all=based_on is not None,
    )
    if not check["valid"]:
        raise _no_longer_valid(check, "no longer validate")
    try:
        stored = await accept_draft(
            sessions, workspace_id, draft_id, ops=ops, name=body.name, based_on=based_on
        )
    except DraftNotFoundError as e:
        raise _not_found(draft_id) from e
    except DraftAlreadyAcceptedError as e:
        raise _conflict(
            "draft_already_accepted",
            str(e),
            workflow_id=e.workflow_id,
            version=e.version,
        ) from e
    except DraftNotValidError as e:
        raise _conflict("draft_not_valid", str(e)) from e
    except VersionConflictError as e:
        raise _conflict(
            "version_conflict",
            f"the workflow is at version {e.latest_version} now, and the draft started from "
            f"version {draft.base_version}: ask for a new draft",
            latest_version=e.latest_version,
        ) from e
    except WorkflowExistsError as e:
        raise _conflict(
            "workflow_exists",
            f"workflow {e} already exists; accept the draft with another `name`",
            workflow_id=str(e),
        ) from e
    except WorkflowNotFoundError as e:
        raise _conflict(
            "draft_no_longer_valid", f"the workflow {draft.base_workflow_id!r} is gone"
        ) from e
    except OpError as e:
        raise _no_longer_valid(
            {
                "op_error": {
                    "code": e.code,
                    "message": e.message,
                    "op_index": e.op_index,
                    "node_id": e.node_id,
                }
            },
            "no longer apply",
        ) from e
    return DraftAccepted(workflow_id=stored.workflow_id, version=stored.version)


async def _base_spec(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    draft: StoredDraft,
    name: str | None,
    based_on: dict[str, JsonValue] | None = None,
) -> dict[str, object] | None:
    """The spec the draft's ops apply to: the blank workflow (or the template's spec, for a draft
    from one), or the stored version it edits; `None` when that workflow is gone. Raises
    `TemplateGoneError`."""
    if draft.base_workflow_id is None:
        assert draft.base_name is not None
        blank = blank_spec(name or draft.base_name)
        start = cast(dict[str, JsonValue], blank.model_dump(mode="json", exclude_defaults=True))
        async with sessions() as session:
            return cast(
                dict[str, object], await template_start_in(session, workspace_id, start, based_on)
            )
    try:
        stored = await get_workflow_version(
            sessions, workspace_id, draft.base_workflow_id, draft.base_version
        )
    except WorkflowNotFoundError:
        return None
    return dict(stored.spec)


__all__ = ["router", "threads_router"]
