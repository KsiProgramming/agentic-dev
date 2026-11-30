import { applyOps, OpError, type GraphOp } from "@/workflows/ops";

/**
 * A proposal's graph operations grouped into **changes**, the unit of "Accept some" (9.5). The
 * ops are grouped by the node each is about (tech-stack → Architect drafts → Changes):
 *
 * - `add x`: an `addNode` with the nodes inside it, the `connect` that places a detached `x`, and
 *   every `setParam` on `x` or on a node inside it;
 * - `change x`: the `setParam`s on an existing node (`document` when there is no node);
 * - `remove x`: a `removeNode`;
 * - `move x`: a `connect` or `disconnect` of an existing node;
 * - `wrap x`: a `wrap` that makes the container `x`.
 *
 * A change **depends on** another when one of its ops names a node the other adds. Ticking a change
 * ticks what it needs; unticking one unticks what needs it. All pure: the pane and the canvas
 * preview are built on these.
 */

export type ChangeKind = "add" | "change" | "remove" | "move" | "wrap";

export interface Change {
  /** Stable: the kind and the node, `add:perf_review`. It is what a decision records. */
  id: string;
  kind: ChangeKind;
  /** The node the change is about (`document` for a change to the workflow's own fields). */
  nodeId: string;
  /** Where its ops are in the proposal. */
  opIndexes: number[];
  /** The changes that add a node this one names. */
  dependsOn: string[];
  /** The added node's reason, as the Architect gave it. */
  rationale: string | null;
}

export const DOCUMENT_NODE = "document";

type Json = Record<string, unknown>;

const isObject = (value: unknown): value is Json =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** The ids of the nodes in `value`: objects with a `type` and an `id` (a route has an id but no
 * type), at any depth. */
function nodeIds(value: unknown, into: string[] = []): string[] {
  if (Array.isArray(value)) {
    for (const item of value) nodeIds(item, into);
  } else if (isObject(value)) {
    if (typeof value.type === "string" && typeof value.id === "string") into.push(value.id);
    for (const child of Object.values(value)) nodeIds(child, into);
  }
  return into;
}

/** The node ids an op names, the ones it adds apart. */
function named(op: GraphOp): string[] {
  switch (op.op) {
    case "addNode": {
      const at = op.at;
      if (!at) return [];
      return "after" in at ? [at.after] : [at.parent];
    }
    case "removeNode":
      return [op.node_id];
    case "connect":
    case "disconnect":
      return [op.from, op.to];
    case "setParam":
      return op.node_id ? [op.node_id] : [];
    case "wrap":
      return op.node_ids;
    case "extract":
      return op.node_ids;
  }
}

function rationaleOf(node: unknown): string | null {
  return isObject(node) && typeof node.rationale === "string" && node.rationale !== ""
    ? node.rationale
    : null;
}

/**
 * The changes of `ops`, in the order their first op appears. `before` is the spec the ops apply
 * to; a node it does not hold is one the proposal adds.
 */
export function groupChanges(ops: readonly GraphOp[], before?: unknown): Change[] {
  void before; // the added nodes are read from the ops, which are all that tells them apart
  const changes = new Map<string, Change>();
  /** The change that adds each node of the proposal, by node id. */
  const addedBy = new Map<string, string>();

  const touch = (kind: ChangeKind, nodeId: string, index: number, rationale?: string | null) => {
    const id = `${kind}:${nodeId}`;
    let change = changes.get(id);
    if (!change) {
      change = { id, kind, nodeId, opIndexes: [], dependsOn: [], rationale: rationale ?? null };
      changes.set(id, change);
    }
    change.opIndexes.push(index);
    return change;
  };

  ops.forEach((op, index) => {
    let change: Change;
    switch (op.op) {
      case "addNode": {
        const node = op.node as Json;
        const id = String(node.id);
        change = touch("add", id, index, rationaleOf(node));
        for (const inner of nodeIds(node)) addedBy.set(inner, change.id);
        break;
      }
      case "wrap": {
        const container = String(op.with.id);
        change = touch("wrap", container, index, rationaleOf(op.with));
        addedBy.set(container, change.id);
        break;
      }
      case "removeNode":
        change = touch("remove", op.node_id, index);
        break;
      case "setParam": {
        const owner = op.node_id ? addedBy.get(op.node_id) : undefined;
        if (owner) {
          change = changes.get(owner)!;
          change.opIndexes.push(index);
          if (op.path === "rationale" && typeof op.value === "string") {
            if (op.node_id === change.nodeId && op.value) change.rationale = op.value;
          }
        } else {
          change = touch("change", op.node_id ?? DOCUMENT_NODE, index);
        }
        break;
      }
      case "connect": {
        const owner = addedBy.get(op.to);
        if (owner && changes.get(owner)?.kind === "add") {
          change = changes.get(owner)!;
          change.opIndexes.push(index);
        } else {
          change = touch("move", op.to, index);
        }
        break;
      }
      case "disconnect":
        change = touch("move", op.to, index);
        break;
      case "extract":
        change = touch("change", op.node_ids[0] ?? DOCUMENT_NODE, index);
        break;
    }
    for (const other of named(op)) {
      const needed = addedBy.get(other);
      if (needed && needed !== change.id && !change.dependsOn.includes(needed)) {
        change.dependsOn.push(needed);
      }
    }
  });
  return [...changes.values()].sort((a, b) => a.opIndexes[0] - b.opIndexes[0]);
}

/** `selected` with every change it needs, and what those need in turn. */
export function withDependencies(
  selected: ReadonlySet<string>,
  changes: readonly Change[],
): Set<string> {
  const byId = new Map(changes.map((c) => [c.id, c]));
  const out = new Set<string>();
  const visit = (id: string) => {
    if (out.has(id)) return;
    out.add(id);
    for (const need of byId.get(id)?.dependsOn ?? []) visit(need);
  };
  for (const id of selected) visit(id);
  return out;
}

/** `selected` without `removed` and without every change that needs it, directly or not. */
export function withoutDependents(
  selected: ReadonlySet<string>,
  changes: readonly Change[],
  removed: string,
): Set<string> {
  const gone = new Set([removed]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const change of changes) {
      if (!gone.has(change.id) && change.dependsOn.some((id) => gone.has(id))) {
        gone.add(change.id);
        grew = true;
      }
    }
  }
  return new Set([...selected].filter((id) => !gone.has(id)));
}

/** The changes a change pulls in that are not ticked yet: "also adds …" under it. */
export function alsoAdds(change: Change, changes: readonly Change[]): Change[] {
  const needed = withDependencies(new Set([change.id]), changes);
  needed.delete(change.id);
  return changes.filter((c) => needed.has(c.id));
}

/** The ops of the chosen changes, in the proposal's order. */
export function opsOf(
  selected: ReadonlySet<string>,
  changes: readonly Change[],
  ops: readonly GraphOp[],
): GraphOp[] {
  const indexes = changes.filter((c) => selected.has(c.id)).flatMap((c) => c.opIndexes);
  return [...new Set(indexes)].sort((a, b) => a - b).map((i) => ops[i]);
}

export type Selection<S> = { ok: true; spec: S } | { ok: false; error: OpError };

/** `ops` applied to `spec`: the new spec, or the refusal (the op that cannot apply and why). */
export function applySelection<S>(spec: S, ops: readonly GraphOp[]): Selection<S> {
  try {
    return { ok: true, spec: applyOps(spec, ops) };
  } catch (error) {
    if (error instanceof OpError) return { ok: false, error };
    throw error;
  }
}

/** The refusal as one sentence for the pane. */
export function refusalText(error: OpError): string {
  const where = error.op_index === null ? "" : ` (operation ${error.op_index + 1})`;
  return `${error.message}${where}`;
}

/** What a decision records: the outcome and every change with whether it was taken. */
export function decisionOf(
  selected: ReadonlySet<string>,
  changes: readonly Change[],
): { outcome: "accepted" | "partial" | "rejected"; changes: { id: string; accepted: boolean }[] } {
  const marked = changes.map((c) => ({ id: c.id, accepted: selected.has(c.id) }));
  const taken = marked.filter((c) => c.accepted).length;
  const outcome = taken === 0 ? "rejected" : taken === marked.length ? "accepted" : "partial";
  return { outcome, changes: marked };
}
