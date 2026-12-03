"""Runtime adaptation at checkpoints (9.8): the rules the platform applies, never a model.

A run may pause at one of three checkpoints (`step_failed`, `reviewer_rejected`,
`plan_off_estimate`), all detected by the engine, so the Architect can propose graph operations on
the run's spec. Everything here is pure:

- `resolve_adaptation` says whether a run may pause, where and how often;
- `open_nodes` says which nodes a change may touch (a node whose output is in the state is part of
  the history and never changes);
- `adapt_issues` refuses a change that cannot be applied to the run in place (`adapt_frozen`,
  `not_in_place`), by comparing the spec before and after;
- `classify_ops` tells a parameter tweak (applied on its own) from a structural change;
- `checkpoint_text` is the one sentence the console and the Architect both read.

What resumes safely in place is recorded in `specs/2026-12-03-runtime-adaptation-checkpoints/
findings.md`: the compiled graph is rebuilt from the new revision and the run continues in the
same LangGraph thread, whose pending step names a node that must still be there.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Final, Literal, cast

from pydantic import JsonValue

from agentic_engine.policy import Policy
from agentic_engine.spec import (
    LoopNode,
    Node,
    OrchestratorNode,
    SequenceNode,
    WorkflowSpec,
    iter_nodes,
)
from agentic_engine.spec.models import (
    ADAPT_CHECKPOINTS,
    AdaptCheckpoint,
    ValidationIssue,
)
from agentic_engine.spec.ops import GraphOp, SetParam

CHECKPOINT_KIND: Final = "adaptation_checkpoint"
"""The `kind` of the interrupt a checkpoint node raises (a gate's has none)."""

MIN_PLAN_RUNS: Final = 5
"""Past completed runs of the workflow a task-count baseline needs (placeholder until 9.10)."""

PLAN_FACTOR: Final = 2
"""A plan with more than this many times the usual task count is off the estimate (placeholder)."""

MAX_CHECKPOINT_CHARS: Final = 4_000
"""The most of an error, an answer, a review or a plan the Architect is shown of a checkpoint."""

REVIEWER_PASSES: Final = 2
"""Passes of a loop in a row with `until` false that make a reviewer's rejection a checkpoint."""

AUTO_PARAMS: Final[dict[str, frozenset[str]]] = {
    "agent": frozenset({"instructions", "role", "rationale", "model"}),
    "loop": frozenset({"max_iterations", "rationale"}),
    "map": frozenset({"max_concurrency", "rationale"}),
    "orchestrator": frozenset(
        {"max_workers", "max_concurrency", "rationale", "hub.instructions", "hub.role", "hub.model"}
    ),
    "tool": frozenset({"timeout_s", "rationale"}),
}
"""The parameters a change may set on its own, by node type (9.8). Anything else a change touches
is structural and waits for a person: `tools`, `provider`, `paths`, breakers, a gate's parameter
and a publisher's parameter change what a run may do."""

_CHILD_SLOTS: Final = ("steps", "branches", "body", "default", "call")


type CheckpointKind = AdaptCheckpoint


@dataclass(frozen=True)
class Checkpoint:
    """A moment a run paused for the Architect: `kind`, the `node_id` it paused at (the failed
    step, the loop, the orchestrator) and `details`, data about it for the Architect and the
    console (the error, the reviewer's feedback, the plan's tasks); never instructions."""

    kind: CheckpointKind
    node_id: str
    details: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])

    def payload(self) -> dict[str, JsonValue]:
        """The `checkpoint_reached` event's payload."""
        return {"kind": self.kind, "node_id": self.node_id, "details": dict(self.details)}

    @classmethod
    def from_payload(cls, node_id: str | None, payload: Mapping[str, JsonValue]) -> "Checkpoint":
        kind = payload.get("kind")
        assert kind in ADAPT_CHECKPOINTS, f"not a checkpoint kind: {kind!r}"
        details = payload.get("details")
        return cls(
            kind,
            str(payload.get("node_id") or node_id or ""),
            cast(dict[str, JsonValue], details) if isinstance(details, dict) else {},
        )


class CheckpointReached(Exception):
    """A step paused its run at a checkpoint (9.8). It leaves the graph as a breaker trip does:
    the step's update is not saved, so the run goes on from the step."""

    def __init__(self, checkpoint: Checkpoint) -> None:
        super().__init__(checkpoint_text(checkpoint))
        self.checkpoint = checkpoint


type PlanProjector = Callable[[str, int, Decimal], Decimal | None]
"""`(orchestrator id, tasks, spent)` → the run's projected cost with that plan, or `None` when it
cannot be priced: what has been spent, plus the plan's tasks, plus the steps left (9.6)."""


@dataclass(frozen=True)
class Adaptation:
    """How a run may be adapted, for one attempt: the checkpoints that may pause it and what the
    plan rule reads. A run with no `Adaptation` never pauses at a checkpoint."""

    checkpoints: frozenset[str]
    plan_baselines: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    projector: PlanProjector | None = None
    budget_usd: Decimal | None = None

    def on(self, kind: CheckpointKind) -> bool:
        return kind in self.checkpoints


@dataclass(frozen=True)
class AdaptationDecision:
    """What was decided at a checkpoint, for `resume_workflow` (9.8): `outcome` `applied` (the
    run goes on on the latest revision of its spec) or `rejected` (it goes on as without
    adaptation: the failed step's failure ends the run, the loop takes its next pass, the plan
    runs). `plan_changed` is whether the orchestrator's own parameters changed, so its plan is
    dropped and its hub asked again. `source` is `auto`, `autonomous`, `person`, `expired` or
    `skipped`."""

    checkpoint: Checkpoint
    outcome: Literal["applied", "rejected"]
    source: str = "person"
    plan_changed: bool = False
    accepted: Sequence[int] = ()
    adaptation_id: str | None = None
    revision: int | None = None
    counts: Mapping[str, int] = field(default_factory=dict[str, int])
    changed: Sequence[str] = ()


@dataclass(frozen=True)
class Resolved:
    """`resolve_adaptation`'s answer."""

    enabled: bool
    checkpoints: frozenset[str]
    max_adaptations: int


def resolve_adaptation(spec: WorkflowSpec, policy: Policy) -> Resolved:
    """Whether a run of `spec` under `policy` may be adapted: the workflow's `adapt` overrides the
    workspace's switch either way and may narrow the checkpoints; the cap is the policy's."""
    settings = spec.adapt
    enabled = policy.adapt_runs
    chosen: Sequence[str] = ADAPT_CHECKPOINTS
    if settings is not None:
        if settings.enabled is not None:
            enabled = settings.enabled
        if settings.checkpoints is not None:
            chosen = settings.checkpoints
    return Resolved(enabled, frozenset(chosen) if enabled else frozenset(), policy.max_adaptations)


def with_adaptation(policy: Policy, spec: WorkflowSpec) -> Policy:
    """`policy` with the switch the workflow settled (its `adapt.enabled` over the workspace's), to
    freeze on the run when it is created, so a run that is going never changes behaviour."""
    resolved = resolve_adaptation(spec, policy)
    if resolved.enabled == policy.adapt_runs:
        return policy
    return policy.model_copy(update={"adapt_runs": resolved.enabled})


# --- progress and open nodes -------------------------------------------------------------------


@dataclass(frozen=True)
class RunProgress:
    """What a run has done, from its saved state: the nodes that ran (`started`), those that
    completed or failed, and each loop's passes."""

    started: frozenset[str] = frozenset()
    completed: frozenset[str] = frozenset()
    failed: frozenset[str] = frozenset()
    iterations: Mapping[str, int] = field(default_factory=dict[str, int])


def progress_of(state: Mapping[str, Any]) -> RunProgress:
    """The progress of a run from its LangGraph state (`results`, `order`, `iterations`)."""
    results: Mapping[str, Any] = state.get("results", {}) or {}
    order: Iterable[str] = state.get("order", []) or []
    started = frozenset(results) | frozenset(order)
    return RunProgress(
        started=started,
        completed=frozenset(n for n, r in results.items() if r.status == "completed"),
        failed=frozenset(n for n, r in results.items() if r.status != "completed"),
        iterations=dict(state.get("iterations", {}) or {}),
    )


def _subtree(spec: WorkflowSpec, node_id: str) -> set[str]:
    for _, node in iter_nodes(spec.root):
        if node.id == node_id:
            return {n.id for _, n in iter_nodes(node)}
    return set()


def open_nodes(spec: WorkflowSpec, progress: RunProgress, checkpoint: Checkpoint) -> set[str]:
    """The nodes of `spec` a change at `checkpoint` may touch: every node not started yet, and the
    nodes that will run again: the failed step, a loop's whole body and the loop itself, an
    orchestrator at its plan with its body. A node whose output is in the state never changes:
    changing it would make the history lie."""
    everything = {n.id for _, n in iter_nodes(spec.root)}
    unstarted = {n for n in everything if n not in progress.started}
    again = _subtree(spec, checkpoint.node_id)
    sequences = {n.id for _, n in iter_nodes(spec.root) if isinstance(n, SequenceNode)}
    return (unstarted | again) - sequences


# --- what a change may do ----------------------------------------------------------------------


def _nodes(spec: WorkflowSpec) -> dict[str, Node]:
    return {n.id: n for _, n in iter_nodes(spec.root)}


def _own(node: Node) -> dict[str, Any]:
    """A node's parameters: what it is without the nodes it holds."""
    dumped = node.model_dump(mode="json", exclude_none=True)
    for slot in _CHILD_SLOTS:
        dumped.pop(slot, None)
    if routes := dumped.get("routes"):
        dumped["routes"] = [{k: v for k, v in r.items() if k != "then"} for r in routes]
    return dumped


def _preorder(spec: WorkflowSpec) -> list[str]:
    return [n.id for _, n in iter_nodes(spec.root) if not isinstance(n, SequenceNode)]


def adapt_issues(
    before: WorkflowSpec,
    after: WorkflowSpec,
    open: set[str],
    checkpoint: Checkpoint,
    progress: RunProgress | None = None,
) -> list[ValidationIssue]:
    """Why a change from `before` to `after` cannot be applied to the run at `checkpoint`:

    - `adapt_frozen`: a node outside `open` changed or went (or the workflow's `adapt` changed);
    - `not_in_place`: the change reaches the part of the graph the run has already gone through, so
      the compiled graph could not resume from the paused step: a node before it was added, moved
      or wrapped, the paused node itself went, changed type or was wrapped, or a loop is left
      with no pass to act on (lesson 13)."""
    issues: list[ValidationIssue] = []
    old, new = _nodes(before), _nodes(after)
    for node_id, node in old.items():
        if isinstance(node, SequenceNode):
            continue
        if node_id not in new:
            if node_id not in open:
                issues.append(_frozen(node_id, f"{node_id!r} already ran and cannot be removed"))
            continue
        if node_id not in open and _own(node) != _own(new[node_id]):
            issues.append(_frozen(node_id, f"{node_id!r} already ran and cannot change"))
    if before.adapt != after.adapt:
        issues.append(
            ValidationIssue(
                code="adapt_frozen",
                path="adapt",
                message="the workflow's adaptation settings do not change during a run",
            )
        )
    target = checkpoint.node_id
    if target not in new or type(new[target]) is not type(old.get(target)):
        issues.append(
            _unplaced(target, f"{target!r} is where the run paused: it must stay, as it is")
        )
    else:
        ahead_before = _preorder(before)
        ahead_after = _preorder(after)
        if ahead_before[: ahead_before.index(target)] != ahead_after[: ahead_after.index(target)]:
            issues.append(
                _unplaced(
                    target,
                    f"a change before {target!r}, where the run paused, cannot apply to a run "
                    "that has already gone past it: add, move or wrap nodes after it",
                )
            )
    if progress is not None:
        for node_id, loop in new.items():
            if (
                isinstance(loop, LoopNode)
                and node_id in progress.iterations
                and loop.max_iterations <= progress.iterations[node_id]
                and node_id in open
            ):
                issues.append(
                    _unplaced(
                        node_id,
                        f"loop {node_id!r} has run {progress.iterations[node_id]} pass(es): "
                        "its max_iterations must leave a pass to act on",
                    )
                )
    return issues


def _frozen(node_id: str, message: str) -> ValidationIssue:
    return ValidationIssue(code="adapt_frozen", path="", node_id=node_id, message=message)


def _unplaced(node_id: str, message: str) -> ValidationIssue:
    return ValidationIssue(code="not_in_place", path="", node_id=node_id, message=message)


type OpClass = Literal["params", "structural"]


def classify_ops(before: WorkflowSpec, ops: Sequence[GraphOp], open: set[str]) -> OpClass:
    """`params` when every op is a `setParam` on an existing open node at a path in
    `AUTO_PARAMS` for its type; `structural` otherwise (added, removed, moved or wrapped nodes,
    `tools`, `provider`, `paths`, breakers, a gate's or a publisher's parameter, a document-level
    change). The platform decides, never the model."""
    nodes = _nodes(before)
    if not ops:
        return "structural"
    for op in ops:
        if not isinstance(op, SetParam) or op.node_id is None:
            return "structural"
        node = nodes.get(op.node_id)
        if node is None:
            return "structural"
        kind = cast(str, node.type)
        if not is_auto_param(kind, op.path, op.node_id in open, writes=not _is_plain_tool(node)):
            return "structural"
    return "params"


def is_auto_param(kind: str, path: str, is_open: bool, *, writes: bool = False) -> bool:
    """Whether a `setParam` of `path` on an existing node of type `kind` is a parameter tweak: the
    node is open, it is not an outward write (`writes`), and `path` is in `AUTO_PARAMS`."""
    return is_open and not writes and path in AUTO_PARAMS.get(kind, frozenset())


def _is_plain_tool(node: Node) -> bool:
    """A tool node that is not an outward write (a publisher): its `timeout_s` is a plain knob."""
    from agentic_engine.spec import OUTWARD_WRITE_TOOLS

    return getattr(node, "tool", None) not in OUTWARD_WRITE_TOOLS


def changed_node_ids(before: WorkflowSpec, after: WorkflowSpec) -> list[str]:
    """The ids of the nodes added, removed or changed from `before` to `after`, in spec order."""
    old, new = _nodes(before), _nodes(after)
    changed = [n for n in new if n not in old or _own(old[n]) != _own(new[n])]
    return changed + [n for n in old if n not in new]


def op_counts(ops: Sequence[GraphOp]) -> dict[str, int]:
    """How many ops of each kind a batch holds."""
    counts: dict[str, int] = {}
    for op in ops:
        counts[op.op] = counts.get(op.op, 0) + 1
    return counts


def orchestrator_changed(before: WorkflowSpec, after: WorkflowSpec, node_id: str) -> bool:
    """Whether the orchestrator `node_id` itself (its own parameters and its hub) changed, which
    drops its plan so its hub is asked again."""
    old, new = _nodes(before).get(node_id), _nodes(after).get(node_id)
    if not isinstance(old, OrchestratorNode) or not isinstance(new, OrchestratorNode):
        return False
    return _own(old) != _own(new)


# --- the checkpoint as a sentence --------------------------------------------------------------


def checkpoint_text(checkpoint: Checkpoint) -> str:
    """The fixed sentence for a checkpoint, read by the console and the Architect alike. It never
    quotes model or repo text (that is in `details`, as data)."""
    node = checkpoint.node_id
    details = checkpoint.details
    if checkpoint.kind == "step_failed":
        return f"step '{node}' failed"
    if checkpoint.kind == "reviewer_rejected":
        return f"the reviewer sent the work back twice in loop '{node}'"
    tasks = details.get("tasks")
    count = tasks if isinstance(tasks, int) else 0
    over = details.get("over_usd")
    if isinstance(over, str):
        return f"the plan of '{node}' has {count} tasks, about ${Decimal(over):.2f} over the budget"
    usual = details.get("mean_tasks")
    if isinstance(usual, int | float):
        return f"the plan of '{node}' has {count} tasks, more than twice the usual {usual:g}"
    return f"the plan of '{node}' has {count} tasks"


def cut(text: str, limit: int = MAX_CHECKPOINT_CHARS) -> str:
    """`text` cut at `limit` characters, for what the Architect is shown of a checkpoint."""
    return text if len(text) <= limit else text[:limit] + "…"


# --- the plan rule -----------------------------------------------------------------------------


def plan_off_estimate(
    adaptation: Adaptation, node_id: str, tasks: int, spent: Decimal
) -> dict[str, JsonValue] | None:
    """Whether the plan of `node_id` with `tasks` tasks is off the estimate: its projected cost
    is over the budget (`over_usd`), or it has more than `PLAN_FACTOR` times the usual task count
    with `MIN_PLAN_RUNS` or more past runs (`mean_tasks`). The details of the checkpoint, or
    `None`."""
    details: dict[str, JsonValue] = {"tasks": tasks}
    if adaptation.budget_usd is not None and adaptation.projector is not None:
        projected = adaptation.projector(node_id, tasks, spent)
        if projected is not None and projected > adaptation.budget_usd:
            details["over_usd"] = str(projected - adaptation.budget_usd)
            return details
    known = adaptation.plan_baselines.get(node_id)
    if isinstance(known, dict):
        mean, runs = known.get("mean_tasks"), known.get("runs")
        if (
            isinstance(mean, int | float)
            and isinstance(runs, int)
            and runs >= MIN_PLAN_RUNS
            and mean > 0
            and tasks > PLAN_FACTOR * mean
        ):
            details["mean_tasks"] = round(float(mean), 1)
            return details
    return None


_CASE_KINDS: Final = ("agent", "loop", "map", "orchestrator", "tool", "gate", "router", "reduce")
_CASE_PATHS: Final = (
    "instructions",
    "role",
    "rationale",
    "model",
    "max_iterations",
    "max_concurrency",
    "max_workers",
    "hub.instructions",
    "hub.role",
    "hub.model",
    "timeout_s",
    "tools",
    "provider",
    "paths",
    "until",
    "title",
    "args",
    "output_schema",
)


def classify_cases() -> list[dict[str, JsonValue]]:
    """Every (node type, path, open, writes) of a `setParam` with how `is_auto_param` classes it:
    `schemas/fixtures/adapt-classify.json`, which the web's mirror of `classify_ops` reads, so the
    two never disagree."""
    cases: list[dict[str, JsonValue]] = []
    for kind in _CASE_KINDS:
        for path in _CASE_PATHS:
            for is_open in (True, False):
                for writes in (False, True) if kind == "tool" else (False,):
                    cases.append(
                        {
                            "node_type": kind,
                            "path": path,
                            "open": is_open,
                            "writes": writes,
                            "class": "params"
                            if is_auto_param(kind, path, is_open, writes=writes)
                            else "structural",
                        }
                    )
    return cases
