import logging
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.runs.routes import existing_workspace
from agentic_engine.spec import WorkflowInput, WorkflowSpec
from agentic_engine.templates import TEMPLATES, Requirement
from agentic_engine.templates.parameters import (
    ParameterValueError,
    TemplateParameter,
    parameters_schema,
)
from agentic_engine.templates.requires import requires_of
from agentic_store import (
    OfferedTemplate,
    TemplateNotOfferedError,
    get_workspace,
    hide,
    list_offered,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/templates", tags=["templates"])
workspace_templates_router = APIRouter(prefix="/workspace-templates", tags=["templates"])

Workspace = Annotated[UUID, Depends(existing_workspace)]

WORKSPACE_PREFIX = "workspace:"
"""The start of a workspace template's id: `workspace:<workflow_id>` (the Architect's too)."""


class TemplateWorkflow(BaseModel):
    """The stored workflow version a workspace template is."""

    id: str
    version: int


class TemplateEvidence(BaseModel):
    """Why a workspace template is offered, as the record says it; the rule that judged it is
    the engine's (`agentic_engine.learning`), never repeated by a client."""

    runs: int = Field(description="Ended runs of the version, those a person cancelled left out.")
    completed: int = Field(description="Of those runs, how many completed.")
    ups: int = Field(description="Up ratings of its runs.")
    downs: int = Field(description="Down ratings of its runs.")


class TemplateOut(BaseModel):
    id: str = Field(description="`workspace:<workflow id>` for a workspace template.")
    name: str
    description: str
    parameters: dict[str, Any] = Field(description="JSON Schema of the template's options.")
    requires: list[Requirement] = Field(
        description="Connections the workspace needs to run it: `claude` for its agents, "
        "`github` for a repo from the GitHub App's installation."
    )
    input: WorkflowInput | None = Field(
        default=None,
        description="What a run is given to work on, if the template asks for it (its spec's "
        "`input`, 6.8): `POST /runs` refuses an empty `input` when it is `required`.",
    )
    source: Literal["builtin", "workspace"] = Field(
        default="builtin",
        description="`builtin` for a template of the platform, `workspace` for a stored "
        "workflow version the workspace's runs and ratings promoted (9.9).",
    )
    workflow: TemplateWorkflow | None = Field(
        default=None,
        description="For a workspace template, the stored workflow version it is: a run starts "
        "from it with `POST /runs` and `stored_workflow`. `null` for a built-in one.",
    )
    evidence: TemplateEvidence | None = Field(
        default=None, description="For a workspace template, why it is offered."
    )
    origin: Literal["promoted", "published"] | None = Field(
        default=None,
        description="For a workspace template: `promoted` (the learning rule found it, 9.9) or "
        "`published` (a person published it with a name, an icon and parameters, 15.2). `null` "
        "for a built-in one.",
    )
    icon: str | None = Field(
        default=None,
        description="A published template's icon (a lucide name from a fixed set, 15.2).",
    )
    template_version: int | None = Field(
        default=None, description="A published template's version, 1 for its first publish."
    )
    published_at: datetime | None = Field(
        default=None, description="When a published template was published."
    )


def _workspace_template(offered: OfferedTemplate) -> TemplateOut | None:
    try:
        spec = WorkflowSpec.model_validate(offered.spec)
    except ValidationError:
        # A stored spec this engine no longer accepts cannot be run: it is not offered.
        log.warning(
            "workspace template %s v%s does not validate", offered.workflow_id, offered.version
        )
        return None
    evidence = offered.evidence
    published = offered.origin == "published"
    schema: dict[str, Any] = {"type": "object", "properties": {}}
    if published:
        try:
            schema = parameters_schema(
                offered.spec, [TemplateParameter.model_validate(p) for p in offered.parameters]
            )
        except (ValidationError, ParameterValueError):
            log.warning(
                "published template %s v%s has parameters that do not read",
                offered.workflow_id,
                offered.version,
            )
            return None
    return TemplateOut(
        id=f"{WORKSPACE_PREFIX}{offered.workflow_id}",
        name=(offered.name if published and offered.name else spec.name),
        description=(offered.description or "") if published else (spec.description or ""),
        parameters=schema,
        origin=offered.origin,
        icon=offered.icon,
        template_version=offered.template_version,
        published_at=offered.published_at,
        requires=requires_of(spec),
        input=spec.input,
        source="workspace",
        workflow=TemplateWorkflow(id=offered.workflow_id, version=offered.version),
        evidence=TemplateEvidence(
            runs=_count(evidence.get("runs")) - _count(evidence.get("cancelled_by_person")),
            completed=_count(evidence.get("completed")),
            ups=_count(evidence.get("ups")),
            downs=_count(evidence.get("downs")),
        ),
    )


def _count(value: object) -> int:
    return value if isinstance(value, int) else 0


@router.get(
    "",
    operation_id="listTemplates",
    responses={404: {"description": "No workspace with this id"}},
)
async def list_templates(
    request: Request,
    workspace_id: Annotated[
        UUID | None,
        Query(
            description="Also list this workspace's templates (9.9) after the built-in ones. "
            "Without it, the built-in templates only."
        ),
    ] = None,
) -> list[TemplateOut]:
    """The workflow templates a run can start from: the platform's (`POST /runs` with
    `template`), then the workspace's, by name (`POST /runs` with `stored_workflow`)."""
    templates = [
        TemplateOut(
            id=t.id,
            name=t.name,
            description=t.description,
            parameters=t.parameters_schema(),
            requires=list(t.requires),
            input=t.build_spec({}).input,
        )
        for t in TEMPLATES
    ]
    if workspace_id is None:
        return templates
    sessions: async_sessionmaker[AsyncSession] = request.app.state.sessions
    if await get_workspace(sessions, workspace_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"workspace {workspace_id} not found")
    async with sessions() as session:
        offered = await list_offered(session, workspace_id)
    ours = [t for o in offered if (t := _workspace_template(o)) is not None]
    return templates + sorted(ours, key=lambda t: (t.name.casefold(), t.id))


class HideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, description="The version the template offers now.")


@workspace_templates_router.post(
    "/{workflow_id}/hide",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="hideWorkspaceTemplate",
    responses={404: {"description": "No such workspace, or `version` is not the one offered"}},
)
async def hide_template(
    workflow_id: str, body: HideIn, request: Request, workspace_id: Workspace
) -> None:
    """Hide the version of the workflow that the workspace offers as a template, from the gallery
    and the Architect. It is never offered again; a newer version that passes the rule is."""
    sessions: async_sessionmaker[AsyncSession] = request.app.state.sessions
    try:
        async with sessions.begin() as session:
            await hide(session, workspace_id, workflow_id, body.version)
    except TemplateNotOfferedError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
