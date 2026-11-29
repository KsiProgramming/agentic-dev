"""The repo profile of a repository in a workspace (9.1)."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, JsonValue
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_store import get_workspace, latest_profile, profile_at

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

_Sha = Annotated[str, Query(pattern=r"^[0-9a-f]{40}$", description="A full commit id.")]


class RepoProfileOut(BaseModel):
    """A repository at one commit: the facts (`schemas/repo-profile.v1.json`) and a short summary.
    The README excerpt in the facts and the summary are repo content and a model's words: show
    them as text."""

    repo: str
    sha: str
    profiler_version: int
    facts: dict[str, JsonValue] = Field(description="A `RepoProfile`.")
    summary: str | None = Field(description="Null when no summary could be made yet.")
    summary_provider: str | None
    summary_model: str | None
    summary_error: str | None = Field(description="A fixed code, when the summary failed.")
    built_by_run_id: UUID | None = Field(description="The run that built the facts.")
    created_at: datetime


def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.app.state.sessions


@router.get(
    "/{workspace_id}/repo-profiles",
    operation_id="getRepoProfile",
    responses={404: {"description": "No such workspace, or no profile (`profile_not_found`)"}},
)
async def get_repo_profile(
    workspace_id: UUID,
    request: Request,
    repo: Annotated[str, Query(min_length=1, max_length=255, description="`owner/name`.")],
    sha: Annotated[
        str | None, Query(pattern=r"^[0-9a-f]{40}$", description="A full commit id.")
    ] = None,
) -> RepoProfileOut:
    """The profile of `repo` at `sha`, or its newest one without `sha`."""
    sessions = _sessions(request)
    if await get_workspace(sessions, workspace_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"workspace {workspace_id} not found")
    stored = (
        await profile_at(sessions, workspace_id, repo, sha)
        if sha is not None
        else await latest_profile(sessions, workspace_id, repo)
    )
    if stored is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            {"code": "profile_not_found", "message": "No profile for this repository."},
        )
    return RepoProfileOut(
        repo=stored.key.repo,
        sha=stored.key.sha,
        profiler_version=stored.key.profiler_version,
        facts=stored.facts,
        summary=stored.summary,
        summary_provider=stored.summary_provider,
        summary_model=stored.summary_model,
        summary_error=stored.summary_error,
        built_by_run_id=stored.built_by_run_id,
        created_at=stored.created_at,
    )
