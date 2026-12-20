"use client";

import { MessageCircleQuestionIcon } from "lucide-react";

import { useQuestionSpend } from "@/api/queries";
import { Money, StatStrip, StatTile } from "@/components/display";
import { ErrorState, LoadingState } from "@/components/states";
import { displayLocale, numberFormat } from "@/lib/locale";
import { useWorkspaceId } from "@/workspace";

import { ConnectionCard } from "./connection-card";

const PURPOSE =
  "What asking a run why costs. Questions are never part of a run's own cost, and a run's budget does not apply to them.";

interface Figures {
  questions: number;
  cost_usd: number;
  unpriced: number;
}

function Cost({ figures }: { figures: Figures }) {
  return (
    <>
      {figures.unpriced > 0 ? "≥ " : null}
      <Money usd={figures.cost_usd} />
    </>
  );
}

function Tile({ label, figures }: { label: string; figures: Figures }) {
  const count = numberFormat().format(figures.questions);
  return (
    <StatTile
      label={label}
      value={<Cost figures={figures} />}
      secondary={`${count} ${figures.questions === 1 ? "question" : "questions"}`}
    />
  );
}

/** Settings › Limits and budgets: what the workspace's run questions cost. */
export function QuestionSpendCard({
  baseUrl,
  workspaceId: givenWorkspaceId,
}: {
  baseUrl?: string;
  workspaceId?: string;
}) {
  const workspaceId = useWorkspaceId(givenWorkspaceId);
  const spend = useQuestionSpend({ workspaceId, timeZone: displayLocale().timeZone, baseUrl });

  return (
    <ConnectionCard
      icon={MessageCircleQuestionIcon}
      title="Run questions"
      purpose={PURPOSE}
      testId="question-spend-card"
    >
      {spend.isPending ? (
        <LoadingState rows={2} label="Loading the question spend…" />
      ) : spend.isError ? (
        <ErrorState message={spend.error.message} onRetry={() => void spend.refetch()} />
      ) : (
        <div className="space-y-2">
          <StatStrip columns={2}>
            <Tile label="This month" figures={spend.data.this_month} />
            <Tile label="All time" figures={spend.data.all_time} />
          </StatStrip>
          {spend.data.this_month.unpriced + spend.data.all_time.unpriced > 0 ? (
            <p className="text-meta text-foreground-secondary">
              Some usage has no price, so these costs are lower bounds. Add a price in Model
              pricing.
            </p>
          ) : null}
        </div>
      )}
    </ConnectionCard>
  );
}
