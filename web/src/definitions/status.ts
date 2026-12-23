import type { RunStatus } from "@/components/status-badge";
import type { TokenUsage } from "@/runs/cost";

import type { Definition, DefinitionStatus, NotDrafted, SaidAbout } from "./api";

/** A draft's status as a `StatusBadge` variant and label. Colour means status only. */
export function badgeOfDefinition(
  status: DefinitionStatus,
  failure?: string | null,
): { status: RunStatus; label: string } {
  switch (status) {
    case "queued":
      return { status: "queued", label: "Queued" };
    case "running":
      return { status: "running", label: "Drafting" };
    case "ready":
      return { status: "succeeded", label: "Ready" };
    case "nothing_found":
      return { status: "failed", label: "Nothing found" };
    case "failed":
      return failure === "cancelled"
        ? { status: "cancelled", label: "Cancelled" }
        : { status: "failed", label: "Failed" };
  }
}

const FAILURES: Record<string, string> = {
  provider_failed: "The provider could not complete the draft.",
  timed_out: "The draft ran out of time.",
  cancelled: "The draft was cancelled.",
  not_valid: "The agent's draft did not pass the platform's checks.",
  workflow_not_found: "The workflow version it was to publish was not found.",
  internal_error: "Something went wrong while drafting.",
  worker_lost: "The worker stopped twice while drafting.",
};

const NOTHING: Record<Definition["kind"], string> = {
  tool: "The file describes no endpoint that could be drafted as a tool.",
  skill: "The file holds nothing that could be drafted as a skill.",
  template: "The file says nothing about how to publish this workflow.",
};

/** Why a finished draft gave nothing to save, in a sentence; null for any other status. */
export function outcomeText(draft: Pick<Definition, "kind" | "status" | "failure">): string | null {
  if (draft.status === "nothing_found") return NOTHING[draft.kind];
  if (draft.status !== "failed") return null;
  return FAILURES[draft.failure ?? ""] ?? "The draft failed.";
}

export const NOT_DRAFTED_REASON: Record<NotDrafted["reason"], string> = {
  method_not_post: "Only a POST endpoint can be a team tool.",
  path_parameters: "Its path has parameters, and a team tool calls a fixed path.",
  not_json: "It does not take a JSON body.",
  unclear: "The file does not say enough to draft it.",
  over_limit: "One file gives at most 8 tools.",
};

export const QUESTION_LABEL: Record<SaidAbout["question"], string> = {
  writes: "Writes",
  reads_private: "Reads private data",
  reads_untrusted: "Reads untrusted content",
  sends_out: "Sends data out",
};

/** A draft's cost as `Money` takes it. */
export function usageOfDraft(usage: NonNullable<Definition["usage"]>): TokenUsage {
  return {
    inputTokens: usage.input_tokens,
    outputTokens: usage.output_tokens,
    cacheReadTokens: 0,
    cacheWriteTokens: 0,
    estimatedUsd: usage.cost_usd,
    costComplete: usage.cost_complete,
    unpricedModels: [],
    aiCredits: 0,
  };
}

/** A draft's page: a tool's or a skill's (a template's draft lives in the publish sheet). */
export function draftHref(kind: Definition["kind"], id: string): string {
  return `/${kind === "skill" ? "skills" : "tools"}/drafts/${encodeURIComponent(id)}`;
}
