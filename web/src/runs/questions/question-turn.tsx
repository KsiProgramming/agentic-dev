"use client";

import { SquareIcon } from "lucide-react";
import Link from "next/link";

import { Duration, Money, TokenCount, TruncatedPath } from "@/components/display";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { AgentMessage } from "@/runs/console/agent-message";

import type { RunQuestion } from "./api";
import { isLive } from "./api";
import { linkCitations, turnHref, type QuestionTurn } from "./citations";

const FAILURE: Record<NonNullable<RunQuestion["failure"]>, string> = {
  provider_failed: "The provider failed before it could answer. Ask again.",
  timed_out: "It took longer than 3 minutes and was stopped.",
  cancelled: "Stopped before it answered.",
  tool_limit: "It looked at the record more than 20 times without an answer, so it was stopped.",
  run_not_found: "This run is no longer there.",
  internal_error: "Something went wrong on our side. Ask again.",
  worker_lost: "The worker handling the question was lost. Ask again.",
};

function TurnList({ label, turns }: { label: string; turns: QuestionTurn[] }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-meta">
      <span className="text-muted-foreground">{label}</span>
      <ul className="flex flex-wrap gap-x-3 gap-y-1">
        {turns.map((t) => (
          <li key={t.seq}>
            <Link
              href={turnHref(t)}
              className="rounded-sm underline underline-offset-4 outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              turn {t.seq}
            </Link>{" "}
            <span className="font-mono text-foreground-secondary">{t.step}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** One question and what came back: the question (with the lines it is about), then a live line
 * while it works, or its answer with the turns it used, or why it failed. The answer is the
 * model's text, shown as sanitised Markdown; only turns a tool returned become links. */
export function QuestionTurnView({
  question,
  elapsedMs,
  onStop,
  stopping,
}: {
  question: RunQuestion;
  /** Time since the question started, while it is live. */
  elapsedMs: number;
  onStop: () => void;
  stopping: boolean;
}) {
  const live = isLive(question);
  const usage = question.usage;
  return (
    <li data-testid="run-question" className="flex flex-col gap-3">
      <div className="flex flex-col gap-1 self-end rounded-lg bg-surface-subtle px-3 py-2 sm:max-w-[85%]">
        {question.anchor ? (
          <span className="flex min-w-0 items-center gap-1 text-caption text-foreground-secondary">
            <TruncatedPath path={question.anchor.path} focusable={false} />
            <span className="tabular-nums">
              lines {question.anchor.start_line}–{question.anchor.end_line}
            </span>
          </span>
        ) : null}
        <p className="text-body break-words whitespace-pre-wrap">{question.question}</p>
      </div>

      {live ? (
        <div role="status" className="flex items-center gap-3 text-meta text-foreground-secondary">
          <span>{question.cancel_requested ? "Stopping…" : "Reading the run…"}</span>
          <Duration ms={elapsedMs} />
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={stopping || question.cancel_requested}
            onClick={onStop}
          >
            <SquareIcon aria-hidden="true" data-icon="inline-start" />
            Stop
          </Button>
        </div>
      ) : question.status === "failed" ? (
        <Alert variant="destructive">
          <AlertDescription>
            {FAILURE[question.failure ?? "internal_error"] ?? FAILURE.internal_error}
          </AlertDescription>
        </Alert>
      ) : (
        <div className="flex flex-col gap-3">
          <AgentMessage text={linkCitations(question.answer ?? "", question.citations)} />
          {question.citations.length > 0 ? (
            <TurnList label="Turns used" turns={question.citations} />
          ) : question.turns_read.length > 0 ? (
            <TurnList label="Turns read" turns={question.turns_read} />
          ) : null}
          {question.dropped_citations > 0 ? (
            <p className="text-caption text-muted-foreground">
              {question.dropped_citations === 1
                ? "1 turn the answer names was not among those the agent read, so it is not linked."
                : `${question.dropped_citations} turns the answer names were not among those the agent read, so they are not linked.`}
            </p>
          ) : null}
          {usage ? (
            <p className="flex flex-wrap items-center gap-x-3 text-caption text-foreground-secondary">
              <Money usd={usage.estimated_usd} focusable={false} />
              {!usage.cost_complete ? <span>cost incomplete</span> : null}
              <TokenCount
                value={usage.input_tokens + usage.output_tokens}
                label="tokens"
                focusable={false}
              />
              <span>Billed to the workspace, not to the run</span>
            </p>
          ) : null}
        </div>
      )}
    </li>
  );
}
