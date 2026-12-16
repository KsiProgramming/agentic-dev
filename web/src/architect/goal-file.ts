/**
 * A goal file's outline and citations (9.11), mirroring `agentic_engine.architect_goal_file` so
 * the page shows the same `§n` ids the platform checked. `goal-file.test.ts` runs both on the
 * shared fixture `schemas/fixtures/goal-file-outline.json`.
 */

/** A heading's title is cut at this many characters. */
export const MAX_TITLE = 120;

export interface Section {
  id: string;
  level: number;
  title: string;
  start_line: number;
  end_line: number;
}

const ATX = /^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$/;
const SETEXT = /^ {0,3}(=+|-+)[ \t]*$/;
const FENCE = /^ {0,3}(`{3,}|~{3,})/;
const CITATION = /§(\d+(?:\.\d+)*)/g;

function clean(title: string): string {
  return Array.from(title.split(/\s+/).filter(Boolean).join(" ")).slice(0, MAX_TITLE).join("");
}

function headings(text: string): { found: [number, string, number][]; total: number } {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const found: [number, string, number][] = [];
  let fence: [string, number] | null = null;
  let previousIsText = false;
  lines.forEach((line, index) => {
    const number = index + 1;
    const opening = FENCE.exec(line);
    if (fence !== null) {
      const closes = opening && opening[1][0] === fence[0] && opening[1].length >= fence[1];
      if (closes && line.trim().replaceAll(fence[0], "") === "") fence = null;
      previousIsText = false;
      return;
    }
    if (opening) {
      fence = [opening[1][0], opening[1].length];
      previousIsText = false;
      return;
    }
    const atx = ATX.exec(line);
    if (atx) {
      found.push([atx[1].length, clean(atx[2] ?? ""), number]);
      previousIsText = false;
      return;
    }
    const underline = SETEXT.exec(line);
    if (underline && previousIsText) {
      found.push([underline[1][0] === "=" ? 1 : 2, clean(lines[index - 1]), number - 1]);
      previousIsText = false;
      return;
    }
    previousIsText = line.trim() !== "" && !line.startsWith("    ") && !line.startsWith("\t");
  });
  const total = lines.length - (lines.length > 1 && lines[lines.length - 1] === "" ? 1 : 0);
  return { found, total };
}

/** The numbered sections of a Markdown text: ATX and setext headings outside fenced code, numbered
 * by place (`§1`, `§1.1`, `§2`); a text with no heading is one section, `§1`, titled `name`. */
export function outline(text: string, name = ""): Section[] {
  const { found, total: lines } = headings(text);
  const total = Math.max(lines, 1);
  if (found.length === 0) {
    return [{ id: "§1", level: 1, title: clean(name) || "File", start_line: 1, end_line: total }];
  }
  const stack: { level: number; path: number[] }[] = [];
  const counters = new Map<string, number>();
  const numbered = found.map(([level, title, line]) => {
    while (stack.length > 0 && stack[stack.length - 1].level >= level) stack.pop();
    const parent = stack.length > 0 ? stack[stack.length - 1].path : [];
    const key = parent.join(".");
    const next = (counters.get(key) ?? 0) + 1;
    counters.set(key, next);
    const path = [...parent, next];
    stack.push({ level, path });
    return { id: `§${path.join(".")}`, level, title, line };
  });
  return numbered.map((section, index) => {
    const later = numbered.slice(index + 1).find((s) => s.level <= section.level);
    const end = later ? later.line - 1 : total;
    return {
      id: section.id,
      level: section.level,
      title: section.title,
      start_line: section.line,
      end_line: Math.max(end, section.line),
    };
  });
}

/** The `§n` tokens of a rationale, in order, each once. */
export function citations(rationale: string): string[] {
  const seen: string[] = [];
  for (const match of rationale.matchAll(CITATION)) {
    const token = `§${match[1]}`;
    if (!seen.includes(token)) seen.push(token);
  }
  return seen;
}

const LEADING = /^\s*§\d+(?:\.\d+)*(?:\s*(?:,|and|&)?\s*§\d+(?:\.\d+)*)*\s*[:\-–—]\s*/;

/** The rationale without the citations it starts with (`§2.1, §3: …`), which the page shows apart
 * as the sections' titles. A rationale with no leading citations is returned as it is. */
export function withoutCitations(rationale: string): string {
  const rest = rationale.replace(LEADING, "");
  return rest.trim() === "" ? rationale : rest;
}

/** What a node cites, each as the section's id and title when the outline has it, else the id
 * alone (an unknown id is shown as it is). */
export function citedSections(
  rationale: string | null,
  sections: readonly Pick<Section, "id" | "title">[],
): { id: string; title: string | null }[] {
  if (!rationale) return [];
  const byId = new Map(sections.map((s) => [s.id, s.title]));
  return citations(rationale).map((id) => ({ id, title: byId.get(id) ?? null }));
}
