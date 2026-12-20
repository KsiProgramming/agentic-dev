import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";

import { pendingGate, type PendingGate } from "../gates";
import { runEvent } from "../testing";
import { ApprovalDock } from "./approval-dock";

const RECORD = {
  node_id: "run_record",
  tool: "github.pushRunRecord",
  action: "push_record",
  optional: true,
  summary: "Push the run record to agentic/runs/v1 on acme/shop",
  target: { kind: "repo", label: "acme/shop", url: "https://github.com/acme/shop" },
  fields: { include_prompts: false, public: false },
  body: "# Run record",
  pending: [],
  error: null,
};

function gateWith(plan: object, title = "Open the pull request?"): PendingGate {
  const gate = pendingGate([
    runEvent(1, "run_started"),
    runEvent(2, "gate_waiting", {
      title,
      expires_at: "2099-01-01T00:00:00.000Z",
      plans: [plan],
    }),
  ]);
  if (!gate) throw new Error("the events pause at a gate");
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

function showDock(gate: PendingGate) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ApprovalDock runId="r" gate={gate} baseUrl="http://api.test" />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

async function openDetails() {
  fireEvent.click(screen.getByRole("button", { name: "Review details" }));
  return within(await screen.findByTestId("gate-details"));
}

test("approving without ticking the record sends no approve_writes", async () => {
  showDock(gateWith(RECORD));
  const sheet = await openDetails();
  expect((sheet.getByRole("checkbox") as HTMLElement).getAttribute("aria-checked")).toBe("false");
  fireEvent.click(sheet.getByRole("button", { name: /^Approve/ }));
  await waitFor(() => expect(posted).toHaveLength(1));
  expect(posted[0]).toEqual({ node_id: "summarizer", decision: "approve" });
});

test("ticking the record sends its write id as approve_writes", async () => {
  showDock(gateWith(RECORD));
  const sheet = await openDetails();
  fireEvent.click(sheet.getByRole("checkbox"));
  fireEvent.click(sheet.getByRole("button", { name: /^Approve/ }));
  await waitFor(() => expect(posted).toHaveLength(1));
  expect(posted[0]).toEqual({
    node_id: "summarizer",
    decision: "approve",
    approve_writes: ["run_record"],
  });
});

test("rejecting never sends approve_writes, even when the record was ticked", async () => {
  showDock(gateWith(RECORD));
  const sheet = await openDetails();
  fireEvent.click(sheet.getByRole("checkbox"));
  fireEvent.click(sheet.getByRole("button", { name: /^Reject/ }));
  const dialog = await screen.findByRole("dialog", { name: /Reject/ });
  fireEvent.click(within(dialog).getByRole("button", { name: /^Reject/ }));
  await waitFor(() => expect(posted).toHaveLength(1));
  expect(posted[0]).toEqual({ node_id: "summarizer", decision: "reject" });
});

test("the record's own gate has no checkbox: plain Approve and Reject", async () => {
  showDock(gateWith({ ...RECORD, optional: false }, "Push the run record?"));
  const dock = within(screen.getByTestId("approval-dock"));
  expect(dock.getByRole("button", { name: /^Reject/ })).toBeTruthy();
  const sheet = await openDetails();
  expect(sheet.queryByRole("checkbox")).toBeNull();
  expect(sheet.queryByRole("button", { name: /^Approve/ })).toBeNull();
  fireEvent.click(sheet.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByTestId("gate-details")).toBeNull());
  fireEvent.click(dock.getByRole("button", { name: /^Approve/ }));
  await waitFor(() => expect(posted).toHaveLength(1));
  expect(posted[0]).toEqual({ node_id: "summarizer", decision: "approve" });
});
