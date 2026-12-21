import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { API, json, renderWithQueries, requested, stubApi } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { RunRecordCard } from "./run-record";

const PATH = `/workspaces/${DEFAULT_WORKSPACE_ID}/run-record`;

afterEach(() => {
  vi.unstubAllGlobals();
});

test("shows a skeleton while loading", () => {
  stubApi({ [`GET ${PATH}`]: () => new Promise<Response>(() => {}) });
  renderWithQueries(<RunRecordCard baseUrl={API} />);
  expect(screen.getByText("Loading the run record setting…")).toBeTruthy();
});

test("shows both switches off by default and says prompts in a public repo are readable", async () => {
  stubApi({ [`GET ${PATH}`]: () => json(200, { enabled: false, include_prompts: false }) });
  renderWithQueries(<RunRecordCard baseUrl={API} />);
  const enabled = await screen.findByRole("switch", { name: /Write a run record to/ });
  expect(enabled.getAttribute("aria-checked")).toBe("false");
  expect(screen.getByRole("switch", { name: "Include prompts" }).getAttribute("aria-checked")).toBe(
    "false",
  );
  expect(screen.getByText("agentic/runs/v1").className).toContain("font-mono");
  expect(screen.getByText(/Prompts in a public repo can be read by anyone/)).toBeTruthy();
});

test("flipping a switch saves both values and says Saved", async () => {
  let saved: unknown = null;
  stubApi({
    [`GET ${PATH}`]: () => json(200, { enabled: false, include_prompts: true }),
    [`PUT ${PATH}`]: async (request) => {
      saved = await request.json();
      return json(200, saved);
    },
  });
  renderWithQueries(<RunRecordCard baseUrl={API} />);
  fireEvent.click(await screen.findByRole("switch", { name: /Write a run record to/ }));
  await waitFor(() => expect(screen.getByText("Saved")).toBeTruthy());
  expect(saved).toEqual({ enabled: true, include_prompts: true });
  expect(
    screen.getByRole("switch", { name: /Write a run record to/ }).getAttribute("aria-checked"),
  ).toBe("true");
});

test("a refused save is shown and the switch keeps its state", async () => {
  stubApi({
    [`GET ${PATH}`]: () => json(200, { enabled: false, include_prompts: false }),
    [`PUT ${PATH}`]: () => json(403, { detail: { code: "forbidden", message: "Not allowed" } }),
  });
  renderWithQueries(<RunRecordCard baseUrl={API} />);
  fireEvent.click(await screen.findByRole("switch", { name: "Include prompts" }));
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(screen.getByRole("switch", { name: "Include prompts" }).getAttribute("aria-checked")).toBe(
    "false",
  );
});

test("an error loading can be retried", async () => {
  let calls = 0;
  const fetch = stubApi({
    [`GET ${PATH}`]: () => {
      calls += 1;
      return calls === 1
        ? json(500, { detail: "boom" })
        : json(200, { enabled: true, include_prompts: false });
    },
  });
  renderWithQueries(<RunRecordCard baseUrl={API} />);
  fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
  await waitFor(() =>
    expect(
      screen.getByRole("switch", { name: /Write a run record to/ }).getAttribute("aria-checked"),
    ).toBe("true"),
  );
  expect(requested(fetch)).toHaveLength(2);
});
