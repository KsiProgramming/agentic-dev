/**
 * Which agent turn wrote each line of a diff (14.2; tech-stack → Gate review). The API gives
 * line ranges on the changed side plus the places lines were removed; Monaco draws its own hunks,
 * so a hunk's why is joined from the ranges that fall in it. Notes are agent output: data, shown
 * as text.
 */

export type WhyKind = "call" | "gate_edit" | "merge" | "unrecorded";

export interface WhyRef {
  kind: WhyKind;
  /** Set when the write was made in another run (a rerun's carried step). */
  runId: string | null;
  step: string | null;
  seq: number | null;
  callId: string | null;
  note: string | null;
  /** The gate's pass, for an approver's edit. */
  pass: number | null;
}

export interface WhyRange {
  start: number;
  end: number;
  last: WhyRef;
  touched: WhyRef[];
  touchedMore: number;
}

export interface WhyRemoved {
  afterLine: number;
  last: WhyRef;
  touched: WhyRef[];
}

export interface FileWhy {
  ranges: WhyRange[];
  removed: WhyRemoved[];
}

const KINDS: readonly WhyKind[] = ["call", "gate_edit", "merge", "unrecorded"];

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}
const str = (v: unknown) => (typeof v === "string" ? v : null);
const int = (v: unknown) => (typeof v === "number" && Number.isInteger(v) ? v : null);

function parseRef(value: unknown): WhyRef | null {
  const r = record(value);
  const kind = KINDS.find((k) => k === r?.kind);
  if (!r || !kind) return null;
  return {
    kind,
    runId: str(r.run_id),
    step: str(r.step),
    seq: int(r.seq),
    callId: str(r.call_id),
    note: str(r.note),
    pass: int(r.pass),
  };
}

function refs(value: unknown): WhyRef[] {
  return Array.isArray(value) ? value.flatMap((v) => parseRef(v) ?? []) : [];
}

/** The `why` of a change entry; `null` when it has none (a gate that paused before 14.2, or one
 * whose why could not be computed) or it is malformed: the diff is then shown as before. */
export function parseWhy(value: unknown): FileWhy | null {
  const r = record(value);
  if (!r) return null;
  const ranges = (Array.isArray(r.ranges) ? r.ranges : []).flatMap((item): WhyRange[] => {
    const x = record(item);
    const start = int(x?.start);
    const end = int(x?.end);
    const last = parseRef(x?.last);
    if (!x || start === null || end === null || !last) return [];
    return [{ start, end, last, touched: refs(x.touched), touchedMore: int(x.touched_more) ?? 0 }];
  });
  const removed = (Array.isArray(r.removed) ? r.removed : []).flatMap((item): WhyRemoved[] => {
    const x = record(item);
    const afterLine = int(x?.after_line);
    const last = parseRef(x?.last);
    if (!x || afterLine === null || !last) return [];
    return [{ afterLine, last, touched: refs(x.touched) }];
  });
  return { ranges, removed };
}

/** A hunk as Monaco's `getLineChanges()` gives it: 1-based and inclusive, with an end of 0 on a
 * side that has no lines (a pure deletion has `modifiedEndLineNumber` 0, and its start is the
 * line it sits under). */
export interface LineChange {
  originalStartLineNumber: number;
  originalEndLineNumber: number;
  modifiedStartLineNumber: number;
  modifiedEndLineNumber: number;
}

export interface HunkWhy {
  /** A stable key within its file. */
  id: string;
  /** The hunk on the changed side; `end` is 0 for a deletion-only hunk. */
  start: number;
  end: number;
  /** The newest writer of the hunk's lines. */
  last: WhyRef;
  /** The other writers that touched it, newest first, at most `MAX_TOUCHING`. */
  touching: WhyRef[];
  /** How many more turns touched it than are listed. */
  more: number;
}

export const MAX_TOUCHING = 10;

const refKey = (r: WhyRef) =>
  [r.kind, r.runId ?? "", r.step ?? "", r.seq ?? "", r.callId ?? "", r.pass ?? ""].join("|");

/** How new a ref is: a call of this run by its `seq`, one of another run before all of them, and
 * an approver's edit after the calls it touched (its pass breaks ties among edits). */
function rank(r: WhyRef): number {
  if (r.kind === "call") return r.runId ? (r.seq ?? 0) - 1e12 : (r.seq ?? 0);
  if (r.kind === "gate_edit") return 1e11 + (r.pass ?? 0);
  return -2e12; // merge and unrecorded: no turn, never the newest of a hunk that has one
}

/**
 * Each hunk of `lineChanges` with who wrote it. A hunk's ranges are those that overlap its lines;
 * a deletion-only hunk takes the removals under its line. A hunk none of the ranges explain is
 * left out (the zone and the row are quiet rather than wrong).
 */
export function hunkWhy(lineChanges: readonly LineChange[], why: FileWhy): HunkWhy[] {
  return lineChanges.flatMap((h, i): HunkWhy[] => {
    const start = h.modifiedStartLineNumber;
    const end = h.modifiedEndLineNumber;
    const found: WhyRef[] = [];
    if (end > 0) {
      for (const r of why.ranges) {
        if (r.end >= start && r.start <= end) found.push(r.last, ...r.touched);
      }
    }
    // A removal sits under the line before the hunk (the hunk's first line minus one), or under
    // its own line for a deletion-only hunk.
    const anchors = end > 0 ? [start - 1] : [start];
    for (const r of why.removed) {
      if (anchors.includes(r.afterLine)) found.push(r.last, ...r.touched);
    }
    if (found.length === 0) return [];
    const unique = [...new Map(found.map((r) => [refKey(r), r])).values()];
    unique.sort((a, b) => rank(b) - rank(a));
    const [last, ...rest] = unique as [WhyRef, ...WhyRef[]];
    return [
      {
        id: `${i}:${start}-${end}`,
        start,
        end,
        last,
        touching: rest.slice(0, MAX_TOUCHING),
        more: Math.max(0, rest.length - MAX_TOUCHING),
      },
    ];
  });
}

/** The first eight characters of a run id. */
export const id8 = (id: string) => id.slice(0, 8);

/**
 * What a ref says it is, for a row or a marker: the step's id for a turn of this run (shown in
 * the mono font by the caller), or a plain label for lines no turn wrote.
 */
export function refLabel(ref: WhyRef, runId?: string): string {
  switch (ref.kind) {
    case "gate_edit":
      return "Edited at the gate";
    case "merge":
      return "From the integration merge";
    case "unrecorded":
      return "No recorded write";
    default:
      return ref.runId && ref.runId !== runId
        ? `Written in run ${id8(ref.runId)}`
        : (ref.step ?? "An agent turn");
  }
}

/** Whether `ref` names a turn that can be opened. */
export const hasTurn = (ref: WhyRef) => ref.kind === "call" && ref.seq !== null;

/** The lines of a hunk, for people: "Line 4", "Lines 4–9" or "After line 3 (removed)". */
export function hunkLines(h: Pick<HunkWhy, "start" | "end">): string {
  if (h.end === 0)
    return h.start === 0 ? "Top of the file (removed)" : `After line ${h.start} (removed)`;
  return h.start === h.end ? `Line ${h.start}` : `Lines ${h.start}–${h.end}`;
}
