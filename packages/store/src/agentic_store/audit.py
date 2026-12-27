"""The audit log: one append-only row per action in a workspace (`audit_log` lists them).

Every writer adds its row with `audit` to the session of the change it records, so the row is
committed with the change or not at all. `details` says what changed for people to read; it
never holds file contents or secrets (edited paths, not edits; key hints, not keys).
"""

from datetime import datetime
from decimal import Decimal
from typing import Final, Literal, get_args
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from agentic_store.models import AuditEvent

AuditAction = Literal[
    "workflow.case_added",
    "workflow.case_replaced",
    "workflow.case_deleted",
    "workflow.rubric_changed",
    "workflow.evaluation_started",
    "workflow.evaluation_ended",
    "run.created",
    "run.rerun",
    "run.cancel_requested",
    "run.ended",
    "repo.created",
    "gate.approved",
    "gate.rejected",
    "gate.changes_requested",
    "gate.sent_back_by_checks",
    "gate.sent_back_by_review",
    "gate.findings_sent_back",
    "gate.expired",
    "write.not_as_planned",
    "write.plan_stale",
    "breaker.tripped",
    "breaker.resumed",
    "breaker.cancelled",
    "breaker.expired",
    "adaptation.proposed",
    "adaptation.applied",
    "adaptation.rejected",
    "adaptation.expired",
    "sandbox.remove_requested",
    "sandbox.removed",
    "connection.added",
    "connection.removed",
    "connection.needs_attention",
    "github.review_received",
    "github.review_ignored",
    "jira.site_updated",
    "jira.projects_changed",
    "jira.fields_mapped",
    "jira.trigger_created",
    "jira.trigger_updated",
    "jira.trigger_deleted",
    "jira.trigger_fired",
    "jira.trigger_failed",
    "jira.webhook_registered",
    "jira.webhook_deleted",
    "jira.webhook_failed",
    "policy.updated",
    "pricing.updated",
    "workspace.settings_changed",
    "workspace.run_record_changed",
    "workspace.agent_rules_changed",
    "run_record.pushed",
    "run_record.skipped",
    "run_record.failed",
    "workflow.created",
    "workflow.updated",
    "workflow.restored",
    "workflow.published",
    "run.rated",
    "run.rating_cleared",
    "run.question_asked",
    "definition_draft.created",
    "template.promoted",
    "template.withdrawn",
    "template.hidden",
    "template.published",
    "template.unpublished",
    "skill.created",
    "skill.versioned",
    "skill.published",
    "prompt.captured",
    "prompt.created",
    "prompt.versioned",
    "prompt.published",
    "tool_connection.created",
    "tool_connection.secret_set",
    "tool_connection.listed",
    "tool_connection.session_opened",
    "tool_connection.resource_read",
    "tool_connection.prompt_rendered",
    "tool_connection.tool_tried",
    "tool.created",
    "tool.versioned",
    "tool.published",
    "tool.tested",
]
AUDIT_ACTIONS: Final[tuple[AuditAction, ...]] = get_args(AuditAction)

ActorType = Literal["user", "system"]


def audit(
    session: AsyncSession,
    workspace_id: UUID,
    action: AuditAction,
    *,
    actor_type: ActorType = "user",
    run_id: UUID | None = None,
    node_id: str | None = None,
    details: dict[str, JsonValue] | None = None,
    at: datetime | None = None,
) -> None:
    """Add an audit row to `session`, committed with the change it records. `at` defaults to
    the transaction's time."""
    row = AuditEvent(
        workspace_id=workspace_id,
        action=action,
        actor_type=actor_type,
        run_id=run_id,
        node_id=node_id,
        details=details or {},
    )
    if at is not None:
        row.at = at
    session.add(row)


def usd(amount: Decimal | None) -> str | None:
    """A USD amount as `details` holds it: a decimal string, so it is never rounded."""
    return None if amount is None else str(amount)
