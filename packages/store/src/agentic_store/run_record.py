"""Reads of a run's record for the questions a person asks it (14.4): its steps, a step's turns,
one turn's events, a step's output, a writer's saved diff, a path's writes and a search of the
events. Every read is up to `as_of_seq`, the seq of the run's last event when the question was
claimed, so an answer about a live or waiting run does not move under it.

A **turn** is the events of one step from after its previous answer (a `message`) or its start
to its next answer, as 14.2 cuts them; it is named by the seq of its first event. A step that
runs in parallel branches or map items keeps one stream per `(item, branch)`.

What these functions return is run content (repo, Jira and model text): data, never
instructions. The tool server redacts it and cuts it to size."""

import difflib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import Text, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import (
    NODE_CANCELLED,
    NODE_COMPLETED,
    NODE_FAILED,
    NODE_STARTED,
    RunEvent,
)
from agentic_engine.provenance_lines import WRITE_FILE
from agentic_engine.spec import WorkflowSpec, iter_nodes
from agentic_store.branches import saved_changes
from agentic_store.models import Run, RunArtifact, RunEventRow
from agentic_store.provenance import cut_write_content, run_writes

_ENDS = (NODE_COMPLETED, NODE_FAILED, NODE_CANCELLED)
_STATUS = {NODE_COMPLETED: "completed", NODE_FAILED: "failed", NODE_CANCELLED: "cancelled"}
_TURN_TYPES = ("text_delta", "reasoning_delta", "message", "tool_call", "tool_result")
_STREAM = (NODE_STARTED, *_TURN_TYPES)

LINE_CHARS = 160
"""A one-line summary is cut to this many characters."""
TOOL_OUTPUT_CHARS = 4000
"""A tool result in a turn is cut to this many characters."""
MESSAGE_CHARS = 12000
"""An agent's message in a turn, or a step's output, is cut to this many characters."""
ARGUMENT_CHARS = 2000
"""A string argument of a tool call in a turn is cut to this many characters."""
DIFF_LINES = 400
"""The most lines of one file's unified diff."""
ARTIFACT_CHARS = 20000
"""The most of one artifact a step's output carries."""
MAX_HITS = 50
"""The most events a search returns."""
SEARCH_TYPES = ("message", "tool_call", "tool_result", "reasoning_delta")
"""The event types `search_events` can be limited to."""


def one_line(text: str | None, limit: int = LINE_CHARS) -> str:
    """The first non-empty line of `text`, cut to `limit` characters."""
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line if len(line) <= limit else line[: limit - 1] + "…"
    return ""


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}… [{len(text) - limit} more characters cut]"


@dataclass
class _Light:
    seq: int
    type: str
    at: datetime
    stream: tuple[str, str]
    name: str | None = None
    path: str | None = None
    intent: str | None = None
    text: str | None = None
    cost: float = 0.0


@dataclass
class Turn:
    """A turn's bounds and what it did, from light event rows."""

    step: str
    first: int
    last: int
    answered: bool
    summary: str
    calls: dict[str, int] = field(default_factory=dict[str, int])
    paths_written: list[str] = field(default_factory=list[str])
    stream: tuple[str, str] = ("", "")


def _split(step: str, rows: Sequence[_Light]) -> list[Turn]:
    """The turns of one step, from its light rows in seq order."""
    streams: dict[tuple[str, str], list[_Light]] = {}
    for r in rows:
        if r.type in _STREAM:
            streams.setdefault(r.stream, []).append(r)
    turns: list[Turn] = []
    for key, events in streams.items():
        current: list[_Light] = []
        for e in events:
            current.append(e)
            if e.type == "message":
                turns.append(_make(step, key, current, answered=True))
                current = []
        if any(e.type != NODE_STARTED for e in current) or (current and not turns):
            turns.append(_make(step, key, current, answered=False))
    return sorted(turns, key=lambda t: t.first)


def _make(step: str, key: tuple[str, str], events: Sequence[_Light], *, answered: bool) -> Turn:
    calls: dict[str, int] = {}
    paths: list[str] = []
    last_intent = ""
    for e in events:
        if e.type == "tool_call" and e.name:
            calls[e.name] = calls.get(e.name, 0) + 1
            last_intent = e.intent or last_intent
            if e.name == WRITE_FILE and e.path and e.path not in paths:
                paths.append(e.path)
    if answered:
        summary = one_line(events[-1].text)
    else:
        summary = one_line(last_intent) or "(no answer in this turn yet)"
    return Turn(
        step=step,
        first=events[0].seq,
        last=events[-1].seq,
        answered=answered,
        summary=summary,
        calls=calls,
        paths_written=paths,
        stream=key,
    )


def _light_query(run_id: UUID, as_of_seq: int, types: Sequence[str]) -> Any:
    p = RunEventRow.payload
    return (
        select(
            RunEventRow.seq,
            RunEventRow.type,
            RunEventRow.node_id,
            RunEventRow.created_at,
            p["item"].astext,
            p["branch"].astext,
            p["name"].astext,
            p["arguments"]["path"].astext,
            p["arguments"]["description"].astext,
            func.left(p["text"].astext, 400),
            p["estimated_usd"].astext,
        )
        .where(
            RunEventRow.run_id == run_id,
            RunEventRow.seq <= as_of_seq,
            RunEventRow.node_id.is_not(None),
            RunEventRow.type.in_(tuple(types)),
        )
        .order_by(RunEventRow.seq)
    )


def _lights(rows: Sequence[Any]) -> dict[str, list[_Light]]:
    by_step: dict[str, list[_Light]] = {}
    for seq, kind, node, at, item, branch, name, path, intent, text, usd in rows:
        by_step.setdefault(node, []).append(
            _Light(
                seq=seq,
                type=kind,
                at=at,
                stream=(item or "", branch or ""),
                name=name,
                path=path,
                intent=intent,
                text=text,
                cost=float(usd) if usd else 0.0,
            )
        )
    return by_step


async def last_seq(sessions: async_sessionmaker[AsyncSession], run_id: UUID) -> int:
    """The seq of the run's last event (0 for none): the record a question reads."""
    async with sessions() as session:
        return (
            await session.scalar(
                select(func.coalesce(func.max(RunEventRow.seq), 0)).where(
                    RunEventRow.run_id == run_id
                )
            )
            or 0
        )


async def _step_turns(session: AsyncSession, run_id: UUID, as_of_seq: int, step: str) -> list[Turn]:
    query = _light_query(run_id, as_of_seq, _STREAM).where(RunEventRow.node_id == step)
    return _split(step, _lights((await session.execute(query)).all()).get(step, []))


def _kinds(spec: Mapping[str, JsonValue]) -> dict[str, tuple[str, str]]:
    """`{node id: (kind, title)}` of the run's spec; empty if it does not parse."""
    try:
        parsed = WorkflowSpec.model_validate(spec)
    except ValueError:
        return {}
    found: dict[str, tuple[str, str]] = {}
    for _, node in iter_nodes(parsed.root):
        title = getattr(node, "role", None) or getattr(node, "title", None) or node.id
        found[node.id] = (node.type, str(title))
    return found


async def list_steps(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, as_of_seq: int
) -> list[dict[str, JsonValue]]:
    """The run's steps that have events, in the order they started."""
    async with sessions() as session:
        run = await session.get(Run, run_id)
        kinds = _kinds(run.spec) if run is not None else {}
        rows = (
            await session.execute(
                _light_query(
                    run_id, as_of_seq, (NODE_STARTED, "message", "tool_call", *_ENDS, "usage")
                )
            )
        ).all()
    by_step = _lights(rows)
    out: list[dict[str, JsonValue]] = []
    for step, events in sorted(by_step.items(), key=lambda kv: kv[1][0].seq):
        ends = [e for e in events if e.type in _ENDS]
        starts = [e for e in events if e.type == NODE_STARTED]
        status = _STATUS[ends[-1].type] if ends and len(ends) >= len(starts) else "running"
        active = sum(
            (e.at - s.at).total_seconds() * 1000
            for s, e in zip(starts, ends, strict=False)
            if e.at >= s.at
        )
        turns = _split(step, events)
        kind, title = kinds.get(step, (None, step))
        answers = [e for e in events if e.type == "message"]
        out.append(
            {
                "step": step,
                "kind": kind,
                "title": title,
                "status": status,
                "line": one_line(answers[-1].text) if answers else "",
                "first_seq": events[0].seq,
                "active_ms": round(active),
                "cost_usd": round(sum(e.cost for e in events if e.type == "usage"), 6),
                "turns": len(turns),
            }
        )
    return out


async def list_turns(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, as_of_seq: int, step: str
) -> list[dict[str, JsonValue]] | None:
    """A step's turns in order; `None` if the step has no events."""
    async with sessions() as session:
        turns = await _step_turns(session, run_id, as_of_seq, step)
    if not turns:
        return None
    return [_turn_view(t) for t in turns]


def _turn_view(t: Turn) -> dict[str, JsonValue]:
    return {
        "seq": t.first,
        "last_seq": t.last,
        "step": t.step,
        "answered": t.answered,
        "summary": t.summary,
        "calls": dict(t.calls),
        "paths_written": list(t.paths_written),
    }


async def _turn_at(session: AsyncSession, run_id: UUID, as_of_seq: int, seq: int) -> Turn | None:
    """The turn that starts at `seq`, or holds it."""
    node = await session.scalar(
        select(RunEventRow.node_id).where(
            RunEventRow.run_id == run_id, RunEventRow.seq == seq, RunEventRow.seq <= as_of_seq
        )
    )
    if node is None:
        return None
    turns = await _step_turns(session, run_id, as_of_seq, node)
    return next((t for t in turns if t.first <= seq <= t.last), None)


async def read_turn(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, as_of_seq: int, seq: int
) -> dict[str, JsonValue] | None:
    """One turn's events: its reasoning, messages, tool calls and results, the long ones cut.
    `seq` is a turn's first seq, or any event of it; `None` if it names no turn."""
    async with sessions() as session:
        turn = await _turn_at(session, run_id, as_of_seq, seq)
        if turn is None:
            return None
        rows = (
            await session.scalars(
                select(RunEventRow)
                .where(
                    RunEventRow.run_id == run_id,
                    RunEventRow.node_id == turn.step,
                    RunEventRow.seq >= turn.first,
                    RunEventRow.seq <= turn.last,
                    RunEventRow.type.in_(_STREAM),
                )
                .order_by(RunEventRow.seq)
            )
        ).all()
    mine = [
        r
        for r in rows
        if (str(r.payload.get("item") or ""), str(r.payload.get("branch") or "")) == turn.stream
    ]
    events = _merge_text(mine)
    view = _turn_view(turn)
    view["events"] = events
    return view


def _merge_text(rows: Sequence[RunEventRow]) -> list[JsonValue]:
    """The turn's events: streamed deltas merged into one entry each, the full `message` kept and
    the deltas of an answered turn's text dropped (the message holds them)."""
    has_message = any(r.type == "message" for r in rows)
    out: list[dict[str, JsonValue]] = []
    for r in rows:
        payload = r.payload
        if r.type in ("text_delta", "reasoning_delta"):
            kind = "reasoning" if r.type == "reasoning_delta" else "text"
            if kind == "text" and has_message:
                continue
            if out and out[-1]["type"] == kind:
                out[-1]["text"] = str(out[-1]["text"]) + str(payload.get("text", ""))
                continue
            out.append({"seq": r.seq, "type": kind, "text": str(payload.get("text", ""))})
        elif r.type == "message":
            out.append({"seq": r.seq, "type": "message", "text": str(payload.get("text", ""))})
        elif r.type == "tool_call":
            cut = cut_write_content(_event(r))
            out.append(
                {
                    "seq": r.seq,
                    "type": "tool_call",
                    "call_id": payload.get("call_id"),
                    "name": payload.get("name"),
                    "arguments": _cut_arguments(cut.payload.get("arguments")),
                }
            )
        elif r.type == "tool_result":
            out.append(
                {
                    "seq": r.seq,
                    "type": "tool_result",
                    "call_id": payload.get("call_id"),
                    "is_error": bool(payload.get("is_error")),
                    "output": str(payload.get("output", "")),
                }
            )
    for e in out:
        if "text" in e:
            e["text"] = _cut(str(e["text"]), MESSAGE_CHARS)
        if "output" in e:
            e["output"] = _cut(str(e["output"]), TOOL_OUTPUT_CHARS)
    return list(out)


def _event(row: RunEventRow) -> RunEvent:
    return RunEvent.model_validate(
        {
            "run_id": row.run_id,
            "seq": row.seq,
            "type": row.type,
            "node_id": row.node_id,
            "payload": row.payload,
            "created_at": row.created_at,
        }
    )


def _cut_arguments(arguments: JsonValue) -> JsonValue:
    if isinstance(arguments, dict):
        return {k: _cut_arguments(v) for k, v in arguments.items()}
    if isinstance(arguments, list):
        return [_cut_arguments(v) for v in arguments]
    if isinstance(arguments, str):
        return _cut(arguments, ARGUMENT_CHARS)
    return arguments


async def read_output(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, as_of_seq: int, step: str
) -> dict[str, JsonValue] | None:
    """What a step ended with: its last answer and the artifacts it wrote. `None` if the step
    has no events."""
    async with sessions() as session:
        turns = await _step_turns(session, run_id, as_of_seq, step)
        if not turns:
            return None
        answers = [t for t in turns if t.answered]
        text = None
        if answers:
            text = await session.scalar(
                select(RunEventRow.payload["text"].astext).where(
                    RunEventRow.run_id == run_id,
                    RunEventRow.seq == answers[-1].last,
                )
            )
        artifacts = (
            await session.scalars(
                select(RunArtifact)
                .where(RunArtifact.run_id == run_id, RunArtifact.node_id == step)
                .order_by(RunArtifact.name, RunArtifact.version)
            )
        ).all()
    latest: dict[str, RunArtifact] = {}
    for a in artifacts:
        latest[a.name] = a
    result: dict[str, JsonValue] = {
        "step": step,
        "answer_seq": answers[-1].first if answers else None,
        "answer": _cut(text or "", MESSAGE_CHARS) if text is not None else None,
        "artifacts": [
            {
                "name": a.name,
                "version": a.version,
                "media_type": a.media_type,
                "content": _cut(a.content, ARTIFACT_CHARS),
            }
            for a in latest.values()
        ],
    }
    return result


class NotWriterError(LookupError):
    """`read_diff` named a step that has no saved branch; `writers` are the keys that have."""

    def __init__(self, writers: list[str]) -> None:
        super().__init__("not a writer")
        self.writers = writers


async def read_diff(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    node: str,
    path: str | None,
) -> dict[str, JsonValue] | str:
    """A writer's saved change (the latest saved version, as `GET /runs/{id}/changes`): its files,
    or with `path`, that file's unified diff. `node` is a writer key (`saved.node_key`: a writer's
    id, `<orchestrator>.<task>` or an orchestrator's id for its integration branch). Raises
    `NotWriterError` for another key; a string is the refusal reason `no_file`."""
    every = await saved_changes(sessions, run_id)
    saved = [s for s in every if s.node_key == node]
    if not saved:
        raise NotWriterError(sorted({s.node_key for s in every if s.kind != "wip"}))
    files: list[dict[str, JsonValue]] = []
    diffs: list[dict[str, JsonValue]] = []
    for s in saved:
        for c in s.changes or []:
            if path is not None and c.path != path:
                continue
            diff = None
            if c.editable and c.after is not None:
                lines = list(
                    difflib.unified_diff(
                        (c.before or "").splitlines(),
                        c.after.splitlines(),
                        f"a/{c.path}",
                        f"b/{c.path}",
                        lineterm="",
                    )
                )
                diff = "\n".join(lines[:DIFF_LINES])
                if len(lines) > DIFF_LINES:
                    diff += f"\n… [{len(lines) - DIFF_LINES} more diff lines cut]"
            entry: dict[str, JsonValue] = {
                "path": c.path,
                "status": c.status,
                "old_path": c.old_path,
                "branch": s.branch,
                "version": s.version,
                "editable": c.editable,
                "reason": c.reason,
            }
            files.append(entry)
            if path is not None:
                diffs.append({**entry, "diff": diff})
    if path is not None:
        return {"node": node, "file": diffs[0]} if diffs else "no_file"
    listing: dict[str, JsonValue] = {
        "node": node,
        "files": list[JsonValue](files),
        "changes_error": saved[0].changes_error,
    }
    return listing


async def file_history(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, as_of_seq: int, path: str
) -> dict[str, JsonValue] | None:
    """The writes to `path` (successful `repo.write_file` calls and approvers' edits) in the order
    they happened, each with the turn that holds it; `None` if there are none."""
    writes = await run_writes(sessions, run_id)
    calls = [c for c in writes.calls if c.path == path and c.seq <= as_of_seq]
    edits = [(seq, e) for seq, e in writes.edits if e.path == path and seq <= as_of_seq]
    if not calls and not edits:
        return None
    turns: dict[str, list[Turn]] = {}
    writers = await _writers_of(sessions, run_id, path)
    async with sessions() as session:
        for step in {c.step for c in calls}:
            turns[step] = await _step_turns(session, run_id, as_of_seq, step)
    items: list[tuple[int, dict[str, JsonValue]]] = []
    for c in calls:
        held = next((t for t in turns.get(c.step, []) if t.first <= c.seq <= t.last), None)
        items.append(
            (
                c.seq,
                {
                    "kind": "write",
                    "seq": c.seq,
                    "turn": held.first if held else None,
                    "step": c.step,
                    "note": c.note,
                    "lines": len(c.content.splitlines()),
                },
            )
        )
    for seq, e in edits:
        items.append(
            (
                seq,
                {
                    "kind": "gate_edit",
                    "seq": seq,
                    "turn": None,
                    "step": e.gate,
                    "note": f"edited by an approver at pass {e.pass_}",
                    "lines": len(e.content.splitlines()),
                },
            )
        )
    return {
        "path": path,
        "writers": list[JsonValue](writers),
        "writes": [v for _, v in sorted(items, key=lambda t: t[0])],
    }


async def _writers_of(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, path: str
) -> list[str]:
    """The writer keys whose saved branch changed `path`: what `read_diff` takes as `node`."""
    return sorted(
        {
            s.node_key
            for s in await saved_changes(sessions, run_id)
            if s.kind == "writer" and any(c.path == path for c in s.changes or [])
        }
    )


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


async def search_events(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    as_of_seq: int,
    query: str,
    *,
    step: str | None = None,
    type: str | None = None,
) -> list[dict[str, JsonValue]]:
    """Events whose payload text holds `query` (case ignored), newest first, at most `MAX_HITS`,
    each with a snippet and the turn that holds it."""
    types = (type,) if type else SEARCH_TYPES
    text = RunEventRow.payload.cast(Text)
    async with sessions() as session:
        rows = (
            await session.execute(
                select(RunEventRow.seq, RunEventRow.type, RunEventRow.node_id, text)
                .where(
                    RunEventRow.run_id == run_id,
                    RunEventRow.seq <= as_of_seq,
                    RunEventRow.node_id.is_not(None),
                    RunEventRow.type.in_(types),
                    text.ilike(_like(query), escape="\\"),
                    *([RunEventRow.node_id == step] if step else []),
                )
                .order_by(RunEventRow.seq.desc())
                .limit(MAX_HITS)
            )
        ).all()
        turns: dict[str, list[Turn]] = {}
        for _, _, node, _ in rows:
            if node is not None and node not in turns:
                turns[node] = await _step_turns(session, run_id, as_of_seq, node)
    hits: list[dict[str, JsonValue]] = []
    needle = query.lower()
    for seq, kind, node, payload_text in rows:
        at = payload_text.lower().find(needle)
        start = max(0, at - 80)
        held = next((t for t in turns.get(node or "", []) if t.first <= seq <= t.last), None)
        hits.append(
            {
                "seq": seq,
                "turn": held.first if held else None,
                "step": node,
                "type": kind,
                "snippet": payload_text[start : at + len(query) + 120],
            }
        )
    return hits


async def step_of_seqs(
    sessions: async_sessionmaker[AsyncSession], run_id: UUID, seqs: Sequence[int]
) -> dict[int, str]:
    """The step each event `seq` of the run belongs to (events with no step are left out)."""
    if not seqs:
        return {}
    async with sessions() as session:
        rows = await session.execute(
            select(RunEventRow.seq, RunEventRow.node_id).where(
                RunEventRow.run_id == run_id,
                RunEventRow.seq.in_(list(seqs)),
                RunEventRow.node_id.is_not(None),
            )
        )
        return {seq: node for seq, node in rows if node}


async def run_context(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, run_id: UUID
) -> dict[str, str | None] | None:
    """What a question is told of the run: its repo, workflow and status; `None` if the run is
    not the workspace's."""
    async with sessions() as session:
        run = await session.get(Run, run_id)
    if run is None or run.workspace_id != workspace_id:
        return None
    return {
        "repo": run.repo_url,
        "workflow": run.workflow_id or run.template_id,
        "status": run.status,
    }
