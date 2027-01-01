"use client";

import { Money, Percent } from "@/components/display";

import type { EvalFigures } from "./api";
import { costCaveat } from "./format";

/** A score, or "—" when none could be made: never 0. */
export function Score({ value, testId }: { value: number | null; testId?: string }) {
  return value === null ? (
    <span data-testid={testId}>—</span>
  ) : (
    <Percent value={value} data-testid={testId} />
  );
}

export function CostPerPassingCase({
  figures,
  focusable = true,
  testId,
}: {
  figures: EvalFigures;
  focusable?: boolean;
  testId?: string;
}) {
  return (
    <Money
      usd={figures.cost_per_passing_case}
      atLeast={figures.cost_partial}
      caveat={costCaveat(figures)}
      focusable={focusable}
      data-testid={testId}
    />
  );
}
