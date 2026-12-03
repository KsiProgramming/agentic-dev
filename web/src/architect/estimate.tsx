import type { ReactNode } from "react";

import { Duration, Money, StatTile } from "@/components/display";

import type { Draft } from "./api";

/** The platform's estimate of a valid draft (`Estimate`): agents, cost and active time per run. */
export type DraftEstimate = NonNullable<Draft["estimate"]>;

/** Whether the cost is a lower bound: a node with no known price is not in it. */
export function isLowerBound(estimate: DraftEstimate): boolean {
  return (estimate.unpriced_nodes ?? []).length > 0;
}

function Range({ low, high, children }: { low: number; high: number; children: ReactNode[] }) {
  // One figure when the range has no width, so "$0.40 – $0.40" never shows.
  return low === high ? (
    <>{children[0]}</>
  ) : (
    <>
      {children[0]} – {children[1]}
    </>
  );
}

/** What one run costs, as a range: "at least" when a step could not be priced. */
export function CostRange({ estimate }: { estimate: DraftEstimate }) {
  const { low, high } = estimate.cost_usd;
  return (
    <span>
      {isLowerBound(estimate) ? "At least " : null}
      <Range low={low} high={high}>
        {[<Money key="low" usd={low} />, <Money key="high" usd={high} />]}
      </Range>
    </span>
  );
}

/** How long one run is active, as a range. Waiting at a gate is never in it. */
export function TimeRange({ estimate }: { estimate: DraftEstimate }) {
  const { low, high } = estimate.active_ms;
  return (
    <Range low={low} high={high}>
      {[<Duration key="low" ms={low} />, <Duration key="high" ms={high} />]}
    </Range>
  );
}

/** The two tiles a draft's `StatStrip` gains: Estimated cost and Estimated time. Returned as a
 * list so they are children of the strip itself. */
export function estimateTiles(estimate: DraftEstimate): ReactNode[] {
  const agents = estimate.agents;
  return [
    <StatTile
      key="estimated-cost"
      label="Estimated cost"
      wrap
      value={<CostRange estimate={estimate} />}
      secondary={isLowerBound(estimate) ? "Per run, a lower bound" : "Per run"}
    />,
    <StatTile
      key="estimated-time"
      label="Estimated time"
      wrap
      value={<TimeRange estimate={estimate} />}
      secondary={
        agents.min === agents.max
          ? `Active time, ${agents.max} ${agents.max === 1 ? "agent" : "agents"}`
          : `Active time, ${agents.min}–${agents.max} agents`
      }
    />,
  ];
}

function runs(n: number): string {
  return `${n} past ${n === 1 ? "run" : "runs"}`;
}

/** What the estimate rests on, in one sentence (principle 6: every figure says where it is from).
 * `source` names the template or workflow whose runs it read. */
export function basisText(estimate: DraftEstimate, source?: string | null): string {
  const of = source ?? estimate.based_on;
  const named = of ? ` of ${of}` : "";
  const unpricedNodes = estimate.unpriced_nodes ?? [];
  const unpriced =
    unpricedNodes.length > 0
      ? ` ${unpricedNodes.join(", ")} could not be priced, so the cost is a lower bound.`
      : "";
  switch (estimate.basis) {
    case "past_runs":
      return `From ${runs(estimate.runs_used)}${named}.${unpriced}`;
    case "mixed":
      return `From ${runs(estimate.runs_used)}${named} for the steps they ran, and from list prices for the rest.${unpriced}`;
    case "list_prices":
      return `From list prices and the repo profile: no past runs yet.${unpriced}`;
  }
}

/** The estimate's basis as a line under a strip. */
export function EstimateBasis({
  estimate,
  source,
}: {
  estimate: DraftEstimate;
  source?: string | null;
}) {
  return (
    <p data-testid="estimate-basis" className="text-meta text-foreground-secondary">
      {basisText(estimate, source)}
    </p>
  );
}

/** The sign and size of a change in the cost of a run, from the middle of each range. */
export function costDelta(before: DraftEstimate, after: DraftEstimate): number {
  const middle = (e: DraftEstimate) => (e.cost_usd.low + e.cost_usd.high) / 2;
  return middle(after) - middle(before);
}

/** What a proposal does to the estimate: the cost after the change and its difference from now
 * ("About $0.40 – $0.90 per run, +$0.20"). With no estimate of the workflow as it stands, only
 * the figure. */
export function EstimateDelta({
  after,
  before,
}: {
  after: DraftEstimate;
  before?: DraftEstimate | null;
}) {
  const delta = before ? costDelta(before, after) : null;
  // Under a tenth of a cent a difference is noise, and "+$0.00" would read as exact.
  const shown = delta !== null && Math.abs(delta) >= 0.001 ? delta : null;
  return (
    <p data-testid="proposal-estimate" className="text-meta text-foreground-secondary">
      About <CostRange estimate={after} /> per run
      {shown !== null ? (
        <>
          ,{" "}
          <span data-testid="estimate-delta">
            {shown > 0 ? "+" : "−"}
            <Money usd={Math.abs(shown)} />
          </span>
        </>
      ) : null}
      .
    </p>
  );
}
