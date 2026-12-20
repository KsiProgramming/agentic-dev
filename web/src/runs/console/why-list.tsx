"use client";

import { ChevronRightIcon, HistoryIcon } from "lucide-react";
import Link from "next/link";

import { EmptyState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";

import { hunkLines, refLabel, type HunkWhy } from "../why";

/**
 * A file's "Why" list (design-language.md → Why in a diff): one row per hunk with its lines, who
 * wrote it, the turn's note and "Open turn". It is the keyboard and screen-reader path to what
 * the markers in the diff say. Choosing a row reveals its hunk. `hunks` is `null` while the diff
 * has not drawn its hunks yet. A note is agent output, shown as text.
 */
export function WhyList({
  hunks,
  runId,
  selectedId,
  onReveal,
  onOpen,
  askHref,
  defaultOpen = false,
}: {
  hunks: HunkWhy[] | null;
  runId: string;
  selectedId?: string | null;
  onReveal: (hunk: HunkWhy) => void;
  onOpen: (hunk: HunkWhy) => void;
  /** Where "Ask about this" goes for a hunk (14.4); no link without it. */
  askHref?: (hunk: HunkWhy) => string;
  defaultOpen?: boolean;
}) {
  return (
    <Collapsible
      data-testid="why-list"
      defaultOpen={defaultOpen}
      className="group/why border-b bg-background"
    >
      <CollapsibleTrigger className="flex w-full items-center gap-2 px-4 py-1.5 text-left text-meta text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset">
        <ChevronRightIcon
          aria-hidden="true"
          className="size-3.5 shrink-0 opacity-60 group-data-[state=open]/why:rotate-90 motion-safe:transition-transform"
        />
        Why
        {hunks ? (
          <span className="text-caption tabular-nums">
            {hunks.length} {hunks.length === 1 ? "change" : "changes"}
          </span>
        ) : null}
      </CollapsibleTrigger>
      <CollapsibleContent>
        {hunks === null ? (
          <LoadingState rows={2} label="Reading the changes…" className="px-4 pb-3" />
        ) : hunks.length === 0 ? (
          <EmptyState
            icon={HistoryIcon}
            message="No change in this file has a recorded writer."
            className="py-4"
          />
        ) : (
          <ul className="flex max-h-48 flex-col divide-y divide-divider overflow-y-auto border-t">
            {hunks.map((hunk) => (
              <li
                key={hunk.id}
                data-testid="why-row"
                className={cn(
                  "flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-1.5",
                  selectedId === hunk.id && "bg-surface-subtle",
                )}
              >
                <button
                  type="button"
                  onClick={() => onReveal(hunk)}
                  className="flex min-w-0 flex-1 basis-60 flex-col rounded-sm text-left outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
                >
                  <span className="flex flex-wrap items-center gap-x-2 text-meta">
                    <span className="text-foreground-secondary">{hunkLines(hunk)}</span>
                    <span
                      className={cn(
                        "text-foreground",
                        hunk.last.kind === "call" && !hunk.last.runId && "font-mono",
                      )}
                    >
                      {refLabel(hunk.last, runId)}
                    </span>
                    {hunk.touching.length + hunk.more > 0 ? (
                      <span className="text-caption text-muted-foreground">
                        {hunk.touching.length + hunk.more + 1} turns
                      </span>
                    ) : null}
                  </span>
                  {hunk.last.note ? (
                    <span className="truncate text-meta text-foreground-secondary">
                      {hunk.last.note}
                    </span>
                  ) : null}
                </button>
                <Button type="button" size="sm" variant="outline" onClick={() => onOpen(hunk)}>
                  Open turn
                </Button>
                {askHref ? (
                  <Button asChild size="sm" variant="ghost">
                    <Link href={askHref(hunk)}>Ask about this</Link>
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}
