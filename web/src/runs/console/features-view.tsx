"use client";

import { ListChecksIcon } from "lucide-react";
import { useId } from "react";

import { Money, StatStrip, StatTile } from "@/components/display";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { cn } from "@/lib/utils";

import {
  FEATURE_BADGE,
  SMOKE_BADGE,
  inPassOrder,
  stateCounts,
  type FeaturesCheck,
} from "../features";
import type { TokenUsage } from "../cost";

/**
 * A features loop's progress (13.10, tech-stack → UI design system → Feature progress): the
 * progress by feature rather than one step per pass. A strip with the features passing (N of M),
 * the passes used against the cap and the cost; the features with their state (`StatusBadge`
 * through `FEATURE_BADGE`, icon and label) and the pass each first passed at; then each pass one
 * click away, with its smoke result. The states are the engine's, worked out from the tests: test
 * names and the smoke output are repo output, so they are text, never markup. It has the three
 * states of a data view: `loading` (skeleton), an `error` with Retry, and nothing graded yet
 * (empty).
 */
export function FeaturesView({
  checks,
  cap = null,
  usage = null,
  loading = false,
  error,
  onRetry,
  className,
}: {
  /** The loop's `features_checked` events. */
  checks: readonly FeaturesCheck[];
  /** The loop's `max_iterations`, when the spec is known. */
  cap?: number | null;
  /** What the loop cost so far. */
  usage?: TokenUsage | null;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  className?: string;
}) {
  const headingId = useId();
  if (loading) return <LoadingState rows={3} label="Loading the features…" className={className} />;
  if (error) return <ErrorState message={error} onRetry={onRetry} className={className} />;
  const passes = inPassOrder(checks);
  const latest = passes.at(-1);
  if (!latest) {
    return (
      <EmptyState
        icon={ListChecksIcon}
        message="No pass has been graded yet."
        description="The platform grades the features after each pass."
        className={className}
      />
    );
  }
  const used = latest.pass;
  const counts = stateCounts(latest).filter(([state, n]) => n > 0 && state !== "passing");
  return (
    <section
      aria-labelledby={headingId}
      data-testid="features"
      className={cn("flex min-w-0 flex-col gap-3", className)}
    >
      <h3 id={headingId} className="text-caption font-medium text-muted-foreground">
        Features
      </h3>
      <StatStrip columns={3}>
        <StatTile
          label="Features passing"
          value={`${latest.passing} of ${latest.total}`}
          secondary={
            counts.length > 0
              ? counts.map(([s, n]) => `${n} ${FEATURE_BADGE[s].label.toLowerCase()}`).join(", ")
              : undefined
          }
        />
        <StatTile
          label="Passes used"
          value={cap ? `${used} of ${cap}` : String(used)}
          secondary={latest.named ? `Next: ${latest.named}` : undefined}
        />
        <StatTile label="Cost" value={usage ? <Money usage={usage} focusable={false} /> : "—"} />
      </StatStrip>
      <ul className="flex min-w-0 flex-col divide-y rounded-lg border" aria-label="Features">
        {latest.features.map((f) => {
          const badge = FEATURE_BADGE[f.state];
          return (
            <li
              key={f.id}
              data-testid="feature-row"
              data-state={f.state}
              className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2"
            >
              <span className="font-mono text-meta text-foreground-secondary">{f.id}</span>
              <span className="min-w-0 flex-1 basis-40 truncate text-body">{f.title}</span>
              <StatusBadge status={badge.status} label={badge.label} />
              <span className="w-28 text-right text-meta text-foreground-secondary tabular-nums">
                {f.firstPassedAtPass === null
                  ? "—"
                  : f.firstPassedAtPass === 0
                    ? "At baseline"
                    : `Passed in pass ${f.firstPassedAtPass}`}
              </span>
            </li>
          );
        })}
      </ul>
      <details className="rounded-lg border" data-testid="feature-passes">
        <summary className="cursor-pointer px-3 py-2 text-body font-medium">
          Passes ({passes.length})
        </summary>
        <ol className="flex flex-col divide-y border-t">
          {[...passes].reverse().map((p) => (
            <li
              key={p.pass}
              data-testid="feature-pass"
              className="flex min-w-0 flex-col gap-1.5 px-3 py-2"
            >
              <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
                <span className="text-body font-medium">
                  {p.pass === 0 ? "Baseline" : `Pass ${p.pass}`}
                </span>
                <span className="text-meta text-foreground-secondary tabular-nums">
                  {p.passing} of {p.total} passing
                </span>
                {p.smoke ? (
                  <StatusBadge
                    status={SMOKE_BADGE[p.smoke.status].status}
                    label={SMOKE_BADGE[p.smoke.status].label}
                  />
                ) : null}
                {p.smoke?.reason ? (
                  <span className="text-meta text-foreground-secondary">{p.smoke.reason}</span>
                ) : null}
              </div>
              {p.smoke && p.smoke.status !== "passed" && p.smoke.outputTail ? (
                <pre className="max-h-40 overflow-auto rounded-md bg-surface-subtle p-2 font-mono text-meta whitespace-pre-wrap">
                  {p.smoke.outputTail}
                </pre>
              ) : null}
            </li>
          ))}
        </ol>
      </details>
    </section>
  );
}
