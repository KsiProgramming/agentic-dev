"""The run record's hidden step (14.5): what the engine adds to a run that keeps a record.

A run whose frozen setting turns the record on gets a `run_record` tool step at the end of its root
sequence, calling `github.pushRunRecord`. The step is a planned write like any other (13.8): the
last gate that certainly runs before it plans it, and that gate's approval must list it in
`approve_writes` (`optional`). When no gate certainly runs before it (a report-only run such as
Audit), the engine adds its own gate, `run_record.gate`, whose only item is the record: approving
it pushes, and rejecting it, or letting it expire, ends the run `completed`.

Neither node is in the stored spec: the spec and its version are unchanged, and only the graph the
run is compiled to has them. `run_record.gate` has a `.` in its id, which no spec node can have."""

import logging

from agentic_engine.run_record import (
    RECORD_GATE,
    RECORD_GATE_PROMPT,
    RECORD_GATE_TITLE,
    RECORD_STEP,
    RECORD_TOOL,
)
from agentic_engine.spec import (
    GateNode,
    Node,
    SequenceNode,
    ToolNode,
    WorkflowSpec,
    certain_nodes,
    iter_nodes,
    planned_writes,
)

_logger = logging.getLogger("agentic_engine")

RECORD_ROOT = "run_record_root"
"""The id of the sequence the engine wraps a root that is not a sequence in."""


def record_step() -> ToolNode:
    return ToolNode(type="tool", id=RECORD_STEP, tool=RECORD_TOOL, args={})


def record_gate() -> GateNode:
    # Built without validation: its id has a `.`, which keeps it apart from every spec node.
    return GateNode.model_construct(
        type="gate",
        id=RECORD_GATE,
        title=RECORD_GATE_TITLE,
        prompt=RECORD_GATE_PROMPT,
        on_reject="end",
    )


def has_record_step(spec: WorkflowSpec) -> bool:
    root = spec.root
    return isinstance(root, SequenceNode) and bool(root.steps) and root.steps[-1].id == RECORD_STEP


def _appended(root: Node, steps: list[Node]) -> SequenceNode:
    if isinstance(root, SequenceNode):
        return root.model_copy(update={"steps": [*root.steps, *steps]})
    return SequenceNode.model_construct(type="sequence", id=RECORD_ROOT, steps=[root, *steps])


def record_planned_by(root: Node) -> list[str]:
    """The gates under `root` that plan its `run_record` step and certainly run before it."""
    certain = certain_nodes(root)
    return [
        gate
        for gate, writes in planned_writes(root).items()
        if RECORD_STEP in writes and gate in certain
    ]


def with_run_record(spec: WorkflowSpec) -> WorkflowSpec:
    """`spec` with the record step at the end of its root sequence and, when no gate of its own
    certainly runs before it, `run_record.gate` before the step. A spec that has them already is
    returned as it is; one with a node named `run_record` gets no record (logged)."""
    if has_record_step(spec):
        return spec
    if any(node.id in (RECORD_STEP, RECORD_ROOT) for _, node in iter_nodes(spec.root)):
        _logger.warning("workflow %s has a node named %s: no run record", spec.id, RECORD_STEP)
        return spec
    root = _appended(spec.root, [record_step()])
    if not record_planned_by(root):
        root = _appended(spec.root, [record_gate(), record_step()])
    return spec.model_copy(update={"root": root})
