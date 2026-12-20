/** How a run's record in the repo went (14.5): from the `run_record_pushed`, `run_record_skipped`
 * and `run_record_failed` events, or from the run's `run_record` once the API has it. The URL is
 * kept only when it is https, so it is safe to link. */
import { httpsUrl } from "./plans";

export type RunRecordResult =
  | { status: "pushed"; url: string | null; commit: string | null; path: string | null }
  | { status: "skipped"; reason: string }
  | { status: "failed"; code: string; message: string | null };

const text = (value: unknown): string | null =>
  typeof value === "string" && value !== "" ? value : null;

/** The result an event says, or null for any other event. */
export function parseRunRecordEvent(
  type: string,
  payload: Record<string, unknown>,
): RunRecordResult | null {
  if (type === "run_record_pushed") {
    return {
      status: "pushed",
      url: httpsUrl(payload.url),
      commit: text(payload.commit),
      path: text(payload.path),
    };
  }
  if (type === "run_record_skipped") {
    return { status: "skipped", reason: text(payload.reason) ?? "not_approved" };
  }
  if (type === "run_record_failed") {
    return {
      status: "failed",
      code: text(payload.code) ?? "push_failed",
      message: text(payload.message),
    };
  }
  return null;
}

/** The result of a run's `run_record` field; null while it is `pending`, or when there is none. */
export function runRecordResult(
  record:
    | {
        enabled: boolean;
        status?: "pending" | "pushed" | "skipped" | "failed" | null;
        reason?: string | null;
        url?: string | null;
        commit?: string | null;
      }
    | null
    | undefined,
): RunRecordResult | null {
  if (!record?.enabled) return null;
  if (record.status === "pushed") {
    return {
      status: "pushed",
      url: httpsUrl(record.url),
      commit: record.commit ?? null,
      path: null,
    };
  }
  if (record.status === "skipped") {
    return { status: "skipped", reason: record.reason ?? "not_approved" };
  }
  if (record.status === "failed") {
    return { status: "failed", code: record.reason ?? "push_failed", message: null };
  }
  return null;
}

const SKIPPED: Record<string, string> = {
  not_approved: "not approved",
  rejected: "rejected",
  expired: "expired",
};

/** Why a record was skipped, for people. */
export function skippedReason(reason: string): string {
  return SKIPPED[reason] ?? reason.replaceAll("_", " ");
}

/** What a failure code says, for people; the message the tool gave goes after it. */
const FAILED: Record<string, string> = {
  push_refused: "GitHub refused the push",
  push_failed: "The push failed",
  retries_exhausted: "Another push kept winning the race",
};

export function failedReason(code: string): string {
  return FAILED[code] ?? code.replaceAll("_", " ");
}

/** One line for a step's row or the banner. */
export function recordLine(result: RunRecordResult): string {
  if (result.status === "pushed") return "Run record pushed";
  if (result.status === "skipped") return `Run record not pushed (${skippedReason(result.reason)})`;
  return `Run record push failed: ${failedReason(result.code)}`;
}
