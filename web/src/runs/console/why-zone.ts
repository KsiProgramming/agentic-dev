import { hunkLines, refLabel, type HunkWhy } from "../why";

/** The height of a why marker: a line for who, and one for the note when there is one. The note
 * is cut to a single line (the Why list and the turn panel hold all of it). */
const LINE_PX = 18;

export function whyZoneHeight(hunk: HunkWhy): number {
  return LINE_PX * (hunk.last.note ? 2 : 1) + 8;
}

/**
 * The quiet marker above a hunk (design-language.md → Why in a diff): the step in the mono font,
 * the turn's note and "N turns" when more than one touched the hunk. Built from text nodes
 * (`textContent`), never markup, because the note is the agent's words. It is a note for the
 * eyes: never focusable, the Why list is the keyboard path. Colours are tokens.
 */
export function whyZoneElement(
  hunk: HunkWhy,
  runId: string,
  doc: Document = document,
): HTMLElement {
  const root = doc.createElement("div");
  root.setAttribute("data-why-zone", hunk.id);
  root.setAttribute("role", "note");
  root.className =
    "m-1 box-border overflow-hidden rounded-sm border-l-2 border-divider bg-surface-subtle px-3 py-0.5 font-sans text-meta text-foreground-secondary";

  const head = doc.createElement("div");
  head.className = "flex flex-wrap items-center gap-x-2";
  const who = doc.createElement("span");
  who.className = hunk.last.kind === "call" && !hunk.last.runId ? "font-mono" : "";
  who.textContent = refLabel(hunk.last, runId);
  head.append(who);
  const turns = hunk.touching.length + hunk.more + 1;
  if (turns > 1) {
    const count = doc.createElement("span");
    count.className = "text-caption text-muted-foreground";
    count.textContent = `${turns} turns`;
    head.append(count);
  }
  const lines = doc.createElement("span");
  lines.className = "text-caption text-muted-foreground";
  lines.textContent = hunkLines(hunk);
  head.append(lines);
  root.append(head);

  if (hunk.last.note) {
    const note = doc.createElement("div");
    note.className = "truncate text-foreground";
    note.textContent = hunk.last.note;
    root.append(note);
  }
  return root;
}
