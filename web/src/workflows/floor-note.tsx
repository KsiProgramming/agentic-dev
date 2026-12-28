"use client";

import { useCases, type GoldenCase } from "./evaluation-api";

const WITHOUT = "only the fixed checks are compared, and a thinner answer can pass";

/** How many cases set a judge floor, in words. A sealed case does not say whether it sets one,
 * so only the others are counted. */
export function judgeFloorText(cases: GoldenCase[]): string | null {
  if (cases.length === 0) return null;
  const open = cases.filter((c) => !c.sealed);
  const floors = open.filter((c) => (c.definition as { min_judge?: unknown })?.min_judge != null);
  const sealed = open.length < cases.length;
  if (open.length === 0) {
    return `Sealed cases do not show whether they set a judge floor (min_judge). Without one, ${WITHOUT}.`;
  }
  const kind = sealed ? "open case" : "case";
  const uncounted = sealed ? " Sealed cases are not counted." : "";
  if (floors.length === 0) {
    return `No ${kind} sets a judge floor (min_judge). Without one, ${WITHOUT}.${uncounted}`;
  }
  const count = `${floors.length} of ${open.length} ${kind}${open.length === 1 ? "" : "s"} ${
    floors.length === 1 ? "sets" : "set"
  } a judge floor (min_judge).`;
  const rest = floors.length < open.length ? ` For the others ${WITHOUT}.` : "";
  return `${count}${rest}${uncounted}`;
}

/** {@link judgeFloorText} of a workflow's cases. It informs, so it blocks and colours nothing. */
export function JudgeFloorNote({
  workspaceId,
  workflowId,
}: {
  workspaceId: string;
  workflowId: string;
}) {
  const cases = useCases(workspaceId, workflowId);
  const text = cases.data ? judgeFloorText(cases.data.items) : null;
  return text ? (
    <p data-testid="judge-floor-note" className="text-meta text-foreground-secondary">
      {text}
    </p>
  ) : null;
}
