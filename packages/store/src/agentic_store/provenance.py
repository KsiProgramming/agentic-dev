"""What the event log says about who wrote a file (14.2): a run's successful `repo.write_file`
calls with the note of the turn they were made in, and the edits its approvers made at gates.
`agentic_engine.provenance_lines` replays them; this only reads them, with the columns it needs."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import GATE_DECIDED
from agentic_engine.provenance_lines import WRITE_FILE, GateEdit, WriteCall, turn_note
from agentic_store.models import Approval, RunEventRow

_TURN_TYPES = ("text_delta", "message", "tool_call", "tool_result", "reasoning_delta")


@dataclass(frozen=True)
class RunWrites:
    """A run's writes in the order they happened: `calls` (successful, each with its turn's
    note) and the approvers' `edits` with the `seq` of the `gate_decided` that made them."""

    calls: Sequence[WriteCall]
    edits: Sequence[tuple[int, GateEdit]]


async def run_writes(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    *,
    steps: Collection[str] | None = None,
    as_run: str | None = None,
) -> RunWrites:
    """The successful `repo.write_file` calls of run `run_id`, and its gate edits. With `steps`,
    only the calls of those nodes (a rerun carries some of the original's); `as_run` is set on
    each call's `run_id` (for a call of another run than the one shown)."""
    async with sessions() as session:
        calls = (
            await session.execute(
                select(
                    RunEventRow.seq,
                    RunEventRow.node_id,
                    RunEventRow.payload["call_id"].astext,
                    RunEventRow.payload["arguments"]["path"].astext,
                    RunEventRow.payload["arguments"]["content"].astext,
                )
                .where(
                    RunEventRow.run_id == run_id,
                    RunEventRow.type == "tool_call",
                    RunEventRow.payload["name"].astext == WRITE_FILE,
                    *([RunEventRow.node_id.in_(steps)] if steps is not None else []),
                )
                .order_by(RunEventRow.seq)
            )
        ).all()
        if not calls:
            return RunWrites([], await _edits(session, run_id))
        failed = set(
            (
                await session.scalars(
                    select(RunEventRow.payload["call_id"].astext).where(
                        RunEventRow.run_id == run_id,
                        RunEventRow.type == "tool_result",
                        RunEventRow.payload["is_error"].astext == "true",
                    )
                )
            ).all()
        )
        turns: dict[str, list[dict[str, Any]]] = {}
        nodes = {c.node_id for c in calls if c.node_id}
        rows = await session.execute(
            select(
                RunEventRow.seq,
                RunEventRow.type,
                RunEventRow.node_id,
                RunEventRow.payload["text"].astext,
                RunEventRow.payload["arguments"]["description"].astext,
                RunEventRow.payload["arguments"]["path"].astext,
            )
            .where(
                RunEventRow.run_id == run_id,
                RunEventRow.node_id.in_(nodes),
                RunEventRow.type.in_(_TURN_TYPES),
            )
            .order_by(RunEventRow.seq)
        )
        for seq, kind, node, text, intent, path in rows:
            if node is None:
                continue
            payload: dict[str, Any] = {"text": text}
            if kind == "tool_call":
                payload = {"arguments": {"description": intent, "path": path}}
            turns.setdefault(node, []).append({"seq": seq, "type": kind, "payload": payload})
        out = [
            WriteCall(
                step=node,
                seq=seq,
                call_id=call_id,
                path=path,
                content=content or "",
                note=turn_note(turns.get(node, []), seq),
                run_id=as_run,
            )
            for seq, node, call_id, path, content in calls
            if node and call_id and path and call_id not in failed
        ]
        return RunWrites(out, await _edits(session, run_id))


async def _edits(session: AsyncSession, run_id: UUID) -> list[tuple[int, GateEdit]]:
    """The approvers' edits of the run, each with the `seq` of the decision, the gate's pass
    counted from 1."""
    approvals = (
        await session.scalars(
            select(Approval).where(Approval.run_id == run_id, Approval.edits.is_not(None))
        )
    ).all()
    if not approvals:
        return []
    decided = (
        await session.execute(
            select(RunEventRow.node_id, RunEventRow.seq)
            .where(RunEventRow.run_id == run_id, RunEventRow.type == GATE_DECIDED)
            .order_by(RunEventRow.seq)
        )
    ).all()
    seqs: dict[str, list[int]] = {}
    for node, seq in decided:
        if node is None:
            continue
        seqs.setdefault(node, []).append(seq)
    out: list[tuple[int, GateEdit]] = []
    for a in approvals:
        at = seqs.get(a.node_id, [])
        if not 0 < a.iteration <= len(at):
            continue
        for e in a.edits or []:
            if isinstance(e, dict) and isinstance(e.get("path"), str):
                content = e.get("content")
                out.append(
                    (
                        at[a.iteration - 1],
                        GateEdit(
                            gate=a.node_id,
                            pass_=a.iteration,
                            path=str(e["path"]),
                            content=content if isinstance(content, str) else "",
                            node_id=str(e.get("node_id", "")),
                        ),
                    )
                )
    return sorted(out, key=lambda t: t[0])
