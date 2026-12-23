"""The workspace's skills (15.3): `POST /skills`, `POST /skills/{id}/versions`,
`POST /skills/{id}/publish`, `GET /skills`, `GET /skills/{id}`, `GET /skills/{id}/versions`,
`GET /skills/{id}/used-by` (15.6) and `GET /skills/{id}/files/{path}`. Another workspace's skill,
version or file is a `404`."""

from typing import Annotated, Any, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.runs.routes import existing_workspace
from agentic_api.skills.models import (
    ImportSkillRequest,
    PublishSkillRequest,
    SkillErrorDetail,
    SkillsResponse,
    SkillSummaryOut,
    SkillUseOut,
    SkillUsesResponse,
    SkillVersionResponse,
    SkillVersionsResponse,
)
from agentic_engine.nodes import AGENT_TOOLS
from agentic_runtime.skills import MAX_VERSION, ParsedSkill, SkillError, parse_skill_md
from agentic_store import (
    DefinitionDraftNotFoundError,
    SkillExistsError,
    SkillNameMismatchError,
    SkillNotFoundError,
    SkillVersionNotFoundError,
    SkillVersionOut,
    create_skill,
    get_skill,
    list_skill_uses,
    list_skills,
    skill_exists,
)
from agentic_store.skills import add_version, list_versions, publish_version, read_file
from agentic_store.workflows import AlreadyPublishedError

router = APIRouter(prefix="/skills", tags=["skills"])

Workspace = Annotated[UUID, Depends(existing_workspace)]

_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "No such workspace, skill or version"}
}
_REFUSED = {422: {"model": SkillErrorDetail, "description": "The parser's code, or `unknown_tool`"}}


def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.app.state.sessions


def _refuse(code: str, message: str, http: int, **more: str) -> NoReturn:
    detail = {"code": code, "message": message, **more}
    raise HTTPException(http, detail)


def _parse(body: ImportSkillRequest) -> ParsedSkill:
    """The request's `SKILL.md` and files, checked; refused with the parser's code as a `422`."""
    unknown = [t for t in body.tools if t not in AGENT_TOOLS]
    try:
        parsed = parse_skill_md(body.skill_md, [(f.path, f.content) for f in body.files])
    except SkillError as e:
        _refuse(e.code, e.message, status.HTTP_422_UNPROCESSABLE_CONTENT)
    if unknown:
        _refuse(
            "unknown_tool",
            f"{', '.join(repr(t) for t in unknown)}: not a platform tool a skill may need",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    return parsed


def _not_found(skill_id: str, version: int | None = None) -> str:
    return f"skill {skill_id} not found" + ("" if version is None else f" at version {version}")


def _response(stored: SkillVersionOut) -> SkillVersionResponse:
    return SkillVersionResponse.model_validate(stored.model_dump())


@router.post(
    "",
    operation_id="createSkill",
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"description": "No workspace with this id"},
        409: {"model": SkillErrorDetail, "description": "`skill_exists`"},
        **_REFUSED,
    },
)
async def create(
    body: ImportSkillRequest, request: Request, workspace_id: Workspace
) -> SkillVersionResponse:
    """Import a `SKILL.md` and its text files as version 1 of the skill its `name` names. The
    version is a draft until it is published. Audited as `skill.created`: ids, counts and sizes,
    never text."""
    parsed = _parse(body)
    try:
        stored = await create_skill(
            _sessions(request),
            workspace_id,
            parsed,
            body.tools,
            source=body.from_draft.stored() if body.from_draft else None,
        )
    except SkillExistsError:
        _refuse(
            "skill_exists",
            f"skill {parsed.name} already exists; add a version with "
            f"POST /skills/{parsed.name}/versions",
            status.HTTP_409_CONFLICT,
            skill_id=parsed.name,
        )
    except DefinitionDraftNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return _response(stored)


@router.get("", operation_id="listSkills", responses={404: {"description": "No such workspace"}})
async def list_all(request: Request, workspace_id: Workspace) -> SkillsResponse:
    """The workspace's skills by id, each with its latest version's name, description and file
    count and its highest published version's description and tools."""
    rows = await list_skills(_sessions(request), workspace_id)
    return SkillsResponse(items=[SkillSummaryOut.model_validate(r.model_dump()) for r in rows])


@router.get("/{skill_id}", operation_id="getSkill", responses=_NOT_FOUND)
async def get(
    skill_id: str,
    request: Request,
    workspace_id: Workspace,
    version: Annotated[
        int | None, Query(ge=1, le=MAX_VERSION, description="Default: the latest.")
    ] = None,
) -> SkillVersionResponse:
    """One version of a skill, the latest by default: its body, its files without their content,
    the tools it needs and when it was published."""
    try:
        stored = await get_skill(_sessions(request), workspace_id, skill_id, version)
    except (SkillNotFoundError, SkillVersionNotFoundError) as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _not_found(skill_id, version)) from e
    return _response(stored)


@router.get("/{skill_id}/used-by", operation_id="listSkillUses", responses=_NOT_FOUND)
async def used_by(skill_id: str, request: Request, workspace_id: Workspace) -> SkillUsesResponse:
    """The workflows whose latest version attaches the skill, each with the nodes and the
    versions they pin. Older workflow versions are not counted."""
    if not await skill_exists(_sessions(request), workspace_id, skill_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, _not_found(skill_id))
    uses = await list_skill_uses(_sessions(request), workspace_id, skill_id)
    return SkillUsesResponse(items=[SkillUseOut.model_validate(u.model_dump()) for u in uses])


@router.get("/{skill_id}/versions", operation_id="listSkillVersions", responses=_NOT_FOUND)
async def versions(
    skill_id: str, request: Request, workspace_id: Workspace
) -> SkillVersionsResponse:
    """Every version of a skill, newest first."""
    try:
        stored = await list_versions(_sessions(request), workspace_id, skill_id)
    except SkillNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _not_found(skill_id)) from e
    return SkillVersionsResponse(items=[_response(s) for s in stored])


@router.post(
    "/{skill_id}/versions",
    operation_id="addSkillVersion",
    status_code=status.HTTP_201_CREATED,
    responses={
        **_NOT_FOUND,
        422: {
            "model": SkillErrorDetail,
            "description": "The parser's code, `unknown_tool` or `skill_name_mismatch`",
        },
    },
)
async def add(
    skill_id: str, body: ImportSkillRequest, request: Request, workspace_id: Workspace
) -> SkillVersionResponse:
    """Import a `SKILL.md` as the next version of a skill. Its `name` must be the skill's id.
    Audited as `skill.versioned`."""
    parsed = _parse(body)
    try:
        stored = await add_version(
            _sessions(request),
            workspace_id,
            skill_id,
            parsed,
            body.tools,
            source=body.from_draft.stored() if body.from_draft else None,
        )
    except SkillNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _not_found(skill_id)) from e
    except DefinitionDraftNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except SkillNameMismatchError:
        _refuse(
            "skill_name_mismatch",
            f"the SKILL.md's name is {parsed.name!r}, but this skill is {skill_id!r}; "
            "a new version keeps the name",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    return _response(stored)


@router.post(
    "/{skill_id}/publish",
    operation_id="publishSkill",
    responses={
        **_NOT_FOUND,
        409: {"model": SkillErrorDetail, "description": "`already_published`"},
    },
)
async def publish(
    skill_id: str, body: PublishSkillRequest, request: Request, workspace_id: Workspace
) -> SkillVersionResponse:
    """Publish a version. Once a skill has a published version, its other versions are drafts
    that no node can attach; a skill never published can be attached at any version. There is no
    unpublish. Audited as `skill.published`."""
    try:
        stored = await publish_version(_sessions(request), workspace_id, skill_id, body.version)
    except (SkillNotFoundError, SkillVersionNotFoundError) as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _not_found(skill_id, body.version)) from e
    except AlreadyPublishedError:
        _refuse(
            "already_published",
            f"version {body.version} is published already",
            status.HTTP_409_CONFLICT,
        )
    return _response(stored)


@router.get(
    "/{skill_id}/files/{path:path}",
    operation_id="getSkillFile",
    response_class=Response,
    responses={
        200: {"content": {"text/plain": {"schema": {"type": "string"}}}},
        **_NOT_FOUND,
    },
)
async def file(
    skill_id: str,
    path: str,
    request: Request,
    workspace_id: Workspace,
    version: Annotated[
        int | None, Query(ge=1, le=MAX_VERSION, description="Default: the latest.")
    ] = None,
) -> Response:
    """One file of a skill version as plain text, with `X-Content-Type-Options: nosniff`: it
    is a team's text, shown as text and never run."""
    try:
        stored = await read_file(_sessions(request), workspace_id, skill_id, path, version)
    except (SkillNotFoundError, SkillVersionNotFoundError) as e:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"{_not_found(skill_id, version)} or no file {path}"
        ) from e
    return Response(
        stored.content,
        media_type="text/plain; charset=utf-8",
        headers={"X-Content-Type-Options": "nosniff"},
    )
