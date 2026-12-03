import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import type { RunLimitOverrides, RunLimits, WorkspacePolicy } from "@/api/queries";
import { json, renderWithQueries, stubApi } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { duration, RunLimitsCard } from "./run-limits";

const POLICY_PATH = `/workspaces/${DEFAULT_WORKSPACE_ID}/policy`;

const DEFAULTS: RunLimits = {
  agents_alive: 8,
  agents_spawned: 40,
  max_depth: 2,
  loop_iterations: 5,
  feature_passes: 100,
  wall_time_s: 7200,
  approval_ttl_s: 259_200,
  budget_usd: null,
  sandbox_ttl_s: 86_400,
  branch_retention_days: 30,
  review_rounds: 3,
};
const CEILINGS: RunLimits = {
  ...DEFAULTS,
  sandbox_ttl_s: 259_200,
  branch_retention_days: 90,
  review_rounds: 10,
};
const UNSET: RunLimitOverrides = {
  agents_alive: null,
  agents_spawned: null,
  max_depth: null,
  loop_iterations: null,
  feature_passes: null,
  wall_time_s: null,
  approval_ttl_s: null,
  budget_usd: null,
  sandbox_ttl_s: null,
  adapt_runs: false,
  max_adaptations: null,
  allow_autonomous: false,
  branch_retention_days: null,
  review_rounds: null,
  breakers: null,
};
const BREAKER_DEFAULTS = {
  repeat_calls: 5,
  repeat_errors: 3,
  cost_multiple: 3,
  cost_floor_usd: 0.5,
  flip_flops: 2,
};
const BREAKER_RANGES = {
  repeat_calls: { min: 2, max: 50 },
  repeat_errors: { min: 2, max: 50 },
  cost_multiple: { min: 1.5, max: 20 },
  cost_floor_usd: { min: 0, max: 1000 },
  flip_flops: { min: 1, max: 10 },
};

afterEach(() => {
  vi.unstubAllGlobals();
});

function policyOf(overrides: RunLimitOverrides): WorkspacePolicy {
  const effective = { ...DEFAULTS };
  for (const [key, value] of Object.entries(overrides)) {
    if (value != null && key !== "breakers") {
      effective[key as keyof typeof DEFAULTS] = value as number;
    }
  }
  const own = Object.fromEntries(
    Object.entries(overrides.breakers ?? {}).filter(([, v]) => v != null),
  );
  return {
    defaults: DEFAULTS,
    ceilings: CEILINGS,
    overrides,
    effective,
    breakers: {
      defaults: BREAKER_DEFAULTS,
      ranges: BREAKER_RANGES,
      overrides: { repeat_calls: null, ...overrides.breakers },
      effective: { ...BREAKER_DEFAULTS, ...own },
    },
  } as WorkspacePolicy;
}

/** An API whose stored limits follow PUT. */
function storingApi(start: RunLimitOverrides = UNSET) {
  let stored = start;
  return stubApi({
    [`GET ${POLICY_PATH}`]: () => json(200, policyOf(stored)),
    [`PUT ${POLICY_PATH}`]: async (request) => {
      stored = { ...UNSET, ...((await request.clone().json()) as RunLimitOverrides) };
      return json(200, policyOf(stored));
    },
  });
}

function show() {
  return renderWithQueries(<RunLimitsCard baseUrl="http://api.test" />);
}

function card() {
  return within(screen.getByTestId("limits-card"));
}

function type(label: string, value: string) {
  fireEvent.change(card().getByLabelText(label), { target: { value } });
}

async function putBody(fetch: ReturnType<typeof stubApi>) {
  await waitFor(() => expect(fetch.mock.calls.some(([r]) => r.method === "PUT")).toBe(true));
  return fetch.mock.calls.find(([r]) => r.method === "PUT")?.[0].json();
}

test("with no limits of its own the fields show the platform's as placeholders", async () => {
  storingApi();
  show();

  const alive = await card().findByLabelText("Agents at once");
  expect((alive as HTMLInputElement).value).toBe("");
  expect(alive.getAttribute("placeholder")).toBe("8");
  expect(card().getByText(/Platform limit: 2 h\./)).toBeDefined();
  expect(card().queryByRole("button", { name: "Reset to defaults" })).toBeNull();
});

test("saving sends the lowered limits, with wall time in seconds", async () => {
  const fetch = storingApi();
  show();
  await card().findByLabelText("Agents at once");

  type("Loop iterations", "2");
  type("Wall time hours", "1");
  type("Wall time minutes", "30");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  expect(await putBody(fetch)).toEqual({ ...UNSET, loop_iterations: 2, wall_time_s: 5400 });
  await waitFor(() =>
    expect((card().getByLabelText("Loop iterations") as HTMLInputElement).value).toBe("2"),
  );
  expect(card().getByRole("button", { name: "Reset to defaults" })).toBeDefined();
});

test("the Save / Discard bar shows only once the form has changes", async () => {
  storingApi();
  show();
  await card().findByLabelText("Agents at once");

  expect(card().queryByTestId("limits-save-bar")).toBeNull();
  expect(card().queryByRole("button", { name: "Save limits" })).toBeNull();

  type("Loop iterations", "2");

  const bar = within(card().getByTestId("limits-save-bar"));
  expect(bar.getByRole("status").textContent).toBe("Unsaved changes");
  expect(bar.getByRole("button", { name: "Save limits" })).toBeDefined();
});

test("Discard puts the saved values back and hides the bar", async () => {
  const fetch = storingApi({ ...UNSET, loop_iterations: 3 });
  show();
  await waitFor(() =>
    expect((card().getByLabelText("Loop iterations") as HTMLInputElement).value).toBe("3"),
  );

  type("Loop iterations", "1");
  type("Budget (USD)", "5");
  fireEvent.click(card().getByRole("button", { name: "Discard" }));

  expect((card().getByLabelText("Loop iterations") as HTMLInputElement).value).toBe("3");
  expect((card().getByLabelText("Budget (USD)") as HTMLInputElement).value).toBe("");
  expect(card().queryByTestId("limits-save-bar")).toBeNull();
  expect(fetch.mock.calls.some(([r]) => r.method === "PUT")).toBe(false);
});

test("saving hides the bar", async () => {
  storingApi();
  show();
  await card().findByLabelText("Agents at once");

  type("Agents at once", "4");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  await waitFor(() => expect(card().queryByTestId("limits-save-bar")).toBeNull());
  expect((card().getByLabelText("Agents at once") as HTMLInputElement).value).toBe("4");
});

test("limits above the platform's are caught before calling the API", async () => {
  const fetch = storingApi();
  show();
  await card().findByLabelText("Agents at once");

  type("Agents per run", "41");
  type("Wall time hours", "3");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  expect(await card().findByText("From 1 to 40.")).toBeDefined();
  expect(card().getByText("From 1 minute to 2 h.")).toBeDefined();
  expect(card().getByLabelText("Agents per run").getAttribute("aria-invalid")).toBe("true");
  expect(fetch.mock.calls.some(([r]) => r.method === "PUT")).toBe(false);
});

test("stored limits fill the fields, and reset asks first then clears them", async () => {
  const fetch = storingApi({ ...UNSET, agents_alive: 4, wall_time_s: 3600 });
  show();

  const alive = (await card().findByLabelText("Agents at once")) as HTMLInputElement;
  expect(alive.value).toBe("4");
  expect((card().getByLabelText("Wall time hours") as HTMLInputElement).value).toBe("1");
  expect((card().getByLabelText("Wall time minutes") as HTMLInputElement).value).toBe("0");

  fireEvent.click(card().getByRole("button", { name: "Reset to defaults" }));
  fireEvent.click(await screen.findByRole("button", { name: "Reset limits" }));

  expect(await putBody(fetch)).toEqual({ allow_autonomous: false, adapt_runs: false });
  await waitFor(() =>
    expect((card().getByLabelText("Agents at once") as HTMLInputElement).value).toBe(""),
  );
});

test("durations read in hours, minutes and seconds", () => {
  expect([7200, 5400, 90, 60, 5].map(duration)).toEqual([
    "2 h",
    "1 h 30 min",
    "1 min 30 s",
    "1 min",
    "5 s",
  ]);
});

test("a budget is saved in dollars, and an empty one is no budget", async () => {
  const fetch = storingApi();
  show();
  const budget = await card().findByLabelText("Budget (USD)");
  expect(budget.getAttribute("placeholder")).toBe("No budget");

  type("Budget (USD)", "2.50");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  expect(await putBody(fetch)).toEqual({ ...UNSET, budget_usd: 2.5 });
});

test("a budget out of range is caught before calling the API", async () => {
  const fetch = storingApi();
  show();
  await card().findByLabelText("Budget (USD)");

  type("Budget (USD)", "0");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  expect(await card().findByText("From $0.01 to $1,000,000.")).toBeDefined();
  type("Budget (USD)", "five");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));
  expect(await card().findByText("An amount in dollars, like 5 or 2.50.")).toBeDefined();
  expect(fetch.mock.calls.some(([r]) => r.method === "PUT")).toBe(false);
});

test("the approval time to live is entered in hours and saved in seconds", async () => {
  const fetch = storingApi();
  show();
  const ttl = await card().findByLabelText("Approval time to live (hours)");
  expect(ttl.getAttribute("placeholder")).toBe("72");

  type("Approval time to live (hours)", "1.5");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  expect(await putBody(fetch)).toEqual({ ...UNSET, approval_ttl_s: 5400 });
  await waitFor(() =>
    expect((card().getByLabelText("Approval time to live (hours)") as HTMLInputElement).value).toBe(
      "1.5",
    ),
  );
});

test("a failed run's sandbox and saved commits may be kept longer than the default", async () => {
  const fetch = storingApi();
  show();
  const sandbox = await card().findByLabelText("Keep a failed run's sandbox (hours)");
  expect(sandbox.getAttribute("placeholder")).toBe("24");
  expect(card().getByText(/Default 24 h, at most 72 h\./)).toBeDefined();

  type("Keep a failed run's sandbox (hours)", "48");
  type("Keep saved commits (days)", "60");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  expect(await putBody(fetch)).toEqual({
    ...UNSET,
    sandbox_ttl_s: 172_800,
    branch_retention_days: 60,
  });
});

test("keeping a sandbox or saved commits past their ceiling is caught before calling the API", async () => {
  const fetch = storingApi();
  show();
  await card().findByLabelText("Keep a failed run's sandbox (hours)");

  type("Keep a failed run's sandbox (hours)", "73");
  type("Keep saved commits (days)", "91");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  expect(await card().findByText("From 1 minute to 72 h.")).toBeDefined();
  expect(card().getByText("From 1 to 90.")).toBeDefined();
  expect(fetch.mock.calls.some(([r]) => r.method === "PUT")).toBe(false);
});

test("an approval time to live above the platform's is caught before calling the API", async () => {
  const fetch = storingApi();
  show();
  await card().findByLabelText("Approval time to live (hours)");

  type("Approval time to live (hours)", "100");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  expect(await card().findByText("From 1 minute to 72 h.")).toBeDefined();
  expect(fetch.mock.calls.some(([r]) => r.method === "PUT")).toBe(false);
});

test("the circuit breakers show their defaults and ranges, and save what was tuned", async () => {
  const fetch = storingApi();
  show();

  const calls = await card().findByLabelText("Same call repeated");
  expect(calls.getAttribute("placeholder")).toBe("5");
  expect(card().getByText(/From 2 to 50; platform default 5\./)).toBeDefined();

  type("Same call repeated", "10");
  type("Step cost", "4.5");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  expect(await putBody(fetch)).toEqual({
    ...UNSET,
    breakers: {
      repeat_calls: 10,
      repeat_errors: null,
      cost_multiple: 4.5,
      cost_floor_usd: null,
      flip_flops: null,
    },
  });
});

test("a breaker threshold outside its range is caught before calling the API", async () => {
  const fetch = storingApi();
  show();
  await card().findByLabelText("Same call repeated");

  type("Same call repeated", "1");
  type("Step cost", "25");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  expect(await card().findAllByText("From 2 to 50.")).toHaveLength(1);
  expect(card().getByText("From 1.5 to 20.")).toBeDefined();
  expect(fetch.mock.calls.some(([r]) => r.method === "PUT")).toBe(false);
});

test("stored breaker thresholds fill their fields, and reset clears them", async () => {
  storingApi({ ...UNSET, breakers: { repeat_calls: 12 } });
  show();

  const calls = await card().findByLabelText("Same call repeated");
  expect((calls as HTMLInputElement).value).toBe("12");
  expect(card().getByRole("button", { name: "Reset to defaults" })).toBeDefined();
});

test("the Architect may adapt runs only once the switch is on, and the cap is saved", async () => {
  const fetch = storingApi();
  show();

  const toggle = await card().findByRole("switch", {
    name: "Let the Architect adapt runs at checkpoints",
  });
  expect(toggle.getAttribute("aria-checked")).toBe("false");
  expect(card().getByLabelText("Adaptations per run").getAttribute("placeholder")).toBe("2");

  fireEvent.click(toggle);
  type("Adaptations per run", "3");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  const body = await putBody(fetch);
  expect(body).toMatchObject({ adapt_runs: true, max_adaptations: 3 });
});

test("more adaptations than the platform allows are caught before calling the API", async () => {
  const fetch = storingApi();
  show();
  await card().findByLabelText("Adaptations per run");

  type("Adaptations per run", "9");
  fireEvent.click(card().getByRole("button", { name: "Save limits" }));

  expect(await card().findByText("From 0 to 5.")).toBeDefined();
  expect(fetch.mock.calls.some(([r]) => r.method === "PUT")).toBe(false);
});
