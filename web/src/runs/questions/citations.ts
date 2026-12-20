import type { components } from "@/api/schema";

export type QuestionTurn = components["schemas"]["QuestionTurn"];

/** Where a turn is shown: the run console's Activity tab, scrolled to the turn. */
export function turnHref(turn: QuestionTurn): string {
  return `?step=${encodeURIComponent(turn.step)}&tab=activity&turn=${turn.seq}`;
}

const MARKER = /\[turn (\d+)\]/g;

/**
 * An answer's `[turn N]` markers as Markdown links to the turns. Only turns a tool of the question
 * returned (`citations`) become links; any other marker stays plain text, because the model wrote
 * it and may have made the number up. Markers inside code (fenced or inline) are left alone.
 */
export function linkCitations(answer: string, citations: QuestionTurn[]): string {
  const bySeq = new Map(citations.map((c) => [c.seq, c]));
  // Split out code so a marker quoted in code is not rewritten.
  return answer
    .split(/(```[\s\S]*?```|`[^`\n]*`)/g)
    .map((part, i) => {
      if (i % 2 === 1) return part;
      return part.replace(MARKER, (marker, n: string) => {
        const turn = bySeq.get(Number(n));
        return turn ? `[turn ${n}](${turnHref(turn)})` : marker;
      });
    })
    .join("");
}
