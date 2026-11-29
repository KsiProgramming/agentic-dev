import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FEATURE_BADGE, parseFeaturesChecked, type FeatureState } from "../features";
import { runEvent } from "../testing";
import { buildTimeline } from "../timeline";
import type { RunEvent } from "../types";
import { FeaturesView } from "./features-view";

function payload(pass: number, states: FeatureState[], smoke: unknown = null) {
  return {
    loop: "build",
    pass,
    smoke,
    named: "F-002",
    passing: states.filter((s) => s === "passing").length,
    total: states.length,
    features: states.map((state, i) => ({
      id: `F-${String(i + 1).padStart(3, "0")}`,
      title: `Feature ${i + 1}`,
      state,
      tests: [`tests.test_app::test_f_${String(i + 1).padStart(3, "0")}_works`],
      first_passed_at_pass: state === "passing" ? pass : null,
    })),
  };
}

function check(pass: number, states: FeatureState[], smoke: unknown = null) {
  const parsed = parseFeaturesChecked(payload(pass, states, smoke));
  if (!parsed) throw new Error("not a check");
  return parsed;
}

const PASSED = { status: "passed", exit_code: 0, reason: null, output_tail: "" };
const FAILED = {
  status: "failed",
  exit_code: 1,
  reason: "smoke failed (exit 1)",
  output_tail: "boom <b>not markup</b>",
};

describe("FeaturesView", () => {
  const checks = [
    check(0, ["failing", "failing", "failing"]),
    check(1, ["passing", "failing", "failing"], PASSED),
    check(2, ["passing", "passing", "failing"], FAILED),
  ];

  it("shows the features passing, the passes used against the cap and the cost", () => {
    render(<FeaturesView checks={checks} cap={20} />);

    const view = screen.getByTestId("features");
    expect(within(view).getByText("2 of 3")).toBeTruthy();
    expect(within(view).getByText("2 of 20")).toBeTruthy();
    expect(within(view).getByText("Features passing")).toBeTruthy();
    expect(within(view).getByText("Passes used")).toBeTruthy();
    expect(within(view).getByText("Cost")).toBeTruthy();
    expect(within(view).getByText("1 failing")).toBeTruthy();
  });

  it("lists every feature with its state and the pass it first passed at", () => {
    const latest = check(2, ["passing", "passing", "failing"]);
    latest.features[0].firstPassedAtPass = 1; // F-001 passed in the pass before
    render(<FeaturesView checks={[latest]} />);

    const rows = screen.getAllByTestId("feature-row");
    expect(rows.map((r) => r.getAttribute("data-state"))).toEqual([
      "passing",
      "passing",
      "failing",
    ]);
    expect(within(rows[0]).getByText("F-001").className).toContain("font-mono");
    expect(within(rows[0]).getByText("Passed in pass 1")).toBeTruthy();
    expect(within(rows[1]).getByText("Passed in pass 2")).toBeTruthy();
    expect(within(rows[2]).getByText("—")).toBeTruthy();
  });

  it("draws every state as a status badge with its label", () => {
    const states: FeatureState[] = ["passing", "failing", "regressed", "stuck", "not_checked"];
    render(<FeaturesView checks={[check(3, states)]} />);

    for (const [i, row] of screen.getAllByTestId("feature-row").entries()) {
      const badge = FEATURE_BADGE[states[i]];
      const found = within(row).getByText(badge.label);
      expect(found.closest("[data-status]")?.getAttribute("data-status")).toBe(badge.status);
    }
  });

  it("has each pass one click away, newest first, with its smoke result as text", () => {
    render(<FeaturesView checks={checks} />);

    const passes = screen.getByTestId("feature-passes");
    expect(within(passes).getByText("Passes (3)")).toBeTruthy();
    fireEvent.click(within(passes).getByText("Passes (3)"));
    const rows = within(passes).getAllByTestId("feature-pass");
    expect(rows.map((r) => r.querySelector("span")?.textContent)).toEqual([
      "Pass 2",
      "Pass 1",
      "Baseline",
    ]);
    expect(within(rows[0]).getByText("Smoke failed")).toBeTruthy();
    expect(within(rows[0]).getByText("smoke failed (exit 1)")).toBeTruthy();
    // The output is repo output: shown as text, never as markup.
    expect(within(rows[0]).getByText("boom <b>not markup</b>")).toBeTruthy();
    expect(within(rows[0]).queryByRole("strong")).toBeNull();
    expect(within(rows[1]).getByText("Smoke passed")).toBeTruthy();
  });

  it("shows a loading skeleton, an empty state and an error with Retry", () => {
    const { rerender } = render(<FeaturesView checks={[]} loading />);
    expect(screen.getByText("Loading the features…")).toBeTruthy();

    rerender(<FeaturesView checks={[]} />);
    expect(screen.getByText("No pass has been graded yet.")).toBeTruthy();

    const retry = vi.fn();
    rerender(<FeaturesView checks={[]} error="Could not load the features." onRetry={retry} />);
    expect(screen.getByText("Could not load the features.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(retry).toHaveBeenCalledOnce();
  });
});

describe("parseFeaturesChecked", () => {
  it("reads the event and leaves out a malformed feature", () => {
    const raw = payload(1, ["passing", "failing"]);
    raw.features.push({
      id: "F-009",
      title: "x",
      state: "wrong" as FeatureState,
      tests: [],
      first_passed_at_pass: null,
    });

    const parsed = parseFeaturesChecked(raw);

    expect(parsed?.features.map((f) => f.id)).toEqual(["F-001", "F-002"]);
    expect(parsed?.named).toBe("F-002");
    expect(parseFeaturesChecked({ nothing: true })).toBeNull();
  });
});

describe("the timeline of a features loop", () => {
  function at(seq: number, type: string, nodeId: string | null, body: RunEvent["payload"] = {}) {
    return { ...runEvent(seq, type, body), node_id: nodeId } as RunEvent;
  }

  it("keeps the engine's grading on the loop's step, the baseline first", () => {
    const timeline = buildTimeline([
      at(1, "run_started", null),
      at(2, "node_started", "build"),
      at(3, "loop_iteration_started", "build", { iteration: 1 }),
      at(4, "features_checked", "build", payload(0, ["failing", "failing"])),
      at(5, "features_checked", "build", payload(1, ["passing", "failing"], PASSED)),
      at(6, "loop_condition_evaluated", "build", { iteration: 1, result: false }),
      at(7, "node_completed", "build", { stop_reason: "all_features_pass", iterations: 1 }),
    ]);

    const [loop] = timeline.steps;
    expect(loop.features?.map((c) => [c.pass, c.passing])).toEqual([
      [0, 0],
      [1, 1],
    ]);
    expect(loop.stopReason).toBe("all_features_pass");
  });
});
