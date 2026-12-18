import type { Page, Route } from "@playwright/test";

import { runSummary } from "../src/runs/testing";

import { apiURL } from "./workspace";

/** A run waiting at a gate whose writer wrote `README.md` three times (14.2), served by the page's
 * own routes instead of a worker: the Inbox review, the turn behind each hunk and nothing else.
 * Everything not listed here goes to the real API. */
export const WHY_RUN = "00000000-0000-4000-8000-0000000000a1";

const BEFORE = ["# Cart", "", "Total: 0", "", "Tax: none", "Shipping: free", "", "End"]
  .map((l) => `${l}\n`)
  .join("");
const AFTER = ["# Cart", "", "Total: sum of items", "", "Tax: 20%", "Shipping: 5", "", "End"]
  .map((l) => `${l}\n`)
  .join("");

const ref = (seq: number, note: string) => ({
  kind: "call",
  run_id: null,
  step: "writer",
  seq,
  call_id: `call-${seq}`,
  note,
  pass: null,
});

/** The gate's `changes`: hunk one (line 3) was written once; hunk two (lines 5 to 6) twice. */
const CHANGES = [
  {
    node_id: "writer",
    path: "README.md",
    old_path: null,
    status: "modified",
    editable: true,
    reason: null,
    before: BEFORE,
    after: AFTER,
    why: {
      ranges: [
        {
          start: 3,
          end: 3,
          last: ref(11, "Total is the sum of the items"),
          touched: [],
          touched_more: 0,
        },
        {
          start: 5,
          end: 6,
          last: ref(21, "Taxes and shipping, as the <i>ticket</i> asks"),
          touched: [ref(15, "First draft of the totals")],
          touched_more: 0,
        },
      ],
      removed: [],
    },
  },
];

function turnOf(seq: number) {
  const base = { run_id: WHY_RUN, node_id: "writer", created_at: "2026-12-18T10:00:00Z" };
  const note =
    seq === 15
      ? "First draft of the totals"
      : seq === 21
        ? "Taxes and shipping, as the <i>ticket</i> asks"
        : "Total is the sum of the items";
  return {
    run_id: WHY_RUN,
    step: "writer",
    seq,
    events: [
      { ...base, seq: seq - 1, type: "text_delta", payload: { text: `${note} <b>now</b>` } },
      {
        ...base,
        seq,
        type: "tool_call",
        payload: {
          call_id: `call-${seq}`,
          name: "repo.write_file",
          arguments: { path: "README.md", content: AFTER, description: note },
        },
      },
      {
        ...base,
        seq: seq + 1,
        type: "tool_result",
        payload: { call_id: `call-${seq}`, output: "ok", is_error: false },
      },
      { ...base, seq: seq + 2, type: "message", payload: { text: `Wrote README.md (${seq}).` } },
    ],
  };
}

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

/** Turns served so far, in order, so a spec can say which ones the panel asked for. */
export const turnsAsked: number[] = [];

export async function mockWhyGate(page: Page): Promise<void> {
  turnsAsked.length = 0;
  const waiting = runSummary({
    id: WHY_RUN,
    status: "waiting",
    finished_at: null,
    duration_ms: null,
    waiting_gate: {
      node_id: "gate",
      title: "Approve the cart notes",
      expires_at: "2999-01-01T00:00:00Z",
    },
  });
  await page.route(`${apiURL}/runs?**`, (route) =>
    json(route, { items: [waiting], next_cursor: null }),
  );
  await page.route(`${apiURL}/runs/${WHY_RUN}/gate`, (route) =>
    json(route, {
      node_id: "gate",
      title: "Approve the cart notes",
      prompt: "Check what the writer changed.",
      artifact: "# Notes",
      changes: CHANGES,
      changes_error: null,
      run_artifacts: [],
      expires_at: "2999-01-01T00:00:00Z",
      select: null,
      on_reject: "cancel",
      changes_left: 0,
      iteration: 1,
      repo: { url: "https://github.com/acme/docs", ref: null },
      base: "main",
      branches: [{ node_id: "writer", branch: `agent/${WHY_RUN}/writer` }],
    }),
  );
  await page.route(new RegExp(`/runs/${WHY_RUN}/turns/\\d+$`), (route) => {
    const seq = Number(route.request().url().split("/").pop());
    turnsAsked.push(seq);
    return json(route, turnOf(seq));
  });
}
