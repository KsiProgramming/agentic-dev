import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { Draft } from "@/architect/api";
import {
  CLAUDE,
  CONNECTIONS_PATH,
  json,
  renderWithQueries,
  stubApi,
  type Routes,
} from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import type { WorkflowVersion } from "./api";
import { WorkflowBuilder } from "./builder";
import type { NodeManifest } from "./node-types";
import type { GraphOp } from "./ops";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }));
vi.mock("sonner", () => ({ toast }));
const navigation = vi.hoisted(() => ({
  search: new URLSearchParams(),
  replace: vi.fn(),
  push: vi.fn(),
}));
vi.mock("next/navigation", () => ({
  useSearchParams: () => navigation.search,
  useRouter: () => ({ replace: navigation.replace, push: navigation.push }),
}));

const WS = DEFAULT_WORKSPACE_ID;
const Q = `workspace_id=${WS}`;
const THREAD = "5c1f0e2a-7b3d-4c8e-9a41-6d2b8f7e3c10";
const ASKED = "1c8b2d0f-5e3a-4b7c-9d4e-6f7a8b9c0d1e";
const PATH = `/workflows/docs?${Q}`;

interface Fixture {
  message: string;
  base: Record<string, unknown> & { root: { steps: Record<string, unknown>[] } };
  ops: GraphOp[];
}
const fixture = JSON.parse(
  readFileSync(
    resolve(__dirname, "../../../schemas/fixtures/architect/chat-proposal.json"),
    "utf8",
  ),
) as Fixture;
const NODE_TYPES = JSON.parse(
  readFileSync(resolve(__dirname, "../../../schemas/fixtures/node-types.json"), "utf8"),
) as NodeManifest[];

/** The fixture's workflow, its first step with a reason (the card shows it in a tooltip). */
const SPEC = {
  ...fixture.base,
  root: {
    ...fixture.base.root,
    steps: [
      { ...fixture.base.root.steps[0], rationale: "Plans before anything is written." },
      fixture.base.root.steps[1],
    ],
  },
};

function stored(): WorkflowVersion {
  return {
    workflow_id: "docs",
    version: 1,
    base_version: null,
    created_at: "2026-11-30T10:00:00Z",
    spec: SPEC as WorkflowVersion["spec"],
    ops: null,
    restored_from: null,
    valid: true,
    issues: [],
  };
}

const PROPOSAL: Draft = {
  id: ASKED,
  goal: "add a reviewer before the PR",
  repo: "acme/api",
  base: { name: null, workflow_id: "docs", base_version: 1 },
  mode: "assisted",
  budget_usd: null,
  launch: null,
  run: null,
  provider: "claude",
  model: null,
  copilot_connection_id: null,
  status: "valid",
  failure: null,
  rounds: [{ round: 1, op_count: 3, valid: true, issue_codes: [], op_error_code: null }],
  ops: fixture.ops as unknown as Draft["ops"],
  spec: null,
  issues: [],
  op_error: null,
  usage: { input_tokens: 1000, output_tokens: 200, cost_usd: 0.03, models: ["m"] },
  final_text: "I added a reviewer and a report step.",
  attempt: 1,
  created_at: "2026-11-30T10:00:00Z",
  started_at: "2026-11-30T10:00:01Z",
  finished_at: "2026-11-30T10:00:20Z",
  active_ms: 19_000,
  cancel_requested: false,
  accepted_workflow_id: null,
  accepted_version: null,
  accepted_at: null,
  thread_id: THREAD,
  kind: "message",
  pending_ops: null,
  decision: null,
  based_on: null,
  estimate: null,
  estimate_before: null,
  estimate_error: null,
};

function routes(extra: Routes = {}): Routes {
  return {
    [`GET ${PATH}`]: () => json(200, stored()),
    [`GET /node-types?${Q}`]: () => json(200, NODE_TYPES),
    [`GET /workflows/docs/versions?${Q}`]: () => json(200, { items: [] }),
    [`GET /architect/threads?${Q}&workflow_id=docs`]: () =>
      json(200, {
        items: [
          {
            id: THREAD,
            workflow_id: "docs",
            repo: "acme/api",
            provider: "claude",
            first_message: PROPOSAL.goal,
            turns: 1,
            last_status: "valid",
            created_at: "2026-11-30T10:00:00Z",
          },
        ],
      }),
    [`GET /architect/threads/${THREAD}?${Q}`]: () =>
      json(200, {
        id: THREAD,
        workflow_id: "docs",
        repo: "acme/api",
        provider: "claude",
        model: null,
        copilot_connection_id: null,
        created_at: "2026-11-30T10:00:00Z",
        turns: [PROPOSAL],
      }),
    [`POST /architect/drafts/${ASKED}/decision?${Q}`]: () => new Response(null, { status: 204 }),
    [`GET ${CONNECTIONS_PATH}`]: () => json(200, [CLAUDE]),
    [`GET /workspaces/${WS}/provider-settings`]: () =>
      json(200, {
        default_provider: "claude",
        copilot_model: null,
        copilot_credit_usd: 0.01,
        default_copilot_credit_usd: 0.01,
      }),
    [`GET /workspaces/${WS}/github-user`]: () => json(200, { configured: false, connections: [] }),
    ...extra,
  };
}

beforeEach(() => {
  navigation.search = new URLSearchParams("architect=1");
  navigation.replace.mockReset();
  navigation.push.mockReset();
});
afterEach(() => {
  vi.unstubAllGlobals();
  Object.values(toast).forEach((f) => f.mockReset());
});

const cards = () => screen.getAllByTestId("builder-node").map((c) => c.dataset.node);
const card = (id: string) =>
  screen.getAllByTestId("builder-node").find((c) => c.dataset.node === id)!;
/** The dialog holds the page behind it out of the accessibility tree; these are found in the DOM. */
const behind = (selector: string) => document.querySelector<HTMLElement>(selector);

async function showWithProposal(extra: Routes = {}) {
  const fetch = stubApi(routes(extra));
  renderWithQueries(<WorkflowBuilder workflowId="docs" />);
  await screen.findByTestId("builder-status"); // the sheet holds the heading out of the tree
  await screen.findByTestId("proposal-block");
  return fetch;
}

test("a step with a reason has an info icon whose tooltip opens on focus", async () => {
  navigation.search = new URLSearchParams();
  stubApi(routes());
  renderWithQueries(<WorkflowBuilder workflowId="docs" />);
  await screen.findByRole("heading", { name: "Docs" });

  const why = within(card("plan")).getByRole("button", { name: "Why this step" });
  expect(within(card("ship")).queryByRole("button", { name: "Why this step" })).toBeNull();
  fireEvent.focus(why);

  const tip = await screen.findByRole("tooltip");
  expect(tip.textContent).toBe("Plans before anything is written.");
});

test("a proposal is drawn on the canvas as a diff and the canvas is locked meanwhile", async () => {
  await showWithProposal();

  await waitFor(() => expect(cards()).toEqual(["plan", "reviewer", "report", "ship"]));
  const marks = (id: string) => within(card(id)).queryByTestId("diff-badge")?.textContent ?? null;
  expect([marks("plan"), marks("reviewer"), marks("report"), marks("ship")]).toEqual([
    "Changed",
    "Added",
    "Added",
    null,
  ]);
  expect(card("reviewer").className).toContain("border-l-diff-added");
  expect(card("plan").className).not.toContain("border-l-diff-added");
  expect(screen.getByText("Accept or reject the Architect's proposal first.")).toBeDefined();
  expect(behind('[aria-label="Edit step plan"]')).toBeNull();
  expect(screen.getByText("Previewing the Architect's proposal")).toBeDefined();
  expect(behind('button[aria-label^="Undo"]')).toHaveProperty("disabled", true);
  expect(
    [...document.querySelectorAll("button")].find((b) => b.textContent === "Save"),
  ).toHaveProperty("disabled", true);
});

test("unticking a change redraws the preview without it", async () => {
  await showWithProposal();
  await waitFor(() => expect(cards()).toHaveLength(4));

  fireEvent.click(screen.getByRole("checkbox", { name: /Add reviewer/ }));

  await waitFor(() => expect(cards()).toEqual(["plan", "ship"]));
  expect(within(card("plan")).getByTestId("diff-badge").textContent).toBe("Changed");
});

test("accepting adds one unsaved edit that Undo takes back, and unlocks the canvas", async () => {
  await showWithProposal();
  await waitFor(() => expect(cards()).toHaveLength(4));

  fireEvent.click(screen.getByRole("button", { name: "Accept all" }));

  await waitFor(() => expect(screen.queryByTestId("diff-badge")).toBeNull());
  expect(cards()).toEqual(["plan", "reviewer", "report", "ship"]);
  expect(screen.getByTestId("builder-status").textContent).toContain("1 unsaved change");
  expect(screen.queryByText("Accept or reject the Architect's proposal first.")).toBeNull();
  const undo = behind('button[aria-label^="Undo"]')!;
  expect(undo.getAttribute("aria-label")).toBe("Undo: Architect: add a reviewer before the PR");
  fireEvent.click(undo);
  expect(cards()).toEqual(["plan", "ship"]);
});

test("rejecting records it and leaves the canvas as it was", async () => {
  const fetch = await showWithProposal();
  await waitFor(() => expect(cards()).toHaveLength(4));

  fireEvent.click(screen.getByRole("button", { name: "Reject" }));

  await waitFor(() => expect(cards()).toEqual(["plan", "ship"]));
  expect(screen.queryByTestId("diff-badge")).toBeNull();
  expect(screen.getByTestId("builder-status").textContent).not.toContain("unsaved");
  const call = fetch.mock.calls.find(([r]) => r.url.includes("/decision"))!;
  expect(((await call[0].clone().json()) as { outcome: string }).outcome).toBe("rejected");
});

test("Save names the Architect turns whose edits are in the batch", async () => {
  const fetch = await showWithProposal({
    [`PATCH ${PATH}`]: () => json(201, { ...stored(), version: 2, base_version: 1 }),
  });
  await waitFor(() => expect(cards()).toHaveLength(4));
  fireEvent.click(screen.getByRole("checkbox", { name: /Change plan/ }));
  fireEvent.click(screen.getByRole("button", { name: "Accept selected (2)" }));
  await waitFor(() => expect(screen.queryByTestId("diff-badge")).toBeNull());
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

  fireEvent.click(screen.getByRole("button", { name: "Save" }));

  await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Saved version 2"));
  const call = fetch.mock.calls.find(([r]) => r.method === "PATCH")!;
  const body = (await call[0].clone().json()) as {
    base_version: number;
    ops: GraphOp[];
    architect_turns?: string[];
  };
  expect(body.base_version).toBe(1);
  expect(body.ops).toEqual([fixture.ops[0], fixture.ops[2]]);
  expect(body.architect_turns).toEqual([ASKED]);
});

test("a canvas edit made before a message is part of the turn's base", async () => {
  navigation.search = new URLSearchParams();
  const fetch = stubApi(
    routes({
      [`POST /architect/drafts/${ASKED}/messages?${Q}`]: () =>
        json(202, { ...PROPOSAL, status: "queued", ops: [], final_text: "" }),
    }),
  );
  renderWithQueries(<WorkflowBuilder workflowId="docs" />);
  await screen.findByRole("heading", { name: "Docs" });
  fireEvent.keyDown(screen.getByRole("button", { name: "Edit step plan" }), { key: "Enter" });
  fireEvent.click(screen.getByRole("menuitem", { name: "Move down" }));
  expect(cards()).toEqual(["ship", "plan"]);

  fireEvent.click(screen.getByRole("button", { name: "Ask the Architect" }));
  const box = await screen.findByLabelText("Message to the Architect");
  fireEvent.change(box, { target: { value: "why this order?" } });
  fireEvent.keyDown(box, { key: "Enter" });

  await waitFor(() =>
    expect(fetch.mock.calls.some(([r]) => r.url.includes("/messages"))).toBe(true),
  );
  const call = fetch.mock.calls.find(([r]) => r.url.includes("/messages"))!;
  const body = (await call[0].clone().json()) as {
    message: string;
    base: { workflow_id: string; base_version: number; pending_ops: GraphOp[] };
  };
  expect(body.message).toBe("why this order?");
  expect(body.base.base_version).toBe(1);
  expect(body.base.pending_ops).toHaveLength(1);
  expect(body.base.pending_ops[0].op).toBe("connect");
});
