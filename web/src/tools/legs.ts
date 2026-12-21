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
