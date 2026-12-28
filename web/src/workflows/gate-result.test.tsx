import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, requested, stubApi, type Routes } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { PublishDialog } from "./composites";
import type { Gate } from "./evaluation-api";
import { gateRecordText } from "./gate-result";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));

afterEach(() => vi.unstubAllGlobals());

const WS = `workspace_id=${DEFAULT_WORKSPACE_ID}`;
const GATE = `GET /workflows/flow/gate?${WS}&version=3&target=composite`;
const START = `POST /workflows/flow/evaluations?${WS}`;

function gate(overrides: Partial<Gate> = {}): Gate {
  return {
    version: 3,
    target: "composite",
    previous_version: 2,
    cases: 1,
    allowed: false,
    code: "not_evaluated",
    overridable: false,
    state: "not_evaluated",
    results: [],
    evaluation: null,
    changes: [],
    planned: { runs: 2, cost_limit_usd: 4, reused: 0 },
    ...overrides,
  };
}

const WORSE = gate({
  code: "scored_worse",
  overridable: true,
  results: [
    {
      case: "api-docs",
      sealed: true,
      verdict: "worse",
      before: { status: "passed", score: 1, run_id: "11111111-0000-0000-0000-000000000000" },
      after: { status: "failed", score: 0.5, run_id: "22222222-0000-0000-0000-000000000000" },
    },
  ],
  changes: [{ action: "workflow.case_deleted", case: "old", at: "2026-12-01T10:00:00Z" }],
});

function show(routes: Routes) {
  const onPublish = vi.fn();
  const fetch = stubApi(routes);
  renderWithQueries(
    <PublishDialog
      open
      workspaceId={DEFAULT_WORKSPACE_ID}
      workflowId="flow"
      version={3}
      callers={{ data: [], error: null, retry: () => {} }}
      error={null}
      pending={false}
      onOpenChange={() => {}}
      onPublish={onPublish}
    />,
  );
  return { fetch, onPublish };
}

const button = (name: string) => screen.getByRole<HTMLButtonElement>("button", { name });

test("an unevaluated version cannot be published, and its cases can be run", async () => {
  let started = false;
  const { fetch } = show({
    [GATE]: () =>
      json(
        200,
        gate(
          started
            ? {
                evaluation: {
                  id: "e1",
                  status: "running",
                  done: 1,
                  planned: 2,
                  cancel_requested: false,
                } as Gate["evaluation"],
              }
            : {},
        ),
      ),
    [START]: () => {
      started = true;
      return json(201, {});
    },
  });
  await screen.findByText("Version 3 has not been evaluated on its golden cases.");
  expect(button("Publish").disabled).toBe(true);
  expect(screen.queryByLabelText("Reason to publish anyway")).toBeNull();
  expect(screen.getByTestId("planned-runs").textContent).toContain("2 runs, cost limit $4.00");

  fireEvent.click(button("Run cases"));
  expect(await screen.findByText("Running cases: 1 of 2 done")).toBeTruthy();
  expect(button("Cancel evaluation")).toBeTruthy();
  const sent = fetch.mock.calls.find(([r]) => r.method === "POST")![0];
  expect(await sent.json()).toMatchObject({ version: 3, target: "composite", provider: "claude" });
  expect(requested(fetch)).toContain(START);
});

test("a worse version names the cases and is published only with a reason", async () => {
  const { onPublish } = show({ [GATE]: () => json(200, WORSE) });
  const item = within(await screen.findByTestId("gate-case-api-docs"));
  expect(item.getByText("Worse")).toBeTruthy();
  expect(item.getByText("Sealed")).toBeTruthy();
  expect(item.getByText("100%")).toBeTruthy();
  expect(item.getByText("50%")).toBeTruthy();
  expect(item.getByRole("link", { name: "Run 22222222" })).toBeTruthy();
  expect(screen.getByRole("list", { name: "Case changes" }).textContent).toContain("Deletedold");

  expect(button("Publish anyway").disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Reason to publish anyway"), {
    target: { value: "  The case is wrong  " },
  });
  await waitFor(() => expect(button("Publish anyway").disabled).toBe(false));
  fireEvent.click(button("Publish anyway"));
  expect(onPublish).toHaveBeenCalledWith({ reason: "The case is wrong" });
});

test("a version the gate allows is published without an override", async () => {
  const { onPublish } = show({
    [GATE]: () => json(200, gate({ allowed: true, code: null, state: "passed" })),
  });
  await screen.findByText("Passed its cases");
  fireEvent.click(button("Publish"));
  expect(onPublish).toHaveBeenCalledWith(undefined);
});

test("a gate record is worded, and none is Not evaluated", () => {
  expect(gateRecordText(null)).toBe("Not evaluated");
  expect(gateRecordText({ state: "no_worse", cases: 1, passed: 0 })).toBe("No case got worse");
  expect(
    gateRecordText({ state: "override", cases: 1, passed: 0, override_reason: "Wrong case" }),
  ).toBe("Published with an override: Wrong case");
});

test("a reason typed for one version is not carried to the next", async () => {
  const fetch = stubApi({
    [GATE]: () => json(200, WORSE),
    [`GET /workflows/flow/gate?${WS}&version=4&target=composite`]: () =>
      json(200, { ...WORSE, version: 4 }),
  });
  const dialog = (version: number) => (
    <PublishDialog
      open
      workspaceId={DEFAULT_WORKSPACE_ID}
      workflowId="flow"
      version={version}
      callers={{ data: [], error: null, retry: () => {} }}
      error={null}
      pending={false}
      onOpenChange={() => {}}
      onPublish={() => {}}
    />
  );
  const { rerender } = renderWithQueries(dialog(3));
  fireEvent.change(await screen.findByLabelText("Reason to publish anyway"), {
    target: { value: "for version 3" },
  });
  expect(button("Publish anyway").disabled).toBe(false);

  rerender(dialog(4));

  const reason = await screen.findByLabelText<HTMLTextAreaElement>("Reason to publish anyway");
  await waitFor(() => expect(reason.value).toBe(""));
  expect(button("Publish anyway").disabled).toBe(true);
  expect(requested(fetch).length).toBeGreaterThan(0);
});

test("a floor that was not reached is shown with its value, and missing floors are said", async () => {
  const score = { status: "passed", score: 1, run_id: null } as const;
  show({
    [GATE]: () =>
      json(
        200,
        gate({
          code: "scored_worse",
          overridable: true,
          results: [
            {
              case: "api-docs",
              sealed: false,
              verdict: "worse",
              before: score,
              after: {
                ...score,
                status: "failed",
                unmet: [{ check: "min_judge", floor: 0.6, score: 0.44 }],
              },
            },
          ],
        }),
      ),
    [`GET /workflows/flow/cases?${WS}`]: () =>
      json(200, {
        items: [{ id: "api-docs", sealed: false, definition: { min_judge: null } }],
        max_cases: 20,
      }),
  });
  const item = await screen.findByTestId("gate-case-api-docs");
  expect(item.textContent).toContain("Judge floor not met: 44%, floor 60%");
  expect((await screen.findByTestId("judge-floor-note")).textContent).toContain(
    "No case sets a judge floor",
  );
});

test("a score that rounds to its floor is shown with decimals", async () => {
  const score = { status: "failed", score: 1, run_id: null } as const;
  const unmet = [{ check: "min_judge" as const, floor: 0.67, score: 2 / 3 }];
  show({
    [GATE]: () =>
      json(
        200,
        gate({
          results: [{ case: "a", sealed: false, verdict: "worse", after: { ...score, unmet } }],
        }),
      ),
  });
  const item = await screen.findByTestId("gate-case-a");
  expect(item.textContent).toContain("Judge floor not met: 66.67%, floor 67%");
});
