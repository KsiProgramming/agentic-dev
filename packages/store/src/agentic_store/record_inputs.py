"""What the record of a run (14.5) is built from, read from Postgres.

`record_inputs` gathers, for one run, the plain data `agentic_engine.run_record.build_record`
takes: the run row, the top-level steps of its current spec with their status, active time and
usage, its gate passes, its latest saved branches with their commit logs, and the events the
builder reads (`pr_opened`, `write_checked`, ...). The worker calls it in the run's last, hidden
step, and at a gate to make a preview.

Only metadata is read. An agent's output (messages, tool calls and results, artifacts) is never
selected; event payloads are read only for the types the builder takes, and for `node_started`
and `usage` only their model and counts. A step's instructions and the run's input are passed on
for the builder, which publishes them only with `include_prompts`.

Time at a gate is waiting time, never active time: a gate step has no active time, and the
stretches a run waited at a gate (or a breaker) are taken out of the steps that held it.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Final, cast
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import (
    BREAKER_TRIPPED,
    EVIDENCE_COLLECTED,
    GATE_WAITING,
    NODE_CANCELLED,
    NODE_COMPLETED,
    NODE_FAILED,
    NODE_STARTED,
    PR_OPENED,
    PROTECTED_PATH_REFUSED,
    REVIEW_COLLECTED,
    WRITE_CHECKED,
)
from agentic_engine.graph.steps import top_level_steps, top_step_of
from agentic_engine.run_record import (
    ApprovalInput,
    BranchInput,
    CommitRecord,
    RecordInputs,
    RunInfo,
    StepInput,
    Totals,
    UsageRecord,
)
from agentic_engine.spec import AgentNode, GateNode, WorkflowSpec, iter_nodes
from agentic_runtime.prompts import PinnedPrompts
from agentic_sandbox import workflow_ref
from agentic_store.approvals import RunNotFoundError
from agentic_store.branches import saved_changes
from agentic_store.models import Approval, Run, RunEventRow
from agentic_store.prompt_pins import pinned_prompts
from agentic_store.subflows import run_spec
from agentic_store.summaries import RunTimesRow

RECORD_EVENT_TYPES: Final = (
    EVIDENCE_COLLECTED,
    REVIEW_COLLECTED,
    WRITE_CHECKED,
    PR_OPENED,
    PROTECTED_PATH_REFUSED,
    BREAKER_TRIPPED,
)
"""The events the record's builder reads, passed on with their payloads."""

USAGE: Final = "usage"
_ENDS: Final = {NODE_COMPLETED: "completed", NODE_FAILED: "failed", NODE_CANCELLED: "cancelled"}
_DECISIONS: Final = {"approve": "approved", "reject": "rejected", "changes": "changes_requested"}
_NODE_KEY: Final = "Agentic-Node"
_GITHUB_HOSTS: Final = ("github.com", "www.github.com")
_USD_PLACES: Final = Decimal("0.00000001")


@dataclass(frozen=True)
class _Light:
    """One event of the run without its payload, but for the few fields read here."""

    seq: int
    type: str
    node_id: str | None
    at: datetime
    model: str | None = None
    breaker: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    usd: str | None = None


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _ms(start: datetime, end: datetime) -> int:
    return max(0, round((end - start).total_seconds() * 1000))


def _usd(amount: Decimal) -> str:
    """A USD amount as a decimal string: at most 8 places, at least 2, never a float."""
    text = format(amount.quantize(_USD_PLACES), "f").rstrip("0")
    whole, _, places = text.partition(".")
    return f"{whole}.{places.ljust(2, '0')}"


def _int(value: str | None) -> int:
    try:
        return int(value) if value is not None else 0
    except ValueError:
        return 0


def _repo_name(url: str | None) -> str | None:
    """`owner/name` for a GitHub repo URL, else the URL as it is."""
    if not url:
        return None
    parts = urlsplit(url)
    path = [p for p in parts.path.split("/") if p]
    if (parts.hostname or "").lower() in _GITHUB_HOSTS and len(path) == 2:
        owner, name = path[0], path[1].removesuffix(".git")
        if owner and name and name not in (".", ".."):
            return f"{owner}/{name}"
    return url


async def _lights(session: AsyncSession, run_id: UUID) -> list[_Light]:
    """The run's events in seq order with only what the record needs of their payloads."""
    p = RunEventRow.payload
    rows = await session.execute(
        select(
            RunEventRow.seq,
            RunEventRow.type,
            RunEventRow.node_id,
            RunEventRow.created_at,
            p["model"].astext,
            p["breaker"].astext,
            p["input_tokens"].astext,
            p["output_tokens"].astext,
            p["estimated_usd"].astext,
        )
        .where(RunEventRow.run_id == run_id)
        .order_by(RunEventRow.seq)
    )
    lights: list[_Light] = []
    for seq, kind, node, at, model, breaker, tokens_in, tokens_out, usd in rows:
        usage = kind == USAGE
        lights.append(
            _Light(
                seq=seq,
                type=kind,
                node_id=node,
                at=at,
                model=model if kind in (NODE_STARTED, USAGE) and model else None,
                breaker=kind == GATE_WAITING and breaker is not None,
                input_tokens=_int(tokens_in) if usage else 0,
                output_tokens=_int(tokens_out) if usage else 0,
                usd=usd if usage else None,
            )
        )
    return lights


def _waits(lights: Sequence[_Light], now: datetime) -> list[tuple[datetime, datetime]]:
    """The stretches the run waited at a gate or a breaker: from each `gate_waiting` to the next
    event (the run resumed, or ended), or to `now` while it still waits."""
    waits: list[tuple[datetime, datetime]] = []
    for i, e in enumerate(lights):
        if e.type == GATE_WAITING:
            end = lights[i + 1].at if i + 1 < len(lights) else now
            waits.append((e.at, max(e.at, end)))
    return waits


def _overlap(start: datetime, end: datetime, waits: Iterable[tuple[datetime, datetime]]) -> int:
    return sum(_ms(max(start, a), min(end, b)) for a, b in waits if a < end and b > start)


def _owner(node_id: str, owners: Mapping[str, str]) -> str | None:
    """The top-level step a node id runs in; a task key (`<orchestrator>.<task>`) or a map
    item's node by its own id's prefix."""
    if node_id in owners:
        return owners[node_id]
    head = node_id.split(".", 1)[0]
    return owners.get(head)


def _usage(events: Sequence[_Light]) -> UsageRecord:
    if not events:
        return UsageRecord(estimated_usd=None)
    total = Decimal(0)
    complete = True
    for e in events:
        if e.usd is None:
            complete = False
        else:
            total += Decimal(e.usd)
    return UsageRecord(
        input_tokens=sum(e.input_tokens for e in events),
        output_tokens=sum(e.output_tokens for e in events),
        estimated_usd=_usd(total),
        cost_complete=complete,
    )


def _step_status(events: Sequence[_Light]) -> str:
    """`not_run`, `running`, `waiting` or the end of the step's last stretch."""
    last = next(
        (e for e in reversed(events) if e.type in (NODE_STARTED, GATE_WAITING, *_ENDS)), None
    )
    if last is None:
        return "not_run"
    if last.type == NODE_STARTED:
        return "running"
    if last.type == GATE_WAITING:
        return "waiting"
    return _ENDS[last.type]


def _active(
    events: Sequence[_Light], waits: Sequence[tuple[datetime, datetime]], now: datetime
) -> int:
    """The step's time from each `node_started` to its end (up to `now` while it runs), less the
    time the run waited in it. A `node_started` again before the end (a gate resumed) goes on with
    the same stretch."""
    total = 0
    start: datetime | None = None
    for e in events:
        if e.type == NODE_STARTED and start is None:
            start = e.at
        elif e.type in _ENDS and start is not None:
            total += _ms(start, e.at) - _overlap(start, e.at, waits)
            start = None
    if start is not None:
        total += _ms(start, now) - _overlap(start, now, waits)
    return max(0, total)


def _name(node: Any) -> str | None:
    for key in ("title", "role"):
        value = getattr(node, key, None)
        if isinstance(value, str) and value:
            return value
    return None


def _instructions(step: Any, prompts: PinnedPrompts) -> str | None:
    """The instructions of the agents in a top-level step: one agent's as they are, several as
    `<node_id>: <instructions>` paragraphs."""
    agents = [node for _, node in iter_nodes(step) if isinstance(node, AgentNode)]
    if not agents:
        return None
    # A node that takes a team prompt (15.9) is recorded with the text it was given.
    told = {a.id: a.instructions or prompts.instructions(a.id) or "" for a in agents}
    if len(agents) == 1:
        return told[agents[0].id]
    return "\n\n".join(f"{a.id}: {told[a.id]}" for a in agents)


def _steps(
    spec: WorkflowSpec,
    run_input: str,
    lights: Sequence[_Light],
    waits: Sequence[tuple[datetime, datetime]],
    now: datetime,
    prompts: PinnedPrompts,
) -> list[StepInput]:
    owners = top_step_of(spec)
    own: dict[str, list[_Light]] = {}
    usage: dict[str, list[_Light]] = {}
    for e in lights:
        if e.node_id is None:
            continue
        own.setdefault(e.node_id, []).append(e)
        if e.type == USAGE and (top := _owner(e.node_id, owners)) is not None:
            usage.setdefault(top, []).append(e)
    steps: list[StepInput] = []
    for i, step in enumerate(top_level_steps(spec)):
        events = own.get(step.id, [])
        steps.append(
            StepInput(
                node_id=step.id,
                name=_name(step),
                type=step.type,
                status=_step_status(events),
                active_ms=0 if isinstance(step, GateNode) else _active(events, waits, now),
                usage=_usage(usage.get(step.id, [])),
                instructions=_instructions(step, prompts),
                input=(run_input or None) if i == 0 else None,
            )
        )
    return steps


def _models(lights: Sequence[_Light], run: Run) -> list[str]:
    """The models the run's agents used, from their events, else from the resolution frozen on
    the run (8.3)."""
    used = {e.model for e in lights if e.model}
    if not used and run.provider_map is not None:
        nodes = run.provider_map.get("nodes")
        if isinstance(nodes, dict):
            for value in nodes.values():
                model = value.get("model") if isinstance(value, dict) else None
                if isinstance(model, str) and model:
                    used.add(model)
    return sorted(used)


def _edit_counts(raw: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """An approval's counts, numbers only: its per-file counts (which name paths) are left out."""
    if raw is None:
        return None
    return {k: v for k, v in raw.items() if isinstance(v, int | float | bool)}


def _edited_files(edits: Sequence[Any] | None) -> list[str]:
    """The distinct paths an approval's edits changed, never their contents."""
    paths: set[str] = set()
    for edit in edits or []:
        path = cast(Mapping[str, Any], edit).get("path") if isinstance(edit, Mapping) else None
        if isinstance(path, str):
            paths.add(path)
    return sorted(paths)


def _approvals(approvals: Sequence[Approval], lights: Sequence[_Light]) -> list[ApprovalInput]:
    passes: dict[str, list[datetime]] = {}
    for e in lights:
        if e.type == GATE_WAITING and not e.breaker and e.node_id is not None:
            passes.setdefault(e.node_id, []).append(e.at)
    out: list[ApprovalInput] = []
    for a in approvals:
        waited = passes.get(a.node_id, [])
        since = waited[a.iteration - 1] if 0 < a.iteration <= len(waited) else None
        out.append(
            ApprovalInput(
                node_id=a.node_id,
                decision=_DECISIONS.get(a.decision, a.decision),
                decided_at=_iso(a.created_at),
                waiting_ms=_ms(since, a.created_at) if since is not None else 0,
                actor="workspace",
                edited_files=_edited_files(a.edits),
                edit_counts=_edit_counts(a.edit_counts),
                selection_count=len(a.selection) if a.selection is not None else None,
                comment=a.comment,
            )
        )
    return out


async def _branches(sessions: async_sessionmaker[AsyncSession], run_id: UUID) -> list[BranchInput]:
    """The latest saved version of each writer and integration branch with its commit log."""
    out: list[BranchInput] = []
    for saved in await saved_changes(sessions, run_id):
        if saved.kind == "wip":
            continue
        log = [
            CommitRecord(
                sha=c.sha,
                subject=c.subject,
                node_id=next((t.value for t in c.trailers if t.key == _NODE_KEY), None),
            )
            for c in saved.commit_log or []
        ]
        out.append(
            BranchInput(
                name=saved.branch, head=saved.head_sha, version=saved.version, commit_log=log
            )
        )
    return out


async def record_inputs(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    *,
    recorded_at: datetime | None = None,
) -> RecordInputs:
    """What the record of `run_id` is built from, as of `recorded_at` (now by default): open
    stretches of time are counted up to it. Raises `RunNotFoundError` for a run that does not
    exist."""
    now = recorded_at or datetime.now(UTC)
    async with sessions() as session:
        run = await session.get(Run, run_id)
        if run is None:
            raise RunNotFoundError(f"run {run_id} not found")
        lights = await _lights(session, run_id)
        approvals = (
            await session.scalars(
                select(Approval)
                .where(Approval.run_id == run_id)
                .order_by(Approval.created_at, Approval.id)
            )
        ).all()
        events = (
            await session.execute(
                select(RunEventRow.type, RunEventRow.node_id, RunEventRow.payload)
                .where(RunEventRow.run_id == run_id, RunEventRow.type.in_(RECORD_EVENT_TYPES))
                .order_by(RunEventRow.seq)
            )
        ).all()
    spec = run_spec(run.current_spec or run.spec, run.subflows)
    prompts = await pinned_prompts(sessions, run.workspace_id, spec.root, run.prompts)
    waits = _waits(lights, now)
    active, waiting = RunTimesRow(
        active_ms=run.active_ms,
        waiting_ms=run.waiting_ms,
        active_since=run.active_since,
        waiting_since=run.waiting_since,
    ).at(now)
    rerun_step = (run.rerun_from or {}).get("node_id")
    repo_ref = (run.repo or {}).get("ref")
    return RecordInputs(
        run=RunInfo(
            id=str(run.id),
            recorded_at=_iso(now),
            status=run.status,
            trigger=run.trigger,
            rerun_of=str(run.rerun_of) if run.rerun_of is not None else None,
            rerun_from_step=rerun_step if isinstance(rerun_step, str) else None,
            workflow_ref=workflow_ref(run.workflow_id, run.workflow_version, run.template_id),
            workflow_name=spec.name,
            workflow_version=run.workflow_version,
            template=run.template_id,
            provider=run.provider,
            models=_models(lights, run),
            repo=_repo_name(run.repo_url),
            base=run.branch or (repo_ref if isinstance(repo_ref, str) else None),
            base_sha=run.base_sha,
        ),
        totals=Totals(
            active_ms=active or 0,
            waiting_ms=waiting,
            usage=UsageRecord(
                input_tokens=run.input_tokens,
                output_tokens=run.output_tokens,
                estimated_usd=_usd(run.estimated_usd),
                cost_complete=run.cost_complete,
            ),
        ),
        steps=_steps(spec, run.input, lights, waits, now, prompts),
        approvals=_approvals(approvals, lights),
        branches=await _branches(sessions, run_id),
        events=[{"type": t, "node_id": n, "payload": p} for t, n, p in events],
    )
