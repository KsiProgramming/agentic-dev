import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi, type Routes } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import type { Draft, DraftEvent } from "./api";
import { DraftView } from "./draft-view";

const navigation = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: navigation.push, replace: vi.fn() }),
}));

const ID = "0b7a1c9e-4d2f-4a6b-8c3d-5e6f7a8b9c0d";
const Q = `workspace_id=${DEFAULT_WORKSPACE_ID}`;
const GET = `GET /architect/drafts/${ID}?${Q}`;
const EVENTS = `GET /architect/drafts/${ID}/events?${Q}`;
const ACCEPT = `POST /architect/drafts/${ID}/accept?${Q}`;
const CANCEL = `POST /architect/drafts/${ID}/cancel?${Q}`;
const CREATE = `POST /architect/drafts?${Q}`;

const SPEC = {
  root: {
    type: "sequence",
    id: "sequence_1",
    steps: [{ type: "agent", id: "write", rationale: "Writes the docs the goal asks for." }],
  },
};
const OPS = [
  { op: "addNode", node: { type: "agent", id: "write" }, at: { after: "agent_1" } },
  { op: "removeNode", node_id: "agent_1" },
];

const VALID: Draft = {
  id: ID,
  goal: "Document the public API",
  repo: "acme/api",
  base: { name: "Docs flow", workflow_id: null, base_version: null },
  mode: "assisted",
  budget_usd: null,
  launch: null,
  run: null,
  provider: "claude",
  model: null,
  copilot_connection_id: null,
  status: "valid",
  failure: null,
  rounds: [{ round: 1, op_count: 2, valid: true, issue_codes: [], op_error_code: null }],
  ops: OPS,
  spec: SPEC,
  issues: [],
  op_error: null,
  usage: { input_tokens: 1200, output_tokens: 300, cost_usd: 0.0423, models: ["gpt-test"] },
  final_text: "A one step draft.",
  attempt: 1,
  created_at: "2026-11-29T10:00:00Z",
  started_at: "2026-11-29T10:00:01Z",
  finished_at: "2026-11-29T10:00:41Z",
  active_ms: 40_000,
  cancel_requested: false,
  accepted_workflow_id: null,
  accepted_version: null,
  accepted_at: null,
  thread_id: "5c1f0e2a-7b3d-4c8e-9a41-6d2b8f7e3c10",
  kind: "goal",
  pending_ops: null,
  decision: null,
  based_on: null,
  estimate: null,
  estimate_before: null,
  estimate_error: null,
};

const EVENT_LIST: DraftEvent[] = [
  {
    seq: 1,
    type: "tool_call",
    payload: {
      type: "tool_call",
      call_id: "c1",
      name: "architect__get_repo_profile",
      arguments: {},
    },
    created_at: "2026-11-29T10:00:02Z",
  },
  {
    seq: 2,
    type: "message",
    payload: { type: "message", text: "A one step draft." },
    created_at: "2026-11-29T10:00:40Z",
  },
];

beforeEach(() => navigation.push.mockReset());
afterEach(() => vi.unstubAllGlobals());

function routes(draft: Partial<Draft> | null, extra: Routes = {}): Routes {
  return {
    [GET]: () => (draft ? json(200, { ...VALID, ...draft }) : json(404, { detail: "no" })),
    [EVENTS]: () => json(200, { items: EVENT_LIST }),
    ...extra,
  };
}

function show() {
  return renderWithQueries(
    <DraftView draftId={ID} workspaceId={DEFAULT_WORKSPACE_ID} baseUrl="http://api.test" />,
  );
}

test("while it loads there is a skeleton", () => {
  stubApi({ [GET]: () => new Promise(() => {}), [EVENTS]: () => new Promise(() => {}) });
  show();

  expect(screen.getByRole("status").textContent).toContain("Loading the draft");
});

test("a draft that is not in the workspace is an empty state with a way back", async () => {
  stubApi(routes(null));
  show();

  expect(await screen.findByText("There is no such draft.")).toBeDefined();
  expect(screen.getByRole("link", { name: "Back to workflows" }).getAttribute("href")).toBe(
    "/workflows",
  );
});

test("a failed load says so and retries", async () => {
  let answer = () => json(500, { detail: "Boom" });
  stubApi({ [GET]: () => answer(), [EVENTS]: () => json(200, { items: [] }) });
  show();

  expect(await screen.findByText("Boom")).toBeDefined();
  answer = () => json(200, VALID);
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));

  expect(await screen.findByText("Document the public API")).toBeDefined();
});

test("a valid draft shows its goal, status, figures, steps with their reasons and activity", async () => {
  stubApi(routes({}));
  show();

  expect(
    await screen.findByRole("heading", { level: 1, name: "Document the public API" }),
  ).toBeDefined();
  expect(screen.getByText("Valid")).toBeDefined();
  expect(screen.getByText("1 of 3")).toBeDefined();
  expect(screen.getByText("$0.0423")).toBeDefined();
  expect(screen.getByText("gpt-test")).toBeDefined();
  expect(screen.getByText("Writes the docs the goal asks for.")).toBeDefined();
  expect(screen.getAllByText("A one step draft.")).not.toHaveLength(0);
  const activity = within(await screen.findByRole("list", { name: "Activity" }));
  expect(activity.getAllByTestId("draft-event")).toHaveLength(2);
  expect(activity.getByText("architect.get_repo_profile")).toBeDefined();
  expect(screen.getByRole("button", { name: "Create workflow" })).toBeDefined();
  expect(screen.queryByRole("button", { name: "Cancel draft" })).toBeNull();
});

test("a queued or running draft offers Cancel and says it is working", async () => {
  stubApi(routes({ status: "running", spec: null, ops: [], usage: null, final_text: "" }));
  show();

  expect(await screen.findByText("Drafting")).toBeDefined();
  expect(screen.getByText(/The Architect is drafting/)).toBeDefined();
  expect(screen.getByRole("button", { name: "Cancel draft" })).toBeDefined();
  expect(screen.queryByRole("button", { name: "Create workflow" })).toBeNull();
});

test("cancelling asks first, then asks the API", async () => {
  const fetch = stubApi(
    routes(
      { status: "running", spec: null, ops: [], usage: null, final_text: "" },
      { [CANCEL]: () => json(202, { draft_id: ID, status: "running" }) },
    ),
  );
  show();

  fireEvent.click(await screen.findByRole("button", { name: "Cancel draft" }));
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(false);
  const dialog = within(await screen.findByRole("alertdialog"));
  fireEvent.click(dialog.getByRole("button", { name: "Cancel draft" }));

  await waitFor(() => expect(fetch.mock.calls.some(([r]) => r.url.includes("/cancel"))).toBe(true));
});

test("a cancelled draft is grey and says so", async () => {
  stubApi(routes({ status: "failed", failure: "cancelled", spec: null, ops: [] }));
  show();

  expect(await screen.findByText("Cancelled")).toBeDefined();
  expect(screen.getByTestId("draft-outcome").textContent).toContain("cancelled");
  expect(screen.queryByRole("button", { name: "Create workflow" })).toBeNull();
});

test("a draft that is not valid lists what is still wrong and offers no accept", async () => {
  stubApi(
    routes({
      status: "invalid",
      issues: [
        { code: "unknown_tool", node_id: "write", message: "agent write: unknown tool 'x'" },
      ],
    }),
  );
  show();

  expect(await screen.findByText("Not valid")).toBeDefined();
  const issue = within(screen.getByTestId("draft-issue"));
  expect(issue.getByText("unknown_tool")).toBeDefined();
  expect(issue.getByText("agent write: unknown tool 'x'")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Create workflow" })).toBeNull();
});

test("a new workflow is named in a dialog, then created, and the canvas opens", async () => {
  let body: unknown;
  stubApi(
    routes(
      {},
      {
        [ACCEPT]: async (request) => {
          body = await request.json();
          return json(201, { workflow_id: "docs-flow", version: 2 });
        },
      },
    ),
  );
  show();

  fireEvent.click(await screen.findByRole("button", { name: "Create workflow" }));
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByLabelText("Name")).toHaveProperty("value", "Docs flow");
  fireEvent.change(dialog.getByLabelText("Name"), { target: { value: "Docs flow two" } });
  fireEvent.click(dialog.getByRole("button", { name: "Create workflow" }));

  await waitFor(() =>
    expect(navigation.push).toHaveBeenCalledWith("/workflows/docs-flow?architect=1"),
  );
  expect(body).toEqual({ name: "Docs flow two" });
});

test("a name that is taken stays in the dialog on the field", async () => {
  stubApi(
    routes(
      {},
      {
        [ACCEPT]: () =>
          json(409, {
            detail: { code: "workflow_exists", message: "workflow docs-flow already exists" },
          }),
      },
    ),
  );
  show();

  fireEvent.click(await screen.findByRole("button", { name: "Create workflow" }));
  const dialog = within(await screen.findByRole("dialog"));
  fireEvent.click(dialog.getByRole("button", { name: "Create workflow" }));

  expect(await dialog.findByText("workflow docs-flow already exists")).toBeDefined();
  expect(navigation.push).not.toHaveBeenCalled();
});

test("a change to a workflow is created at once, with no name asked", async () => {
  let body: unknown;
  stubApi(
    routes(
      { base: { name: null, workflow_id: "docs", base_version: 3 } },
      {
        [ACCEPT]: async (request) => {
          body = await request.json();
          return json(201, { workflow_id: "docs", version: 4 });
        },
      },
    ),
  );
  show();

  fireEvent.click(await screen.findByRole("button", { name: "Create workflow" }));

  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/workflows/docs?architect=1"));
  expect(body).toEqual({});
});

test("a stale base says nothing was saved and offers a new draft with the same goal", async () => {
  let asked: unknown;
  stubApi(
    routes(
      { base: { name: null, workflow_id: "docs", base_version: 1 } },
      {
        [ACCEPT]: () =>
          json(409, {
            detail: {
              code: "version_conflict",
              message: "the workflow is at version 2 now: ask for a new draft",
              latest_version: 2,
            },
          }),
        [CREATE]: async (request) => {
          asked = await request.json();
          return json(202, { ...VALID, id: "next-draft" });
        },
      },
    ),
  );
  show();

  fireEvent.click(await screen.findByRole("button", { name: "Create workflow" }));
  const refusal = within(await screen.findByTestId("accept-refusal"));
  expect(refusal.getByText(/at version 2 now/)).toBeDefined();
  expect(refusal.getByText(/Nothing was saved/)).toBeDefined();
  fireEvent.click(refusal.getByRole("button", { name: "Draft again" }));

  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/workflows/drafts/next-draft"));
  expect(asked).toMatchObject({
    goal: "Document the public API",
    repo: "acme/api",
    base: { workflow_id: "docs" },
    provider: "claude",
  });
});

test("an accepted draft links to its workflow and cannot be accepted again", async () => {
  stubApi(routes({ accepted_workflow_id: "docs-flow", accepted_version: 2 }));
  show();

  const note = within(await screen.findByTestId("draft-accepted"));
  expect(note.getByRole("link", { name: "docs-flow" }).getAttribute("href")).toBe(
    "/workflows/docs-flow",
  );
  expect(screen.getByRole("link", { name: "Open workflow" }).getAttribute("href")).toBe(
    "/workflows/docs-flow?architect=1",
  );
  expect(screen.queryByRole("button", { name: "Create workflow" })).toBeNull();
});

test("the goal, a reason and the final text are shown as text, never as markup", async () => {
  const html = '<img src=x onerror="alert(1)"> <b>bold</b>';
  stubApi(
    routes({
      goal: html,
      final_text: `${html} <script>alert(1)</script>`,
      spec: {
        root: { type: "sequence", id: "s", steps: [{ type: "agent", id: "a", rationale: html }] },
      },
    }),
  );
  const { container } = show();

  expect(await screen.findByRole("heading", { level: 1, name: html })).toBeDefined();
  expect(screen.getAllByText(html).length).toBeGreaterThan(1);
  expect(container.querySelector("img")).toBeNull();
  expect(container.querySelector("b")).toBeNull();
  expect(container.querySelector("script")).toBeNull();
});

test("an activity that cannot load says so and retries, apart from the draft", async () => {
  let answer = () => json(500, { detail: "Events boom" });
  stubApi({ ...routes({}), [EVENTS]: () => answer() });
  show();

  expect(await screen.findByText("Events boom")).toBeDefined();
  expect(screen.getByRole("heading", { level: 1 })).toBeDefined();
  answer = () => json(200, { items: EVENT_LIST });
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));

  expect(await screen.findAllByTestId("draft-event")).toHaveLength(2);
});

const ESTIMATE: NonNullable<Draft["estimate"]> = {
  agents: { min: 2, max: 5 },
  cost_usd: { low: 0.4, high: 0.9 },
  active_ms: { low: 60_000, high: 180_000 },
  basis: "past_runs",
  runs_used: 7,
  based_on: "generate-docs",
  unpriced_nodes: [],
  estimator_version: 1,
};

test("a draft from a template says so and shows its estimate and what it rests on", async () => {
  stubApi(
    routes({
      based_on: { template_id: "generate-docs", template_name: "Generate docs", parameters: {} },
      estimate: ESTIMATE,
    }),
  );
  show();

  expect((await screen.findByTestId("draft-based-on")).textContent).toBe("Based on Generate docs");
  const strip = within(screen.getByRole("region", { name: "Estimate" }));
  expect(strip.getByText("Estimated cost")).toBeDefined();
  expect(strip.getByText("Estimated time")).toBeDefined();
  expect(strip.getByText("Active time, 2–5 agents")).toBeDefined();
  expect(screen.getByTestId("estimate-basis").textContent).toBe(
    "From 7 past runs of Generate docs.",
  );
});

test("a draft built from primitives says so, with a list price basis", async () => {
  stubApi(
    routes({
      estimate: { ...ESTIMATE, basis: "list_prices", runs_used: 0, based_on: null },
    }),
  );
  show();

  expect((await screen.findByTestId("draft-based-on")).textContent).toBe("Built from primitives");
  expect(screen.getByTestId("estimate-basis").textContent).toBe(
    "From list prices and the repo profile: no past runs yet.",
  );
});

test("a draft with no estimate shows no tiles, and a failed one says it is unavailable", async () => {
  stubApi(routes({ status: "invalid", spec: null }));
  const first = show();
  expect(await screen.findByText("Not valid")).toBeDefined();
  expect(screen.queryByText("Estimated cost")).toBeNull();
  expect(screen.queryByTestId("estimate-unavailable")).toBeNull();
  first.unmount();

  stubApi(routes({ estimate_error: "estimate_failed" }));
  show();
  expect(await screen.findByTestId("estimate-unavailable")).toBeDefined();
  expect(screen.queryByText("Estimated cost")).toBeNull();
});

test("an edit draft names the workflow it changes and not a template", async () => {
  stubApi(routes({ base: { name: null, workflow_id: "docs", base_version: 1 } }));
  show();

  await screen.findByText(/Changes/);
  expect(screen.queryByTestId("draft-based-on")).toBeNull();
});

// --- 9.11: a draft from a Markdown file ----------------------------------------------------------

const GOAL_FILE = `GET /architect/drafts/${ID}/goal-file?${Q}`;
const FILE = {
  source: "upload" as const,
  name: "export.md",
  path: null,
  ref: null,
  size: 40,
  sha256: "a".repeat(64),
};
const FILED: Partial<Draft> = {
  goal: "",
  goal_file: FILE,
  outline: [
    { id: "§1", level: 1, title: "Export", start_line: 1, end_line: 6 },
    { id: "§1.1", level: 2, title: "Goals", start_line: 3, end_line: 6 },
  ],
  spec: {
    root: {
      type: "sequence",
      id: "sequence_1",
      steps: [{ type: "agent", id: "write", rationale: "§1.1: Writes what the goals ask." }],
    },
  },
};

test("a draft from a file is titled by it, names it in the header and shows each node's sections", async () => {
  stubApi(routes(FILED));
  show();

  expect(await screen.findByRole("heading", { level: 1, name: "From export.md" })).toBeDefined();
  expect(screen.getByTestId("draft-goal-file").textContent).toContain("export.md");
  const node = screen.getAllByTestId("draft-node").find((n) => within(n).queryByText("write"))!;
  expect(within(node).getByTestId("draft-node-sections").textContent).toBe("§1.1 Goals");
});

test("the goal file is read only when its disclosure opens, and shown as sanitised Markdown", async () => {
  const fetch = stubApi(
    routes(FILED, {
      [GOAL_FILE]: () =>
        json(200, {
          file: FILE,
          text: "# Export\n\nAdmins <script>alert(1)</script> export orders.\n\n![x](http://evil/x.png)\n",
        }),
    }),
  );
  const { container } = show();

  const trigger = await screen.findByRole("button", { name: /Goal file/ });
  expect(fetch.mock.calls.some(([r]) => r.url.includes("/goal-file"))).toBe(false);
  fireEvent.click(trigger);

  expect(await screen.findByText(/export orders/)).toBeDefined();
  expect(container.querySelector("script")).toBeNull();
  expect(container.querySelector("img")).toBeNull();
  expect(fetch.mock.calls.filter(([r]) => r.url.includes("/goal-file"))).toHaveLength(1);
});

test("a goal file that cannot be read shows an error with Retry", async () => {
  let fail = true;
  stubApi(
    routes(FILED, {
      [GOAL_FILE]: () =>
        fail
          ? json(500, { detail: "Boom" })
          : json(200, { file: FILE, text: "# Export\n\nBack again.\n" }),
    }),
  );
  show();

  fireEvent.click(await screen.findByRole("button", { name: /Goal file/ }));
  const retry = await screen.findByRole("button", { name: "Retry" });
  fail = false;
  fireEvent.click(retry);

  expect(await screen.findByText("Back again.")).toBeDefined();
});

test("a draft with a goal line keeps it as its title, and one with no file has no disclosure", async () => {
  stubApi(routes({ goal_file: FILE, goal: "Plan the work" }));
  show();
  expect(await screen.findByRole("heading", { level: 1, name: "Plan the work" })).toBeDefined();
});

test("a draft without a goal file shows no Goal file section", async () => {
  stubApi(routes({}));
  show();
  await screen.findByRole("heading", { level: 1, name: "Document the public API" });
  expect(screen.queryByTestId("goal-file")).toBeNull();
  expect(screen.queryByTestId("draft-goal-file")).toBeNull();
});
