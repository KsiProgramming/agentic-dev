import { fireEvent, render, screen } from "@testing-library/react";
import type { ReactElement } from "react";
import { expect, test, vi } from "vitest";

import { groupChanges } from "@/architect/changes";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { GraphOp } from "@/workflows/ops";

import { adaptationRows, type PendingAdaptation } from "../adaptation";
import { runEvent } from "../testing";
import { AdaptationCard, AdaptationHistory, acceptLabel } from "./adaptation-card";
import type { AdaptationChoice } from "./use-gate-decision";

const OPS = [
  { op: "setParam", node_id: "a", path: "instructions", value: "Go, carefully." },
  {
    op: "addNode",
    node: { type: "agent", id: "c", role: "R", instructions: "Go.", rationale: "Checks a." },
    at: { after: "a" },
  },
] as GraphOp[];

const ADAPTATION: PendingAdaptation = {
  adaptationId: "d1",
  changeClass: "structural",
  kind: "step_failed",
  nodeId: "a",
  text: "step 'a' failed",
  details: { error: "boom <script>alert(1)</script>" },
  ops: OPS,
  summary: "Sharpened **step a**. ![x](http://evil.test/x.png)",
  revision: 1,
};

function choice(selected?: string[]): AdaptationChoice {
  const changes = groupChanges(OPS);
  const set = new Set(selected ?? changes.map((c) => c.id));
  const all = changes.every((c) => set.has(c.id));
  return {
    adaptation: ADAPTATION,
    changes,
    selected: set,
    count: set.size,
    opIndexes: all ? null : [0],
    blocked: set.size === 0 ? "Choose at least one change, or reject the proposal." : null,
    toggle: vi.fn(),
    all: vi.fn(),
  };
}

function view(ui: ReactElement) {
  return render(<TooltipProvider>{ui}</TooltipProvider>);
}

test("the card says what happened in a fixed sentence and shows the rest as text", () => {
  view(<AdaptationCard adaptation={ADAPTATION} choice={choice()} />);
  expect(screen.getByTestId("checkpoint-text").textContent).toBe("step 'a' failed");
  expect(screen.getByText("Structural change")).toBeTruthy();
  // The error is text: no element came out of it, and the image the Architect wrote is dropped.
  expect(document.querySelector("script")).toBeNull();
  expect(document.querySelector("img")).toBeNull();
  expect(screen.getByText(/boom <script>/)).toBeTruthy();
  expect(screen.getByText("step a").tagName).toBe("STRONG");
});

test("every change is a row to tick, and unticking asks the hook", () => {
  const picked = choice();
  view(<AdaptationCard adaptation={ADAPTATION} choice={picked} />);
  const boxes = screen.getAllByRole("checkbox");
  expect(boxes).toHaveLength(2);
  fireEvent.click(boxes[0]!);
  expect(picked.toggle).toHaveBeenCalledOnce();
});

test("nothing ticked says why it cannot be accepted", () => {
  view(<AdaptationCard adaptation={ADAPTATION} choice={choice([])} />);
  expect(screen.getByRole("status").textContent).toContain("Choose at least one change");
});

test("the accept button counts what is ticked", () => {
  expect(acceptLabel(choice())).toBe("Accept all");
  expect(acceptLabel({ ...choice(["change:a"]), opIndexes: [0], count: 1 })).toBe("Accept 1 of 2");
});

test("the history lists each checkpoint with what became of it", () => {
  const rows = adaptationRows([
    runEvent(2, "checkpoint_reached", { kind: "step_failed", node_id: "a", details: {} }),
    runEvent(3, "adaptation_proposed", { adaptation_id: "d", class: "params", ops: [OPS[0]!] }),
    runEvent(4, "adaptation_decided", { outcome: "applied", accepted: [0], source: "auto" }),
    runEvent(5, "spec_adapted", { revision: 2 }),
  ]);
  view(<AdaptationHistory rows={rows} />);
  const row = screen.getByTestId("adaptation-row");
  expect(row.textContent).toContain("Step 'a' failed");
  expect(row.textContent).toContain("Applied on its own (parameter tweak) · Revision 2");
  expect(row.getAttribute("data-state")).toBe("applied");
});

test("no adaptations, no section", () => {
  view(<AdaptationHistory rows={[]} />);
  expect(screen.queryByTestId("adaptations")).toBeNull();
});
