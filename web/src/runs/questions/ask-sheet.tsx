"use client";

import { MessagesSquareIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { messageOf } from "@/api/errors";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { LG_UP, useMediaQuery } from "@/lib/use-media-query";
import { useNow } from "@/runs/use-now";

import {
  isLive,
  useAskRun,
  useCancelQuestion,
  useRunQuestions,
  type QuestionAnchor,
  type QuestionCreate,
} from "./api";
import { QuestionComposer } from "./composer";
import { QuestionTurnView } from "./question-turn";

/** What a question about a hunk starts with. */
export function anchorQuestion(step: string | null, anchor: QuestionAnchor): string {
  const lines =
    anchor.start_line === anchor.end_line
      ? `line ${anchor.start_line}`
      : `lines ${anchor.start_line}–${anchor.end_line}`;
  return `Why did ${step ?? "the agent"} change ${lines} of ${anchor.path}?`;
}

/**
 * "Ask about this run" (14.4): the run's conversation with a read-only agent that answers from the
 * run's record. A right sheet from 1024 px, a bottom sheet below. Answers link to the turns they
 * used (`?turn=<seq>` on the Activity tab). The questions' cost is the workspace's, not the run's.
 */
export function RunQuestionsSheet({
  runId,
  workspaceId,
  open,
  onOpenChange,
  anchor: initialAnchor = null,
  initialText = "",
  baseUrl,
}: {
  runId: string;
  workspaceId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  anchor?: QuestionAnchor | null;
  initialText?: string;
  baseUrl?: string;
}) {
  const wide = useMediaQuery(LG_UP);
  const questions = useRunQuestions(runId, { enabled: open, baseUrl });
  const ask = useAskRun(runId, baseUrl);
  const stop = useCancelQuestion(runId, baseUrl);
  // The anchor the person removed or already used; a new anchor from outside shows again.
  const [dropped, setDropped] = useState<QuestionAnchor | null>(null);
  const anchor = dropped === initialAnchor ? null : initialAnchor;
  const [error, setError] = useState<string | null>(null);
  const items = questions.data ?? [];
  const live = items.some(isLive);
  const now = useNow(1000, live);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [items.length, live]);

  async function send(body: QuestionCreate): Promise<boolean> {
    setError(null);
    try {
      await ask.mutateAsync(body);
      setDropped(initialAnchor);
      return true;
    } catch (err) {
      setError(messageOf((err as { body?: unknown }).body) ?? (err as Error).message);
      return false;
    }
  }

  let body;
  if (questions.isPending) {
    body = <LoadingState rows={3} label="Loading the questions…" className="p-4" />;
  } else if (questions.isError) {
    body = (
      <ErrorState
        message={questions.error.message}
        onRetry={() => void questions.refetch()}
        className="p-4"
      />
    );
  } else if (items.length === 0) {
    body = (
      <EmptyState
        icon={MessagesSquareIcon}
        message="Ask why a step did what it did."
        description="Answers come from the run's record, with links to the turns they used."
        className="p-4"
      />
    );
  } else {
    body = (
      <ol className="flex flex-col gap-6 p-4">
        {items.map((q) => (
          <QuestionTurnView
            key={q.id}
            question={q}
            elapsedMs={Math.max(0, now - Date.parse(q.started_at ?? q.created_at))}
            onStop={() => stop.mutate(q.id)}
            stopping={stop.isPending}
          />
        ))}
      </ol>
    );
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side={wide ? "right" : "bottom"}
        data-testid="ask-run"
        className="gap-0 data-[side=bottom]:h-svh data-[side=right]:w-[min(560px,92vw)]! data-[side=right]:max-w-none!"
      >
        <SheetHeader>
          <SheetTitle>Ask about this run</SheetTitle>
          <SheetDescription>
            A read-only agent reads the run&apos;s record. It cannot change anything.
          </SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-y-auto">
          {body}
          <div ref={end} />
        </div>
        <QuestionComposer
          workspaceId={workspaceId}
          first={questions.isSuccess && items.length === 0}
          anchor={anchor}
          onClearAnchor={() => setDropped(initialAnchor)}
          initialText={initialText}
          busy={ask.isPending || live}
          error={error}
          onSend={send}
          baseUrl={baseUrl}
        />
      </SheetContent>
    </Sheet>
  );
}
