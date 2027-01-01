import { dateFormat, numberFormat } from "@/lib/locale";
import { formatUsd } from "@/runs/cost";

import type { EvalFigures, EvalKind, EvalVersion } from "./api";

/** The page of a workflow or a built-in template. */
export function evalHref(kind: EvalKind, id: string): string {
  return `/evals/${kind === "workflow" ? "workflows" : "templates"}/${encodeURIComponent(id)}`;
}

/** What names a version: its number, or a built-in template's recording date and time. */
export function versionName(version: Pick<EvalVersion, "version" | "evaluated_at">): string {
  return version.version != null
    ? `Version ${version.version}`
    : dateFormat({ dateStyle: "medium", timeStyle: "short" }).format(
        Date.parse(version.evaluated_at),
      );
}

/** The change of a score from the version before, in points of a hundred ("+5 pts"). */
export function formatScoreChange(change: number): string {
  const points = Math.round(change * 100);
  if (points === 0) return "No change";
  return `${numberFormat({ signDisplay: "exceptZero" }).format(points)} pts`;
}

/** The change of a cost from the version before ("+$0.0012"). */
export function formatCostChange(change: number): string {
  // Below a millionth of a dollar is the float's noise, not a change.
  if (Math.abs(change) < 1e-6) return "No change";
  return `${change > 0 ? "+" : "−"}${formatUsd(Math.abs(change))}`;
}

/** Why a cost per passing case is missing or partial, or null when it is complete. */
export function costCaveat(figures: EvalFigures): string | null {
  if (figures.cost_per_passing_case === null) {
    return figures.passing === 0 ? "No case passed" : "No run has a price";
  }
  return figures.cost_partial ? "Some run had no price, so this is a lower bound" : null;
}
