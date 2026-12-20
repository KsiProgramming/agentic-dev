import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { runEvent } from "../testing";
import { buildTimeline } from "../timeline";
import { recordLine } from "../run-record";
import { RunBanner } from "./run-banner";
import { RunRecordOutcome } from "./run-record-outcome";

test("pushed shows the badge, a link to summary.md and the commit", () => {
  render(
    <RunRecordOutcome
      result={{
        status: "pushed",
        url: "https://github.com/acme/shop/blob/agentic/runs/v1/runs/2026/r1/summary.md",
        commit: "0123456789abcdef0123456789abcdef01234567",
        path: "runs/2026/r1/summary.md",
      }}
    />,
  );
  expect(screen.getByText("Run record pushed")).toBeTruthy();
  const link = screen.getByRole("link", { name: /summary\.md/ });
  expect(link.getAttribute("href")).toContain("github.com/acme/shop");
  expect(link.className).not.toContain("font-mono");
  expect(screen.getByText("01234567")).toBeTruthy();
});

test("a pushed record without an https url is not linked", () => {
  render(
    <RunRecordOutcome
      result={{ status: "pushed", url: null, commit: null, path: "x/summary.md" }}
    />,
  );
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.getByText("x/summary.md")).toBeTruthy();
});

test.each([
  ["not_approved", "Run record not pushed (not approved)"],
  ["rejected", "Run record not pushed (rejected)"],
  ["expired", "Run record not pushed (expired)"],
])("skipped for %s says why", (reason, line) => {
  render(<RunRecordOutcome result={{ status: "skipped", reason }} />);
  expect(screen.getByTestId("run-record-outcome").textContent).toBe(line);
});

test("failed shows a failed badge and the reason as text", () => {
  render(
    <RunRecordOutcome
      result={{ status: "failed", code: "push_refused", message: "protected branch" }}
    />,
  );
  expect(screen.getByText("Run record not pushed")).toBeTruthy();
  expect(screen.getByText(/GitHub refused the push: protected branch/)).toBeTruthy();
});

test("the timeline takes the run_record events onto the run and the step they name", () => {
  const timeline = buildTimeline([
    runEvent(1, "run_started"),
    { ...runEvent(2, "node_started", { node_type: "tool" }), node_id: "run_record" },
    { ...runEvent(3, "run_record_skipped", { reason: "not_approved" }), node_id: "run_record" },
    runEvent(4, "run_completed"),
  ]);
  expect(timeline.runRecord).toEqual({ status: "skipped", reason: "not_approved" });
  expect(timeline.steps.find((s) => s.id === "run_record")?.runRecord).toEqual(timeline.runRecord);
  expect(recordLine(timeline.runRecord!)).toBe("Run record not pushed (not approved)");

  const pushed = buildTimeline([
    runEvent(1, "run_started"),
    runEvent(2, "run_record_pushed", {
      branch: "agentic/runs/v1",
      path: "runs/r/summary.md",
      commit: "abc",
      url: "javascript:alert(1)",
    }),
  ]);
  expect(pushed.runRecord).toEqual({
    status: "pushed",
    url: null,
    commit: "abc",
    path: "runs/r/summary.md",
  });
});

test("a failed push is a warning banner that says the run itself completed", () => {
  render(
    <RunBanner
      banner={{ kind: "record_failed", code: "retries_exhausted", message: null }}
      onGoToStep={() => {}}
    />,
  );
  const banner = screen.getByTestId("run-banner");
  expect(banner.getAttribute("data-kind")).toBe("record_failed");
  expect(banner.textContent).toContain("The run record was not pushed");
  expect(banner.textContent).toContain("The run itself completed");
});
