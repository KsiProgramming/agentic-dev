"""`GET /edit-share`: the share of agent lines people edited over a workflow's runs (14.3)."""

from datetime import date
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from agentic_api.runs.routes import existing_workspace
from agentic_store import (
    ShareBucket,
    WorkflowNotFoundError,
    edit_share_history,
    list_workflow_versions,
)

router = APIRouter(prefix="/edit-share", tags=["edit-share"])

Workspace = Annotated[UUID, Depends(existing_workspace)]


class ShareBucketOut(BaseModel):
    """The counted runs of a group: how many, their approved gates and summed lines."""

    runs: int
    gates: int
    gates_unedited: int
    agent: int
    kept: int
    edited: int
    added: int
    share: float | None = Field(
        description="`(edited + added) / (agent + added)`; `null` with no lines or no runs."
    )


class WeekShareOut(ShareBucketOut):
    week_start: date = Field(description="The Monday of the ISO week, in the asked time zone.")


class VersionShareOut(ShareBucketOut):
    version: int


class EditShareWindow(BaseModel):
    last_30_days: ShareBucketOut
    all_time: ShareBucketOut


class EditShareResponse(BaseModel):
    window: EditShareWindow
    by_week: list[WeekShareOut] = Field(
        description="The last 12 weeks, oldest first; weeks with no counted run have `runs: 0`."
    )
    by_version: list[VersionShareOut] = Field(
        description="Stored versions with counted runs, newest first; empty for a template."
    )


def _bucket(b: ShareBucket) -> dict[str, object]:
    return {
        "runs": b.runs,
        "gates": b.gates,
        "gates_unedited": b.gates_unedited,
        "agent": b.agent,
        "kept": b.kept,
        "edited": b.edited,
        "added": b.added,
        "share": b.share,
    }


@router.get(
    "",
    operation_id="getEditShare",
    responses={
        404: {"description": "No such workspace, or no such stored workflow in it"},
        422: {"description": "Not exactly one of `workflow_id` and `template_id`, or a bad zone"},
    },
)
async def get_edit_share(
    request: Request,
    workspace_id: Workspace,
    workflow_id: Annotated[str | None, Query(max_length=64)] = None,
    template_id: Annotated[str | None, Query(max_length=128)] = None,
    time_zone: Annotated[
        str, Query(description="An IANA time zone for the weeks, such as `Europe/Paris`.")
    ] = "UTC",
) -> EditShareResponse:
    """The share edited over the ended runs of a stored workflow (by version and by week) or of
    a template (by week): last 30 days, all time and the last 12 weeks."""
    if (workflow_id is None) == (template_id is None):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "give exactly one of workflow_id and template_id",
        )
    try:
        ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown time zone") from e
    sessions = request.app.state.sessions
    if workflow_id is not None:
        try:
            await list_workflow_versions(sessions, workspace_id, workflow_id)
        except WorkflowNotFoundError as e:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no workflow {workflow_id!r}") from e
    async with sessions() as session:
        h = await edit_share_history(
            session,
            workspace_id,
            workflow_id=workflow_id,
            template_id=template_id,
            tz=time_zone,
        )
    return EditShareResponse(
        window=EditShareWindow(
            last_30_days=ShareBucketOut(**_bucket(h.last_30_days)),  # type: ignore[arg-type]
            all_time=ShareBucketOut(**_bucket(h.all_time)),  # type: ignore[arg-type]
        ),
        by_week=[WeekShareOut(week_start=w.week_start, **_bucket(w.bucket)) for w in h.by_week],  # type: ignore[arg-type]
        by_version=[VersionShareOut(version=v.version, **_bucket(v.bucket)) for v in h.by_version],  # type: ignore[arg-type]
    )
