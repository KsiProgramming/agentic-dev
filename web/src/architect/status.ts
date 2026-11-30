import type { RunStatus } from "@/components/status-badge";

import type { Draft } from "./api";

type DraftState = Pick<Draft, "status" | "failure"> & { kind?: "goal" | "message" };

/** A draft's status as a `StatusBadge` variant and label (tech-stack → UI design system →
 * Architect drafts). Colour means status only: a draft that did not reach a valid workflow
 * (`invalid`, `no_proposal`, `failed`) is red with its own wording, a cancelled one is grey, and
 * a valid one is green, because it is ready to read and accept. */
export function badgeOfDraft({ status, failure }: DraftState): {
  status: RunStatus;
  label: string;
} {
  switch (status) {
    case "queued":
      return { status: "queued", label: "Queued" };
    case "running":
      return { status: "running", label: "Drafting" };
    case "valid":
      return { status: "succeeded", label: "Valid" };
    case "invalid":
      return { status: "failed", label: "Not valid" };
    case "no_proposal":
      return { status: "failed", label: "No draft" };
    case "answered":
      // A chat turn that only answered (9.5): a success, not a missing draft.
      return { status: "succeeded", label: "Answered" };
    case "failed":
      return failure === "cancelled"
        ? { status: "cancelled", label: "Cancelled" }
        : { status: "failed", label: "Failed" };
  }
}

/** Why a draft ended as it did, for people: the API's fixed failure codes, in a sentence. */
const FAILURES: Record<string, string> = {
  provider_failed: "The provider could not complete the draft.",
  timed_out: "The Architect ran out of time.",
  cancelled: "The draft was cancelled.",
  base_not_found: "The workflow the draft started from was deleted.",
  internal_error: "Something went wrong while drafting.",
  worker_lost: "The worker stopped twice while drafting.",
};

/** Why a chat turn ended as it did: the same codes, worded for a conversation. */
const TURN_FAILURES: Record<string, string> = {
  ...FAILURES,
  provider_failed: "The provider could not complete the answer.",
  timed_out: "The Architect ran out of time.",
  cancelled: "The turn was stopped.",
  base_not_found: "The workflow changed since you asked; ask again.",
  internal_error: "Something went wrong while answering.",
  worker_lost: "The worker stopped twice while answering.",
};

export function failureText(
  failure: string | null,
  kind: "goal" | "message" = "goal",
): string | null {
  if (failure === null) return null;
  if (kind === "message") return TURN_FAILURES[failure] ?? "The turn failed.";
  return FAILURES[failure] ?? "The draft failed.";
}

/** The sentence under a draft that did not end valid, or null. */
export function outcomeText({ status, failure, kind }: DraftState): string | null {
  if (status === "invalid") {
    return "The Architect used all its rounds and the draft is still not valid. The last issues are below.";
  }
  if (status === "no_proposal") return "The Architect finished without handing in a draft.";
  if (status === "failed") return failureText(failure, kind);
  return null;
}
