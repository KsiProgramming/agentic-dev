import type { Draft, GoalSection } from "./api";
import { citedSections, withoutCitations } from "./goal-file";

type Json = Draft["ops"][number][string];
type JsonObject = { [key: string]: Json };

/** One node of the draft's workflow, for reading: what it is, and why it is there. */
export interface DraftNode {
  id: string;
  kind: string;
  rationale: string | null;
  depth: number;
  /** The draft added it (an `addNode` or a `wrap`), as opposed to the base workflow's own. */
  added: boolean;
}

function isObject(value: Json | undefined): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** A node is an object with a string `type` and `id` (a route or a `workflow` reference has an
 * `id` but no `type`). */
function isNode(value: Json | undefined): value is JsonObject {
  return isObject(value) && typeof value.type === "string" && typeof value.id === "string";
}

/** The nodes directly under `value`, without crossing into a node: a container's `steps`,
 * `body`, `branches`, a router's routes and their `then`, an orchestrator's `hub`. */
function childrenOf(value: Json | undefined): JsonObject[] {
  if (Array.isArray(value)) return value.flatMap(childrenOf);
  if (isNode(value)) return [value];
  if (isObject(value)) return Object.values(value).flatMap(childrenOf);
  return [];
}

/** Every node id a batch of ops adds: the nodes of each `addNode`, with the ones inside them,
 * and the container (and its body sequence) of each `wrap`. */
export function addedIds(ops: Draft["ops"]): Set<string> {
  const ids = new Set<string>();
  const inside = (value: Json | undefined) => {
    if (isNode(value)) ids.add(value.id as string);
    if (Array.isArray(value)) value.forEach(inside);
    else if (isObject(value)) Object.values(value).forEach(inside);
  };
  for (const op of ops) {
    if (op.op === "addNode") inside(op.node);
    if (op.op === "wrap") {
      const container = op.with;
      if (isObject(container) && typeof container.id === "string") ids.add(container.id);
      if (typeof op.sequence_id === "string") ids.add(op.sequence_id);
    }
  }
  return ids;
}

/** The draft's workflow as a flat list in reading order, each node with its depth. Empty while
 * there is no spec (the draft is still running, or its ops did not apply). */
export function draftNodes(draft: Pick<Draft, "spec" | "ops">): DraftNode[] {
  const root = draft.spec?.root;
  if (!isNode(root)) return [];
  const added = addedIds(draft.ops);
  const out: DraftNode[] = [];
  const walk = (node: JsonObject, depth: number) => {
    const rationale = typeof node.rationale === "string" ? node.rationale : null;
    out.push({
      id: node.id as string,
      kind: node.type as string,
      rationale: rationale && rationale.trim() ? rationale : null,
      depth,
      added: added.has(node.id as string),
    });
    for (const key of Object.keys(node)) {
      if (key === "rationale") continue;
      for (const child of childrenOf(node[key])) walk(child, depth + 1);
    }
  };
  walk(root, 0);
  return out;
}

/** The nodes of a draft with the reason each is there. The reason is written by a model from the
 * repo's content, so it is shown as text and never as markup. */
export function DraftNodes({
  draft,
  outline = [],
}: {
  draft: Pick<Draft, "spec" | "ops">;
  /** The goal file's sections (9.11), when the draft has one: a node's `§n` citations are shown
   * as the sections' titles before its reason. */
  outline?: readonly GoalSection[];
}) {
  const nodes = draftNodes(draft);
  if (nodes.length === 0) return null;
  return (
    <ol aria-label="Steps of the draft" className="flex flex-col divide-y divide-divider">
      {nodes.map((node) => {
        const cited = outline.length > 0 ? citedSections(node.rationale, outline) : [];
        return (
          <li
            key={`${node.depth}-${node.id}`}
            data-testid="draft-node"
            data-added={node.added || undefined}
            // Indented by depth (a nested node sits under its container).
            style={{ paddingLeft: `${node.depth * 1.25}rem` }}
            className="flex flex-col gap-0.5 py-2.5"
          >
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span className="font-mono text-caption font-medium">{node.id}</span>
              <span className="text-caption text-muted-foreground">{node.kind}</span>
              {node.added ? (
                <span className="text-caption font-medium text-foreground-secondary">· added</span>
              ) : null}
            </div>
            {cited.length > 0 ? (
              <p
                data-testid="draft-node-sections"
                className="flex flex-wrap gap-x-3 text-meta font-medium text-foreground-secondary"
              >
                {cited.map((section) => (
                  <span key={section.id}>
                    {section.id}
                    {section.title ? ` ${section.title}` : ""}
                  </span>
                ))}
              </p>
            ) : null}
            {node.rationale ? (
              <p className="max-w-prose text-meta text-foreground-secondary">
                {cited.length > 0 ? withoutCitations(node.rationale) : node.rationale}
              </p>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}
