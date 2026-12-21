import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { components } from "@/api/schema";

import type { WorkflowSpec } from "../graph/spec-graph";
import { runEvent } from "../testing";
import { buildTimeline } from "../timeline";
import { stepEntries, stepRows } from "./step-entries";
import { StepInput } from "./step-input";

const SPEC: WorkflowSpec = {
  spec_version: "0",
  id: "wf",
  name: "Workflow",
  root: { type: "agent", id: "w", role: "Writer", instructions: "Go." },
};

type Parameters = components["schemas"]["RunTemplateParameters"];

function inputFor(templateParameters: Parameters | null, first = true) {
  const events = [{ ...runEvent(1, "node_started"), node_id: "w" }];
  const [row] = stepRows(stepEntries(buildTimeline(events).steps));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <StepInput
        runId="run-1"
        row={row!}
        spec={SPEC}
        runInput="Cover the API."
        first={first}
        runContext={{
          repoUrl: null,
          request: "Cover the API.",
          issue: null,
          templateParameters,
        }}
      />
    </QueryClientProvider>,
  );
}

describe("Input tab: template parameters", () => {
  it("lists title and value as text, a list as JSON, with the template version", () => {
    const { container } = inputFor({
      template_version: 3,
      values: [
        { key: "focus", title: "Focus", value: "<b>security</b>" },
        { key: "depth", title: "Depth", value: 4 },
        { key: "strict", title: "Strict", value: true },
        { key: "paths", title: "Paths", value: ["src", "docs"] },
      ],
    });
    const block = screen.getByTestId("run-template-parameters");
    expect(
      within(block).getByRole("heading", { name: "Template parameters (template version 3)" }),
    ).toBeTruthy();
    expect(within(block).getByText("Focus")).toBeTruthy();
    expect(within(block).getByText("<b>security</b>")).toBeTruthy();
    expect(container.querySelector("b")).toBeNull();
    expect(within(block).getByText("4")).toBeTruthy();
    expect(within(block).getByText("Yes")).toBeTruthy();
    expect(block.textContent).toContain("docs");
    expect(within(block).getByText("Paths")).toBeTruthy();
  });

  it.each([
    ["a run without template parameters", null, true],
    ["a step after the first", { template_version: 1, values: [] }, false],
  ])("shows nothing for %s", (_name, parameters, first) => {
    inputFor(parameters, first);
    expect(screen.queryByTestId("run-template-parameters")).toBeNull();
  });
});
