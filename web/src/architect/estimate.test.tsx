import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { StatStrip } from "@/components/display";
import { formatDuration } from "@/runs/summaries";
import { formatUsd } from "@/runs/cost";

import {
  basisText,
  costDelta,
  CostRange,
  EstimateBasis,
  EstimateDelta,
  estimateTiles,
  TimeRange,
  type DraftEstimate,
} from "./estimate";

function estimate(over: Partial<DraftEstimate> = {}): DraftEstimate {
  return {
    agents: { min: 2, max: 5 },
    cost_usd: { low: 0.4, high: 0.9 },
    active_ms: { low: 60_000, high: 180_000 },
    basis: "past_runs",
    runs_used: 7,
    based_on: "generate-docs",
    unpriced_nodes: [],
    estimator_version: 1,
    ...over,
  };
}

test("a range is two figures from the display components, in the display locale", () => {
  const { container } = render(
    <>
      <CostRange estimate={estimate()} />
      <TimeRange estimate={estimate()} />
    </>,
  );

  expect(container.textContent).toContain(`${formatUsd(0.4)} – ${formatUsd(0.9)}`);
  expect(container.textContent).toContain(`${formatDuration(60_000)} – ${formatDuration(180_000)}`);
});

test("a range with no width is one figure", () => {
  const { container } = render(
    <CostRange estimate={estimate({ cost_usd: { low: 0.4, high: 0.4 } })} />,
  );

  expect(container.textContent).toBe(formatUsd(0.4));
});

test("a cost that could not be fully priced says at least", () => {
  const { container } = render(<CostRange estimate={estimate({ unpriced_nodes: ["b"] })} />);

  expect(container.textContent).toMatch(/^At least /);
});

test("the two tiles are children of the strip, with what the time counts", () => {
  render(<StatStrip columns={2}>{estimateTiles(estimate())}</StatStrip>);

  expect(screen.getByText("Estimated cost")).toBeDefined();
  expect(screen.getByText("Estimated time")).toBeDefined();
  expect(screen.getByText("Per run")).toBeDefined();
  expect(screen.getByText("Active time, 2–5 agents")).toBeDefined();
});

test("an unpriced estimate is a lower bound in its tile too", () => {
  render(
    <StatStrip columns={2}>
      {estimateTiles(estimate({ unpriced_nodes: ["b"], agents: { min: 1, max: 1 } }))}
    </StatStrip>,
  );

  expect(screen.getByText("Per run, a lower bound")).toBeDefined();
  expect(screen.getByText("Active time, 1 agent")).toBeDefined();
});

test("the basis says where each kind of estimate comes from", () => {
  expect(basisText(estimate(), "Generate docs")).toBe("From 7 past runs of Generate docs.");
  expect(basisText(estimate({ runs_used: 1 }))).toBe("From 1 past run of generate-docs.");
  expect(basisText(estimate({ basis: "mixed" }), "Generate docs")).toBe(
    "From 7 past runs of Generate docs for the steps they ran, and from list prices for the rest.",
  );
  expect(basisText(estimate({ basis: "list_prices", runs_used: 0, based_on: null }))).toBe(
    "From list prices and the repo profile: no past runs yet.",
  );
});

test("the basis names the steps it could not price", () => {
  render(
    <EstimateBasis
      estimate={estimate({ basis: "list_prices", unpriced_nodes: ["scan", "write"] })}
    />,
  );

  expect(screen.getByTestId("estimate-basis").textContent).toContain(
    "scan, write could not be priced, so the cost is a lower bound.",
  );
});

test("the delta is the change of the middle of the range, with its sign", () => {
  const before = estimate({ cost_usd: { low: 0.2, high: 0.4 } });
  const after = estimate({ cost_usd: { low: 0.4, high: 0.9 } });

  expect(costDelta(before, after)).toBeCloseTo(0.35);
  expect(costDelta(after, before)).toBeCloseTo(-0.35);
});

test("a proposal says what it costs and what it adds", () => {
  const before = estimate({ cost_usd: { low: 0.2, high: 0.4 } });
  render(<EstimateDelta after={estimate()} before={before} />);

  const line = screen.getByTestId("proposal-estimate").textContent ?? "";
  expect(line).toContain(`About ${formatUsd(0.4)} – ${formatUsd(0.9)} per run`);
  expect(screen.getByTestId("estimate-delta").textContent).toBe(`+${formatUsd(0.35)}`);
});

test("a cheaper proposal has a minus, and a change too small to matter has none", () => {
  const { rerender } = render(
    <EstimateDelta
      after={estimate({ cost_usd: { low: 0.1, high: 0.2 } })}
      before={estimate({ cost_usd: { low: 0.4, high: 0.6 } })}
    />,
  );
  expect(screen.getByTestId("estimate-delta").textContent).toBe(`−${formatUsd(0.35)}`);

  rerender(<EstimateDelta after={estimate()} before={estimate()} />);
  expect(screen.queryByTestId("estimate-delta")).toBeNull();

  rerender(<EstimateDelta after={estimate()} before={null} />);
  expect(screen.queryByTestId("estimate-delta")).toBeNull();
  expect(screen.getByTestId("proposal-estimate")).toBeDefined();
});
