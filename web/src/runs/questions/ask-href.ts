import type { HunkWhy } from "../why";

/**
 * The console link that opens "Ask about this run" about a hunk: the file and its lines (a
 * deletion-only hunk is anchored on the line it follows) and the step that wrote it, so the
 * question starts as "Why did <step> change lines 4–9 of <path>?".
 */
export function askHref(runId: string, path: string, hunk: HunkWhy): string {
  const start = Math.max(hunk.start, 1);
  const end = Math.max(hunk.end, start);
  const query = new URLSearchParams({ ask: "1", path, lines: `${start}-${end}` });
  if (hunk.last.kind === "call" && !hunk.last.runId && hunk.last.step) {
    query.set("step", hunk.last.step);
  }
  return `/runs/${encodeURIComponent(runId)}?${query.toString()}`;
}
