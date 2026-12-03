"use client";

import { SparklesIcon } from "lucide-react";
import { useId, type ReactNode } from "react";

import { alsoAdds, groupChanges } from "@/architect/changes";
import { ChangeList, ChangeRow } from "@/architect/proposal-block";
import { RelativeTime } from "@/components/display";
import { Button } from "@/components/ui/button";

import { decidedLabel, type AdaptationRow, type PendingAdaptation } from "../adaptation";
import { AgentMessage } from "./agent-message";
import type { AdaptationChoice } from "./use-gate-decision";

/** Longest piece of a checkpoint's details (an error, a reviewer's answer) the card shows. */
const DETAIL_MAX = 600;

function cut(value: string): string {
  return value.length <= DETAIL_MAX ? value : `${value.slice(0, DETAIL_MAX)}…`;
}

/** What the run saw at the checkpoint, as text: `error`, `last_answer`, the plan's `tasks`. */
function seen(details: Record<string, unknown>): { label: string; text: string }[] {
  const out: { label: string; text: string }[] = [];
  if (typeof details.error === "string") out.push({ label: "Error", text: details.error });
  if (typeof details.last_answer === "string") {
    out.push({ label: "Last answer", text: details.last_answer });
  }
  return out.filter((d) => d.text.trim() !== "");
}

/**
 * The Architect's proposal at a checkpoint, waiting for a decision (9.8, tech-stack → UI design
 * system → Runtime adaptation): the checkpoint as one fixed sentence, what the run saw, what the
 * Architect says it changed (sanitised Markdown) and its changes to tick. The buttons are the
 * dock's (`ApproveButton`, `RejectButton`), so this card and the dock make one decision. All of the
 * text in it came from a model, a repo or the run: it is shown as text.
 */
export function AdaptationCard({
  adaptation,
  choice,
  pending = false,
  actions,
}: {
  adaptation: PendingAdaptation;
  choice: AdaptationChoice | null;
  pending?: boolean;
  actions?: ReactNode;
}) {
  const headingId = useId();
  const details = seen(adaptation.details);
  const changes = choice?.changes ?? [];
  return (
    <section
      aria-labelledby={headingId}
      data-testid="adaptation-card"
      className="flex flex-col gap-3 rounded-lg border bg-surface-subtle p-4"
    >
      <div className="flex flex-wrap items-baseline gap-x-2">
        <SparklesIcon aria-hidden="true" className="size-4 self-center text-muted-foreground" />
        <h3 id={headingId} className="font-medium">
          The Architect proposes a change
        </h3>
        <span className="text-meta text-muted-foreground">
          {adaptation.changeClass === "params" ? "Parameter tweak" : "Structural change"}
        </span>
      </div>
      <p className="text-body">
        The run paused because <span data-testid="checkpoint-text">{adaptation.text}</span>.
      </p>
      {details.map((d) => (
        <div key={d.label} className="flex flex-col gap-1">
          <span className="text-meta text-muted-foreground">{d.label}</span>
          <p className="max-h-40 overflow-y-auto text-meta break-words whitespace-pre-wrap text-foreground-secondary">
            {cut(d.text)}
          </p>
        </div>
      ))}
      {adaptation.summary ? <AgentMessage text={adaptation.summary} /> : null}
      {changes.length === 0 ? (
        <p className="text-meta text-foreground-secondary">
          The proposal has no change to show. Reject it.
        </p>
      ) : (
        <ul className="flex flex-col gap-2" aria-label="Changes">
          {changes.map((change) => (
            <ChangeRow
              key={change.id}
              change={change}
              extra={alsoAdds(change, changes).filter((c) => !choice?.selected.has(c.id))}
              checked={choice?.selected.has(change.id) ?? false}
              disabled={pending || choice === null}
              onTick={(on) => choice?.toggle(change, on)}
            />
          ))}
        </ul>
      )}
      {choice?.blocked ? (
        <p role="status" className="text-meta text-status-failed">
          {choice.blocked}
        </p>
      ) : null}
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </section>
  );
}

/** "Accept all", "Accept 2 of 3" while some are unticked. */
export function acceptLabel(choice: AdaptationChoice | null): string {
  if (!choice || choice.opIndexes === null) return "Accept all";
  return `Accept ${choice.count} of ${choice.changes.length}`;
}

/**
 * The adaptations of a run as the monitor lists them (9.8): one card per checkpoint the run paused
 * at, in order, with what became of it. A proposal that waits is decided in the dock, so its
 * entry says so and offers "Review changes".
 */
export function AdaptationHistory({
  rows,
  revision,
  onReview,
}: {
  rows: AdaptationRow[];
  /** The revision of the workflow the run is on; shown once it is past the first. */
  revision?: number;
  /** Opens the decision for the proposal that waits; unset where there is none to open. */
  onReview?: () => void;
}) {
  const headingId = useId();
  if (rows.length === 0) return null;
  return (
    <section aria-labelledby={headingId} data-testid="adaptations" className="flex flex-col gap-2">
      <h2 id={headingId} className="text-section font-semibold">
        Adaptations
      </h2>
      {revision && revision > 1 ? (
        <p className="text-meta text-foreground-secondary" data-testid="spec-revision">
          The run is on revision {revision} of its workflow.
        </p>
      ) : null}
      <ul className="flex flex-col gap-2">
        {rows.map((row) => (
          <li
            key={row.key}
            data-testid="adaptation-row"
            data-state={row.state}
            className="flex flex-col gap-1 rounded-lg border bg-card p-3"
          >
            <div className="flex flex-wrap items-baseline gap-x-2">
              <SparklesIcon
                aria-hidden="true"
                className="size-4 self-center text-muted-foreground"
              />
              <span className="font-medium">
                {row.text.charAt(0).toUpperCase() + row.text.slice(1)}
              </span>
              {row.at ? (
                <RelativeTime iso={row.at} className="text-meta text-foreground-secondary" />
              ) : null}
            </div>
            <p className="text-meta text-foreground-secondary">
              {decidedLabel(row)}
              {row.revision ? ` · Revision ${row.revision}` : ""}
            </p>
            {row.ops.length > 0 && row.state !== "waiting" ? (
              <ChangeList changes={groupChanges(row.ops)} />
            ) : null}
            {row.state === "waiting" && onReview ? (
              <div>
                <Button type="button" variant="link" size="sm" onClick={onReview}>
                  Review changes
                </Button>
              </div>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
