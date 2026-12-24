"""Definitions drafted from a Markdown file (15.5): the file is checked, redacted and stored, and a
queued worker job drafts from it. Nothing here creates a tool, a skill, a template or a
connection: the draft is read back, and a person saves it through the usual routes (which mark the
item saved, `from_draft`)."""

import hashlib
import logging
import re
from typing import Annotated, Any, NoReturn, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.architect.models import MAX_GOAL_FILE_BYTES
from agentic_api.definitions.models import (
    DefinitionCreate,
    DefinitionErrorDetail,
    DefinitionEvent,
    DefinitionEventsResponse,
    DefinitionFile,
    DefinitionFileText,
    DefinitionsResponse,
    DefinitionSummary,
    DefinitionUsage,
    DefinitionView,
    DraftedToolOut,
    DraftWorkflowRef,
    MatchedConnection,
    SaidAboutOut,
    SavedItem,
    ToolSetOut,
)
from agentic_api.runs.routes import existing_workspace
from agentic_api.spec_files import NO_GITHUB_FOR_FILE, SpecFileError, load_spec_file
from agentic_engine.definition_drafts import (
    DefinitionKind,
    DraftedSkill,
    DraftedTemplate,
    ToolSetResult,
    fields_not_in_file,
    match_connection,
    quoted_from,
)
from agentic_runtime import Provider
from agentic_runtime.skills import SkillError, parse_skill_md
from agentic_secrets import redact_patterns, redact_patterns_counted
from agentic_store import (
    MAX_LISTED_DRAFTS,
    DefinitionDraftFinishedError,
    DefinitionDraftNotFoundError,
    StoredDefinitionDraft,
    ToolConnectionOut,
    WorkflowNotFoundError,
    create_definition_draft,
    enqueue_definition,
    get_definition_draft,
    get_github_user_connection,
    get_provider_settings,
    get_workflow_version,
    list_definition_drafts,
    list_definition_events,
    list_tool_connections,
    request_definition_cancel,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/definition-drafts", tags=["definitions"])

Workspace = Annotated[UUID, Depends(existing_workspace)]

_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "No such workspace or draft"}}


def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.app.state.sessions


def _refuse(code: str, message: str, http: int = status.HTTP_422_UNPROCESSABLE_CONTENT) -> NoReturn:
    raise HTTPException(http, DefinitionErrorDetail(code=code, message=message).model_dump())


async def _stored(request: Request, workspace_id: UUID, draft_id: UUID) -> StoredDefinitionDraft:
    draft = await get_definition_draft(_sessions(request), workspace_id, draft_id)
    if draft is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"definition draft {draft_id} not found")
    return draft


# --- create ------------------------------------------------------------------------------------


async def _provider(
    request: Request, workspace_id: UUID, body: DefinitionCreate
) -> tuple[Provider, UUID | None]:
    """The provider the draft runs on (the request's, else the workspace's default, else Claude)
    and, for Copilot, the personal connection, checked as `POST /architect/drafts` checks one."""
    sessions = _sessions(request)
    provider = (
        body.provider or (await get_provider_settings(sessions, workspace_id)).default_provider
    ) or "claude"
    if provider != "copilot":
        return provider, None
    if body.copilot_connection_id is None:
        _refuse(
            "copilot_connection_required",
            "a draft on Copilot needs a personal GitHub connection with a Copilot subscription; "
            "pass `copilot_connection_id`, or draft on Claude",
        )
    info = await get_github_user_connection(sessions, workspace_id, body.copilot_connection_id)
    if info is None:
        _refuse(
            "copilot_connection_not_found",
            f"the workspace has no personal GitHub connection {body.copilot_connection_id}",
        )
    if info.needs_attention is not None:
        _refuse(
            "copilot_needs_attention",
            f"{info.login}'s GitHub connection needs attention ({info.needs_attention}); connect "
            "it again in Settings > Integrations",
            status.HTTP_409_CONFLICT,
        )
    return provider, info.id


async def _workflow(
    request: Request, workspace_id: UUID, body: DefinitionCreate
) -> DraftWorkflowRef | None:
    if body.kind != "template":
        if body.workflow is not None:
            _refuse("workflow_not_allowed", "only a template draft takes a `workflow`")
        return None
    if body.workflow is None:
        _refuse("workflow_required", "a template draft needs the `workflow` version to publish")
    try:
        await get_workflow_version(
            _sessions(request), workspace_id, body.workflow.id, body.workflow.version
        )
    except WorkflowNotFoundError:
        _refuse(
            "workflow_not_found",
            f"the workspace has no workflow {body.workflow.id} at version {body.workflow.version}",
        )
    return body.workflow


async def _file(
    request: Request, workspace_id: UUID, body: DefinitionCreate
) -> dict[str, JsonValue]:
    """The checked file with its text redacted: the original is never kept. The refusals are
    9.11's codes."""
    if body.repo is not None and not _REPO.fullmatch(body.repo):
        _refuse("repo_invalid", "the repo must be `owner/name`")
    try:
        loaded = await load_spec_file(
            body.file,
            sessions=_sessions(request),
            workspace_id=workspace_id,
            github=request.app.state.github,
            full_name=body.repo,
            ref=None,
            max_bytes=MAX_GOAL_FILE_BYTES,
            too_large_code="goal_file_too_large",
            no_github=NO_GITHUB_FOR_FILE,
        )
    except SpecFileError as e:
        if e.status == status.HTTP_502_BAD_GATEWAY:
            raise HTTPException(e.status, e.message) from None
        code = "github_not_connected" if e.status == status.HTTP_409_CONFLICT else e.code
        _refuse(code, e.message, e.status)
    if "\x00" in str(loaded["text"]) or "\x00" in str(loaded["name"]):
        _refuse("spec_file_invalid", "the file holds a NUL byte, so it is not a text file")
    text, redactions = redact_patterns_counted(str(loaded["text"]))
    data = text.encode()
    return {
        **loaded,
        "name": redact_patterns(str(loaded["name"])),
        "repo": body.repo if loaded["source"] == "repo" else None,
        "text": text,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "redactions": redactions,
    }


@router.post(
    "",
    operation_id="createDefinitionDraft",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        404: {"description": "No workspace with this id"},
        409: {
            "model": DefinitionErrorDetail,
            "description": "`copilot_needs_attention`, `github_not_connected`",
        },
        422: {
            "model": DefinitionErrorDetail,
            "description": "`spec_file_invalid`, `goal_file_too_large`, `path_invalid`, "
            "`path_not_found`, `not_a_file`, `repo_invalid`, `already_a_skill`, "
            "`workflow_required`, `workflow_not_found`, `workflow_not_allowed`, "
            "`copilot_connection_required` or `copilot_connection_not_found`",
        },
        502: {"description": "GitHub could not be asked for the file"},
    },
)
async def create(
    body: DefinitionCreate, request: Request, workspace_id: Workspace
) -> DefinitionView:
    """Store the file, redacted, and queue the draft. Audited as `definition_draft.created`: the
    kind, source, size and redactions, never the text."""
    provider, connection = await _provider(request, workspace_id, body)
    workflow = await _workflow(request, workspace_id, body)
    file = await _file(request, workspace_id, body)
    if body.kind == "skill":
        try:
            parse_skill_md(str(file["text"]))
        except SkillError:
            pass
        else:
            _refuse(
                "already_a_skill",
                "this file is already a SKILL.md: import it instead of drafting from it",
            )
    stored = await create_definition_draft(
        _sessions(request),
        workspace_id,
        kind=body.kind,
        file=file,
        note=redact_patterns((body.note or "").replace("\x00", "").strip()),
        workflow_id=workflow.id if workflow else None,
        workflow_version=workflow.version if workflow else None,
        provider=provider,
        model=body.model,
        copilot_connection_id=connection,
    )
    await enqueue_definition(request.app.state.redis, stored.id)
    return await _view(request, stored)


# --- read --------------------------------------------------------------------------------------


def _usage(draft: StoredDefinitionDraft) -> DefinitionUsage | None:
    raw = draft.usage
    if raw is None:
        return None
    return DefinitionUsage(
        input_tokens=int(cast(int, raw.get("input_tokens", 0))),
        output_tokens=int(cast(int, raw.get("output_tokens", 0))),
        cost_usd=float(cast(float, raw.get("cost_usd", 0.0))),
        cost_complete=not raw.get("unpriced", False),
        models=[str(m) for m in cast(list[object], raw.get("models", []))],
        seconds=float(cast(float, raw.get("seconds", 0.0))),
        rounds=int(cast(int, raw.get("rounds", 0))),
    )


def _tool_set(draft: StoredDefinitionDraft, connections: list[ToolConnectionOut]) -> ToolSetOut:
    """The drafted tools with what only reading now can say: the connection each URL starts with
    (one added since the draft is picked up) and the schema fields the file never names."""
    result = ToolSetResult.model_validate(draft.result or {})
    text = str(draft.file.get("text", ""))
    tools: list[DraftedToolOut] = []
    for tool in result.tools:
        found = match_connection(tool.base_url, tool.path, connections)
        match = None
        if found is not None:
            connection, rest = found
            match = MatchedConnection(
                id=connection.connection_id,
                name=connection.name,
                base_url=connection.base_url,
                path=rest,
            )
        schemas = [tool.input_schema, *([tool.output_schema] if tool.output_schema else [])]
        missing = sorted({f for schema in schemas for f in fields_not_in_file(schema, text)})
        remarks = [
            SaidAboutOut(**r.model_dump(), verbatim=quoted_from(r.says, text))
            for r in tool.said_about
        ]
        tools.append(
            DraftedToolOut(
                **tool.model_dump(exclude={"said_about"}),
                said_about=remarks,
                connection=match,
                fields_not_in_file=missing,
            )
        )
    return ToolSetOut(tools=tools, not_drafted=result.not_drafted, rejected=result.rejected)


def _drafted_for(draft: StoredDefinitionDraft) -> DraftWorkflowRef | None:
    if draft.workflow_id is None or draft.workflow_version is None:
        return None
    return DraftWorkflowRef(id=draft.workflow_id, version=draft.workflow_version)


async def _view(request: Request, draft: StoredDefinitionDraft) -> DefinitionView:
    kind = cast(DefinitionKind, draft.kind)
    tools = skill = template = None
    if kind == "tool" and draft.result is not None:
        connections = await list_tool_connections(_sessions(request), draft.workspace_id)
        tools = _tool_set(draft, connections)
    elif kind == "skill" and draft.result and draft.result.get("skill"):
        skill = DraftedSkill.model_validate(draft.result["skill"])
    elif kind == "template" and draft.result and draft.result.get("template"):
        template = DraftedTemplate.model_validate(draft.result["template"])
    return DefinitionView(
        id=draft.id,
        kind=kind,
        status=cast(Any, draft.status),
        failure=draft.failure,
        file=DefinitionFile.model_validate({k: v for k, v in draft.file.items() if k != "text"}),
        note=draft.note,
        workflow=_drafted_for(draft),
        provider=cast(Provider, draft.provider),
        model=draft.model,
        usage=_usage(draft),
        created_at=draft.created_at,
        started_at=draft.started_at,
        finished_at=draft.finished_at,
        cancel_requested=draft.cancel_requested_at is not None,
        tools=tools,
        skill=skill,
        template=template,
        saved={k: SavedItem.model_validate(v) for k, v in draft.saved.items()},
    )


def _item_names(draft: StoredDefinitionDraft) -> list[str]:
    result = draft.result or {}
    if draft.kind == "tool":
        return [
            str(t.get("id")) for t in cast(list[dict[str, JsonValue]], result.get("tools") or [])
        ]
    item = result.get(draft.kind)
    return [str(item.get("name"))] if isinstance(item, dict) else []


@router.get("", operation_id="listDefinitionDrafts", responses=_NOT_FOUND)
async def list_all(
    request: Request,
    workspace_id: Workspace,
    kind: DefinitionKind | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LISTED_DRAFTS)] = 20,
) -> DefinitionsResponse:
    """The workspace's drafts, newest first."""
    drafts = await list_definition_drafts(_sessions(request), workspace_id, kind, limit)
    items: list[DefinitionSummary] = []
    for draft in drafts:
        usage = _usage(draft)
        items.append(
            DefinitionSummary(
                id=draft.id,
                kind=cast(DefinitionKind, draft.kind),
                status=cast(Any, draft.status),
                failure=draft.failure,
                name=str(draft.file.get("name", "")),
                created_at=draft.created_at,
                finished_at=draft.finished_at,
                cost_usd=usage.cost_usd if usage else None,
                cost_complete=usage.cost_complete if usage else True,
                items=_item_names(draft),
                saved=len(draft.saved),
                workflow=_drafted_for(draft),
            )
        )
    return DefinitionsResponse(items=items)


@router.get("/{draft_id}", operation_id="getDefinitionDraft", responses=_NOT_FOUND)
async def get(draft_id: UUID, request: Request, workspace_id: Workspace) -> DefinitionView:
    """One draft: its status, what the checks kept and what was saved of it. Everything from the
    file or the agent is data: render it as text."""
    return await _view(request, await _stored(request, workspace_id, draft_id))


@router.get("/{draft_id}/file", operation_id="getDefinitionDraftFile", responses=_NOT_FOUND)
async def file_text(
    draft_id: UUID, request: Request, workspace_id: Workspace
) -> DefinitionFileText:
    draft = await _stored(request, workspace_id, draft_id)
    return DefinitionFileText(
        name=str(draft.file.get("name", "")), text=str(draft.file.get("text", ""))
    )


@router.get("/{draft_id}/events", operation_id="listDefinitionDraftEvents", responses=_NOT_FOUND)
async def events(
    draft_id: UUID,
    request: Request,
    workspace_id: Workspace,
    after_seq: Annotated[int, Query(ge=0)] = 0,
) -> DefinitionEventsResponse:
    await _stored(request, workspace_id, draft_id)
    found = await list_definition_events(
        _sessions(request), workspace_id, draft_id, after_seq=after_seq
    )
    return DefinitionEventsResponse(
        items=[
            DefinitionEvent(
                seq=e.seq,
                type=e.type,
                payload=cast(dict[str, object], e.payload),
                created_at=e.created_at,
            )
            for e in found
        ]
    )


@router.post(
    "/{draft_id}/cancel",
    operation_id="cancelDefinitionDraft",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        **_NOT_FOUND,
        409: {"model": DefinitionErrorDetail, "description": "`draft_finished`"},
    },
)
async def cancel(draft_id: UUID, request: Request, workspace_id: Workspace) -> DefinitionView:
    try:
        await request_definition_cancel(_sessions(request), workspace_id, draft_id)
    except DefinitionDraftNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except DefinitionDraftFinishedError as e:
        _refuse("draft_finished", str(e), status.HTTP_409_CONFLICT)
    return await _view(request, await _stored(request, workspace_id, draft_id))
