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

/** The body of the request that saved the case. */
async function sentCase(fetch: ReturnType<typeof stubApi>) {
  const save = () =>
    fetch.mock.calls.find(([r]) => r.method === "POST" && !r.url.includes("/from-run"));
  await waitFor(() => expect(save()).toBeDefined());
  return save()![0].json();
}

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
    [`GET /workflows/flow/rubric?${WS}`]: () => json(200, { rubric: null }),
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
  const body = await sentCase(fetch);
  expect(body.case.min_judge).toBeNull();
  expect(body.sealed).toBeNull();
  expect(body.case.expect).toEqual({
    ends: "review",
    only_changes: null,
    files: ["docs/api.md"],
    findings: [],
  });
});

test.each([
  ["0.6", 0.6],
  ["0.8", 0.8],
  ["0,7", 0.7],
  ["", null],
])("with a rubric a judge floor is offered, and %j is saved", async (typed, saved) => {
  const fetch = stubApi({
    [`POST /workflows/flow/cases/from-run?${WS}`]: () => json(200, PROPOSAL),
    [`POST /workflows/flow/cases?${WS}`]: () => json(201, { id: "run-1a2b3c4d" }),
    [`GET /workflows/flow/rubric?${WS}`]: () => json(200, { rubric: { criteria: [] } }),
  });
  renderWithQueries(
    <SaveCaseButton workspaceId={DEFAULT_WORKSPACE_ID} workflowId="flow" runId="r1" gates={[]} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Save as golden case" }));
  const floor = await screen.findByLabelText<HTMLInputElement>("Judge floor (optional, 0 to 1)");
  expect(floor.value).toBe("0.6");
  expect(screen.queryByTestId("no-rubric")).toBeNull();
  fireEvent.change(floor, { target: { value: typed } });

  fireEvent.click(screen.getByRole("button", { name: "Save case" }));

  expect((await sentCase(fetch)).case.min_judge).toBe(saved);
});

test("without a rubric it says that one is needed to judge the content", async () => {
  stubApi({
    [`POST /workflows/flow/cases/from-run?${WS}`]: () => json(200, PROPOSAL),
    [`GET /workflows/flow/rubric?${WS}`]: () => json(200, { rubric: null }),
  });
  renderWithQueries(
    <SaveCaseButton workspaceId={DEFAULT_WORKSPACE_ID} workflowId="flow" runId="r1" gates={[]} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Save as golden case" }));

  expect((await screen.findByTestId("no-rubric")).textContent).toContain("Add a rubric");
  expect(screen.queryByLabelText("Judge floor (optional, 0 to 1)")).toBeNull();
});

test.each(["0.6e", "2", "-"])("a floor of %j is not saved as no floor", async (typed) => {
  stubApi({
    [`POST /workflows/flow/cases/from-run?${WS}`]: () => json(200, PROPOSAL),
    [`GET /workflows/flow/rubric?${WS}`]: () => json(200, { rubric: { criteria: [] } }),
  });
  renderWithQueries(
    <SaveCaseButton workspaceId={DEFAULT_WORKSPACE_ID} workflowId="flow" runId="r1" gates={[]} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Save as golden case" }));
  fireEvent.change(await screen.findByLabelText("Judge floor (optional, 0 to 1)"), {
    target: { value: typed },
  });

  expect(screen.getByRole("alert").textContent).toContain("Enter a number from 0 to 1");
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Save case" }).disabled).toBe(true);
});

test("a rubric that cannot be loaded stops the form, with a retry", async () => {
  stubApi({
    [`POST /workflows/flow/cases/from-run?${WS}`]: () => json(200, PROPOSAL),
    [`GET /workflows/flow/rubric?${WS}`]: () => json(500, { detail: "broken" }),
  });
  renderWithQueries(
    <SaveCaseButton workspaceId={DEFAULT_WORKSPACE_ID} workflowId="flow" runId="r1" gates={[]} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Save as golden case" }));

  expect(await screen.findByRole("button", { name: "Retry" }, { timeout: 10_000 })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Save case" })).toBeNull();
});
