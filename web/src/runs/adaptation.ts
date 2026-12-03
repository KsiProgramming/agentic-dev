import { groupChanges } from "@/architect/changes";
import type { GraphOp } from "@/workflows/ops";

import type { RunEvent } from "./types";

/**
 * Runtime adaptation at checkpoints (9.8), read from a run's events: where a run paused for the
 * Architect, what it proposed and what became of it. All pure. Everything in a payload is data:
 * the checkpoint's `details` and the proposal's `summary` and ops are model, repo and run text, so
 * they are shown as text and never trusted (tech-stack → UI design system → Runtime adaptation).
 */

export type CheckpointKind = "step_failed" | "reviewer_rejected" | "plan_off_estimate";
export type ChangeClass = "params" | "structural";

/** The Architect's proposal a run waits for a decision on. */
export interface PendingAdaptation {
  adaptationId: string;
  changeClass: ChangeClass;
  kind: CheckpointKind | null;
  /** The node the run paused at. */
  nodeId: string;
  /** The one fixed sentence saying what happened: never model text. */
  text: string;
  /** What was seen, as data: an error, the last answer, the plan's tasks. */
  details: Record<string, unknown>;
  ops: GraphOp[];
  /** What the Architect says it changed and why: data, shown as text. */
  summary: string;
  /** The revision of the run's spec the ops apply to, when known. */
  revision: number | null;
}

const KINDS: readonly CheckpointKind[] = ["step_failed", "reviewer_rejected", "plan_off_estimate"];

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

const text = (value: unknown): string | null => (typeof value === "string" ? value : null);

export function checkpointKind(value: unknown): CheckpointKind | null {
  return KINDS.find((k) => k === value) ?? null;
}

/** The sentence the engine and the Architect both read for a checkpoint (`checkpoint_text`). */
export function checkpointText(
  kind: CheckpointKind | null,
  nodeId: string,
  details: Record<string, unknown>,
): string {
  if (kind === "step_failed") return `step '${nodeId}' failed`;
  if (kind === "reviewer_rejected") {
    return `the reviewer sent the work back twice in loop '${nodeId}'`;
  }
  const tasks = typeof details.tasks === "number" ? details.tasks : 0;
  const over = text(details.over_usd);
  if (over !== null && !Number.isNaN(Number(over))) {
    return `the plan of '${nodeId}' has ${tasks} tasks, about $${Number(over).toFixed(2)} over the budget`;
  }
  if (typeof details.mean_tasks === "number") {
    return `the plan of '${nodeId}' has ${tasks} tasks, more than twice the usual ${details.mean_tasks}`;
  }
  return `the plan of '${nodeId}' has ${tasks} tasks`;
}

function opsOf(value: unknown): GraphOp[] {
  return Array.isArray(value) ? (value.filter((o) => record(o) !== null) as GraphOp[]) : [];
}

/** The proposal a run waits for, from its events: the last `gate_waiting` that carries an
 * `adaptation`, with the checkpoint and the proposal written before it. */
export function adaptationAt(events: RunEvent[], index: number): PendingAdaptation | null {
  const waiting = events[index];
  const shown = record(waiting?.payload?.adaptation);
  if (!waiting || !shown) return null;
  const before = events.slice(0, index);
  const reached = before.findLast((e) => e.type === "checkpoint_reached")?.payload;
  const proposed = before.findLast((e) => e.type === "adaptation_proposed")?.payload;
  const kind = checkpointKind(reached?.kind ?? shown.kind);
  const nodeId = text(reached?.node_id) ?? waiting.node_id ?? "";
  const details = record(reached?.details) ?? {};
  return {
    adaptationId: text(shown.draft_id) ?? text(proposed?.adaptation_id) ?? "",
    changeClass: (shown.class ?? shown.change_class) === "params" ? "params" : "structural",
    kind,
    nodeId,
    text: checkpointText(kind, nodeId, details),
    details,
    ops: opsOf(proposed?.ops),
    summary: text(proposed?.summary) ?? "",
    revision: null,
  };
}

/** How an adaptation ended, for the card and the step list. */
export type AdaptationState =
  | "deciding" // the Architect is working
  | "waiting" // a person decides
  | "applied"
  | "rejected"
  | "skipped"
  | "expired";

export interface AdaptationRow {
  /** Stable: the checkpoint's position among the events. */
  key: string;
  kind: CheckpointKind | null;
  nodeId: string;
  text: string;
  state: AdaptationState;
  changeClass: ChangeClass | null;
  /** Who applied or rejected it. */
  source: string | null;
  /** The revision an applied change made. */
  revision: number | null;
  ops: GraphOp[];
  summary: string;
  /** How many of the proposal's ops were taken, and how many changes that is. */
  accepted: number[];
  /** Why the checkpoint was skipped. */
  reason: string | null;
  at: string | null;
}

const SKIPPED: Record<string, string> = {
  cap: "the run has made as many adaptations as it may",
  budget: "the run has spent its budget",
  disabled: "this checkpoint is not enabled",
  architect_failed: "the Architect could not make a proposal",
  no_proposal: "the Architect had no change to propose",
  revision_conflict: "the run's workflow changed meanwhile",
};

export function skippedText(reason: string | null): string {
  return reason ? (SKIPPED[reason] ?? "it was skipped") : "it was skipped";
}

/** One row per checkpoint the run paused at, in order, from its events. */
export function adaptationRows(events: RunEvent[]): AdaptationRow[] {
  const rows: AdaptationRow[] = [];
  let open: AdaptationRow | null = null;
  events.forEach((event, index) => {
    const p = event.payload ?? {};
    switch (event.type) {
      case "checkpoint_reached": {
        const kind = checkpointKind(p.kind);
        const nodeId = text(p.node_id) ?? event.node_id ?? "";
        const details = record(p.details) ?? {};
        open = {
          key: `checkpoint-${index}`,
          kind,
          nodeId,
          text: checkpointText(kind, nodeId, details),
          state: "deciding",
          changeClass: null,
          source: null,
          revision: null,
          ops: [],
          summary: "",
          accepted: [],
          reason: null,
          at: event.created_at ?? null,
        };
        rows.push(open);
        break;
      }
      case "adaptation_proposed":
        if (open) {
          open.changeClass = p.class === "params" ? "params" : "structural";
          open.ops = opsOf(p.ops);
          open.summary = text(p.summary) ?? "";
        }
        break;
      case "gate_waiting":
        if (open && record(p.adaptation)) open.state = "waiting";
        break;
      case "adaptation_decided":
        if (open) {
          open.state =
            p.source === "expired" ? "expired" : p.outcome === "applied" ? "applied" : "rejected";
          open.source = text(p.source);
          open.accepted = Array.isArray(p.accepted)
            ? p.accepted.filter((n): n is number => typeof n === "number")
            : [];
          open.at = event.created_at ?? open.at;
        }
        break;
      case "spec_adapted":
        if (open && typeof p.revision === "number") open.revision = p.revision;
        break;
      case "checkpoint_skipped": {
        if (!open) {
          const kind = checkpointKind(p.kind);
          const nodeId = text(p.node_id) ?? event.node_id ?? "";
          open = {
            key: `checkpoint-${index}`,
            kind,
            nodeId,
            text: checkpointText(kind, nodeId, {}),
            state: "skipped",
            changeClass: null,
            source: null,
            revision: null,
            ops: [],
            summary: "",
            accepted: [],
            reason: null,
            at: event.created_at ?? null,
          };
          rows.push(open);
        }
        open.state = "skipped";
        open.reason = text(p.reason);
        break;
      }
      default:
        break;
    }
  });
  return rows;
}

/** What became of an adaptation, in a few words: "Applied on its own (parameter tweak)",
 * "Accepted 2 of 3 changes", "Rejected". */
export function decidedLabel(row: AdaptationRow): string {
  if (row.state === "deciding") return "The Architect is working on a change";
  if (row.state === "waiting") return "Waiting for your decision";
  if (row.state === "expired") return "Not decided in time";
  if (row.state === "skipped") return `Skipped: ${skippedText(row.reason)}`;
  if (row.state === "rejected") return row.source === "person" ? "Rejected" : "Not applied";
  if (row.source === "auto") return "Applied on its own (parameter tweak)";
  if (row.source === "autonomous") return "Applied on its own (Autonomous run)";
  const changes = groupChanges(row.ops);
  const taken = new Set(row.accepted);
  const done = changes.filter((c) => c.opIndexes.every((i) => taken.has(i))).length;
  return changes.length === 0 || done === changes.length
    ? "Accepted"
    : `Accepted ${done} of ${changes.length} changes`;
}
