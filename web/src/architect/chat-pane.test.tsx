import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { Edit } from "@/workflows/edits";
import type { GraphOp } from "@/workflows/ops";
import {
  CLAUDE,
  CONNECTIONS_PATH,
  json,
  renderWithQueries,
  stubApi,
  type Routes,
} from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { ArchitectChat, activityLine, type ProposalPreview } from "./chat-pane";
import type { Draft } from "./api";

const WS = DEFAULT_WORKSPACE_ID;
const Q = `workspace_id=${WS}`;
const THREAD = "5c1f0e2a-7b3d-4c8e-9a41-6d2b8f7e3c10";
const FIRST = "0b7a1c9e-4d2f-4a6b-8c3d-5e6f7a8b9c0d";
const ASKED = "1c8b2d0f-5e3a-4b7c-9d4e-6f7a8b9c0d1e";
const THREADS = `GET /architect/threads?${Q}&workflow_id=docs`;
const GET_THREAD = `GET /architect/threads/${THREAD}?${Q}`;
const MESSAGE = `POST /architect/drafts/${ASKED}/messages?${Q}`;
const DECISION = `POST /architect/drafts/${ASKED}/decision?${Q}`;

interface Fixture {
  message: string;
  base: { root: { steps: { id: string }[] } };
  ops: GraphOp[];
}
const fixture = JSON.parse(
  readFileSync(
    resolve(__dirname, "../../../schemas/fixtures/architect/chat-proposal.json"),
    "utf8",
  ),
) as Fixture;

function turn(over: Partial<Draft>): Draft {
  return {
    id: FIRST,
    goal: "Document the public API",
    repo: "acme/api",
    base: { name: null, workflow_id: "docs", base_version: 1 },
    mode: "assisted",
    budget_usd: null,
    launch: null,
    run: null,
    provider: "claude",
    model: null,
    copilot_connection_id: null,
    status: "answered",
    failure: null,
    rounds: [],
    ops: [],
    spec: null,
    issues: [],
    op_error: null,
    usage: { input_tokens: 1000, output_tokens: 200, cost_usd: 0.03, models: ["m"] },
    final_text: "Because the repo has two packages.",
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
    ...over,
  };
}

const QUESTION = turn({ id: FIRST, goal: "why two steps?" });
const PROPOSAL = turn({
  id: ASKED,
  goal: "add a reviewer before the PR",
  status: "valid",
  final_text: "I added a reviewer and a report step.",
  ops: fixture.ops as unknown as Draft["ops"],
  rounds: [{ round: 1, op_count: 3, valid: true, issue_codes: [], op_error_code: null }],
});

function threadOf(turns: Draft[]) {
  return {
    id: THREAD,
    workflow_id: "docs",
    repo: "acme/api",
    provider: "claude",
    model: null,
    copilot_connection_id: null,
    created_at: "2026-11-30T10:00:00Z",
    turns,
  };
}

function row() {
  return {
    id: THREAD,
    workflow_id: "docs",
    repo: "acme/api",
    provider: "claude",
    first_message: "why two steps?",
    turns: 2,
    last_status: "valid",
    created_at: "2026-11-30T10:00:00Z",
  };
}

function routes(turns: Draft[] | null, extra: Routes = {}): Routes {
  return {
    [THREADS]: () => json(200, { items: turns ? [row()] : [] }),
    [GET_THREAD]: () => json(200, threadOf(turns ?? [])),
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

interface Handlers {
  onPreview: ReturnType<typeof vi.fn<(p: ProposalPreview | null) => void>>;
  onAccept: ReturnType<typeof vi.fn<(e: Edit) => boolean>>;
}

function show(
  over: { spec?: unknown; pendingOps?: GraphOp[]; active?: boolean; readOnly?: boolean } = {},
): Handlers {
  const handlers: Handlers = { onPreview: vi.fn(), onAccept: vi.fn(() => true) };
  renderWithQueries(
    <ArchitectChat
      workspaceId={WS}
      workflowId="docs"
      baseVersion={1}
      pendingOps={over.pendingOps ?? []}
      spec={over.spec ?? fixture.base}
      active={over.active ?? true}
      readOnly={over.readOnly ?? false}
      onPreview={handlers.onPreview}
      onAccept={handlers.onAccept}
      baseUrl="http://api.test"
    />,
  );
  return handlers;
}

const lastPreview = (h: Handlers) => h.onPreview.mock.calls.at(-1)?.[0] ?? null;

beforeEach(() => vi.unstubAllGlobals());
afterEach(() => vi.unstubAllGlobals());

test("while it loads there is a skeleton", () => {
  stubApi({ [THREADS]: () => new Promise(() => {}) });
  show();

  expect(screen.getByRole("status").textContent).toContain("Loading the conversation");
});

test("a failed load says so and retries", async () => {
  let answer: () => Response = () => json(500, { detail: "Boom" });
  stubApi(routes(null, { [THREADS]: () => answer() }));
  show();

  expect(await screen.findByText("Boom")).toBeDefined();
  answer = () => json(200, { items: [] });
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));

  expect(
    await screen.findByText("Ask the Architect to change this workflow or explain it."),
  ).toBeDefined();
});

test("a workflow with no conversation asks the repo and the provider with the first message", async () => {
  const fetch = stubApi(
    routes(null, {
      [`POST /architect/threads?${Q}`]: () => json(202, { ...PROPOSAL, status: "queued" }),
    }),
  );
  show();

  await screen.findByText("Ask the Architect to change this workflow or explain it.");
  expect(screen.getByLabelText("Repository")).toBeDefined();
  expect(
    screen.getByRole("group", { name: /provider/i }) ?? screen.getByText(/Claude/),
  ).toBeDefined();
  fireEvent.change(screen.getByLabelText("Repository"), { target: { value: "acme/api" } });
  fireEvent.change(screen.getByLabelText("Message to the Architect"), {
    target: { value: "add a reviewer before the PR" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));

  await waitFor(() =>
    expect(fetch.mock.calls.some(([r]) => r.method === "POST" && r.url.includes("/threads"))).toBe(
      true,
    ),
  );
  const call = fetch.mock.calls.find(
    ([r]) => r.method === "POST" && r.url.includes("/architect/threads?"),
  )!;
  const body = (await call[0].clone().json()) as Record<string, unknown>;
  expect(body).toMatchObject({
    message: "add a reviewer before the PR",
    repo: "acme/api",
    workflow_id: "docs",
    provider: "claude",
    base: { workflow_id: "docs", base_version: 1 },
  });
});

test("a question is answered as text with no proposal, rounds and cost", async () => {
  stubApi(
    routes([
      turn({
        ...QUESTION,
        final_text:
          "**two** packages.\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>",
      }),
    ]),
  );
  const handlers = show();

  const item = await screen.findByTestId("architect-turn");
  expect(within(item).getByText("why two steps?")).toBeDefined();
  expect(within(item).getByText("Answered")).toBeDefined();
  expect(item.textContent).toContain("two packages");
  expect(item.querySelector("script")).toBeNull();
  expect(item.querySelector("img")).toBeNull();
  expect(within(item).queryByText(/0 rounds/)).toBeNull();
  expect(screen.queryByTestId("proposal-block")).toBeNull();
  expect(lastPreview(handlers)).toBeNull();
});

test("a proposal lists its changes with their reasons, all ticked, and previews them all", async () => {
  stubApi(routes([QUESTION, PROPOSAL]));
  const handlers = show();

  const block = await screen.findByTestId("proposal-block");
  const list = within(block).getByRole("list", { name: "Changes" });
  expect(within(list).getAllByRole("checkbox")).toHaveLength(3);
  expect(within(list).getByText("reviewer")).toBeDefined();
  expect(within(list).getByText(/Checks the change before the pull request/)).toBeDefined();
  expect(within(block).getByRole("button", { name: "Accept selected (3)" })).toBeDefined();
  await waitFor(() => expect(lastPreview(handlers)?.ops).toHaveLength(3));
  expect(lastPreview(handlers)?.turnId).toBe(ASKED);
});

test("ticking a change ticks what it needs, and unticking one unticks what needs it", async () => {
  stubApi(routes([QUESTION, PROPOSAL]));
  const handlers = show();
  const block = await screen.findByTestId("proposal-block");
  const box = (name: RegExp) => within(block).getByRole("checkbox", { name });

  fireEvent.click(box(/Add reviewer/)); // untick: the report step needs it
  expect(box(/Add reviewer/).getAttribute("aria-checked")).toBe("false");
  expect(box(/Add report/).getAttribute("aria-checked")).toBe("false");
  expect(within(block).getByRole("button", { name: "Accept selected (1)" })).toBeDefined();
  await waitFor(() => expect(lastPreview(handlers)?.ops).toHaveLength(1));

  fireEvent.click(box(/Add report/)); // tick it again: it brings the reviewer back
  expect(box(/Add reviewer/).getAttribute("aria-checked")).toBe("true");
  expect(within(block).getByRole("button", { name: "Accept selected (3)" })).toBeDefined();
});

test("an unticked change that needs another says ticking it also adds it", async () => {
  stubApi(routes([PROPOSAL]));
  show();
  const block = await screen.findByTestId("proposal-block");
  expect(within(block).queryByText(/Also adds/)).toBeNull();

  fireEvent.click(within(block).getByRole("checkbox", { name: /Add reviewer/ }));

  expect(within(block).getByText(/Also adds/).textContent).toContain("reviewer");
});

test("Accept selected hands the chosen ops to the canvas as one edit and records the decision", async () => {
  const fetch = stubApi(
    routes([QUESTION, PROPOSAL], { [DECISION]: () => new Response(null, { status: 204 }) }),
  );
  const handlers = show();
  const block = await screen.findByTestId("proposal-block");
  fireEvent.click(within(block).getByRole("checkbox", { name: /Change plan/ }));

  fireEvent.click(within(block).getByRole("button", { name: "Accept selected (2)" }));

  expect(handlers.onAccept).toHaveBeenCalledTimes(1);
  const edit = handlers.onAccept.mock.calls[0][0];
  expect(edit.label).toBe("Architect: add a reviewer before the PR");
  expect(edit.architectTurn).toBe(ASKED);
  expect(edit.ops).toEqual([fixture.ops[0], fixture.ops[2]]);
  await waitFor(() =>
    expect(fetch.mock.calls.some(([r]) => r.url.includes("/decision"))).toBe(true),
  );
  const call = fetch.mock.calls.find(([r]) => r.url.includes("/decision"))!;
  expect(await call[0].clone().json()).toEqual({
    outcome: "partial",
    changes: [
      { id: "add:reviewer", accepted: true },
      { id: "change:plan", accepted: false },
      { id: "add:report", accepted: true },
    ],
  });
});

test("when the canvas refuses the edit, nothing is recorded", async () => {
  const fetch = stubApi(routes([PROPOSAL]));
  const handlers = show();
  handlers.onAccept.mockReturnValue(false);
  const block = await screen.findByTestId("proposal-block");

  fireEvent.click(within(block).getByRole("button", { name: "Accept all" }));

  expect(fetch.mock.calls.some(([r]) => r.url.includes("/decision"))).toBe(false);
});

test("Reject records the decision and takes nothing", async () => {
  const fetch = stubApi(
    routes([PROPOSAL], { [DECISION]: () => new Response(null, { status: 204 }) }),
  );
  const handlers = show();
  const block = await screen.findByTestId("proposal-block");

  fireEvent.click(within(block).getByRole("button", { name: "Reject" }));

  await waitFor(() =>
    expect(fetch.mock.calls.some(([r]) => r.url.includes("/decision"))).toBe(true),
  );
  const call = fetch.mock.calls.find(([r]) => r.url.includes("/decision"))!;
  expect(((await call[0].clone().json()) as { outcome: string }).outcome).toBe("rejected");
  expect(handlers.onAccept).not.toHaveBeenCalled();
});

test("a decided proposal reads as its decision, with no actions", async () => {
  stubApi(
    routes([
      turn({
        ...PROPOSAL,
        decision: {
          outcome: "partial",
          changes: [
            { id: "add:reviewer", accepted: true },
            { id: "change:plan", accepted: false },
            { id: "add:report", accepted: true },
          ],
          decided_at: "2026-11-30T10:05:00Z",
        },
      }),
    ]),
  );
  const handlers = show();

  const block = await screen.findByTestId("proposal-block");
  expect(within(block).getByText("Accepted 2 of 3 changes")).toBeDefined();
  expect(within(block).getByText(/Refused · Change/)).toBeDefined();
  expect(within(block).queryByRole("button")).toBeNull();
  expect(lastPreview(handlers)).toBeNull();
});

test("a proposal that no longer applies to the canvas says to ask again and offers only Reject", async () => {
  stubApi(routes([PROPOSAL]));
  const handlers = show({
    spec: {
      ...fixture.base,
      root: { ...fixture.base.root, steps: [{ id: "other", type: "agent" }] },
    },
  });

  const block = await screen.findByTestId("proposal-block");
  expect(within(block).getByText("The workflow changed since you asked; ask again.")).toBeDefined();
  expect(within(block).queryByRole("button", { name: /Accept/ })).toBeNull();
  expect(within(block).getByRole("button", { name: "Reject" })).toBeDefined();
  expect(lastPreview(handlers)).toBeNull();
});

test("a proposal that ended not valid shows what is still wrong and nothing to accept", async () => {
  stubApi(
    routes([
      turn({
        ...PROPOSAL,
        status: "invalid",
        issues: [{ code: "unknown_tool", message: "no such tool", node_id: "reviewer" }],
      }),
    ]),
  );
  const handlers = show();

  const block = await screen.findByTestId("proposal-block");
  expect(within(block).getByText(/no such tool/)).toBeDefined();
  expect(within(block).queryByRole("button", { name: /Accept/ })).toBeNull();
  expect(lastPreview(handlers)).toBeNull();
});

test("no preview is drawn while another tab is shown", async () => {
  stubApi(routes([PROPOSAL]));
  const handlers = show({ active: false });

  await screen.findByTestId("proposal-block");

  expect(lastPreview(handlers)).toBeNull();
});

test("a running turn shows its status, its latest activity and Stop, and the composer waits", async () => {
  const running = turn({ ...PROPOSAL, status: "running", final_text: "", ops: [], usage: null });
  const fetch = stubApi(
    routes([running], {
      [`GET /architect/drafts/${ASKED}/events?${Q}`]: () =>
        json(200, {
          items: [
            {
              seq: 1,
              type: "tool_call",
              payload: { type: "tool_call", name: "architect__get_repo_profile" },
              created_at: "2026-11-30T10:00:02Z",
            },
          ],
        }),
      [`POST /architect/drafts/${ASKED}/cancel?${Q}`]: () =>
        json(202, { draft_id: ASKED, status: "running" }),
    }),
  );
  show();

  expect(await screen.findByText("Reading the repo profile…")).toBeDefined();
  expect(screen.getByText("Drafting")).toBeDefined();
  expect(screen.getByLabelText("Message to the Architect")).toHaveProperty("disabled", true);
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  await waitFor(() => expect(fetch.mock.calls.some(([r]) => r.url.includes("/cancel"))).toBe(true));
});

test("a turn that failed says why in words", async () => {
  stubApi(
    routes([
      turn({ ...PROPOSAL, status: "failed", failure: "base_not_found", final_text: "", ops: [] }),
    ]),
  );
  show();

  expect(await screen.findByText("The workflow changed since you asked; ask again.")).toBeDefined();
});

test("Enter sends the message with the canvas's unsaved edits, Shift+Enter adds a line", async () => {
  const fetch = stubApi(
    routes([QUESTION], { [MESSAGE.replace(ASKED, FIRST)]: () => json(202, PROPOSAL) }),
  );
  const pending: GraphOp[] = [{ op: "removeNode", node_id: "ship" }];
  show({ pendingOps: pending });
  const box = await screen.findByLabelText("Message to the Architect");

  fireEvent.change(box, { target: { value: "make it faster" } });
  fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
  expect(fetch.mock.calls.some(([r]) => r.url.includes("/messages"))).toBe(false);
  fireEvent.keyDown(box, { key: "Enter" });

  await waitFor(() =>
    expect(fetch.mock.calls.some(([r]) => r.url.includes("/messages"))).toBe(true),
  );
  const call = fetch.mock.calls.find(([r]) => r.url.includes("/messages"))!;
  expect(await call[0].clone().json()).toEqual({
    message: "make it faster",
    base: { workflow_id: "docs", base_version: 1, pending_ops: pending },
  });
});

test("the composer counts characters and refuses an empty or too long message", async () => {
  const fetch = stubApi(routes([QUESTION]));
  show();
  const box = await screen.findByLabelText("Message to the Architect");

  fireEvent.change(box, { target: { value: "hello" } });
  expect(screen.getByText("5 / 4000")).toBeDefined();
  fireEvent.change(box, { target: { value: "   " } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(
    await screen.findByText("Write what you want the Architect to do or explain."),
  ).toBeDefined();
  fireEvent.change(box, { target: { value: "x".repeat(4001) } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText(/at most 4000/)).toBeDefined();
  expect(fetch.mock.calls.some(([r]) => r.url.includes("/messages"))).toBe(false);
});

test("a refusal of the API is shown under the composer", async () => {
  stubApi(
    routes([QUESTION], {
      [MESSAGE.replace(ASKED, FIRST)]: () =>
        json(409, { detail: { code: "turn_in_progress", message: "busy" } }),
    }),
  );
  show();
  fireEvent.change(await screen.findByLabelText("Message to the Architect"), {
    target: { value: "again" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));

  expect(
    await screen.findByText("The Architect is still working on the last message."),
  ).toBeDefined();
});

test("New conversation starts a fresh thread that asks for the repo again", async () => {
  stubApi(routes([QUESTION]));
  show();

  fireEvent.click(await screen.findByRole("button", { name: "New conversation" }));

  expect(await screen.findByLabelText("Repository")).toBeDefined();
  expect(
    screen.getByText("Ask the Architect to change this workflow or explain it."),
  ).toBeDefined();
});

test("an older version cannot be asked about", async () => {
  stubApi(routes(null));
  show({ readOnly: true });

  expect(await screen.findByText(/Open the latest to talk to the Architect/)).toBeDefined();
  expect(screen.queryByLabelText("Message to the Architect")).toBeNull();
});

test("the activity line follows the last thing the Architect did", () => {
  expect(activityLine([])).toBe("Thinking…");
  expect(
    activityLine([
      { type: "tool_call", payload: { name: "architect__list_primitives" } },
      { type: "tool_call", payload: { name: "architect__propose_ops" } },
    ]),
  ).toBe("Checking a proposal…");
  expect(activityLine([{ type: "tool_call", payload: { name: "architect__odd" } }])).toBe(
    "Calling odd…",
  );
});

const AFTER: NonNullable<Draft["estimate"]> = {
  agents: { min: 3, max: 6 },
  cost_usd: { low: 0.4, high: 0.9 },
  active_ms: { low: 60_000, high: 180_000 },
  basis: "past_runs",
  runs_used: 4,
  based_on: "docs",
  unpriced_nodes: [],
  estimator_version: 1,
};

test("a proposal shows the estimate after the change and what it adds", async () => {
  stubApi(
    routes([
      {
        ...PROPOSAL,
        estimate: AFTER,
        estimate_before: { ...AFTER, cost_usd: { low: 0.2, high: 0.4 } },
      },
    ]),
  );
  show();

  const block = await screen.findByTestId("proposal-block");

  expect(within(block).getByTestId("proposal-estimate").textContent).toContain("per run");
  expect(within(block).getByTestId("estimate-delta").textContent).toMatch(/^\+/);
});

test("a proposal with no estimate shows none", async () => {
  stubApi(routes([PROPOSAL]));
  show();

  const block = await screen.findByTestId("proposal-block");

  expect(within(block).queryByTestId("proposal-estimate")).toBeNull();
});

// --- 9.11: a file attached to a message -----------------------------------------------------------

test("Attach a file adds the field, sends the repo path with the message and clears it after", async () => {
  const fetch = stubApi(
    routes([QUESTION], { [MESSAGE.replace(ASKED, FIRST)]: () => json(202, PROPOSAL) }),
  );
  show();
  const box = await screen.findByLabelText("Message to the Architect");

  expect(screen.queryByLabelText("Attached file: path in the repository")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Attach a file" }));
  fireEvent.mouseDown(screen.getByRole("tab", { name: "From the repo" }));
  fireEvent.click(screen.getByRole("tab", { name: "From the repo" }));
  fireEvent.change(screen.getByLabelText("Attached file: path in the repository"), {
    target: { value: "docs/spec.md" },
  });
  fireEvent.change(box, { target: { value: "add the tests for §3" } });
  fireEvent.keyDown(box, { key: "Enter" });

  await waitFor(() =>
    expect(fetch.mock.calls.some(([r]) => r.url.includes("/messages"))).toBe(true),
  );
  const call = fetch.mock.calls.find(([r]) => r.url.includes("/messages"))!;
  expect(await call[0].clone().json()).toMatchObject({
    message: "add the tests for §3",
    goal_file: { source: "repo", path: "docs/spec.md" },
  });
  // The next message does not attach it again: the API keeps the latest file in effect.
  await waitFor(() =>
    expect(screen.queryByLabelText("Attached file: path in the repository")).toBeNull(),
  );
  expect(screen.getByRole("button", { name: "Attach a file" })).toBeDefined();
});

test("an attached file that is not Markdown is refused before anything is sent", async () => {
  const fetch = stubApi(routes([QUESTION]));
  show();
  const box = await screen.findByLabelText("Message to the Architect");

  fireEvent.click(screen.getByRole("button", { name: "Attach a file" }));
  fireEvent.mouseDown(screen.getByRole("tab", { name: "From the repo" }));
  fireEvent.click(screen.getByRole("tab", { name: "From the repo" }));
  fireEvent.change(screen.getByLabelText("Attached file: path in the repository"), {
    target: { value: "docs/notes.txt" },
  });
  fireEvent.change(box, { target: { value: "use it" } });
  fireEvent.keyDown(box, { key: "Enter" });

  expect(await screen.findByText("Give a Markdown file (.md).")).toBeDefined();
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(false);
});

test("the thread header names the file in effect", async () => {
  stubApi(
    routes([QUESTION], {
      [GET_THREAD]: () =>
        json(200, {
          ...threadOf([QUESTION]),
          goal_file: {
            source: "upload",
            name: "export.md",
            path: null,
            ref: null,
            size: 3,
            sha256: "a".repeat(64),
          },
        }),
    }),
  );
  show();

  expect((await screen.findByTestId("thread-file")).textContent).toBe("export.md");
});
