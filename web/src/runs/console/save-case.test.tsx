import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { SaveCaseButton } from "./save-case";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

afterEach(() => vi.unstubAllGlobals());

const WS = `workspace_id=${DEFAULT_WORKSPACE_ID}`;

const PROPOSAL = {
  case: {
    id: "run-1a2b3c4d",
    input: "Document the API",
    repo: "https://github.com/acme/shop",
    sha: "a".repeat(40),
    expect: { ends: "review" },
    usual: { tool_calls: 7, cost_usd: 0.5, seconds: 60 },
    budget_usd: 1.5,
    timeout_s: 600,
  },
  found_files: ["docs/api.md", "docs/other.md"],
  found_findings: [{ path: "app.py", line: 3, categories: ["security"], min_severity: "high" }],
};

test("nothing the run produced is expected unless it is ticked", async () => {
  const fetch = stubApi({
    [`POST /workflows/flow/cases/from-run?${WS}`]: () => json(200, PROPOSAL),
    [`POST /workflows/flow/cases?${WS}`]: () => json(201, { id: "run-1a2b3c4d" }),
  });
  renderWithQueries(
    <SaveCaseButton
      workspaceId={DEFAULT_WORKSPACE_ID}
      workflowId="flow"
      runId="r1"
      gates={["review"]}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Save as golden case" }));
  const file = await screen.findByRole("checkbox", { name: "docs/api.md" });
  for (const box of screen.getAllByRole("checkbox")) {
    expect(box.getAttribute("aria-checked")).toBe("false");
  }
  expect(screen.getByTestId("usual-figures").textContent).toContain("from this one run");

  fireEvent.click(file);
  fireEvent.click(screen.getByRole("button", { name: "Save case" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  const body = await fetch.mock.calls[1][0].json();
  expect(body.sealed).toBeNull();
  expect(body.case.expect).toEqual({
    ends: "review",
    only_changes: null,
    files: ["docs/api.md"],
    findings: [],
  });
});
