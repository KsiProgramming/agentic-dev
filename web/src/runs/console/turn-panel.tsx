"use client";

import { ArrowLeftIcon, ExternalLinkIcon, FileQuestionIcon, XIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useRef } from "react";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";

import { buildTimeline } from "../timeline";
import type { RunEvent } from "../types";
import { useRunTurn } from "../use-run-turn";
import { hasTurn, id8, refLabel, type HunkWhy, type WhyRef } from "../why";
import { AgentMessage } from "./agent-message";
import { HighlightedCall } from "./tool-calls";
import { agentTurns, workStart } from "./work-blocks";
import { WorkBlock } from "./work-block";

/** Why no agent turn is behind lines of these kinds. */
const NO_TURN: Record<Exclude<WhyRef["kind"], "call">, string> = {
  gate_edit: "An approver edited these lines at a gate, after the agent wrote the file.",
  merge: "The integration merge produced these lines, combining the work of several tasks.",
  unrecorded: "The run's log holds no write that explains these lines.",
};

const keyOf = (r: WhyRef) => `${r.runId ?? ""}|${r.kind}|${r.seq ?? ""}|${r.pass ?? ""}`;

/**
 * The turn behind a hunk, inside the review sheet (14.2): the turn that wrote it (its work block
 * with the call marked, then its answer, as the console shows them) and, when more than one turn
 * touched the hunk, each of them, newest first. Agent text is shown as text. It is fed by
 * `GET /runs/{id}/turns/{seq}`, so it works where there is no event stream. `onBack` returns to
 * the diff (below 1024 px the panel replaces it); `onClose` closes it.
 */
export function TurnPanel({
  runId,
  hunk,
  selected,
  onSelect,
  onBack,
  onClose,
  askHref,
  baseUrl,
}: {
  runId: string;
  hunk: HunkWhy;
  selected: WhyRef;
  onSelect: (ref: WhyRef) => void;
  onBack?: () => void;
  onClose: () => void;
  /** Where "Ask about this" goes (14.4); no link without it. */
  askHref?: string;
  baseUrl?: string;
}) {
  const refs = [hunk.last, ...hunk.touching];
  const owner = selected.runId ?? runId;
  const turn = useRunTurn(owner, hasTurn(selected) ? selected.seq : null, { baseUrl });
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), [selected]);

  return (
    <section
      aria-label="The turn behind these lines"
      data-testid="turn-panel"
      className="flex min-h-0 min-w-0 flex-1 flex-col"
    >
      <div className="flex flex-wrap items-center gap-2 border-b px-4 py-2">
        {onBack ? (
          <Button type="button" variant="ghost" size="sm" onClick={onBack}>
            <ArrowLeftIcon aria-hidden="true" data-icon="inline-start" />
            Back to the diff
          </Button>
        ) : null}
        <h3 ref={heading} tabIndex={-1} className="min-w-0 text-section font-semibold outline-none">
          {selected.kind === "call" && !selected.runId ? (
            <>
              Turn of <span className="font-mono">{selected.step}</span>
            </>
          ) : (
            refLabel(selected, runId)
          )}
        </h3>
        {hasTurn(selected) && selected.step ? (
          <Button asChild variant="link" size="sm">
            <Link
              href={`/runs/${owner}?step=${encodeURIComponent(selected.step)}&tab=activity`}
              target="_blank"
            >
              Open in console
              <ExternalLinkIcon aria-hidden="true" data-icon="inline-end" />
            </Link>
          </Button>
        ) : null}
        {askHref ? (
          <Button asChild variant="link" size="sm">
            <Link href={askHref}>Ask about this</Link>
          </Button>
        ) : null}
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className="ml-auto"
          aria-label="Close the turn"
          onClick={onClose}
        >
          <XIcon aria-hidden="true" />
        </Button>
      </div>

      {refs.length > 1 ? (
        <nav
          aria-label="Turns that touched these lines"
          className="flex flex-wrap gap-1 border-b px-4 py-2"
        >
          {refs.map((ref, i) => {
            const current = keyOf(ref) === keyOf(selected);
            return (
              <Button
                key={keyOf(ref)}
                type="button"
                size="sm"
                variant={current ? "default" : "outline"}
                aria-current={current ? "true" : undefined}
                onClick={() => onSelect(ref)}
              >
                {i === 0 ? "Latest · " : ""}
                {ref.kind === "call" && !ref.runId ? (
                  <span className="font-mono">{ref.step}</span>
                ) : (
                  refLabel(ref, runId)
                )}
              </Button>
            );
          })}
          {hunk.more > 0 ? (
            <span className="self-center text-caption text-muted-foreground">
              and {hunk.more} more
            </span>
          ) : null}
        </nav>
      ) : null}

      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
        {!hasTurn(selected) ? (
          <EmptyState
            icon={FileQuestionIcon}
            message="No agent turn wrote these lines."
            description={NO_TURN[selected.kind as keyof typeof NO_TURN]}
          />
        ) : turn.isPending ? (
          <LoadingState rows={4} label="Loading the turn…" />
        ) : turn.isError ? (
          <ErrorState message={turn.error.message} onRetry={() => void turn.refetch()} />
        ) : (
          <TurnBody
            events={turn.data.events}
            step={turn.data.step}
            callId={selected.callId}
            note={selected.note}
            from={selected.runId && selected.runId !== runId ? id8(selected.runId) : null}
          />
        )}
      </div>
    </section>
  );
}

function TurnBody({
  events,
  step,
  callId,
  note,
  from,
}: {
  events: RunEvent[];
  step: string;
  callId: string | null;
  note: string | null;
  from: string | null;
}) {
  const turns = useMemo(() => {
    const first = events[0];
    // The step is built from its events, so it needs the start the turn begins after.
    const started: RunEvent | null = first
      ? { ...first, seq: 0, type: "node_started", node_id: step, payload: {} }
      : null;
    const timeline = buildTimeline(started ? [started, ...events] : events);
    const built = timeline.steps.find((s) => s.id === step) ?? timeline.steps[0];
    return built ? { step: built, turns: agentTurns(built) } : null;
  }, [events, step]);
  const marked = useRef<HTMLDivElement>(null);
  useEffect(() => {
    marked.current?.querySelector("[data-highlighted]")?.scrollIntoView?.({ block: "center" });
  }, [turns]);

  if (!turns || turns.turns.length === 0) {
    return <p className="text-meta text-foreground-secondary">This turn left no events.</p>;
  }
  return (
    <div ref={marked} className="flex min-w-0 flex-col gap-3" data-testid="turn-body">
      {from ? (
        <p className="text-meta text-foreground-secondary">
          Written in run <span className="font-mono">{from}</span>, before this run started from it.
        </p>
      ) : null}
      {note ? (
        <p className="text-meta text-foreground-secondary">
          Note: <span className="text-foreground">{note}</span>
        </p>
      ) : null}
      <HighlightedCall.Provider value={callId}>
        {turns.turns.map((turn, i) => (
          <div key={turn.key} className="flex min-w-0 flex-col gap-3">
            {turn.work.length > 0 ? (
              <WorkBlock
                turn={turn}
                startedAt={workStart(turns.step, turn, i)}
                live={false}
                defaultOpen
              />
            ) : null}
            {turn.answer?.text.trim() ? <AgentMessage text={turn.answer.text} /> : null}
          </div>
        ))}
      </HighlightedCall.Provider>
    </div>
  );
}
