/** The three legs of the lethal trifecta a tool can hold (13.9), as the definition form asks them
 * and the version shows them. */
export type LegKey = "reads_private" | "reads_untrusted" | "sends_out";

export const LEGS: readonly { key: LegKey; label: string; question: string; help: string }[] = [
  {
    key: "reads_private",
    label: "Private data",
    question: "Reads private data",
    help: "It returns data the workspace does not publish.",
  },
  {
    key: "reads_untrusted",
    label: "Untrusted input",
    question: "Reads untrusted content",
    help: "It returns content other people wrote, which may carry instructions.",
  },
  {
    key: "sends_out",
    label: "Sends out",
    question: "Sends data out",
    help: "It can send data out of the run.",
  },
];

const NOT_READ_ONLY =
  "the server does not say this tool is read-only (`readOnlyHint`), but `writes` is false; check that it never changes anything";

/** The warnings of a version: the server's (they come only with the response that created it), and
 * for an MCP version, the one the server would have given, worked out from what is stored, so
 * the warning stays on the page after a reload. */
export function warningsOf(v: {
  warnings?: string[];
  endpoint: { kind: string };
  writes: boolean;
  annotations: Record<string, unknown> | null;
}): string[] {
  const given = v.warnings ?? [];
  if (given.length > 0) return given;
  const readOnly = v.annotations?.readOnlyHint === true;
  return v.endpoint.kind === "mcp" && !v.writes && !readOnly ? [NOT_READ_ONLY] : [];
}
