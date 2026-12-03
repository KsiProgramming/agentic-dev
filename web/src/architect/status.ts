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

/** Why an Autonomous draft did not start its run (`launch.reason`), as a sentence for people. */
const LAUNCH_REASONS: Record<string, string> = {
  not_from_template:
    "No template fits this goal, so the Architect did not start a run. Review it and create the workflow.",
  unpriced:
    "The cost of this workflow could not be priced in full, so the Architect did not start a run. Review it and create the workflow.",
  over_budget:
    "The estimate is above the budget, so the Architect did not start a run. Review it and create the workflow.",
  needs_input:
    "This workflow needs an input the Architect cannot give, so it did not start a run. Review it and create the workflow.",
  run_refused:
    "The workspace's limits do not let this run start, so the Architect did not start it. Review it and create the workflow.",
};

/** The sentence for a draft whose hand-off decided not to start its run, or null (it started, it
 * is not Autonomous, or the hand-off has not decided yet). */
export function launchText(draft: Pick<Draft, "mode" | "status" | "launch">): string | null {
  if (draft.mode !== "autonomous" || draft.status !== "valid") return null;
  const launch = draft.launch;
  if (!launch || launch.started) return null;
  return LAUNCH_REASONS[launch.reason ?? ""] ?? "The Architect did not start a run.";
}

/** What a draft's mode is called on the goal sheet and the draft page. */
export function modeLabel(mode: Draft["mode"]): string {
  switch (mode) {
    case "autonomous":
      return "Draft and run";
    case "manual":
      return "Build it yourself";
    default:
      return "Draft for review";
  }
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
