"""The Architect's proposal at a checkpoint, as the API shows and decides it (9.8).

A run waiting at a checkpoint (`waiting_gate.adaptation`) shows the proposal in its gate view and
takes Accept (`approve`, all of its ops or the chosen ones) or Reject. Accepting adds a revision of
the run's spec in the same transaction as the approval (`PendingRevision`): the new spec is worked
out here from the chosen ops, validated as the Architect's own rounds were (`check_ops`, then
`adapt_issues`, so a subset that leaves a node that already ran changed is refused) and written
only if it holds.
"""

from typing import Any, cast
from uuid import UUID

from fastapi import HTTPException, status
from pydantic import JsonValue, TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.runs.models import (
    AdaptationCheckpoint,
    ApprovalRequest,
    EditErrorDetail,
    GateAdaptation,
)
from agentic_engine.adapt import Checkpoint, adapt_issues, checkpoint_text
from agentic_engine.spec import GraphOp, apply_graph_ops, parse_spec
from agentic_store import (
    AdaptationShown,
    ApprovalError,
    PendingRevision,
    RunNotFoundError,
    get_run_summary,
    pending_gate,
)
from agentic_tools.architect import check_ops

_OPS = TypeAdapter[list[GraphOp]](list[GraphOp])


def _checkpoint(shown: AdaptationShown) -> Checkpoint:
    return Checkpoint.from_payload(None, shown.checkpoint)


def gate_adaptation(shown: AdaptationShown) -> GateAdaptation:
    """The proposal as the gate view shows it."""
    checkpoint = _checkpoint(shown)
    opened = shown.checkpoint.get("open")
    return GateAdaptation(
        adaptation_id=shown.draft_id,
        change_class="params" if shown.klass == "params" else "structural",
        checkpoint=AdaptationCheckpoint(
            kind=checkpoint.kind,
            node_id=checkpoint.node_id,
            text=checkpoint_text(checkpoint),
            details=dict(checkpoint.details),
        ),
        ops=[o for o in shown.ops if isinstance(o, dict)],
        summary=shown.summary,
        revision=shown.revision,
        open_nodes=[str(n) for n in opened] if isinstance(opened, list) else [],
    )


def _refused(message: str) -> HTTPException:
    detail = EditErrorDetail(code="adaptation_decision_invalid", message=message)
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail.model_dump())


async def adaptation_revision(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, body: ApprovalRequest
) -> PendingRevision | None:
    """The revision accepting the run's proposal adds, or `None` when the run waits for no
    proposal (the approval is then a gate's, a breaker's or refused by `record_approval`).
    Raises `HTTPException` `422` for chosen ops that are not the proposal's or do not hold."""
    try:
        pending = await pending_gate(sessions, run_id)
    except (RunNotFoundError, ApprovalError):
        return None  # `record_approval` says why
    shown = pending.adaptation
    if shown is None:
        if body.adaptation is not None:
            raise _refused("this run is not waiting for a decision on a proposal")
        return None
    count = len(shown.ops)
    chosen = body.adaptation.ops if body.adaptation and body.adaptation.ops is not None else None
    indices = list(range(count)) if chosen is None else chosen
    if not indices or len(set(indices)) != len(indices) or any(not 0 <= i < count for i in indices):
        raise _refused(f"choose one or more of the proposal's {count} ops, each once")
    indices = sorted(indices)
    taken = [shown.ops[i] for i in indices]
    row = await get_run_summary(sessions, run_id)
    assert row is not None
    before = cast(dict[str, object], shown.spec)
    checked = await check_ops(
        sessions,
        row.workspace_id,
        before,
        cast(list[dict[str, JsonValue]], taken),
        require_rationale=True,
    )
    if not checked["valid"]:
        found: Any = checked.get("op_error") or checked.get("issues")
        raise _refused(f"the chosen ops do not apply together: {found}")
    after = dict(apply_graph_ops(before, _OPS.validate_python(taken)).spec)
    opened = shown.checkpoint.get("open")
    issues = adapt_issues(
        parse_spec(before),
        parse_spec(after),
        {str(n) for n in opened} if isinstance(opened, list) else set(),
        _checkpoint(shown),
    )
    if issues:
        raise _refused("; ".join(i.message for i in issues))
    # The decision's `selection` carries the indices, so the worker can count what was taken.
    body.selection = [str(i) for i in indices]
    return PendingRevision(cast(dict[str, JsonValue], after), taken, shown.revision, shown.draft_id)
