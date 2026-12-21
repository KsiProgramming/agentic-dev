import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { API, json, renderWithQueries, requested, stubApi } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { AgentRulesCard, AGENT_RULES_MAX } from "./agent-rules";

const PATH = `/workspaces/${DEFAULT_WORKSPACE_ID}/agent-rules`;

afterEach(() => {
  vi.unstubAllGlobals();
});

const box = () => screen.getByRole("textbox", { name: "Rules" }) as HTMLTextAreaElement;
const saveButton = () => screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;

test("shows a skeleton while loading", () => {
  stubApi({ [`GET ${PATH}`]: () => new Promise<Response>(() => {}) });
  renderWithQueries(<AgentRulesCard baseUrl={API} />);
  expect(screen.getByText("Loading the workspace rules…")).toBeTruthy();
});

test("an error loading can be retried", async () => {
  let calls = 0;
  const fetch = stubApi({
    [`GET ${PATH}`]: () => {
      calls += 1;
      return calls === 1 ? json(500, { detail: "boom" }) : json(200, { text: "Be brief." });
    },
  });
  renderWithQueries(<AgentRulesCard baseUrl={API} />);
  fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
  await waitFor(() => expect(box().value).toBe("Be brief."));
  expect(requested(fetch)).toHaveLength(2);
});

test("shows the saved text as plain text with its count, and Save is off until it changes", async () => {
  stubApi({ [`GET ${PATH}`]: () => json(200, { text: "Use <b>British</b> English." }) });
  renderWithQueries(<AgentRulesCard baseUrl={API} />);
  await screen.findByRole("textbox", { name: "Rules" });
  expect(box().value).toBe("Use <b>British</b> English.");
  expect(document.querySelector("b")).toBeNull();
  expect(screen.getByTestId("agent-rules-count").textContent).toMatch(/^27 \/ 8.?000$/);
  expect(saveButton().disabled).toBe(true);
  fireEvent.change(box(), { target: { value: "Use British English." } });
  expect(saveButton().disabled).toBe(false);
});

test("an empty setting shows an empty box; saving sends the text", async () => {
  let saved: unknown = null;
  stubApi({
    [`GET ${PATH}`]: () => json(200, { text: "" }),
    [`PUT ${PATH}`]: async (request) => {
      saved = await request.json();
      return json(200, saved);
    },
  });
  renderWithQueries(<AgentRulesCard baseUrl={API} />);
  await screen.findByRole("textbox", { name: "Rules" });
  expect(box().value).toBe("");
  fireEvent.change(box(), { target: { value: "Write docs in British English." } });
  fireEvent.click(saveButton());
  await waitFor(() => expect(saved).toEqual({ text: "Write docs in British English." }));
  await waitFor(() => expect(saveButton().disabled).toBe(true));
  expect(box().value).toBe("Write docs in British English.");
});

test("text over the cap cannot be saved", async () => {
  stubApi({ [`GET ${PATH}`]: () => json(200, { text: "" }) });
  renderWithQueries(<AgentRulesCard baseUrl={API} />);
  await screen.findByRole("textbox", { name: "Rules" });
  fireEvent.change(box(), { target: { value: "a".repeat(AGENT_RULES_MAX) } });
  expect(saveButton().disabled).toBe(false);
  fireEvent.change(box(), { target: { value: "a".repeat(AGENT_RULES_MAX + 1) } });
  expect(saveButton().disabled).toBe(true);
  expect(screen.getByTestId("agent-rules-count").textContent).toMatch(/^8.?001 \/ 8.?000$/);
  expect(screen.getByText(/Too long/)).toBeTruthy();
});

test("a refused save is shown", async () => {
  stubApi({
    [`GET ${PATH}`]: () => json(200, { text: "" }),
    [`PUT ${PATH}`]: () => json(403, { detail: { code: "forbidden", message: "Not allowed" } }),
  });
  renderWithQueries(<AgentRulesCard baseUrl={API} />);
  await screen.findByRole("textbox", { name: "Rules" });
  fireEvent.change(box(), { target: { value: "x" } });
  fireEvent.click(saveButton());
  expect(await screen.findByRole("alert")).toBeTruthy();
});
