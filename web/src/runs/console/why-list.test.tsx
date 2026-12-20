import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { HunkWhy, WhyRef } from "../why";
import { askHref } from "../questions/ask-href";
import { WhyList } from "./why-list";

const ref = (seq: number, note: string | null): WhyRef => ({
  kind: "call",
  runId: null,
  step: "writer",
  seq,
  callId: `c${seq}`,
  note,
  pass: null,
});

const hunk = (id: string, start: number, end: number, last: WhyRef, more = 0): HunkWhy => ({
  id,
  start,
  end,
  last,
  touching: more ? [ref(1, null)] : [],
  more: 0,
});

describe("WhyList", () => {
  it("shows a row for each hunk, with its note as text, and opens its turn", () => {
    const onOpen = vi.fn();
    const onReveal = vi.fn();
    const first = hunk("a", 2, 4, ref(9, "<b>Fix</b> the total"), 1);
    const second = hunk("b", 10, 10, { ...ref(0, null), kind: "gate_edit", seq: null, pass: 1 });
    render(
      <WhyList
        hunks={[first, second]}
        runId="r1"
        onReveal={onReveal}
        onOpen={onOpen}
        defaultOpen
      />,
    );

    const rows = screen.getAllByTestId("why-row");
    expect(rows).toHaveLength(2);
    within(rows[0]!).getByText("Lines 2–4");
    within(rows[0]!).getByText("writer");
    within(rows[0]!).getByText("2 turns");
    // Agent output is text, never markup.
    within(rows[0]!).getByText("<b>Fix</b> the total");
    expect(rows[0]!.querySelector("b")).toBeNull();
    within(rows[1]!).getByText("Edited at the gate");

    fireEvent.click(within(rows[0]!).getByRole("button", { name: "Open turn" }));
    expect(onOpen).toHaveBeenCalledWith(first);
    fireEvent.click(within(rows[1]!).getByText("Line 10"));
    expect(onReveal).toHaveBeenCalledWith(second);
  });

  it("has loading and empty states", () => {
    const { rerender } = render(
      <WhyList hunks={null} runId="r1" onReveal={vi.fn()} onOpen={vi.fn()} defaultOpen />,
    );
    expect(screen.getByRole("status").textContent).toContain("Reading the changes…");
    rerender(<WhyList hunks={[]} runId="r1" onReveal={vi.fn()} onOpen={vi.fn()} defaultOpen />);
    screen.getByText("No change in this file has a recorded writer.");
  });

  it("links each hunk to a question about it when asked to (14.4)", () => {
    const only = hunk("a", 4, 9, ref(9, null));
    render(
      <WhyList
        hunks={[only]}
        runId="r1"
        onReveal={vi.fn()}
        onOpen={vi.fn()}
        askHref={(h) => askHref("r1", "src/app.py", h)}
        defaultOpen
      />,
    );
    expect(screen.getByRole("link", { name: "Ask about this" }).getAttribute("href")).toBe(
      "/runs/r1?ask=1&path=src%2Fapp.py&lines=4-9&step=writer",
    );
  });
});
