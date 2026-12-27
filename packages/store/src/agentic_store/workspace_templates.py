"""Workspace templates (9.9): the stored workflow versions a workspace offers as templates.

A workflow has at most one live template: its newest version that is highly rated
(`agentic_engine.learning.is_highly_rated`, over the version's `run_learning` records and the
ratings of those runs) and not hidden. `refresh` works that out again and promotes, moves or
withdraws the row; the sink calls it when a run's record is written and the rating functions'
caller calls it after a rating is set or cleared, always in the transaction that changed the
evidence, so the template and its evidence never disagree. The row refers to the version and keeps
no spec: a version is immutable (5.1), so what was rated is what is offered.

A version a person hid is never offered again, and a newer version that passes is. A version that
stops passing is withdrawn, and the newest older version that passes takes its place.

15.2 adds the template a person publishes (`publish`): a row with `origin = "published"`, its own
name, description, icon and parameters, and a `template_version` (1, 2, ... per workflow). The
person's choice wins over the rule: while a workflow has a live published row, `refresh` only brings
its evidence up to date, and a publish replaces whatever row is live. `unpublish` withdraws it and
hides its version and every older one. The withdrawn published rows are the template's history.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agentic_engine.learning import Evidence, is_highly_rated
from agentic_store.audit import audit
from agentic_store.definition_drafts import FromDraft, mark_definition_saved
from agentic_store.evaluations import (
    check_publish,
    gate_details,
    gate_for,
    gate_record,
    previous_version,
)
from agentic_store.models import (
    RunLearning,
    RunRating,
    Workflow,
    WorkflowVersion,
    WorkspaceTemplate,
    WorkspaceTemplateHidden,
)

Refreshed = Literal["none", "unchanged", "promoted", "moved", "withdrawn"]
"""What `refresh` did to the workflow's template."""


class TemplateNotOfferedError(Exception):
    """The version is not the one the workflow's template offers."""


class TemplateVersionNotFoundError(LookupError):
    """The workflow, or the version, to publish as a template does not exist."""


@dataclass(frozen=True)
class OfferedTemplate:
    """A live workspace template: the version it points at (and that version's spec, read from
    `workflow_versions`, never copied) and what the record said."""

    workflow_id: str
    version: int
    spec: dict[str, JsonValue]
    evidence: dict[str, JsonValue]
    promoted_at: datetime
    origin: Literal["promoted", "published"] = "promoted"
    name: str | None = None
    description: str | None = None
    icon: str | None = None
    parameters: tuple[dict[str, JsonValue], ...] = ()
    template_version: int | None = None
    published_at: datetime | None = None
    gate: dict[str, JsonValue] | None = None


@dataclass(frozen=True)
class TemplateHistoryEntry:
    """One published template version, live or withdrawn."""

    template_version: int
    version: int
    name: str
    published_at: datetime
    withdrawn_at: datetime | None
    withdrawn_reason: str | None
    replaced_by: int | None
    gate: dict[str, JsonValue] | None = None


def _evidence_json(evidence: Evidence) -> dict[str, JsonValue]:
    return {
        "runs": evidence.runs,
        "completed": evidence.completed,
        "cancelled_by_person": evidence.cancelled_by_person,
        "ups": evidence.ups,
        "downs": evidence.downs,
    }


async def evidence_by_version(
    session: AsyncSession, workspace_id: UUID, workflow_id: str
) -> dict[int, Evidence]:
    """The evidence of each version of the workflow that has a record: its ended runs, how they
    ended and how people rated them. A run of no stored version, or one that ended before the
    records began, is not in it."""
    outcomes = await session.execute(
        select(
            RunLearning.workflow_version,
            func.count(),
            func.count().filter(RunLearning.status == "completed"),
            func.count().filter(RunLearning.status == "cancelled"),
        )
        .where(
            RunLearning.workspace_id == workspace_id,
            RunLearning.workflow_id == workflow_id,
            RunLearning.workflow_version.is_not(None),
        )
        .group_by(RunLearning.workflow_version)
    )
    ratings = await session.execute(
        select(
            RunLearning.workflow_version,
            func.count().filter(RunRating.value == "up"),
            func.count().filter(RunRating.value == "down"),
        )
        .join(RunLearning, RunLearning.run_id == RunRating.run_id)
        .where(
            RunRating.workspace_id == workspace_id,
            RunLearning.workflow_id == workflow_id,
            RunLearning.workflow_version.is_not(None),
        )
        .group_by(RunLearning.workflow_version)
    )
    rated = {version: (ups, downs) for version, ups, downs in ratings if version is not None}
    result: dict[int, Evidence] = {}
    for version, runs, completed, cancelled in outcomes:
        if version is None:
            continue
        ups, downs = rated.get(version, (0, 0))
        result[version] = Evidence(
            runs=runs, completed=completed, cancelled_by_person=cancelled, ups=ups, downs=downs
        )
    return result


async def _live(
    session: AsyncSession, workspace_id: UUID, workflow_id: str
) -> WorkspaceTemplate | None:
    return await session.scalar(
        select(WorkspaceTemplate).where(
            WorkspaceTemplate.workspace_id == workspace_id,
            WorkspaceTemplate.workflow_id == workflow_id,
            WorkspaceTemplate.withdrawn_at.is_(None),
        )
    )


async def _name(session: AsyncSession, workspace_id: UUID, workflow_id: str, version: int) -> str:
    row = await session.get(WorkflowVersion, (workspace_id, workflow_id, version))
    name = row.spec.get("name") if row else None
    return name if isinstance(name, str) else workflow_id


async def refresh(session: AsyncSession, workspace_id: UUID, workflow_id: str) -> Refreshed:
    """Work out the workflow's template again, in the caller's transaction, and promote, move or
    withdraw it. Writes `template.promoted` (with `replaces` when it moves to another version) or
    `template.withdrawn` (with the `reason`: why the version no longer passes, or `hidden`); a
    template whose version stays the same only has its evidence brought up to date."""
    # Locks the workflow, so two refreshes of it (two runs ending) go one after the other.
    workflow = await session.scalar(
        select(Workflow)
        .where(Workflow.workspace_id == workspace_id, Workflow.id == workflow_id)
        .with_for_update()
    )
    if workflow is None:
        return "none"
    evidence = await evidence_by_version(session, workspace_id, workflow_id)
    hidden = set(
        await session.scalars(
            select(WorkspaceTemplateHidden.version).where(
                WorkspaceTemplateHidden.workspace_id == workspace_id,
                WorkspaceTemplateHidden.workflow_id == workflow_id,
            )
        )
    )
    passing = [v for v, e in evidence.items() if v not in hidden and is_highly_rated(e) is True]
    live = await _live(session, workspace_id, workflow_id)

    if live is not None and live.origin == "published":
        # A person published it: the rule never moves or withdraws it, it only counts its runs.
        seen = evidence.get(live.version)
        live.evidence = _evidence_json(seen if seen is not None else Evidence(0, 0, 0, 0, 0))
        return "unchanged"
    chosen, gate = await _allowed(session, workspace_id, workflow_id, passing, live)
    if chosen is not None and live is not None and live.version == chosen:
        live.evidence = _evidence_json(evidence[chosen])
        return "unchanged"
    if live is not None:
        live.withdrawn_at = func.now()
        live.withdrawn_reason = "moved"
        if chosen is None:
            seen = evidence.get(live.version)
            reason = (
                "hidden"
                if live.version in hidden
                else (is_highly_rated(seen) if seen is not None else "too_few_runs")
            )
            live.evidence = _evidence_json(seen) if seen is not None else live.evidence
            live.withdrawn_reason = reason if isinstance(reason, str) else "withdrawn"
            audit(
                session,
                workspace_id,
                "template.withdrawn",
                actor_type="system",
                details={
                    "workflow_id": workflow_id,
                    "version": live.version,
                    "name": await _name(session, workspace_id, workflow_id, live.version),
                    "reason": cast(JsonValue, reason),
                },
            )
            return "withdrawn"
        # The partial unique index allows one live row: the old one leaves first.
        await session.flush()
    if chosen is None:
        return "none"
    session.add(
        WorkspaceTemplate(
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            version=chosen,
            evidence=_evidence_json(evidence[chosen]),
            gate=gate,
        )
    )
    details: dict[str, JsonValue] = {
        "workflow_id": workflow_id,
        "version": chosen,
        "name": await _name(session, workspace_id, workflow_id, chosen),
        "evidence": _evidence_json(evidence[chosen]),
    }
    if live is not None:
        details["replaces"] = live.version
    audit(session, workspace_id, "template.promoted", actor_type="system", details=details)
    return "moved" if live is not None else "promoted"


async def _allowed(
    session: AsyncSession,
    workspace_id: UUID,
    workflow_id: str,
    passing: list[int],
    live: WorkspaceTemplate | None,
) -> tuple[int | None, dict[str, JsonValue] | None]:
    """The newest of the `passing` versions the quality gate lets be offered (17.3), and what it
    said of it: a version newer than the last one offered must not be worse on the workflow's
    cases, nor lack an evaluation. The one already offered stays, and an older one needs no
    gate."""
    last = await previous_version(session, workspace_id, workflow_id, "template")
    for version in sorted(passing, reverse=True):
        if live is not None and live.version == version:
            return version, live.gate
        if last is None or version > last:
            report = await gate_for(session, workspace_id, workflow_id, version, "template")
            if report.cases and not report.allowed:
                continue
            return version, gate_record(report) if report.cases else None
        return version, None
    return None, None


async def held_version(
    session: AsyncSession, workspace_id: UUID, workflow_id: str
) -> tuple[int, str] | None:
    """The highly rated version the gate keeps from replacing the offered template, and why
    (`not_evaluated`, `evaluation_incomplete` or `scored_worse`)."""
    live = await _live(session, workspace_id, workflow_id)
    if live is not None and live.origin == "published":
        return None
    last = await previous_version(session, workspace_id, workflow_id, "template")
    if last is None:
        return None
    hidden = set(
        await session.scalars(
            select(WorkspaceTemplateHidden.version).where(
                WorkspaceTemplateHidden.workspace_id == workspace_id,
                WorkspaceTemplateHidden.workflow_id == workflow_id,
            )
        )
    )
    evidence = await evidence_by_version(session, workspace_id, workflow_id)
    newer = [
        v
        for v, e in evidence.items()
        if v > last and v not in hidden and is_highly_rated(e) is True
    ]
    if not newer:
        return None
    report = await gate_for(session, workspace_id, workflow_id, max(newer), "template")
    return None if report.allowed or not report.cases else (report.version, report.code)


def _offered(row: WorkspaceTemplate, spec: dict[str, JsonValue]) -> OfferedTemplate:
    return OfferedTemplate(
        workflow_id=row.workflow_id,
        version=row.version,
        spec=spec,
        evidence=row.evidence,
        promoted_at=row.promoted_at,
        origin="published" if row.origin == "published" else "promoted",
        name=row.name,
        description=row.description,
        icon=row.icon,
        parameters=tuple(p for p in row.parameters if isinstance(p, dict)),
        template_version=row.template_version,
        published_at=row.published_at,
        gate=row.gate,
    )


def _live_with_spec(workspace_id: UUID):
    return (
        select(WorkspaceTemplate, WorkflowVersion.spec)
        .join(
            WorkflowVersion,
            (WorkflowVersion.workspace_id == WorkspaceTemplate.workspace_id)
            & (WorkflowVersion.workflow_id == WorkspaceTemplate.workflow_id)
            & (WorkflowVersion.version == WorkspaceTemplate.version),
        )
        .where(
            WorkspaceTemplate.workspace_id == workspace_id, WorkspaceTemplate.withdrawn_at.is_(None)
        )
    )


async def list_offered(session: AsyncSession, workspace_id: UUID) -> list[OfferedTemplate]:
    """The workspace's live templates, by workflow id."""
    rows = await session.execute(
        _live_with_spec(workspace_id).order_by(WorkspaceTemplate.workflow_id)
    )
    return [_offered(row, spec) for row, spec in rows]


async def get_offered(
    session: AsyncSession, workspace_id: UUID, workflow_id: str
) -> OfferedTemplate | None:
    """The workflow's live template, if it has one."""
    found = (
        await session.execute(
            _live_with_spec(workspace_id).where(WorkspaceTemplate.workflow_id == workflow_id)
        )
    ).first()
    return _offered(found[0], found[1]) if found else None


async def hide(session: AsyncSession, workspace_id: UUID, workflow_id: str, version: int) -> None:
    """Hide the version the workflow's template offers: it is never offered again, and a newer
    version that passes is (`refresh` runs in the same transaction, so an older one that passes
    takes the place of this one). Raises `TemplateNotOfferedError` when `version` is not the one
    offered."""
    # The same lock as `refresh`, taken first: two hides, or a hide and a run ending, go one
    # after the other, and the version checked below is still the offered one when it is hidden.
    await session.scalar(
        select(Workflow.id)
        .where(Workflow.workspace_id == workspace_id, Workflow.id == workflow_id)
        .with_for_update()
    )
    live = await _live(session, workspace_id, workflow_id)
    if live is None or live.version != version or live.origin == "published":
        # A published template is withdrawn with `unpublish`, not hidden.
        raise TemplateNotOfferedError(f"{workflow_id} version {version} is not offered")
    session.add(
        WorkspaceTemplateHidden(workspace_id=workspace_id, workflow_id=workflow_id, version=version)
    )
    audit(
        session,
        workspace_id,
        "template.hidden",
        details={
            "workflow_id": workflow_id,
            "version": version,
            "name": await _name(session, workspace_id, workflow_id, version),
        },
    )
    await session.flush()
    await refresh(session, workspace_id, workflow_id)


async def _lock(session: AsyncSession, workspace_id: UUID, workflow_id: str) -> bool:
    """Lock the workflow (as `refresh` does); `False` when it does not exist."""
    found = await session.scalar(
        select(Workflow.id)
        .where(Workflow.workspace_id == workspace_id, Workflow.id == workflow_id)
        .with_for_update()
    )
    return found is not None


async def publish(
    session: AsyncSession,
    workspace_id: UUID,
    workflow_id: str,
    version: int,
    *,
    name: str,
    description: str,
    icon: str,
    parameters: list[dict[str, JsonValue]],
    source: FromDraft | None = None,
    override: str | None = None,
) -> OfferedTemplate:
    """Offer the version as a template a person published, in the caller's transaction. The
    workflow's live row (promoted or published) is withdrawn as `replaced` and the new row takes
    its place, as template version N + 1; both in one transaction, serialised by the workflow's
    lock. Audits `template.published` (the number of parameters, never their text). The caller
    has checked that the version can run and that the parameters bind to it. Raises
    `TemplateVersionNotFoundError`."""
    if not await _lock(session, workspace_id, workflow_id):
        raise TemplateVersionNotFoundError(f"no workflow {workflow_id!r}")
    row = await session.get(WorkflowVersion, (workspace_id, workflow_id, version))
    if row is None:
        raise TemplateVersionNotFoundError(f"workflow {workflow_id!r} has no version {version}")
    # Before anything changes: the gate reads the last template offered (17.3).
    gate = await check_publish(session, workspace_id, workflow_id, version, "template", override)
    live = await _live(session, workspace_id, workflow_id)
    if live is not None:
        live.withdrawn_at = func.now()
        live.withdrawn_reason = "replaced"
        # The partial unique index allows one live row: the old one leaves first.
        await session.flush()
    latest = await session.scalar(
        select(func.max(WorkspaceTemplate.template_version)).where(
            WorkspaceTemplate.workspace_id == workspace_id,
            WorkspaceTemplate.workflow_id == workflow_id,
        )
    )
    template_version = (latest or 0) + 1
    seen = (await evidence_by_version(session, workspace_id, workflow_id)).get(version)
    template = WorkspaceTemplate(
        workspace_id=workspace_id,
        workflow_id=workflow_id,
        version=version,
        evidence=_evidence_json(seen if seen is not None else Evidence(0, 0, 0, 0, 0)),
        origin="published",
        name=name,
        description=description,
        icon=icon,
        parameters=cast(list[JsonValue], parameters),
        template_version=template_version,
        published_at=func.now(),
        gate=gate,
    )
    session.add(template)
    details: dict[str, JsonValue] = {
        "workflow_id": workflow_id,
        "version": version,
        "template_version": template_version,
        "parameters": len(parameters),
    }
    if live is not None:
        details["replaces"] = live.version
        if live.template_version is not None:
            details["replaces_template_version"] = live.template_version
    if source is not None:
        details["draft_id"] = str(source.draft_id)
        became: dict[str, JsonValue] = {
            "kind": "template",
            "id": workflow_id,
            "version": template_version,
        }
        await mark_definition_saved(
            session, workspace_id, source, "template", became, workflow_id=workflow_id
        )
    audit(session, workspace_id, "template.published", details={**details, **gate_details(gate)})
    await session.flush()
    await session.refresh(template)
    found = await get_offered(session, workspace_id, workflow_id)
    assert found is not None
    return found


async def unpublish(session: AsyncSession, workspace_id: UUID, workflow_id: str) -> None:
    """Withdraw the workflow's published template (`unpublished`) and hide its version and every
    older one, so the promotion rule does not bring an older version back; a newer version that
    passes may still come. The workflow and its versions are untouched. Raises
    `TemplateNotOfferedError` when nothing is published."""
    await _lock(session, workspace_id, workflow_id)
    live = await _live(session, workspace_id, workflow_id)
    if live is None or live.origin != "published":
        raise TemplateNotOfferedError(f"{workflow_id} has no published template")
    live.withdrawn_at = func.now()
    live.withdrawn_reason = "unpublished"
    older = await session.scalars(
        select(WorkflowVersion.version).where(
            WorkflowVersion.workspace_id == workspace_id,
            WorkflowVersion.workflow_id == workflow_id,
            WorkflowVersion.version <= live.version,
        )
    )
    for version in older:
        await session.execute(
            insert(WorkspaceTemplateHidden)
            .values(workspace_id=workspace_id, workflow_id=workflow_id, version=version)
            .on_conflict_do_nothing()
        )
    audit(
        session,
        workspace_id,
        "template.unpublished",
        details={
            "workflow_id": workflow_id,
            "version": live.version,
            "template_version": cast(JsonValue, live.template_version),
        },
    )
    await session.flush()


async def template_history(
    session: AsyncSession, workspace_id: UUID, workflow_id: str
) -> list[TemplateHistoryEntry]:
    """The workflow's published template versions, newest first: when each was published and,
    when it is no longer live, why and by which template version it was replaced."""
    rows = list(
        await session.scalars(
            select(WorkspaceTemplate)
            .where(
                WorkspaceTemplate.workspace_id == workspace_id,
                WorkspaceTemplate.workflow_id == workflow_id,
                WorkspaceTemplate.origin == "published",
            )
            .order_by(WorkspaceTemplate.template_version.desc())
        )
    )
    entries: list[TemplateHistoryEntry] = []
    for index, row in enumerate(rows):
        newer = rows[index - 1] if index > 0 else None
        replaced = row.withdrawn_reason == "replaced" and newer is not None
        entries.append(
            TemplateHistoryEntry(
                template_version=cast(int, row.template_version),
                version=row.version,
                name=row.name or workflow_id,
                published_at=cast(datetime, row.published_at),
                withdrawn_at=row.withdrawn_at,
                withdrawn_reason=row.withdrawn_reason,
                replaced_by=newer.template_version if replaced and newer else None,
                gate=row.gate,
            )
        )
    return entries


__all__ = [
    "OfferedTemplate",
    "Refreshed",
    "TemplateHistoryEntry",
    "TemplateNotOfferedError",
    "TemplateVersionNotFoundError",
    "evidence_by_version",
    "get_offered",
    "held_version",
    "hide",
    "list_offered",
    "publish",
    "refresh",
    "template_history",
    "unpublish",
]
