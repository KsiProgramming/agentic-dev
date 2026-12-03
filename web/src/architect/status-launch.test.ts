import { describe, expect, test } from "vitest";

import { awaitingLaunch } from "./api";
import { launchText } from "./status";
import { stashHandoff, takeHandoff } from "./handoff";

describe("the Autonomous hand-off (9.7)", () => {
  const valid = { mode: "autonomous", status: "valid", launch: null, finished_at: null } as const;

  test("a draft that did not start says why, one that started or is not Autonomous says nothing", () => {
    expect(launchText({ ...valid, launch: { started: false, reason: "over_budget" } })).toMatch(
      /above the budget/,
    );
    expect(launchText({ ...valid, launch: { started: true } })).toBeNull();
    expect(launchText({ ...valid, mode: "assisted" })).toBeNull();
    expect(launchText(valid)).toBeNull();
  });

  test("the page waits for the decision for two minutes, then stops", () => {
    const end = "2026-12-03T10:00:00Z";
    const at = Date.parse(end);
    expect(awaitingLaunch({ ...valid, finished_at: end }, at + 5_000)).toBe(true);
    expect(awaitingLaunch({ ...valid, finished_at: end }, at + 3 * 60_000)).toBe(false);
    expect(awaitingLaunch({ ...valid, launch: { started: true }, finished_at: end }, at)).toBe(
      false,
    );
    expect(awaitingLaunch({ ...valid, mode: "assisted" }, at)).toBe(false);
  });

  test("the goal reaches the builder once", () => {
    stashHandoff("docs", { goal: "Document it", repo: "acme/api" });
    expect(takeHandoff("docs")).toEqual({ goal: "Document it", repo: "acme/api" });
    expect(takeHandoff("docs")).toBeNull();
  });
});
