import { allSpecNodes, type SpecNode, type WorkflowSpec } from "@/runs/graph/spec-graph";

import type { Edit } from "./edits";
import { applyOps, type GraphOp } from "./ops";

/**
 * Team tools in a workflow (15.7). A node names a user tool `custom.<id>` (an agent's `tools`, a
 * `tool` node's `tool`) and the workflow pins its version once in `custom_tools`; a node that
 * names a tool nothing pins fails validation (`custom_tool_unpinned`). So the picker grants and
 * pins in one edit, and takes the pin away when the last node that named the tool lets go. Pure.
 */

const PREFIX = "custom.";

export interface Pin {
  id: string;
  version: number;
}

/** The ids of the team tools `node` names. */
function idsOf(node: SpecNode): string[] {
  const named: string[] =
    node.type === "agent" ? (node.tools ?? []) : node.type === "tool" ? [node.tool] : [];
  return named.filter((n) => n.startsWith(PREFIX)).map((n) => n.slice(PREFIX.length));
}

/** The ids of the team tools any node of `spec` names. */
export function namedToolIds(spec: WorkflowSpec): Set<string> {
  return new Set(allSpecNodes(spec).flatMap(idsOf));
}

/** The workflow's pins. */
export function pinsOf(spec: WorkflowSpec): Pin[] {
  return ((spec as unknown as { custom_tools?: Pin[] | null }).custom_tools ?? []).map((p) => ({
    id: p.id,
    version: p.version,
  }));
}

/**
 * `edit` plus, in the same edit, the `custom_tools` pins it needs: a tool the edit made a node
 * name is pinned at `published.get(id)` (the latest published version) unless it is pinned
 * already, and a pin whose tool the edit stopped naming anywhere is removed. A pin nothing
 * named before is left alone. Returns `edit` itself when the pins stay as they are.
 */
export function withPins(
  spec: WorkflowSpec,
  edit: Edit,
  published: ReadonlyMap<string, number>,
): Edit {
  let after: WorkflowSpec;
  try {
    after = applyOps(spec, edit.ops);
  } catch {
    return edit;
  }
  const before = namedToolIds(spec);
  const named = namedToolIds(after);
  const pins = pinsOf(after);
  const next = pins.filter((p) => named.has(p.id) || !before.has(p.id));
  for (const id of named) {
    const version = published.get(id);
    if (!next.some((p) => p.id === id) && version !== undefined) next.push({ id, version });
  }
  if (JSON.stringify(next) === JSON.stringify(pins)) return edit;
  const op: GraphOp = {
    op: "setParam",
    path: "custom_tools",
    value: (next.length > 0 ? next : null) as never,
  };
  return { ...edit, ops: [...edit.ops, op] };
}

/** The edit that moves a tool's pin to `version`. */
export function pinEdit(id: string, version: number, spec: WorkflowSpec): Edit {
  const pins = pinsOf(spec).map((p) => (p.id === id ? { id, version } : p));
  return {
    label: `Use v${version} of custom.${id}`,
    ops: [{ op: "setParam", path: "custom_tools", value: pins as never }],
    key: `pin:${id}`,
  };
}
