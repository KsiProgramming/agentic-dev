"""The workspace's team prompts (15.9): `POST /prompts`, `GET /prompts`, `GET /prompts/{id}`,
`GET` and `POST /prompts/{id}/versions`, `POST /prompts/{id}/publish` and
`GET /prompts/{id}/used-by`. Another workspace's prompt or version is a `404`. Nothing here calls
a server; a capture does (`agentic_api.prompts.capture`)."""

import re
from typing import Annotated, Any, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.prompts.models import (
    CreatePromptRequest,
    PromptContentIn,
    PromptErrorDetail,
    PromptResponse,
    PromptsResponse,
    PromptSummaryOut,
    PromptUseOut,
    PromptUsesResponse,
    PromptVersionResponse,
    PromptVersionsResponse,
    PublishPromptRequest,
)
from agentic_api.runs.routes import existing_workspace
from agentic_runtime.hidden_text import has_hidden_text
from agentic_runtime.prompts import (
    ARGUMENT_NAME_PATTERN,
    MAX_ARGUMENTS,
    PROMPT_TEXT_CAP,
    PromptArgument,
)
from agentic_store import (
    NewPromptVersion,
    PromptExistsError,
    PromptNotFoundError,
    PromptSourceError,
    PromptSummary,
    PromptVersionNotFoundError,
    PromptVersionOut,
    add_prompt_version,
    create_prompt,
    list_prompt_uses,
    list_prompt_versions,
    list_prompts,
    publish_prompt_version,
)
from agentic_store.workflows import AlreadyPublishedError

router = APIRouter(prefix="/prompts", tags=["prompts"])

Workspace = Annotated[UUID, Depends(existing_workspace)]

_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "No such workspace, prompt or version"}
}
_REFUSED: dict[int | str, dict[str, Any]] = {
    422: {"model": PromptErrorDetail, "description": "A fixed refusal code"}
}


def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.app.state.sessions


def refuse(
    code: str,
    message: str,
    http: int = status.HTTP_422_UNPROCESSABLE_CONTENT,
    **more: str,
) -> NoReturn:
    raise HTTPException(http, {"code": code, "message": message, **more})


def check_text(text: str) -> None:
    """The rules a version's text passes, saved or captured."""
    if has_hidden_text(text):
        refuse("hidden_text", "the text holds HTML comments or characters a reader cannot see")
    if len(text) > PROMPT_TEXT_CAP:
        refuse("prompt_too_large", f"the text is longer than {PROMPT_TEXT_CAP} characters")


def check_argument_names(names: list[str]) -> None:
    if len(names) > MAX_ARGUMENTS:
        refuse("prompt_too_many_arguments", f"a prompt has at most {MAX_ARGUMENTS} arguments")
    if any(re.fullmatch(ARGUMENT_NAME_PATTERN, name) is None for name in names):
        refuse(
            "prompt_argument_name_invalid",
            "an argument's name starts with a letter or `_` and holds letters, digits, `_`, `.` "
            "and `-`, at most 64",
        )


def _content(body: PromptContentIn) -> NewPromptVersion:
    check_text(body.text)
    names = [a.name for a in body.arguments]
    check_argument_names(names)
    if len(names) != len(set(names)):
        refuse("prompt_argument_duplicate", "argument names must be unique")
    return NewPromptVersion(
        description=body.description,
        text=body.text,
        arguments=tuple(PromptArgument.model_validate(a.model_dump()) for a in body.arguments),
        source=body.source,
    )


def _source_refused(e: PromptSourceError) -> NoReturn:
    refuse(e.code, "the source must name an MCP connection of the workspace")


def _not_found(prompt_id: str, version: int | None = None) -> str:
    return f"prompt {prompt_id} not found" + ("" if version is None else f" at version {version}")


def _response(stored: PromptVersionOut) -> PromptVersionResponse:
    return PromptVersionResponse.model_validate(stored.model_dump())


def _summary(row: PromptSummary) -> PromptSummaryOut:
    return PromptSummaryOut.model_validate({**row.model_dump(), "id": row.prompt_id})


@router.post(
    "",
    operation_id="createPrompt",
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"description": "No workspace with this id"},
        409: {"model": PromptErrorDetail, "description": "`prompt_exists`"},
        **_REFUSED,
    },
)
async def create(
    body: CreatePromptRequest, request: Request, workspace_id: Workspace
) -> PromptVersionResponse:
    """Save a text as version 1 of a new team prompt. The version is a draft until it is
    published. Audited as `prompt.created`: ids, counts and sizes, never text."""
    content = _content(body)
    try:
        stored = await create_prompt(_sessions(request), workspace_id, body.id, content)
    except PromptExistsError:
        refuse(
            "prompt_exists",
            f"prompt {body.id} already exists; add a version with POST /prompts/{body.id}/versions",
            status.HTTP_409_CONFLICT,
            prompt_id=body.id,
        )
    except PromptSourceError as e:
        _source_refused(e)
    return _response(stored)


@router.get("", operation_id="listPrompts", responses={404: {"description": "No such workspace"}})
async def list_all(request: Request, workspace_id: Workspace) -> PromptsResponse:
    """The workspace's team prompts by id."""
    rows = await list_prompts(_sessions(request), workspace_id)
    return PromptsResponse(items=[_summary(r) for r in rows])


@router.get("/{prompt_id}", operation_id="getPrompt", responses=_NOT_FOUND)
async def get(prompt_id: str, request: Request, workspace_id: Workspace) -> PromptResponse:
    """One team prompt: its summary, its latest version and its highest published one."""
    rows = await list_prompts(_sessions(request), workspace_id, prompt_id)
    if not rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _not_found(prompt_id))
    found = await list_prompt_versions(_sessions(request), workspace_id, prompt_id)
    return PromptResponse(
        **_summary(rows[0]).model_dump(),
        latest=_response(found[0]),
        published=next((_response(v) for v in found if v.published), None),
    )


@router.get("/{prompt_id}/used-by", operation_id="listPromptUses", responses=_NOT_FOUND)
async def used_by(prompt_id: str, request: Request, workspace_id: Workspace) -> PromptUsesResponse:
    """The workflows whose latest version takes instructions from the prompt, each with the
    nodes and the versions they pin. Older workflow versions are not counted."""
    if not await list_prompts(_sessions(request), workspace_id, prompt_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, _not_found(prompt_id))
    uses = await list_prompt_uses(_sessions(request), workspace_id, prompt_id)
    return PromptUsesResponse(items=[PromptUseOut.model_validate(u.model_dump()) for u in uses])


@router.get("/{prompt_id}/versions", operation_id="listPromptVersions", responses=_NOT_FOUND)
async def versions(
    prompt_id: str, request: Request, workspace_id: Workspace
) -> PromptVersionsResponse:
    """Every version of a team prompt, newest first."""
    try:
        stored = await list_prompt_versions(_sessions(request), workspace_id, prompt_id)
    except PromptNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _not_found(prompt_id)) from e
    return PromptVersionsResponse(items=[_response(s) for s in stored])


@router.post(
    "/{prompt_id}/versions",
    operation_id="addPromptVersion",
    status_code=status.HTTP_201_CREATED,
    responses={**_NOT_FOUND, **_REFUSED},
)
async def add(
    prompt_id: str, body: PromptContentIn, request: Request, workspace_id: Workspace
) -> PromptVersionResponse:
    """Save a text as the next version of a team prompt, a draft. Audited as
    `prompt.versioned`."""
    content = _content(body)
    try:
        stored = await add_prompt_version(_sessions(request), workspace_id, prompt_id, content)
    except PromptNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _not_found(prompt_id)) from e
    except PromptSourceError as e:
        _source_refused(e)
    return _response(stored)


@router.post(
    "/{prompt_id}/publish",
    operation_id="publishPrompt",
    responses={
        **_NOT_FOUND,
        409: {"model": PromptErrorDetail, "description": "`already_published`"},
    },
)
async def publish(
    prompt_id: str, body: PublishPromptRequest, request: Request, workspace_id: Workspace
) -> PromptVersionResponse:
    """Publish a version: only a published one may be used by a node. There is no unpublish.
    Audited as `prompt.published`."""
    try:
        stored = await publish_prompt_version(
            _sessions(request), workspace_id, prompt_id, body.version
        )
    except (PromptNotFoundError, PromptVersionNotFoundError) as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _not_found(prompt_id, body.version)) from e
    except AlreadyPublishedError:
        refuse(
            "already_published",
            f"version {body.version} is published already",
            status.HTTP_409_CONFLICT,
        )
    return _response(stored)
