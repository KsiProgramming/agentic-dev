import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";

import { pendingGate, type PendingGate } from "../gates";
import { runEvent } from "../testing";
import { ApprovalDock } from "./approval-dock";

const TWEAK = { op: "setParam", node_id: "a", path: "instructions", value: "Go, carefully." };
const ADD = {
  op: "addNode",
  node: { type: "agent", id: "c", role: "R", instructions: "Go.", rationale: "Checks a." },
  at: { after: "a" },
};

function proposal(): PendingGate {
  const gate = pendingGate([
    runEvent(1, "run_started"),
    runEvent(2, "checkpoint_reached", {
      kind: "step_failed",
      node_id: "a",
      details: { error: "boom" },
    }),
    runEvent(3, "adaptation_proposed", {
      adaptation_id: "d1",
      class: "structural",
      auto: false,
      ops: [TWEAK, ADD],
      summary: "Sharpened step a.",
    }),
    runEvent(4, "gate_waiting", {
      title: "The Architect proposes a change",
      expires_at: "2099-01-01T00:00:00.000Z",
      adaptation: { draft_id: "d1", class: "structural", kind: "step_failed" },
    }),
  ]);
  if (!gate?.adaptation) throw new Error("the events pause at a proposal");
  return gate;
}

const posted: Record<string, unknown>[] = [];

beforeEach(() => {
  posted.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn<(r: Request) => Promise<Response>>(async (request) => {
      if (new URL(request.url).pathname.endsWith("/approvals") && request.method === "POST") {
        const body = (await request.json()) as Record<string, unknown>;
        posted.push(body);
        return new Response(
          JSON.stringify({ run_id: "r", node_id: body.node_id, decision: body.decision }),
          { status: 202, headers: { "content-type": "application/json" } },
        );
      }
      throw new Error(`unexpected ${request.method} ${request.url}`);
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function showDock() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ApprovalDock runId="r" gate={proposal()} baseUrl="http://api.test" />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

test("the dock names the proposal and offers Accept all and Reject", () => {
  showDock();
  const dock = within(screen.getByTestId("approval-dock"));
  expect(dock.getByRole("heading").textContent).toContain("step 'a' failed");
  expect(dock.getByRole("button", { name: /Accept all/ })).toBeDefined();
  expect(dock.getByRole("button", { name: /^Reject/ })).toBeDefined();
  expect(dock.getByRole("button", { name: "Review changes" })).toBeDefined();
});

test("accepting all posts an approval with no ops chosen", async () => {
  showDock();
  fireEvent.click(screen.getByRole("button", { name: /Accept all/ }));
  await waitFor(() => expect(posted).toHaveLength(1));
  expect(posted[0]).toEqual({ node_id: "summarizer", decision: "approve" });
});

test("accepting some posts only the ticked changes, and a change takes what it needs", async () => {
  showDock();
  fireEvent.click(screen.getByRole("button", { name: "Review changes" }));
  const sheet = await screen.findByTestId("gate-details");
  const boxes = within(sheet).getAllByRole("checkbox");
  expect(boxes).toHaveLength(2);
  fireEvent.click(boxes[1]!); // untick "Add c"
  const accept = within(sheet).getByRole("button", { name: "Accept 1 of 2" });
  fireEvent.click(accept);
  await waitFor(() => expect(posted).toHaveLength(1));
  expect(posted[0]).toEqual({
    node_id: "summarizer",
    decision: "approve",
    adaptation: { ops: [0] },
  });
});

test("with nothing ticked there is nothing to accept", async () => {
  showDock();
  fireEvent.click(screen.getByRole("button", { name: "Review changes" }));
  const sheet = await screen.findByTestId("gate-details");
  for (const box of within(sheet).getAllByRole("checkbox")) fireEvent.click(box);
  const accept = within(sheet).getByRole("button", { name: /^Accept/ }) as HTMLButtonElement;
  expect(accept.disabled).toBe(true);
  expect(within(sheet).getByRole("status").textContent).toContain("Choose at least one change");
});

test("rejecting asks first, then posts a rejection", async () => {
  showDock();
  fireEvent.click(
    within(screen.getByTestId("approval-dock")).getByRole("button", { name: /^Reject/ }),
  );
  const dialog = await screen.findByRole("dialog");
  expect(dialog.textContent).toContain("Reject the Architect's proposal?");
  fireEvent.click(within(dialog).getByRole("button", { name: "Reject proposal" }));
  await waitFor(() => expect(posted).toHaveLength(1));
  expect(posted[0]).toEqual({ node_id: "summarizer", decision: "reject" });
});
