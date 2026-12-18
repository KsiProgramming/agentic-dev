import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { API, json, renderWithQueries, stubApi } from "@/testing/api";

import type { HunkWhy, WhyRef } from "../why";
import { TurnPanel } from "./turn-panel";

const RUN = "00000000-0000-4000-8000-000000000001";

const call = (seq: number, extra: Partial<WhyRef> = {}): WhyRef => ({
  kind: "call",
  runId: null,
  step: "writer",
  seq,
  callId: `c${seq}`,
  note: `note ${seq}`,
  pass: null,
  ...extra,
});

function event(seq: number, type: string, payload: Record<string, unknown>) {
  return {
    run_id: RUN,
    seq,
    type,
    node_id: "writer",
    payload,
    created_at: `2026-12-18T10:00:${String(seq % 60).padStart(2, "0")}Z`,
  };
}

const TURN = {
  run_id: RUN,
  step: "writer",
  seq: 12,
  events: [
    event(11, "text_delta", { text: "I will fix the total" }),
    event(12, "tool_call", {
      call_id: "c12",
      name: "repo.write_file",
      arguments: { path: "src/cart.ts", content: "x\n", description: "Fix the total" },
    }),
    event(13, "tool_result", { call_id: "c12", output: "ok", is_error: false }),
    event(14, "message", { text: "Done: **fixed** <script>alert(1)</script>" }),
  ],
};

const hunk = (last: WhyRef, touching: WhyRef[] = []): HunkWhy => ({
  id: "0:2-3",
  start: 2,
  end: 3,
  last,
  touching,
  more: 0,
});

afterEach(() => vi.unstubAllGlobals());

function renderPanel(
  h: HunkWhy,
  selected: WhyRef,
  extra: Partial<Parameters<typeof TurnPanel>[0]> = {},
) {
  return renderWithQueries(
    <TurnPanel
      runId={RUN}
      hunk={h}
      selected={selected}
      onSelect={vi.fn()}
      onClose={vi.fn()}
      baseUrl={API}
      {...extra}
    />,
  );
}

describe("TurnPanel", () => {
  it("shows the turn: its work, the call marked, and the answer as text", async () => {
    stubApi({ [`GET /runs/${RUN}/turns/12`]: () => json(200, TURN) });
    const last = call(12);
    renderPanel(hunk(last), last);

    expect(screen.getByRole("status").textContent).toContain("Loading the turn…");
    const body = await screen.findByTestId("turn-body");
    const marked = body.querySelector("[data-highlighted]");
    expect(marked).not.toBeNull();
    expect(marked?.textContent).toContain("Fix the total");
    // The answer is rendered as text: no script element, the Markdown is formatted.
    expect(body.querySelector("script")).toBeNull();
    expect(body.textContent).toContain("alert(1)");
    expect(body.textContent).toContain("Note: note 12");
    const link = screen.getByRole("link", { name: /Open in console/ });
    expect(link.getAttribute("href")).toBe(`/runs/${RUN}?step=writer&tab=activity`);
  });

  it("lists every turn that touched the hunk and opens another", async () => {
    stubApi({ [`GET /runs/${RUN}/turns/12`]: () => json(200, TURN) });
    const last = call(12);
    const older = call(5);
    const onSelect = vi.fn();
    renderPanel(hunk(last, [older]), last, { onSelect });
    await screen.findByTestId("turn-body");

    const nav = screen.getByRole("navigation", { name: "Turns that touched these lines" });
    expect(within(nav).getAllByRole("button")).toHaveLength(2);
    fireEvent.click(within(nav).getAllByRole("button")[1]!);
    expect(onSelect).toHaveBeenCalledWith(older);
  });

  it("says why no turn is behind lines an approver edited, with no request", () => {
    const fetch = stubApi({});
    const edit: WhyRef = { ...call(0), kind: "gate_edit", seq: null, callId: null, pass: 1 };
    renderPanel(hunk(edit), edit);
    screen.getByText("No agent turn wrote these lines.");
    screen.getByText(/approver edited these lines/);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("fetches the original run's turn for a carried-over hunk", async () => {
    const other = "11111111-2222-4333-8444-555555555555";
    const fetch = stubApi({
      [`GET /runs/${other}/turns/3`]: () => json(200, { ...TURN, run_id: other, seq: 3 }),
    });
    const carried = call(3, { runId: other });
    renderPanel(hunk(carried), carried);
    await screen.findByTestId("turn-body");
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("turn-body").textContent).toContain("Written in run 11111111");
  });

  it("shows an error with Retry, and 'Back to the diff' when asked for", async () => {
    let answer = 404;
    stubApi({
      [`GET /runs/${RUN}/turns/12`]: () =>
        answer === 200 ? json(200, TURN) : json(answer, { detail: "turn_not_found" }),
    });
    const last = call(12);
    const onBack = vi.fn();
    renderPanel(hunk(last), last, { onBack });
    await screen.findByText("That turn is not in the run's log.");
    answer = 200;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.getByTestId("turn-body")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "Back to the diff" }));
    expect(onBack).toHaveBeenCalled();
  });
});
