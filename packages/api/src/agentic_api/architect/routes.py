"""The Flow Architect's drafts (9.4): a goal is drafted as a queued worker job, read back while it
runs, and accepted by a person as a workflow. Nothing here runs a draft or saves a workflow on its
own: `POST` stores and queues, `accept` is the only route that creates a workflow."""

import logging
import re
from datetime import UTC, datetime
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import JsonValue, TypeAdapter, ValidationError
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.architect.models import (
    MAX_GOAL_CHARS,
    DraftAccept,
    DraftAccepted,
    DraftBaseOut,
    DraftCancelled,
    DraftCreate,
    DraftErrorCode,
    DraftErrorDetail,
    DraftEventOut,
    DraftEvents,
    DraftPage,
    DraftRound,
    DraftRow,
    DraftUsage,
    DraftView,
)
from agentic_api.runs.routes import existing_workspace
from agentic_engine.nodes import blank_spec
from agentic_engine.spec import GraphOp, OpError, ValidationIssue
from agentic_github import GithubApiError, InstallationNotFoundError
from agentic_runtime import Provider
from agentic_store import (
    DraftAlreadyAcceptedError,
    DraftEndedError,
    DraftNotFoundError,
    DraftNotValidError,
    InvalidDraftCursorError,
    StoredDraft,
    VersionConflictError,
    WorkflowExistsError,
    WorkflowNotFoundError,
    accept_draft,
    create_draft,
    enqueue_draft,
    get_draft,
    get_github_installation,
    get_github_user_connection,
    get_provider_settings,
    get_workflow_version,
    list_draft_events,
    list_drafts,
    request_draft_cancel,
)
from agentic_tools.architect import check_ops

log = logging.getLogger(__name__)

router = APIRouter(prefix="/architect/drafts", tags=["architect"])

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
    )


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
        mode="assisted",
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


async def _provider(
    request: Request, workspace_id: UUID, body: DraftCreate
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
        409: {"model": DraftErrorDetail, "description": "`copilot_needs_attention`"},
        422: {
            "model": DraftErrorDetail,
            "description": "`goal_empty`, `goal_too_long`, `repo_invalid`, `repo_not_reachable`, "
            "`workflow_not_found` (the base workflow or version) or "
            "`copilot_connection_required` / `copilot_connection_not_found`",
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
    if not goal:
        raise _unprocessable("goal_empty", "describe what the workflow should do")
    if len(goal) > MAX_GOAL_CHARS:
        raise _unprocessable(
            "goal_too_long", f"the goal is {len(goal)} characters; at most {MAX_GOAL_CHARS}"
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
    provider, connection_id = await _provider(request, workspace_id, body)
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
    if draft.accepted_workflow_id is not None:
        raise _conflict(
            "draft_already_accepted",
            f"the draft became {draft.accepted_workflow_id} version {draft.accepted_version}",
            workflow_id=draft.accepted_workflow_id,
            version=draft.accepted_version,
        )
    if draft.status != "valid":
        raise _conflict("draft_not_valid", f"the draft is {draft.status}, not valid")
    raw_ops = cast(list[dict[str, JsonValue]], _result(draft).get("ops") or [])
    try:
        ops = _OPS.validate_python(raw_ops)
    except ValidationError:
        raise _conflict(
            "draft_no_longer_valid", "the draft's ops are not graph operations any more"
        ) from None
    before = await _base_spec(sessions, workspace_id, draft, body.name)
    if before is None:
        raise _conflict(
            "draft_no_longer_valid",
            f"the workflow {draft.base_workflow_id!r} the draft edits is gone",
        )
    check = await check_ops(sessions, workspace_id, before, raw_ops, require_rationale=True)
    if not check["valid"]:
        raise _no_longer_valid(check, "no longer validate")
    try:
        stored = await accept_draft(sessions, workspace_id, draft_id, ops=ops, name=body.name)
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
) -> dict[str, object] | None:
    """The spec the draft's ops apply to: the blank workflow, or the stored version it edits;
    `None` when that workflow is gone."""
    if draft.base_workflow_id is None:
        assert draft.base_name is not None
        blank = blank_spec(name or draft.base_name)
        return cast(dict[str, object], blank.model_dump(mode="json", exclude_defaults=True))
    try:
        stored = await get_workflow_version(
            sessions, workspace_id, draft.base_workflow_id, draft.base_version
        )
    except WorkflowNotFoundError:
        return None
    return dict(stored.spec)


__all__ = ["router"]
