/**
 * Another system's Markdown cut into parts that are formatted one by one (15.8), so a long
 * document is read as a document and only a part that is really too heavy stays as written.
 * One pass over the lines.
 */

export interface Section {
  text: string;
  /** Definitions written in other parts that this one points to. */
  borrowed: string;
  /** Definitions written here that other parts point to (`^` before a footnote's). */
  lent?: string[];
  /** The first heading, for the contents list. */
  title?: string;
  level?: number;
}

// `[\s\S]`, not `.`: a U+2028 in a line stops `.`, and the failing match backtracks for minutes.
const FENCE = /^ {0,3}(`{3,}|~{3,})([\s\S]*)$/;
// No lazy group before a trailing class: on a long line of spaces that takes minutes.
const HEADING = /^ {0,3}(#{1,6})[ \t]+([\s\S]*)$/;
const DEFINITION = /^ {0,3}\[(\^?[^\]\n]{1,200})\]:/;
/** A part longer than this is also cut at a blank line, or in spite of an open `<details>`. */
const LONG = 20_000;

/** Without the spaces and `#` that may close a heading. */
function unclosed(text: string): string {
  let end = text.length;
  while (end > 0 && " \t#".includes(text[end - 1]!)) end -= 1;
  return text.slice(0, end);
}

/** A heading without the marks of its inline Markdown. */
const plainTitle = (text: string) =>
  unclosed(text.slice(0, 200))
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[`*]/g, "")
    .trim();

export function sections(text: string): Section[] {
  const found: Section[] = [];
  const definitions = new Map<string, string>();
  let lines: string[] = [];
  let size = 0;
  let body = false;
  let title: string | undefined;
  let level: number | undefined;
  let fence: string | null = null;
  let open = 0;
  let definition: string | null = null;

  const cut = () => {
    if (lines.length > 0) found.push({ text: lines.join("\n"), borrowed: "", title, level });
    lines = [];
    size = 0;
    body = false;
    title = level = undefined;
  };

  for (const line of text.split(/\r\n|\r|\n/)) {
    const mark = FENCE.exec(line);
    if (fence) {
      if (mark && mark[1]!.startsWith(fence) && mark[2]!.trim() === "") fence = null;
    } else {
      const heading = HEADING.exec(line);
      // A heading right under another stays with it: "Page: Overview", then "Overview".
      if (heading && body && (open <= 0 || size > LONG)) {
        cut();
        open = 0;
      } else if (size > LONG && line.trim() === "" && (open <= 0 || size > 2 * LONG)) {
        cut();
        open = 0;
      }
      if (heading && title === undefined) {
        title = plainTitle(heading[2]!);
        level = heading[1]!.length;
      }
      if (!heading && line.trim() !== "") body = true;
      if (mark) fence = mark[1]!;
      else {
        if (/^\s*<details(\s|>)/i.test(line)) open += 1;
        if (/<\/details>\s*$/i.test(line)) open -= 1;
      }
      const named = DEFINITION.exec(line)?.[1]?.toLowerCase();
      if (named !== undefined) {
        definition = named;
        if (!definitions.has(named)) definitions.set(named, line);
      } else if (definition?.startsWith("^") && /^ {4}\S/.test(line)) {
        definitions.set(definition, `${definitions.get(definition)}\n${line}`);
      } else definition = null;
    }
    lines.push(line);
    size += line.length + 1;
  }
  cut();

  if (definitions.size > 0 && found.length > 1) {
    for (const section of found) {
      const wanted = new Set<string>();
      for (const [, label = ""] of section.text.matchAll(/\[([^[\]\n]{1,200})\]/g)) {
        const name = label.toLowerCase();
        const line = definitions.get(name);
        if (line === undefined || section.text.includes(line)) continue;
        wanted.add(line);
        const home = found.find((other) => other.text.includes(line));
        if (home) (home.lent ??= []).push(name);
      }
      section.borrowed = [...wanted].join("\n");
    }
  }
  return found;
}

/** Past these, a part is shown as written: parsing it can take seconds. */
export const MAX_LENGTH = 100_000;
export const MAX_MARKS = 5_000;
/** And past this many marks in all the parts together, the rest is too. */
export const MAX_MARKS_IN_ALL = 25_000;
export const MAX_LENGTH_IN_ALL = 1_200_000;

/** Past this many cells a table takes all the memory: every short row is filled out. */
export const MAX_CELLS = 20_000;

/** What a part costs to parse. A comment left open is read to the end each time: about 100 of
 * them in a long part are seconds, so one counts fifty marks. */
function marksOf(text: string): number {
  return (text.match(/[*_[<]/g)?.length ?? 0) + 49 * (text.match(/<[!?]/g)?.length ?? 0);
}

/** The most cells a table in the text could have: its widest delimiter row, on every line. */
function cellsOf(text: string): number {
  const lines = text.split("\n");
  let columns = 0;
  for (const line of lines) {
    if (!line.includes("-") || !/^[ \t>|:-]+$/.test(line)) continue;
    columns = Math.max(columns, line.split("|").length - 1);
  }
  return columns * lines.length;
}

/** Which parts are formatted: each within its limits, and all of them within the total. */
export function formattable(parts: Section[]): boolean[] {
  let marks = 0;
  let length = 0;
  return parts.map(({ text, borrowed }) => {
    const size = text.length + borrowed.length;
    if (size > MAX_LENGTH) return false;
    const found = marksOf(text) + marksOf(borrowed);
    if (found > MAX_MARKS || cellsOf(text) > MAX_CELLS) return false;
    if (marks + found > MAX_MARKS_IN_ALL || length + size > MAX_LENGTH_IN_ALL) return false;
    marks += found;
    length += size;
    return true;
  });
}
