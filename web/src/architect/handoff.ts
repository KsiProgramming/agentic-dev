/**
 * What "Build it yourself" (9.7) hands to the builder: the goal the person wrote and the repo they
 * picked, so the Architect's composer opens with them, not sent. It goes through the session's
 * storage, not the URL: a goal is up to 4,000 characters of the person's own text, and it is read
 * once.
 */
export interface Handoff {
  goal: string;
  repo: string;
}

function key(workflowId: string): string {
  return `architect-handoff:${workflowId}`;
}

export function stashHandoff(workflowId: string, handoff: Handoff): void {
  try {
    window.sessionStorage.setItem(key(workflowId), JSON.stringify(handoff));
  } catch {
    // Storage is blocked: the composer just opens empty.
  }
}

/** The hand-off for the workflow, once; `null` when there is none. */
export function takeHandoff(workflowId: string): Handoff | null {
  try {
    const raw = window.sessionStorage.getItem(key(workflowId));
    if (raw === null) return null;
    window.sessionStorage.removeItem(key(workflowId));
    const parsed: unknown = JSON.parse(raw);
    if (
      typeof parsed === "object" &&
      parsed !== null &&
      typeof (parsed as Handoff).goal === "string" &&
      typeof (parsed as Handoff).repo === "string"
    ) {
      return parsed as Handoff;
    }
  } catch {
    // Unreadable: treated as none.
  }
  return null;
}
