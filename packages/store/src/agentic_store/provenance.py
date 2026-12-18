"""What the event log says about who wrote a file (14.2): a run's successful `repo.write_file`
calls with the note of the turn they were made in, and the edits its approvers made at gates.
`agentic_engine.provenance_lines` replays them; this only reads them, with the columns it needs."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import GATE_DECIDED, NODE_STARTED, RunEvent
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


PREVIEW_LINES = 20
"""Lines of a `repo.write_file` call's `content` a turn keeps: the diff already shows the rest."""

_STEP_END = ("node_completed", "node_failed", "node_cancelled")
_AGENT_TYPES = (*_TURN_TYPES, "usage")


@dataclass(frozen=True)
class RunTurn:
    """The turn that holds a tool call: its step and that step's events from the turn's start to
    its answer."""

    step: str
    seq: int
    events: list[RunEvent]


def cut_write_content(event: RunEvent) -> RunEvent:
    """`event` with the `content` of a `repo.write_file` call cut to `PREVIEW_LINES` lines, and
    `content_more_lines` counting the rest."""
    args = event.payload.get("arguments")
    if event.type != "tool_call" or event.payload.get("name") != WRITE_FILE:
        return event
    if not isinstance(args, dict) or not isinstance(content := args.get("content"), str):
        return event
    lines = content.splitlines(keepends=True)
    if len(lines) <= PREVIEW_LINES:
        return event
    cut = {
        **args,
        "content": "".join(lines[:PREVIEW_LINES]),
        "content_more_lines": len(lines) - PREVIEW_LINES,
    }
    return event.model_copy(update={"payload": {**event.payload, "arguments": cut}})


async def turn_of(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, seq: int
) -> RunTurn | None:
    """The turn that holds the tool call at `seq`: its step's events from after the previous
    answer (a `message`) or the step's start to the next answer or the step's end, with write
    contents cut. `None` if `seq` is not an agent's tool call."""
    async with sessions() as session:
        row = await session.scalar(
            select(RunEventRow).where(RunEventRow.run_id == run_id, RunEventRow.seq == seq)
        )
        if row is None or row.type != "tool_call" or row.node_id is None:
            return None
        node = row.node_id
        marks = ("item", "branch")
        started = await session.scalar(
            select(func.max(RunEventRow.seq)).where(
                RunEventRow.run_id == run_id,
                RunEventRow.node_id == node,
                RunEventRow.type == NODE_STARTED,
                RunEventRow.seq < seq,
            )
        )
        rows = (
            await session.scalars(
                select(RunEventRow)
                .where(
                    RunEventRow.run_id == run_id,
                    RunEventRow.node_id == node,
                    RunEventRow.seq > (started or 0),
                    RunEventRow.type.in_((*_AGENT_TYPES, *_STEP_END)),
                )
                .order_by(RunEventRow.seq)
            )
        ).all()
    same = [r for r in rows if all(r.payload.get(k) == row.payload.get(k) for k in marks)]
    end = next((r.seq for r in same if r.type in _STEP_END and r.seq > seq), None)
    own = [r for r in same if r.type != "usage" and (end is None or r.seq < end)]
    before = [r.seq for r in own if r.type == "message" and r.seq < seq]
    after = [r.seq for r in own if r.type == "message" and r.seq > seq]
    lo, hi = (before[-1] if before else 0), (after[0] if after else None)
    events = [
        cut_write_content(
            RunEvent.model_validate(
                {
                    "run_id": r.run_id,
                    "seq": r.seq,
                    "type": r.type,
                    "node_id": r.node_id,
                    "payload": r.payload,
                    "created_at": r.created_at,
                }
            )
        )
        for r in own
        if r.seq > lo and (hi is None or r.seq <= hi)
    ]
    return RunTurn(step=node, seq=seq, events=events)
