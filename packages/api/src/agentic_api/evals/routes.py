"""`/evals` (17.4): read only. The list holds the built-in templates that have recordings and the
workspace's workflows with a golden case or an evaluation."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.evals.history_files import load_histories
from agentic_api.evals.models import (
    EvalDetailOut,
    EvalListOut,
    EvalSubjectOut,
    EvalVersionDetailOut,
    EvalVersionOut,
)
from agentic_api.evals.versions import providers_of, template_versions, workflow_versions
from agentic_api.runs.routes import existing_workspace
from agentic_engine.golden import GoldenHistory
from agentic_engine.templates import get_template
from agentic_runtime import Provider
from agentic_store import workflow_histories

router = APIRouter(prefix="/evals", tags=["evals"])

Workspace = Annotated[UUID, Depends(existing_workspace)]


def _histories(request: Request) -> dict[str, GoldenHistory]:
    return load_histories(request.app.state.settings.evals_dir)


def _latest(versions: list[EvalVersionDetailOut]) -> EvalVersionOut | None:
    if not versions:
        return None
    return EvalVersionOut.model_validate(versions[-1].model_dump(exclude={"cases", "publications"}))


def _template_name(template_id: str) -> str:
    template = get_template(template_id)
    assert template is not None  # only the known templates' histories are read
    return template.name


@router.get("", operation_id="listEvals", responses={404: {"description": "No such workspace"}})
async def list_evals(request: Request, workspace_id: Workspace) -> EvalListOut:
    """The built-in templates with recordings, then the workspace's workflows with a golden case
    or an evaluation, each with its latest version on the provider last used."""
    items: list[EvalSubjectOut] = []
    for template_id, history in _histories(request).items():
        providers = providers_of(history)
        provider = providers[0] if providers else None
        latest = _latest(template_versions(history, provider))
        items.append(
            EvalSubjectOut(
                kind="template",
                id=template_id,
                name=_template_name(template_id),
                cases=latest.figures.total if latest else 0,
                provider=provider,
                latest=latest,
            )
        )
    sessions: async_sessionmaker[AsyncSession] = request.app.state.sessions
    async with sessions() as session:
        workflows = await workflow_histories(session, workspace_id)
    items += [
        EvalSubjectOut(
            kind="workflow",
            id=w.workflow_id,
            name=w.name,
            cases=w.cases,
            provider=w.provider,
            latest=_latest(workflow_versions(w)),
        )
        for w in workflows
    ]
    return EvalListOut(items=items)


@router.get(
    "/workflows/{workflow_id}",
    operation_id="getWorkflowEvals",
    responses={404: {"description": "No such workspace or workflow"}},
)
async def get_workflow_evals(
    workflow_id: str,
    request: Request,
    workspace_id: Workspace,
    provider: Provider | None = None,
) -> EvalDetailOut:
    """A workflow's versions that have results, on `provider`, by default the one its newest
    evaluation used. A `provider` with no result answers as the default."""
    sessions: async_sessionmaker[AsyncSession] = request.app.state.sessions
    async with sessions() as session:
        found = await workflow_histories(session, workspace_id, workflow_id, provider)
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"workflow {workflow_id} not found")
    history = found[0]
    return EvalDetailOut(
        kind="workflow",
        id=workflow_id,
        name=history.name,
        cases=history.cases,
        providers=history.providers,
        provider=history.provider,
        versions=workflow_versions(history),
    )


@router.get(
    "/templates/{template_id}",
    operation_id="getTemplateEvals",
    responses={404: {"description": "No built-in template with recordings has this id"}},
)
async def get_template_evals(
    template_id: str, request: Request, provider: Provider | None = None
) -> EvalDetailOut:
    """A built-in template's recordings, one row each, on `provider` (as for a workflow)."""
    history = _histories(request).get(template_id)
    if history is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no recordings of a template {template_id}")
    providers = providers_of(history)
    chosen = provider if provider in providers else (providers[0] if providers else None)
    versions = template_versions(history, chosen)
    return EvalDetailOut(
        kind="template",
        id=template_id,
        name=_template_name(template_id),
        cases=versions[-1].figures.total if versions else 0,
        providers=providers,
        provider=chosen,
        versions=versions,
    )
