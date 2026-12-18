import type { components } from "@/api/schema";

/** One commit of a saved branch version, with the platform's trailers (14.1). */
export type SavedCommit = components["schemas"]["SavedCommitOut"];

const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const RUN_TRAILER = new RegExp(`Agentic-Run:\\s*(${UUID})`, "i");
const BARE_ID = new RegExp(UUID, "i");

/**
 * The id of the run named by pasted text: the first `Agentic-Run: <uuid>` line of a trailer
 * block, else the first bare run id in it; lower-cased. A browser may join the lines of a pasted
 * block into one, so neither pattern depends on line breaks. `null` when there is none.
 */
export function runIdFromText(text: string): string | null {
  const found = RUN_TRAILER.exec(text) ?? BARE_ID.exec(text);
  if (!found) return null;
  return (found[1] ?? found[0]).toLowerCase();
}

/** What the changes sheet shows of a commit: its trailers read for people. */
export interface CommitView {
  sha: string;
  subject: string;
  /** The step that made the commit (`Agentic-Node`), if the commit has one. */
  node: string | null;
  /** The run that made it, when it is not `runId`: a rerun from a step carries its original
   * run's commits over (12.4). */
  fromRun: string | null;
  /** The commit is an approver's edit at a gate. */
  editedAtGate: boolean;
  trailers: SavedCommit["trailers"];
}

export function commitView(commit: SavedCommit, runId: string): CommitView {
  const value = (key: string) =>
    commit.trailers.find((t) => t.key.toLowerCase() === key.toLowerCase())?.value ?? null;
  const run = value("Agentic-Run")?.toLowerCase() ?? null;
  return {
    sha: commit.sha,
    subject: commit.subject,
    node: value("Agentic-Node"),
    fromRun: run !== null && run !== runId.toLowerCase() ? run : null,
    editedAtGate: value("Edited-by") !== null,
    trailers: commit.trailers,
  };
}
