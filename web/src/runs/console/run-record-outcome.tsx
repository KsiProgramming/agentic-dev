import { ArchiveIcon, ExternalLinkIcon } from "lucide-react";

import { IdChip } from "@/components/display";
import { StatusBadge } from "@/components/status-badge";
import { cn } from "@/lib/utils";

import { failedReason, skippedReason, type RunRecordResult } from "../run-record";

/**
 * How the run's record in the repo went (14.5), in the record step's Output: "Run record pushed"
 * with a link to its `summary.md` on GitHub (https only) and the commit as an `IdChip`; "Run
 * record not pushed (not approved)" when nobody approved it, it was rejected or the gate
 * expired; or the failure with its reason as text. A skip is not a failure: it has no colour.
 */
export function RunRecordOutcome({
  result,
  className,
}: {
  result: RunRecordResult;
  className?: string;
}) {
  if (result.status === "pushed") {
    return (
      <div
        data-testid="run-record-outcome"
        data-status="pushed"
        className={cn("flex min-w-0 flex-col gap-1", className)}
      >
        <StatusBadge status="succeeded" label="Run record pushed" className="w-fit" />
        <p className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-meta text-foreground-secondary">
          {result.url ? (
            <a
              href={result.url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex min-w-0 items-center gap-1 text-foreground underline-offset-4 hover:underline"
            >
              <span className="font-mono break-all">{result.path ?? "summary.md"}</span>
              <ExternalLinkIcon aria-hidden="true" className="size-3 shrink-0" />
              <span className="sr-only">(opens in a new tab)</span>
            </a>
          ) : result.path ? (
            <span className="font-mono break-all">{result.path}</span>
          ) : null}
          {result.commit ? <IdChip id={result.commit} label="commit" /> : null}
        </p>
      </div>
    );
  }
  if (result.status === "skipped") {
    return (
      <p
        data-testid="run-record-outcome"
        data-status="skipped"
        className={cn("flex items-center gap-1.5 text-meta text-foreground-secondary", className)}
      >
        <ArchiveIcon aria-hidden="true" className="size-4 shrink-0" />
        Run record not pushed ({skippedReason(result.reason)})
      </p>
    );
  }
  return (
    <div
      data-testid="run-record-outcome"
      data-status="failed"
      className={cn("flex min-w-0 flex-col gap-1", className)}
    >
      <StatusBadge status="failed" label="Run record not pushed" className="w-fit" />
      <p className="text-meta break-words text-status-failed">
        {failedReason(result.code)}
        {result.message ? `: ${result.message}` : ""}
      </p>
    </div>
  );
}
